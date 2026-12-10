---
name: prompt-context-engineering
description: Design, evaluate, and optimize system prompts, tool instructions, context assembly, and agent workflows for reliability and token efficiency.
license: GPL-3.0-or-later
compatibility: aira-desktop>=0.1
metadata:
  category: engineering
  version: "1.0"
---

# Prompt and context engineering

1. Define the task success criteria, model constraints, available tools, and failure modes before changing instructions.
2. Separate policy, stable system behavior, task-specific context, retrieved data, and tool results. Keep untrusted data clearly delimited.
3. Prefer concise, testable instructions with explicit priorities and conflict resolution over long persona descriptions.
4. Use progressive disclosure: expose short skill descriptions first, then load detailed instructions and references only when needed.
5. Specify tool preconditions, schemas, expected outputs, error handling, and when to ask the user rather than guessing.
6. Build representative evaluation cases, including ambiguous requests, prompt injection, tool failure, long context, and conflicting instructions.
7. Measure task success, tool correctness, latency, and token/context cost across multiple runs where feasible.
8. Change one major instruction variable at a time and keep a regression set. Do not infer improvement from a single successful example.

Do not use prompt wording to pretend a missing tool, permission, or runtime capability exists.
