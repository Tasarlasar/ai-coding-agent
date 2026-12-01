---
name: docs-update
description: Keeping documentation in step with the code it describes.
when_to_use: When a change alters behavior, config, or user-facing flows.
---
Every behavior change ships with its documentation: README section,
user-guide page, or docstring. Write for the reader who has never seen
the feature: what it does, one concrete example, and where the knobs
live. Prefer a short example over a paragraph of prose.

Cite requirement or design IDs where the docs describe intended
behavior. Delete documentation for removed features; stale docs are
worse than none. Verify that referenced commands, files, and paths
actually exist in the repository before finishing.
