---
name: code-review
description: Review or improve a code change with scoped evidence and regression checks. Use when inspecting a patch, diagnosing a defect, or proposing a safe implementation change.
license: GPL-3.0-or-later
compatibility: aira-desktop>=0.1
metadata:
  category: engineering
---

# Code review

1. State the intended behavior and identify the smallest relevant files, public contracts, and tests.
2. Inspect the current implementation before proposing a change; avoid inferring behavior from names alone.
3. Identify correctness, security, lifecycle, error-handling, and compatibility risks separately.
4. Prefer minimal, reversible changes that preserve typed boundaries and user data.
5. Add or update a regression that reproduces the defect, then run the narrow test before broader validation.
6. Report changed behavior, verification evidence, and remaining limitations.

Do not merge, publish, delete data, or execute destructive commands without explicit approval.
