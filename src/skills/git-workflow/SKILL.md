---
name: git-workflow
description: Use Git safely for repository inspection, branching, commits, conflict resolution, and release preparation.
license: GPL-3.0-or-later
compatibility: aira-desktop>=0.1
metadata:
  category: engineering
  version: "1.0"
---

# Git workflow

1. Inspect `git status`, current branch, remotes, recent history, and repository instructions before acting.
2. Understand existing user changes. Never overwrite, reset, stash-drop, or clean untracked files without explicit approval.
3. Keep changes focused and reviewable. Separate unrelated fixes into distinct commits when asked to commit.
4. Before commit, inspect the full diff, whitespace errors, generated files, secrets, and tests.
5. Write commit messages that describe the behavioral change and rationale.
6. For conflicts, inspect both sides and surrounding intent; do not resolve by blindly accepting ours/theirs.
7. Do not force-push, rewrite shared history, delete branches, create releases, or push to remotes unless explicitly requested.
8. Report branch, commit hash, changed files, and verification results only when actually observed.
