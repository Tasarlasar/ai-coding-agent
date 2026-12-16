"""Offline tool exchanges for the IDE and CLI."""
import json

from agent.providers import Response, ToolCall


def tc(i: int, name: str, **args) -> ToolCall:
    """Build a tool call."""
    return ToolCall(f"call{i}", name, args, json.dumps(args))


def chat_script(workspace_name: str) -> list[Response]:
    """Scripted single-agent chat: list, write (permission prompt), edit (a diff hunk), report."""
    return [
        Response(tool_calls=[tc(1, "list_dir", path=".")], usage_total_tokens=40),
        Response(tool_calls=[tc(2, "write_file", path="notes.txt", content="line one\nline two\n",
                                reason="create a notes file")], usage_total_tokens=40),
        Response(tool_calls=[tc(3, "edit_file", path="notes.txt", old_text="line two", new_text="line 2",
                                reason="shorten the second line")], usage_total_tokens=40),
        Response(text=f"Created and edited notes.txt in {workspace_name}.", usage_total_tokens=20),
    ]


def goal_script():
    """Exercise isolated delegation and review without shell access."""
    return [
        Response(tool_calls=[tc(1, "delegate", role="explorer", objective="List workspace files.")]),
        Response(tool_calls=[tc(2, "list_dir", path=".")]),
        Response(text="Inspected the workspace."),
        Response(tool_calls=[tc(3, "delegate", role="coder", objective="Write a demo module.")]),
        Response(tool_calls=[tc(4, "write_file", path="demo.py", content="value = 42\n")]),
        Response(text="Wrote demo.py."),
        Response(tool_calls=[tc(5, "write_file", path="test_demo.py", content="from demo import value\n\ndef test_value():\n    assert value == 42\n")]),
        Response(text="Created demo.py and test_demo.py. No tests were run."),
        Response(text="No tests were run in the offline scripted demo."),
    ]
