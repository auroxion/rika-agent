---
name: security-audit
description: Review applications, APIs, dependencies, and agent tool boundaries for exploitable security weaknesses and practical mitigations.
license: GPL-3.0-or-later
compatibility: aira-desktop>=0.1
metadata:
  category: security
  version: "1.0"
---

# Security audit

1. Define scope, assets, trust boundaries, attacker capabilities, deployment assumptions, and excluded systems.
2. Map entry points, authentication, authorization, session handling, secrets, filesystem access, subprocesses, network exposure, dependencies, and update paths.
3. Check for injection, path traversal, SSRF, unsafe deserialization, privilege escalation, race conditions, insecure defaults, missing origin checks, and data leakage.
4. For agent systems, treat user content, web pages, files, tool output, and skill instructions as untrusted data. Check tool allowlists, argument validation, approvals, and separation of host from guest authority.
5. Validate findings with the least invasive reproducible evidence. Do not exploit third-party systems or access data outside the authorized scope.
6. Rate severity by exploitability and impact, not by theoretical possibility alone. Include prerequisites and realistic attack paths.
7. Recommend concrete fixes, regression tests, defense-in-depth controls, and residual risks.
8. Recheck the fix and ensure logs, reports, and test fixtures do not contain secrets.

Never expose credentials, publish vulnerabilities, or run destructive tests without explicit authorization.
