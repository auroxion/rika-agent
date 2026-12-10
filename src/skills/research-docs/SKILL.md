---
name: research-docs
description: Research from local documentation and the workspace itself. Use for questions about this codebase, vendored docs, or bundled references before touching the live web. Enabled by default.
license: GPL-3.0-or-later
compatibility: aira-desktop>=0.1
metadata:
  category: research
---

# Documentation research

1. Start with what the workspace already contains: `search_docs`, `read_spill`, and the file tools over the attached workspace.
2. Prefer the project's own README, docs tree, and inline contract tests over memory or assumption.
3. Quote the file path and line for every claim about the codebase.
4. Only escalate to web research when the local answer is missing or stale; hand the open questions to the `research-web` skill.
5. Never invent API names — verify they exist in the searched sources.
