---
name: document-pdf
description: Read, extract, analyze, create, and validate PDF documents while preserving layout and source traceability.
license: GPL-3.0-or-later
compatibility: aira-desktop>=0.1
metadata:
  category: documents
  version: "1.0"
---

# PDF workflows

## Reading and extraction
1. Determine whether the PDF is text-based, scanned, mixed, encrypted, form-based, or tagged. Inspect page count and metadata.
2. Extract text with available tools such as `pypdf` or `pdfplumber`. For scanned pages, use OCR only if an OCR engine is installed and identify OCR uncertainty.
3. Preserve page numbers and section context. Inspect page images for tables, columns, diagrams, handwriting, or garbled extraction.
4. Extract tables with layout-aware tools where available; verify totals, merged cells, and reading order against rendered pages.
5. Never assume missing extracted text means the page is blank.

## Creation and editing
1. Clarify whether the user needs a searchable PDF, fillable form, report, merge/split, annotation, or conversion.
2. Generate text-first PDFs with ReportLab when available; use vector elements for diagrams and keep selectable text.
3. For edits, preserve the original and create a new output. Verify page size, fonts, links, bookmarks, metadata, and page count.
4. Render representative pages and inspect for clipping, overflow, broken glyphs, missing images, and layout shifts.
5. Re-open the final PDF and verify extracted text and page count before delivery.

Check installed tools before relying on them (`pypdf`, `pdfplumber`, ReportLab, OCRmyPDF/Tesseract, or LibreOffice). Never claim OCR, form filling, or visual verification unless performed.
