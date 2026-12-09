# Backlog

## 1. Desktop GUI for the sync tool

Replace CMD with a simple tkinter window: buttons per command (`qc_full`, `tasks`, `all`, etc.), a scrolling log area showing real-time output, and a Stop button that terminates the process cleanly.

## 2. Area normalisation panel in dashboard

The `to_canon()` function maps free-text area variants to 11 canonical codes. Add an expander in the dashboard showing: (1) what canonical areas are, (2) the three-source priority hierarchy, (3) a table of all variants that map to each canonical area, (4) how many records came from each source.

## 3. Reference field panel in dashboard

The `reference` field is extracted from different columns depending on workflow and form version (`Drawing`, `Road number/Structure number`, etc.). Add an expander with a table showing: workflow, form version, and the column name used. Data available in `values_json`.

## 4. Online dashboard for the team

Publish on Streamlit Community Cloud (free tier) connected to the GitHub repo. The DB cannot live on a local PC — options: upload to S3/Azure Blob after each scrape, or use an internal server with VPN. Evaluate which is more practical for the team.

## 5. Incremental update command

Add `python dalux_sync.py update` that: (1) sorts checklists by Date Modified descending, (2) compares with `MAX(modified_date)` in the DB for that folder/workflow, (3) scrapes only records modified after that date. Requires the Date Modified column to be visible in the table.

## 6. Select ALL columns in the column picker

Instead of activating only the "Values" and "Status" groups in `ensure_column_groups()`, activate all available checkboxes. This captures any field present in any workflow without depending on known column names.

## 7. Identify which forms need modal scraping for PDF names

Some forms have PDF attachments referenced by name in the detail modal. Identify which workflows/folders have relevant attachments and prioritise them for `qc_details` scraping.
