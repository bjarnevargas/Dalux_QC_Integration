# Dalux QC Integration & Dashboard

A Python tool for extracting Quality Control data from **Dalux Build** and visualising it in a **Streamlit dashboard**.

Built to solve a real problem on a large infrastructure project: Dalux's web interface makes it hard to get cross-cutting visibility across hundreds of QIC checklists spread over multiple work packages. This tool automates the data extraction and provides a live dashboard for the QC team.

## What it does

- **Extracts** QIC checklists and MIR records from Dalux Build using Playwright (Chrome automation with persistent session — no password handling needed)
- **Stores** everything in a local SQLite database with upsert logic (safe to re-run)
- **Exports** Excel files per checklist via Dalux's native export, then re-imports with enriched fields
- **Displays** a Streamlit dashboard with:
  - Status breakdown by area and workflow
  - D1 documentation status tracking
  - Reference number panel (drawings, road/structure numbers)
  - Area normalisation panel (maps free-text area variants to canonical codes)

## Setup

```bash
pip install -r requirements.txt
playwright install chrome
```

Edit `dalux_sync.py` and configure:

```python
# Your Dalux client ID (from the URL: .../client/YOUR_ID/...)
BASE_URL  = "https://node1.build.dalux.com/client/YOUR_CLIENT_ID/quality-control"
CLIENT_ID = "YOUR_CLIENT_ID"

# Path to a Chrome profile directory where you are already logged in to Dalux
CHROME_USER_DATA = r"C:\Users\YOUR_USERNAME\AppData\Local\DaluxScraper"
CHROME_PROFILE   = "Default"
```

The sync tool uses a **persistent Chrome profile** — log in to Dalux once in that profile and the session is maintained automatically. No credentials are stored in the code.

## Usage

```bash
# Sync all QC folders
python dalux_sync.py qc_full

# Sync tasks (WIR, Q-TA, F-Issue)
python dalux_sync.py tasks

# Export Excel files from all QC forms and import to DB
python dalux_sync.py excel_export

# Import previously exported Excel files
python dalux_sync.py import_excel

# Discover folder IDs in the sidebar
python dalux_sync.py discover
```

```bash
# Launch dashboard
streamlit run dashboard.py
```

## Architecture

```
dalux_sync.py      → Playwright (Chrome) → dalux.db (SQLite)
dashboard.py    → Streamlit           → reads dalux.db
inspector.py    → Playwright          → record detail modal + PDF download
```

## Key technical choices

| Challenge | Solution |
|-----------|----------|
| Dalux is an Angular SPA — no stable URLs per record | Navigate entirely via sidebar clicks using `data-cy` attributes; never `page.goto()` mid-session |
| Virtual scroll table shows only ~11 rows | Paginate via row height calculation + scroll position |
| Same folder name appears in multiple places | Use exact `data-cy` attribute (`tree-view-node-<name>`) instead of text match |
| Area field filled inconsistently across workflows | Three-level priority: form Area field → Area2 field → system SotraLink Area |
| Excel export uses browser download dialog | Intercept download event, rename file with form name + timestamp |

## Database schema

| Table | Contents |
|-------|----------|
| `checklists` | QICs and MIRs (list + detail fields) |
| `tasks` | WIRs, Q-TAs, F-Issues, CO-FCRs |
| `attachments` | PDFs per record |
| `folder_ids` | Discovered QC folder IDs |
| `scrape_log` | Scrape run history |

## Record types

| Prefix | Type |
|--------|------|
| `QIC-` | Quality Inspection Checklist |
| `Q-WIR-` | Work Inspection Request |
| `Q-TA-` | Quality Task |
| `F-Issue` | Non-Conformance / F-Issue |
| `Q-MIR-` | Material Inspection Report |
| `CO-FCR-` | Field Change Request |
