---
name: workflow-automation
description: Turn repeatable multi-step tasks into reliable workflows with explicit triggers, state, retries, logging, and recovery.
license: GPL-3.0-or-later
compatibility: aira-desktop>=0.1
metadata:
  category: automation
  version: "1.0"
---

# Workflow automation

1. Define trigger, inputs, outputs, completion condition, side effects, and failure behavior.
2. Separate deterministic steps from model judgment. Use code for parsing, calculations, validation, and repetitive transformations where possible.
3. Make each step idempotent or define deduplication and recovery for repeated execution.
4. Validate inputs and external responses; use timeouts, bounded retries, and backoff.
5. Persist only the minimum state needed to resume. Record step status and safe identifiers, not secrets or unnecessary personal data.
6. Require explicit approval for external or irreversible actions such as sending, purchasing, publishing, deleting, or changing access.
7. Test success, partial failure, retry, cancellation, and resume paths.
8. Provide an execution summary with completed steps, skipped steps, failures, and next action.
