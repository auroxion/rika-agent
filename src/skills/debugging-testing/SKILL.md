---
name: debugging-testing
description: Reproduce defects, isolate root causes, build regression tests, and validate software behavior systematically.
license: GPL-3.0-or-later
compatibility: aira-desktop>=0.1
metadata:
  category: engineering
  version: "1.0"
---

# Debugging and testing

1. Capture exact symptoms, reproduction steps, environment, expected behavior, and actual behavior.
2. Reproduce before editing. Reduce the case while preserving the failure.
3. Trace the path across UI, transport, runtime, storage, and external dependencies. Inspect real payloads and logs with secrets redacted.
4. Form ranked hypotheses and run experiments that distinguish them. Change one variable at a time when practical.
5. Identify root cause rather than masking symptoms. Check lifecycle, concurrency, state transitions, retries, timeouts, and cleanup.
6. Add a regression test that fails before the fix and passes after it. Cover adjacent boundary and failure cases.
7. Run tests from narrow to broad. Separate unit, contract, integration, GUI, and packaged-runtime coverage.
8. Report reproducibility, root cause, changed files, commands executed, results, skipped tests, and remaining uncertainty.

A green unit suite does not prove GUI, packaging, network integration, or production behavior.
