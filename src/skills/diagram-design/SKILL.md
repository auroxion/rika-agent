---
name: diagram-design
description: Design clear technical and conceptual diagrams such as architecture, sequence, flow, state, ER, and process diagrams.
license: GPL-3.0-or-later
compatibility: aira-desktop>=0.1
metadata:
  category: design
  version: "1.0"
---

# Diagram design

1. Identify the diagram's audience, decision it supports, abstraction level, and intended medium.
2. Choose a diagram type that fits the relationship: flowchart for decisions, sequence for interactions over time, state machine for lifecycle, ER for data, architecture for components and boundaries.
3. Define a consistent visual grammar: shapes, arrows, labels, grouping, direction, and legend. Use one meaning per visual convention.
4. Show system boundaries, trust boundaries, ownership, and external dependencies explicitly when relevant.
5. Keep labels concise and relationships unambiguous. Avoid crossing lines, decorative clutter, and excessive detail in a single view.
6. Validate that every node and edge reflects source evidence. Mark assumptions and unresolved interfaces as such.
7. Prefer editable text-based formats (Mermaid, PlantUML, DOT) when source maintainability matters; use SVG when precise visual composition is requested.
8. Check layout at the final display size and provide a short explanation of important paths or decisions.

Do not present an inferred architecture as if it were verified from source code.
