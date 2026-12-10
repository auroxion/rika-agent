---
name: data-analysis
description: Inspect, clean, analyze, and communicate structured datasets with reproducible transformations and transparent assumptions.
license: GPL-3.0-or-later
compatibility: aira-desktop>=0.1
metadata:
  category: data
  version: "1.0"
---

# Data analysis

## Workflow
1. Inspect file types, sheets/tables, dimensions, column names, data types, units, missingness, duplicates, and provenance before analysis.
2. Preserve the original input. Work on a copy and keep transformations reproducible in code or a clearly documented sequence.
3. Validate schema and semantics: ranges, categories, dates, units, identifiers, impossible values, inconsistent labels, and duplicate keys.
4. Profile distributions and missingness before choosing cleaning rules. Never silently drop rows, impute values, or convert units.
5. Ask or state assumptions when column meanings are ambiguous. Keep raw and normalized values traceable.
6. Choose analysis methods appropriate to the data-generating process and question. Check assumptions and perform sensitivity checks.
7. Visualize with readable labels, units, appropriate scales, accessible colors, and uncertainty where relevant. Avoid misleading truncation and unnecessary 3D effects.
8. Deliver the result with methodology, key findings, caveats, reproducible code, and a clean output file where requested.

## Tools
- Check available libraries before use. Common options include pandas or Polars for tabular work, NumPy/SciPy/statsmodels for numerical and statistical analysis, and matplotlib for plots.
- For large files, inspect samples and schemas before loading everything. Avoid printing private or sensitive rows into logs.
- Keep calculations in code or spreadsheet formulas rather than manually transcribing results.

Never claim data supports a conclusion that the analysis did not test.
