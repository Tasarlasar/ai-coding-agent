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
from agent.hooks.runner import SNIPPET_CAP, HookDecision, HookRunner, writing_config

__all__ = [
    "HOOK_EVENTS",
    "MATCHLESS_EVENTS",
    "PREVIEW_CHARS",
    "PRE_EVENTS",
    "SNIPPET_CAP",
    "HookConfig",
    "HookDecision",
    "HookRunner",
    "build_payload",
    "load_hooks",
    "matches",
    "scrub_preview",
    "writing_config",
]
