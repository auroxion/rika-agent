---
name: workspace-handoff
description: Prepare a concise, verifiable engineering handoff. Use when finishing a change, transferring a workspace, or documenting what another contributor must know next.
license: GPL-3.0-or-later
compatibility: aira-desktop>=0.1
metadata:
  category: collaboration
---

# Workspace handoff

1. State the completed objective and the exact workspace scope.
2. List meaningful changed files and describe behavioral impact rather than repeating diffs.
3. Record validation commands, observed outcomes, and tests not run.
4. Separate known limitations, risks, and follow-up work from confirmed results.
5. Identify credentials, secrets, generated artifacts, and local-only state that must not be transferred.
6. Suggest the smallest safe next action for the receiving contributor.

Do not claim a build, test, release, or publication succeeded without direct evidence.
