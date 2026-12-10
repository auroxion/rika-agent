---
name: document-word
description: Read, create, edit, and format Microsoft Word DOCX documents with structured styles, tables, headers, and validation.
license: GPL-3.0-or-later
compatibility: aira-desktop>=0.1
metadata:
  category: documents
  version: "1.0"
---

# Word document workflows

1. Inspect document structure: sections, headings, paragraphs, tables, headers/footers, page breaks, styles, fields, images, and comments where supported.
2. Use `python-docx` when available for DOCX content and layout operations. Check library availability before assuming it exists.
3. Preserve semantic heading levels and named styles; do not simulate headings with bold text alone.
4. For creation, define page size, margins, styles, heading hierarchy, numbering, table layout, headers/footers, and page numbering before writing content.
5. Keep tables readable: repeat header rows when supported, avoid overly wide tables, and use meaningful column labels.
6. When editing, change only requested content and preserve unaffected formatting as far as the library allows. Warn when unsupported features may be lost.
7. Validate by reopening the DOCX, checking paragraph/table counts and key text, and converting to PDF for visual inspection only if a converter is installed.
8. Deliver the editable DOCX and any requested PDF separately; never imply visual fidelity from a successful save alone.
