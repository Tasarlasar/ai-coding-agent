"""Skills subsystem: discovery, precedence, validation, index, and pinning.

Exports: `SkillRegistry`, `Skill`, `load_skills`, `build_index`.
"""
from agent.skills.index import build_index, build_index_line
from agent.skills.loader import Skill, SkillRegistry, load_skills

__all__ = ["Skill", "SkillRegistry", "load_skills", "build_index", "build_index_line"]
