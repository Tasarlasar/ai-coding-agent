"""Hooks subsystem: config parsing, event definitions, and the runner.

Exports: `HookConfig`, `load_hooks`, `HOOK_EVENTS`, `build_payload`,
`matches`. `HookRunner` arrives with slice msh-015.
"""
from agent.hooks.config import HookConfig, load_hooks
from agent.hooks.events import (
    HOOK_EVENTS,
    MATCHLESS_EVENTS,
    PRE_EVENTS,
    PREVIEW_CHARS,
    build_payload,
    matches,
    scrub_preview,
)

__all__ = [
    "HookConfig",
    "load_hooks",
    "HOOK_EVENTS",
    "MATCHLESS_EVENTS",
    "PRE_EVENTS",
    "PREVIEW_CHARS",
    "build_payload",
    "matches",
    "scrub_preview",
]
