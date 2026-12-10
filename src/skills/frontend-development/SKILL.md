---
name: frontend-development
description: Design, implement, and validate accessible, responsive frontend interfaces with consistent component architecture and interaction states.
license: GPL-3.0-or-later
compatibility: aira-desktop>=0.1
metadata:
  category: engineering
  version: "1.0"
---

# Frontend development

1. Inspect the framework, build system, routing, state model, design tokens, component conventions, and supported browsers before editing.
2. Translate the user flow into states: initial, loading, success, empty, validation error, network error, disabled, and recovery.
3. Reuse existing components and tokens. Avoid introducing a new dependency or design system without a concrete need.
4. Build semantic, keyboard-accessible interfaces with visible focus, labels, sensible tab order, responsive layout, and sufficient contrast.
5. Keep state transitions explicit. Avoid duplicated sources of truth, hidden side effects, and controls that appear interactive but do nothing.
6. Handle async operations, cancellation, retries, stale responses, and optimistic updates deliberately.
7. Test the critical flow at narrow and wide sizes and with keyboard navigation. Use browser automation or screenshot comparison only if available.
8. Inspect the final diff and verify that the UI is connected to real backend contracts rather than mock-only behavior.

Do not claim visual polish or accessibility compliance without testing the rendered interface.
