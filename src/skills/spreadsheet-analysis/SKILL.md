---
name: spreadsheet-analysis
description: Read, create, edit, validate, and analyze Excel workbooks with formulas, formatting, charts, and data integrity.
license: GPL-3.0-or-later
compatibility: aira-desktop>=0.1
metadata:
  category: documents
  version: "1.0"
---

# Spreadsheet workflows

1. Inspect workbook sheets, dimensions, hidden rows/columns, merged cells, named ranges, formulas, tables, charts, validations, and external links before editing.
2. Use `openpyxl` for XLSX editing and `pandas`/Polars for data analysis when installed. Preserve the original workbook.
3. Distinguish formulas from cached displayed values. A library may write formulas without calculating them; use LibreOffice or Excel-compatible recalculation only when available.
4. Preserve formulas, styles, number formats, data validation, freeze panes, filters, print areas, and workbook relationships where possible.
5. For new workbooks, use clear sheet names, structured tables, consistent units, meaningful formulas, and explicit assumptions. Avoid hard-coded results where formulas are expected.
6. Validate formulas, references, totals, row counts, data types, and key invariants. Check for formula errors and broken external links.
7. Use charts that match the data and label axes, units, series, and source. Avoid misleading scales.
8. Reopen the final file and inspect workbook structure. If visual layout matters, render sheets with an office renderer and inspect them.

Never overwrite the source workbook unless explicitly asked. State when formula recalculation or visual rendering was unavailable.
