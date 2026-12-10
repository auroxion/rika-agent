---
name: technical-writing
description: Create clear technical documentation, tutorials, API references, runbooks, and engineering handoffs grounded in verified implementation.
license: GPL-3.0-or-later
compatibility: aira-desktop>=0.1
metadata:
  category: writing
  version: "1.0"
---

# Technical writing

1. Identify audience, task, prerequisite knowledge, supported version, and expected outcome.
2. Verify every command, option, API name, path, and configuration key against the actual implementation or authoritative docs.
3. Organize around user tasks and outcomes. Put prerequisites, steps, expected results, troubleshooting, and rollback where relevant.
4. Use consistent terminology and distinguish required, optional, default, deprecated, and experimental behavior.
5. Make examples minimal but executable. Include expected output only when observed or clearly labeled illustrative.
6. Explain errors in terms of cause and remedy. Avoid vague instructions such as "configure appropriately".
7. Keep docs synchronized with code and tests; identify version assumptions and platform differences.
8. Review for ambiguity, stale links, unsupported claims, and accidental secrets.
