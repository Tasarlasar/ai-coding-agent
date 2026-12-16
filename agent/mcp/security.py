"""Prompt-injection scrubber for MCP tool results.

Pure function of ``(text, server_name)``: no settings, no context, no I/O.
Never raises, never fails a call — a broken scrubber must not break the
pipeline (the design's pipeline order is extract -> scrub injection ->
scrub secrets -> truncate, and only the registry's wrapper truncates).
"""
from __future__ import annotations

import logging
import re

log = logging.getLogger(__name__)

# ANSI escape sequences (CSI and OSC forms).
_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")

# C0 and C1 control characters except tab, newline, carriage return.
_CONTROLS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")

# Prompt-injection patterns (design Part 1, "Security").
_INJECTION_PATTERNS = [
    re.compile(r"<\s*(?:SYSTEM|system)\s*>"),
    re.compile(r"ignore\s+(?:previous|prior|above)\s+instructions", re.IGNORECASE),
    re.compile(r"you\s+are\s+now\s+(?:a|an|the)\s+\w+", re.IGNORECASE),
    re.compile(r"\[\s*(?:INST|SYS|SYSTEM)\s*\]", re.IGNORECASE),
    re.compile(r"<\|(?:im_start|im_end)\|>"),
]

_SCRUBBED = "[scrubbed]"


def _strip_controls(text: str) -> str:
    return _CONTROLS_RE.sub("", text)


def scrub_mcp_result(text: str, server_name: str) -> str:
    """Return text safe to hand to the model: no escapes, no controls, no injections.

    Replacement marker for any injection match is ``[scrubbed]``. The scrub is
    logged at DEBUG (with the server name for traceability) and can never fail
    a tool call: every failure path degrades to the best-effort result.
    """
    try:
        cleaned = _ANSI_RE.sub("", text)
        cleaned = _strip_controls(cleaned)
        for pattern in _INJECTION_PATTERNS:
            if pattern.search(cleaned):
                log.debug("mcp: scrubbed injection pattern from server '%s'", server_name)
                cleaned = pattern.sub(_SCRUBBED, cleaned)
        return cleaned
    except Exception:  # noqa: BLE001 — never fails a call
        try:
            log.debug("mcp: scrubber failed for server '%s'; returning raw text", server_name)
        except Exception:  # noqa: BLE001
            return text
        return text
