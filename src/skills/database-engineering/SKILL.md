---
name: database-engineering
description: Design, query, migrate, and optimize relational databases with data integrity, safe migrations, and measurable performance.
license: GPL-3.0-or-later
compatibility: aira-desktop>=0.1
metadata:
  category: engineering
  version: "1.0"
---

# Database engineering

1. Inspect the database engine/version, schema, constraints, indexes, migration history, transaction model, and data volume.
2. Model entities and relationships with explicit ownership, cardinality, nullability, uniqueness, and deletion behavior.
3. Use parameterized queries and validated identifiers. Never concatenate untrusted values into SQL.
4. Design migrations to be reversible where feasible and safe for existing data. Back up before destructive transformations.
5. Consider locking, transaction duration, write amplification, and compatibility between old and new application versions.
6. Use indexes based on observed query patterns and query plans, not intuition alone. Avoid indexing every column.
7. Test migrations against representative fixtures and include integrity checks before and after.
8. Measure performance with realistic data and report trade-offs; do not claim an optimization without measurement.
