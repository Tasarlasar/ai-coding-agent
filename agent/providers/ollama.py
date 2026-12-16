"""Native local chat. No API keys, discovery, proxy, or cloud fallback."""
from __future__ import annotations

import json
import re
import uuid

import httpx

from agent.providers import ProviderError, Response, ToolCall

MODEL = "qwen3:4b-instruct"
THINKING_MODEL = "qwen3:4b"
WINDOW = 8192


def _cost(value) -> int:
    """Estimate serialized tokens, accounting for UTF-8 and dense numbers in source."""
    data = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()
    return (len(data) + 2 * sum(c in b"0123456789" for c in data)) // 3 + 8


def _available(window: int, tools: list[dict]) -> int:
    # Leave headroom for Ollama's template and tokenizer estimation error.
    return window - _cost(tools) - max(192, window // 16)


def _history(messages: list[dict]) -> list[dict]:
    history = []
    names = {}
    for message in messages:
        item = {"role": message["role"], "content": message.get("content") or ""}
        if message.get("tool_calls"):
            calls = []
            for call in message["tool_calls"]:
                fn = call["function"]
                names[call["id"]] = fn["name"]
                calls.append({"function": {"name": fn["name"], "arguments": json.loads(fn["arguments"])}})
            item["tool_calls"] = calls
        if message["role"] == "tool":
            item["tool_name"] = names[message["tool_call_id"]]
        history.append(item)
    return history


class OllamaProvider:
    """One request at a time, using the same model for all roles."""

    def __init__(self, *, seed: int | None = None, thinking: bool = False):
        if seed is not None and (type(seed) is not int or not 0 <= seed < 2**31):
            raise ValueError("Use an integer seed between 0 and 2147483647.")
        if type(thinking) is not bool:
            raise TypeError("Thinking must be a boolean.")
        self.seed = seed
        self.model = THINKING_MODEL if thinking else MODEL
        self.last_budget: dict = {}

    def complete(self, messages: list[dict], tools: list[dict], *, window: int = WINDOW) -> Response:
        self.last_budget = {}
        if type(window) is not int or not 2000 <= window <= WINDOW:
            raise ProviderError(f"Use a local window between 2000 and {WINDOW} tokens.")
        remaining = _available(window, tools) - _cost(messages)
        if remaining < 1:
            raise ProviderError("Local context full. Shorten attachments or reduce tools.")
        options = {"num_ctx": window, "num_predict": remaining}
        if self.seed is not None:
            options["seed"] = self.seed
        self.last_budget = {"window": window, "reply_limit": remaining}
        try:
            # Non-streaming requests include reasoning and generation in a single read.
            timeout = httpx.Timeout(max(180, 60 + remaining / 8), connect=5)
            with httpx.Client(trust_env=False, timeout=timeout) as client:
                response = client.post("http://127.0.0.1:11434/api/chat", json={
                    "model": self.model, "messages": _history(messages), "tools": tools,
                    **({"think": True} if self.model == THINKING_MODEL else {}),
                    "stream": False,
                    "options": options,
                })
            if response.status_code == 404:
                raise ProviderError(f"Local model missing. Run ollama pull {self.model}.")
            response.raise_for_status()
            data = response.json()
            prompt = int(data.get("prompt_eval_count", 0))
            generated = int(data.get("eval_count", 0))
            self.last_budget.update(prompt=prompt, generated=generated,
                                    thinking=bool(data.get("message", {}).get("thinking")))
            if data.get("done_reason") == "length":
                raise ProviderError("Local generation reached its limit. No partial tool call was executed.")
            msg = data["message"]
            content = msg.get("content", "")
            calls = []
            for item in msg.get("tool_calls") or []:
                fn = item["function"]
                args = fn["arguments"]
                if not isinstance(fn["name"], str) or not isinstance(args, dict):
                    raise ValueError
                # Some local tool calls double-escape an entire Python module.
                # Normalize before permissions, hooks and history see the proposal.
                source = args.get("content")
                path = args.get("path")
                if (fn["name"] == "write_file" and isinstance(path, str) and path.endswith(".py")
                        and isinstance(source, str) and len(source) <= 64_000
                        and "\n" not in source and "\r" not in source and source.count(r"\n") >= 2
                        and re.match(r"(?:class|(?:async )?def) \w+(?:\([\w, ]*\))?:\\n +", source)
                        and '"""' not in source and "'''" not in source and "\\" not in source.replace(r"\n", "")):
                    candidate = source.replace(r"\n", "\n")
                    try:
                        compile(candidate, "<write_file>", "exec", dont_inherit=True)
                    except (SyntaxError, ValueError, RecursionError, OverflowError):
                        pass
                    else:
                        args["content"] = candidate
                        self.last_budget["normalized_newlines"] = True
                calls.append(ToolCall(uuid.uuid4().hex, fn["name"], args, json.dumps(args)))
            if not isinstance(content, str) or not (content.strip() or calls):
                raise ValueError
            return Response(content or None, calls, prompt + generated)
        except httpx.HTTPStatusError as exc:
            raise ProviderError(f"Ollama rejected the request (HTTP {exc.response.status_code}).") from None
        except httpx.ReadTimeout:
            raise ProviderError("Local generation timed out. No partial tool call was executed.") from None
        except httpx.HTTPError:
            raise ProviderError("Cannot reach local Ollama. Check ollama serve and available memory.") from None
        except (ValueError, TypeError, AttributeError, KeyError, OverflowError):
            raise ProviderError("Invalid Ollama chat message or tool call.") from None
