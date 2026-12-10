---
name: svg-design
description: Create, edit, optimize, and validate clean, responsive, accessible SVG artwork, icons, diagrams, and illustrations.
license: GPL-3.0-or-later
compatibility: aira-desktop>=0.1
metadata:
  category: design
  version: "1.0"
---

# SVG design

## Design process
1. Clarify purpose, target dimensions, aspect ratio, visual style, background behavior, and whether the SVG must remain editable.
2. Establish a small design system: viewBox, grid, spacing, stroke widths, palette, typography, corner radii, and reusable symbols.
3. Prefer semantic, compact SVG primitives (`path`, `rect`, `circle`, `line`, `polyline`, `polygon`, `text`, `g`, `defs`, `use`) over embedded raster images when vector output is expected.
4. Use a `viewBox` and scalable dimensions. Avoid hard-coded pixel assumptions that break at other sizes.
5. Group related elements, use descriptive IDs, and keep source readable. Reuse repeated elements with `<symbol>`/`<use>` when appropriate.
6. Make contrast sufficient; do not encode meaning by color alone. Add `<title>` and `<desc>` for meaningful graphics, and ensure text alternatives exist in the surrounding document.
7. Validate XML well-formedness, namespaces, path syntax, clipping, filters, and font fallback. Test rendering at target and small sizes.
8. Optimize only after visual verification: remove unused metadata, simplify paths carefully, and avoid filters or masks that render inconsistently.

## Output rules
- Return actual SVG source when the user requests an SVG file or editable vector asset; do not substitute a PNG preview.
- Keep text as text unless outlined glyphs are specifically required. Note font dependencies.
- Avoid scripts, event handlers, external resource references, and unsafe embedded content unless explicitly required and safe.
- If a renderer is available, render a preview and inspect it before delivery. State if rendering could not be verified.
