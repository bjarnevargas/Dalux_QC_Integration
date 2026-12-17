# QC Export Dashboard for Dalux

A small Python tool that turns **Excel exports from Dalux** into one local SQLite database and a **Streamlit dashboard** for Quality Control follow-up.

On a large infrastructure project, checklists and tasks are spread across many folders and workflows, and the same information (area, drawing reference, documentation status) is entered in different fields depending on the form version. This tool merges the exported lists, normalises those fields and gives the QC team one cross-cutting view.

The tool never connects to Dalux. You export the lists yourself with Dalux's built-in Excel export, and the tool only reads those files.

## What it does

- **Imports** every Excel export in a folder into SQLite, upserting by record number (safe to re-run with newer exports)
- **Normalises** area names written in different ways into canonical area codes
- **Unifies** reference fields that live in different columns depending on the workflow
- **Shows** a Streamlit dashboard with:
  - Progress by area and status for each record type
  - Documentation-status tracking by workflow
  - A filterable checklist table with search
  - Panels explaining how areas and references were resolved, including unmapped values

## Setup

```bash
pip install -r requirements.txt
cp config.example.json config.json   # then adapt it to your project
```

`config.json` holds everything project-specific: record number prefixes, column names, the documentation-status field and the area mapping. It is git-ignored, so no project details end up in the repository.

## Usage

1. In Dalux, open each list you want (checklists, tasks) and use the Excel export.
2. Save the files in `excel_exports/`.
3. Import and launch the dashboard:

```bash
python qc_import.py              # imports every .xlsx in excel_exports/
python qc_import.py file.xlsx    # or specific files

streamlit run dashboard.py
```

## Files

```
qc_import.py         → reads the Excel exports → qc.db (SQLite)
dashboard.py         → Streamlit dashboard, reads qc.db
qc_config.py         → loads config.json, record-type and area helpers
config.example.json  → template for config.json
```

## Key design choices

| Challenge | Solution |
|-----------|----------|
| Exports start with metadata rows before the header | Header row detected as the first row that contains the record-number column |
| Same record appears in several exports over time | Upsert by record number; a column present in the file overwrites the stored value, a missing column keeps it |
| Area written inconsistently across forms | Three-level priority: form Area field → second form field → system area field, each mapped through `config.json` → `areas` |
| Reference stored in different columns per workflow | First non-empty column from a configured list; the source column is stored so the dashboard can show it |
| Project details must not live in the code | All names and mappings in a git-ignored `config.json` |

## Database

| Table | Contents |
|-------|----------|
| `records` | One row per checklist or task, with canonical fields plus any other columns as JSON |
| `import_log` | Imported files, record counts and timestamps |

Keep `excel_exports/` and `qc.db` out of version control: they contain project data.
