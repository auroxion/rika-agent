---
name: api-integration
description: Design, implement, and debug API integrations with verified schemas, authentication, retries, pagination, and robust error handling.
license: GPL-3.0-or-later
compatibility: aira-desktop>=0.1
metadata:
  category: engineering
  version: "1.0"
---

# API integration

1. Identify the authoritative API documentation, version, base URL, authentication model, rate limits, pagination, and deprecation policy.
2. Verify endpoint paths, methods, request/response schemas, and error formats from current documentation or captured contracts.
3. Keep credentials in the approved secret store or environment mechanism; never hard-code, print, or commit them.
4. Define typed request/response models and validate untrusted responses. Handle optional fields and schema evolution explicitly.
5. Set connection/read timeouts, bounded retries with backoff and jitter, idempotency where supported, and rate-limit handling.
6. Implement pagination and partial-failure behavior. Avoid retrying non-idempotent writes blindly.
7. Test with mocks or official sandboxes first; redact payloads and credentials in logs.
8. Document scopes/permissions, data flow, failure modes, and revocation steps. Verify the end-to-end result before reporting success.

Do not invent undocumented API behavior or request broader permissions than the task requires.
