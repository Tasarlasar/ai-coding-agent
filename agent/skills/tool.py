"""The use_skill tool: lazy, token-controlled skill body loading."""
from __future__ import annotations

from agent.tools import Tool, ToolResult, _schema


def use_skill_tool(registry) -> Tool:
    """Build the `use_skill` Tool bound to a SkillRegistry (category: read)."""
    def run(args: dict, ctx) -> ToolResult:
        name = args.get("name", "")
        skill = registry.get(name) if isinstance(name, str) else None
        if skill is None:
            available = ", ".join(s.name for s in registry.all()) or "(none installed)"
            return ToolResult(False, f"ERROR: skill '{name}' not found. Available: {available}")
        registry.note_activated(skill.name)
        return ToolResult(True, f"## Skill: {skill.name}\n\n{registry.body(skill)}")

    return Tool(
        name="use_skill", category="read",
        schema=_schema(
            "use_skill",
            "Load the full instructions of an installed skill by name. Use it when a task "
            "matches a skill in the available-skills list; the result is the skill's body.",
            {"name": {"type": "string", "description": "the skill's exact name"}},
            ["name"]),
        run=run)
