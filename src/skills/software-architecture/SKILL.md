---
name: software-architecture
description: Analyze and design software architecture, module boundaries, API contracts, data flows, and migration strategies.
license: GPL-3.0-or-later
compatibility: aira-desktop>=0.1
metadata:
  category: engineering
  version: "1.0"
---

# Software architecture

1. Establish functional and nonfunctional requirements: latency, reliability, security, portability, deployment, maintainability, and resource constraints.
2. Map the current system from source and runtime evidence: components, dependencies, data stores, trust boundaries, startup/shutdown, and failure paths.
3. Separate observed architecture from proposed architecture. Mark unknowns and validate critical assumptions.
4. Define module responsibilities, ownership, interfaces, data contracts, lifecycle, error semantics, and compatibility policy.
5. Evaluate alternatives with explicit trade-offs: complexity, operational burden, performance, migration cost, and reversibility.
6. Prefer stable boundaries and dependency inversion where they reduce coupling; avoid microservices or abstractions without a concrete need.
7. Plan migration as incremental, testable steps with rollback and compatibility handling.
8. Produce diagrams and decision records for consequential choices. Include rejected options and why they were rejected.

Do not optimize for theoretical purity at the expense of the project's actual constraints.
