---
name: git-commit-hygiene
description: Keeping git history small, honest, and reviewable.
when_to_use: When committing changes or preparing a release.
---
Stage whole logical units, not drive-by hunks. The subject line is
imperative, <= 72 characters, and names the subsystem (`feat(mcp): ...`,
`fix(ide): ...`, `docs: ...`). The body, when needed, explains why, not
what — the diff already says what.

Rules:
- Never commit credentials, `.agent/` runtime state, editor droppings, or
  generated artifacts. Check `git status` for strays before staging.
- Never rewrite or force-push shared history; never amend a commit that
  failed hooks (fix, re-stage, new commit).
- One green build per commit: the suite passes before `git commit`.
