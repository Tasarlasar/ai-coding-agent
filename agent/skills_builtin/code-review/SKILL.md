---
name: code-review
description: Reviewing code for correctness, readability, and fit with the design.
when_to_use: When asked to review, audit, or approve changes.
---
Read the diff before the surrounding file; judge the change, then its
context. Report findings by severity (high, medium, low), each with a
file path and a concrete fix, citing the requirement or design ID it
violates. Approve unless something is wrong, missing, or contradicts the
requirements — a style-only objection is a low finding, not a revision.

Check, in order: correctness (does it do what the requirement says),
error handling at trust boundaries, naming and duplication, dead code,
and fit with the existing architecture. Never invent requirements.
