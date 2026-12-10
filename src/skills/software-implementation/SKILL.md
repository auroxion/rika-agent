---
name: software-implementation
description: Implement software changes from a verified requirement with minimal scope, maintainable code, tests, and a clear handoff.
license: GPL-3.0-or-later
compatibility: aira-desktop>=0.1
metadata:
  category: engineering
  version: "1.0"
---

# Software implementation

1. Convert the request into observable acceptance criteria and identify non-goals.
2. Inspect repository structure, contribution instructions, architecture, dependencies, existing patterns, and relevant tests before editing.
3. Trace the runtime path end to end. Verify symbols and contracts from source; do not invent APIs or assume a function is called because it exists.
4. Plan the smallest coherent change. Preserve public interfaces unless the task explicitly changes them.
5. Implement incrementally with clear names, typed boundaries, explicit errors, and comments only where they explain non-obvious reasoning.
6. Add regression tests for the behavior, edge cases, and failure paths. Prefer deterministic tests without network or real external side effects.
7. Run formatting, lint, type checks, targeted tests, and broader tests as appropriate. Report exact commands and results.
8. Review the final diff for accidental changes, secrets, generated files, compatibility, and incomplete TODOs.

Do not claim tests passed unless they were run. Do not commit, push, publish, or delete user data unless explicitly requested.
