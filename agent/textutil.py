"""Small text helpers shared by the CLI and the IDE chat."""
from __future__ import annotations

import re
import unicodedata

# CSI (ESC [ ... final), SS3 (ESC O x) and two-character ESC sequences, as echoed for arrow keys etc.
_ESCAPE = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|O[@-~]|[@-Z\\-_])")
NO_INPUT_HINT = "ignored: that line held only control characters (for example Ctrl-R or an arrow key). Type a task or /help."


def clean_input(text: str) -> str:
    """Remove terminal escape sequences and control characters, keeping newlines and tabs."""
    text = _ESCAPE.sub("", text)
    return "".join(c for c in text if c in "\n\t" or unicodedata.category(c) != "Cc")
