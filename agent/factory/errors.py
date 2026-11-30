"""Error codes and one-line, actionable user messages. Pure; messages never contain secrets."""
from __future__ import annotations
from agent import secrets

MESSAGES = {
    "provider_rate_limited": "the provider kept rate limiting requests; wait a minute, lower 'concurrency' or raise "
                             "'min_call_interval_s', then resume",
    "provider_timeout": "the provider timed out; check the endpoint or try again later",
    "provider_auth": "the provider rejected the API key; check the key and the model name in /config",
    "provider_unreachable": "could not reach the provider; check the network and api_base",
    "step_limit": "the agent ran out of steps; raise roles.<Role>.max_steps or simplify the task",
    "token_budget": "the token budget was used up; raise token_budget or simplify the task",
    "tool_missing": "a tool is not installed and was skipped",
    "scope_violation": "an agent tried to write outside its allowed paths",
    "validation_failed": "the artifact failed validation",
    "acceptance_failed": "some requirements are not covered or not passing",
    "debug_limit": "tests still fail after the debug round limit",
}

def message(code: str, detail: str = "") -> str:
    """Return `code: text`, with the optional detail appended after the text."""
    text = MESSAGES.get(code, code.replace("_", " "))
    return f"{code}: {text}" + (f" ({detail})" if detail else "")

def from_outcome(outcome: str, error: str | None, provider_code: str | None = None) -> str | None:
    """Map an agent-loop outcome to a coded message, or None when no code applies."""
    if outcome == "provider_error":
        return message(provider_code, "") if provider_code in MESSAGES else None
    if outcome == "step_limit":
        return message("step_limit", error or "")
    return None

def resume_hint(run_id: str) -> str:
    """Command that continues an interrupted or failed run."""
    return f"agent factory --resume {run_id}"

def clean(text: str, secret_values=()) -> str:
    """Single line, scrubbed and bounded: no stack traces, no secrets."""
    one = " ".join(str(text).split())
    return secrets.scrub(one, list(secret_values))[:300]
