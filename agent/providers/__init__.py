"""Provider interface: the agent core only depends on this module."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol


@dataclass
class ToolCall:
    """A tool call requested by the model."""
    id: str
    name: str
    arguments: dict  # {"__parse_error": raw} when the raw string is not a JSON object
    raw_arguments: str


@dataclass
class Response:
    """A model reply: optional text, tool calls and token usage."""
    text: str | None = None
    tool_calls: list[ToolCall] = field(default_factory=list)
    usage_total_tokens: int | None = None


class ProviderError(Exception):
    """One-line, already scrubbed message. `retryable` marks transient failures."""

    def __init__(self, message: str = "", retryable: bool = False, code: str | None = None,
                 retry_after: float | None = None):
        super().__init__(message)
        self.retryable = retryable
        self.code = code  # stable error code, e.g. provider_rate_limited
        self.retry_after = retry_after  # seconds the server asked us to wait, when known


class Provider(Protocol):
    """Anything that can turn messages and tool schemas into a Response."""

    def complete(self, messages: list[dict], tools: list[dict]) -> Response:
        """Send messages and tool schemas to the model and return its reply."""
        ...
