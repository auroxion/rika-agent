---
name: plan-work
description: Build an implementation plan before changing files or executing consequential work.
license: GPL-3.0-or-later
compatibility: aira-desktop
metadata:
  category: planning
---

## Workflow

1. Restate the requested outcome and identify the real backend or tool contracts required.
2. Inspect the relevant local source and existing tests before modifying behavior.
3. Present a short, ordered implementation plan when the user has requested planning or when a change is consequential.
4. Implement only after the plan is approved or the user has explicitly asked to proceed.
5. Verify every changed contract with targeted tests before reporting completion.

Do not describe a control, feature, or integration as available unless its backend path is implemented and verified.
