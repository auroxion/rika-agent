---
name: presentation-design
description: Plan, create, edit, and review polished PowerPoint presentations with clear narrative, visual hierarchy, and accessible slides.
license: GPL-3.0-or-later
compatibility: aira-desktop>=0.1
metadata:
  category: documents
  version: "1.0"
---

# Presentation design

## Narrative
1. Identify audience, purpose, time limit, prior knowledge, and the action or understanding the presentation should produce.
2. Build a story arc before designing slides: context, problem, evidence, insight, recommendation, next step.
3. Give each slide one main message. Use assertion-style titles that communicate the takeaway rather than generic labels.
4. Match evidence to claims; label estimates, sources, units, and uncertainty directly on slides.

## Production
1. Use `python-pptx` when available; check dependencies and existing templates before creating a deck.
2. Set slide dimensions and theme. Use consistent typography, spacing, alignment, color tokens, and reusable layouts.
3. Prefer native editable shapes, text, tables, and charts. Use SVG only when it imports reliably and the asset is suitable for the target PowerPoint version.
4. Avoid paragraph-heavy slides, tiny fonts, chartjunk, decorative gradients, and inconsistent alignment.
5. Provide speaker notes or a separate script when requested. Add source notes for externally sourced claims and visuals.
6. Make slides accessible: readable contrast, meaningful reading order, alt text where supported, and no color-only encoding.
7. Render the entire deck to images/PDF using an available office renderer and inspect every slide for overflow, clipping, font substitution, and inconsistent layout.
8. Reopen the final PPTX and verify slide count, key text, and embedded media before delivery.

Do not claim a deck is presentation-ready without visual inspection.
