---
name: backend-development
description: Build reliable backend services with clear API contracts, lifecycle management, validation, concurrency control, and observability.
license: GPL-3.0-or-later
compatibility: aira-desktop>=0.1
metadata:
  category: engineering
  version: "1.0"
---

# Backend development

1. Inspect the service framework, startup/shutdown hooks, dependency injection, persistence layer, and API conventions.
2. Define request and response schemas, status codes, authentication/authorization requirements, and compatibility expectations.
3. Validate all untrusted input at the boundary. Keep business logic independent of transport and UI where practical.
4. Handle concurrency, transactions, cancellation, timeouts, retries, idempotency, and resource cleanup explicitly.
5. Keep secrets out of source, logs, exceptions, and client-visible responses. Apply least privilege to external dependencies.
6. Use structured, redacted logs with correlation identifiers and actionable error categories.
7. Test normal, invalid, unauthorized, concurrent, timeout, restart, and partial-failure paths.
8. Verify the service through its public contract and document operational assumptions and migration impact.
