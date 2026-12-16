# Ciro Skills Guide

This guide covers [explicit provider chat](USER_GUIDE.md#2-ask-the-cli-agent-to-do-a-task). The default local goal runner does not load these tools.

Skills are local instruction packs (a `SKILL.md` each) that keep agent
behavior consistent without inflating every prompt. Content is trusted only
from three directories; it is never loaded from tool results or the network.

## Where skills come from

Scan order, lowest to highest precedence (same name: higher source wins):

1. builtins shipped with the package: `write-tests`,
   `git-commit-hygiene`, `code-review`, `debug-loop-discipline`,
   `docs-update`;
2. global: `~/.config/agent-cli/skills/`;
3. workspace: `<workspace>/.agent/skills/`.

## Writing a SKILL.md

```markdown
---
name: deploy-check
description: Pre-deploy verification steps.
when_to_use: When asked to verify a deployment.
---
(body markdown, up to `skill_body_max_chars`, default 4000)
```

The front matter is parsed line by line: `name` must match
`[a-z0-9_-]{1,50}`, `description` is capped at 500 characters, and
`when_to_use` is required. Files that fail validation are skipped with a
warning — including anything matching the safety denylist (instructions to
ignore/bypass/disable permissions, `session_allow` mutation, references to
`.agent/config.json`).

## How the model sees skills

- An always-included index (~200 tokens) is appended to the system prompt
  of every task, listing each skill's name, when-to-use and description.
- The `use_skill` tool (category `read`) loads a body on demand; the
  result starts `## Skill: <name>`.
- Pinning loads the body into the system prompt for the whole session:
  - CLI: `--skill <name>` (unknown name: startup error) or `#<name>` in
    the REPL (exact match; anything else stays a normal task).
  - IDE: the Skills panel's Pin button (`POST /api/skills/<name>/pin`).
- Token accounting is approximate (chars/4) and reported per run.

## Factory roles

`RoleSpec.skills` names the skills a role starts with; the Tester role
ships with `("write-tests",)`. Their bodies are appended to the role's
system prompt up front, and `use_skill` is added to its tools.
