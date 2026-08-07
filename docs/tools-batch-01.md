# Tool Specs — Batch 1 (In/Out core + Preparation core)

Fetched from help.alteryx.com/current. "vs ours" = gap in Velocity's current registry.

## 1. Input Data  (In/Out)
- Anchors: none in · 1 out.
- Features: **Data Connections dialog** (Recent / Files / Data sources / Server); browse or drag-drop; **wildcard multi-file** (`*.csv`, `2019*.csv`) for identical schemas; **Excel**: pick sheet / named range / cell range, "import sheet names only"; **First row contains field names**; **delimiter**; **code page**; **Start data import on line N**; **record limit**; **Output filename as field**; compressed-file extraction (.gz/.tgz/.zip); unknown types → fixed-width (ruler) or delimited; auto-rename duplicate columns.
- Formats (all except SAP per you): CSV, Excel .xlsx/.xlsb/.xlsm, JSON, XML, Avro, Parquet .parquet/.pqt, SQLite, Text .txt/.asc/.log/.dat, Gzip, Zip, dBase, ESRI Shapefile .shp, KML, MapInfo .tab, QlikView .qvx, Tableau .hyper, SPSS .sav, yxdb, Calgary .cydb.
- **vs ours:** we only have a source dropdown + row limit → ADD data-connections dialog, Excel sheet/range, wildcard, first-row/delimiter/code-page/skip-lines, filename-as-field.

## 2. Output Data  (In/Out)
- Anchors: 1 in · none out.
- Features: write to file/DB; **Take File/Table Name From Field** → split into many files (append suffix / prepend prefix / replace name / replace path); overwrite/append/create; first-row field names; delimiter; code page; **max records per file**; Excel sheet name; Disable-tool checkbox.
- **vs ours:** we have path/format/overwrite → ADD take-name-from-field (multi-file split), max-records-per-file, sheet name, first-row/delimiter.

## 3. Browse  (In/Out)
- Anchors: 1 in · 0 out (viewer).
- Features: **holistic multi-column profile** + single-column view; **Data Quality bar** = Ok / Unique / Null / Not Ok / Empty %; top-values chart (top 50); type-specific stats (length, quartiles, stdev, freq, date range); spatial map view; filter by field/type; 300 MB profiling cap.
- **vs ours:** ProfileView has histograms/top-K → ADD the Ok/Null/Empty/NotOk **data-quality bar** per column.

## 4. Text Input  (In/Out)
- Anchors: none in · 1 out.
- Features: **manual grid** (type cells, auto type); **Import** existing file (10,000-cell cap, expandable); **Paste**; insert rows/cols/header rows; rename headers; blank cell → NULL.
- **vs ours:** we use an inline CSV textarea → optionally ADD a real editable grid + paste.

## 5. Select  (Preparation)
- Anchors: 1 in · 1 out.
- Features: include/exclude (checkboxes, select/deselect all); **reorder** (drag or move up/down); **rename**; **change data type & size**; **description**; search across name/rename/description; **Unknown** field row to accept new columns; Options menu: **add prefix/suffix**, change type for many, clear renames, revert type/size, **forget missing columns**, **deselect duplicate columns** (multi-input), sort by name/newname/type, revert order; forced type; decimal separator.
- **vs ours:** we only "keep columns" → BIG upgrade: rename, retype+size, reorder, description, prefix/suffix, forget-missing, dedupe columns.

## 6. Filter  (Preparation)
- Anchors: 1 in · **T (True)** + **F (False)** out.
- Basic operators: `=`, `!=`, `>`, `>=`, `<`, `<=`, Is null / Is not null, **Comes before / Comes after** (string), Contains / Does not contain, **Is empty / Is not empty**, **Is true / Is false**, **Range** (date span), **Start date + periods after**, **End date + periods before** (relative dates). Plus Custom expression (AND/OR, autocomplete).
- **vs ours:** we have core ops + expression → ADD comes-before/after, is-empty/not-empty, is-true/false, Range, relative-date operators.

## 7. Formula  (Preparation)
- Anchors: 1 in · 1 out (+ Question anchor in apps).
- Features: **MULTIPLE expressions** in one tool (add `+`, enable/disable each, reorder — order matters, sequential IDs); create new OR overwrite column; output **data type & size**; expression editor: Ctrl+Space functions, `[` for variables/columns/constants, fx/x/folder browsers, saved/recent expressions; first-row preview.
- **vs ours:** we do ONE expression → upgrade to **multiple expressions per Formula tool** + output type/size.

## 8. Sort  (Preparation)
- Anchors: 1 in · 1 out.
- Features: **multiple sort fields** with per-field Ascending/Descending + priority reorder; **Dictionary Order** (lowercase-before-uppercase; default for en/fr/de/it/pt/es) vs **Unicode code point**; language/charset selector; **stable sort** (keeps equal-row order).
- **vs ours:** single column asc/desc → ADD multiple sort keys + dictionary/unicode option.

## 9. Sample  (Preparation)
- Anchors: 1 in · 1 out.
- Methods: **First N**, **Last N**, **Skip 1st N**, **1 of every N** (first of each N-group), **1 in N chance** (random, independent — approximate), **First N%** (two passes). N value; **Group by** columns (N applies per group).
- **vs ours:** first/last/random + seed → ADD skip-first-N, 1-of-every-N, 1-in-N-chance, First-N%, **Group by**.

## 10. Unique  (Preparation)
- Anchors: 1 in · **U (Unique)** + **D (Duplicate)** out.
- Features: pick fields determining uniqueness (select/deselect all); groups+sorts on those; **first occurrence = Unique**, rest = Duplicate.
- **vs ours:** MATCHES already (unique/dupe anchors + key columns). ✓ minor: it sorts on keys.
