"""
Import Excel lists exported from Dalux into a local SQLite database.

Export each list (checklists, tasks) with Dalux's built-in Excel export,
save the files in the folder set in config.json (default: excel_exports/),
then run:

    python qc_import.py                      # import every .xlsx in the folder
    python qc_import.py file1.xlsx file2.xlsx

Re-running is safe: records are upserted by number. When a column is present
in the file, its value overwrites the stored one (even if empty); when a column
is missing from the file, the stored value is kept.
"""

import json
import re
import sqlite3
import sys
from datetime import datetime, date
from pathlib import Path

import openpyxl

from qc_config import load_config, record_type_for

# Canonical fields stored in the database. Each one is filled from the first
# non-empty column listed for it in config.json -> "columns".
FIELDS = [
    "status", "workflow", "work_package",
    "area_form", "area_form_2", "area_system",
    "reference", "chainage", "works_performed_by",
    "records_status", "records_comment",
    "description", "responsible", "inspection_date",
    "created_by", "created_date", "modified_by", "modified_date",
    "linked_tasks",
]


# ── Database ──────────────────────────────────────────────────────────────────

def init_db(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    field_cols = ",\n            ".join(f"{f} TEXT" for f in FIELDS)
    conn.executescript(f"""
        CREATE TABLE IF NOT EXISTS records (
            number           TEXT PRIMARY KEY,
            type             TEXT,
            kind             TEXT,
            {field_cols},
            reference_source TEXT,
            extra_json       TEXT,
            source_file      TEXT,
            imported_at      TEXT
        );

        CREATE TABLE IF NOT EXISTS import_log (
            id          INTEGER PRIMARY KEY,
            file        TEXT,
            records     INTEGER,
            skipped     INTEGER,
            imported_at TEXT
        );
    """)
    conn.commit()
    return conn


# ── Excel reading ─────────────────────────────────────────────────────────────

def cell_to_text(v) -> str:
    """Normalise a cell value to text (dates as ISO, whole floats as ints)."""
    if v is None:
        return ""
    if isinstance(v, datetime):
        return v.strftime("%Y-%m-%d") if (v.hour, v.minute) == (0, 0) else v.strftime("%Y-%m-%d %H:%M")
    if isinstance(v, date):
        return v.strftime("%Y-%m-%d")
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


def read_export(xlsx_path: Path, number_cols: list[str]) -> tuple[list[str], list[dict]]:
    """
    Read a Dalux Excel export. The export starts with a few metadata rows;
    the header row is the first one that contains the record-number column.
    """
    wb = openpyxl.load_workbook(xlsx_path, read_only=True, data_only=True)
    ws = wb.active
    rows = ws.iter_rows(values_only=True)

    headers: list[str] = []
    for i, row in enumerate(rows):
        cells = [cell_to_text(c) for c in row]
        if any(c in number_cols for c in cells):
            headers = cells
            break
        if i >= 20:
            break
    if not headers:
        wb.close()
        return [], []

    records = []
    for row in rows:
        values = [cell_to_text(c) for c in row]
        rec = {h: v for h, v in zip(headers, values) if h}
        if any(rec.values()):
            records.append(rec)
    wb.close()
    return headers, records


# ── Import ────────────────────────────────────────────────────────────────────

def first_value(row: dict, candidates: list[str]) -> tuple[str, str]:
    """Return (value, column) for the first candidate column with a value."""
    for col in candidates:
        v = row.get(col, "")
        if v:
            return v, col
    return "", ""


def import_file(conn: sqlite3.Connection, xlsx_path: Path, cfg: dict) -> tuple[int, int]:
    columns: dict[str, list[str]] = cfg["columns"]
    number_cols = columns["number"]

    headers, rows = read_export(xlsx_path, number_cols)
    if not headers:
        print(f"  [!] {xlsx_path.name}: no header row with {number_cols} found — skipped")
        return 0, 0

    header_set = set(headers)
    # Only fields whose columns exist in this file are written (see module docstring)
    present = [f for f in FIELDS if header_set & set(columns.get(f, []))]
    mapped_cols = {c for f in FIELDS for c in columns.get(f, [])} | set(number_cols)

    cols = ["number", "type", "kind", *present, "extra_json", "source_file", "imported_at"]
    if "reference" in present:
        cols.insert(cols.index("reference") + 1, "reference_source")
    update_cols = [c for c in cols if c != "number"]
    sql = (
        f"INSERT INTO records ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))}) "
        f"ON CONFLICT(number) DO UPDATE SET "
        + ", ".join(f"{c} = excluded.{c}" for c in update_cols)
    )

    now = datetime.now().isoformat(timespec="seconds")
    imported = skipped = 0

    for row in rows:
        number, _ = first_value(row, number_cols)
        rt = record_type_for(number, cfg)
        if not number or rt is None:
            skipped += 1
            continue

        values = {"number": number, "type": rt["type"], "kind": rt["kind"]}
        for f in present:
            val, col = first_value(row, columns[f])
            if f == "linked_tasks":
                m = re.search(r"\d+", val)
                val = m.group() if m else ""
            values[f] = val
            if f == "reference":
                values["reference_source"] = col
        values["extra_json"] = json.dumps(
            {k: v for k, v in row.items() if k not in mapped_cols and v},
            ensure_ascii=False,
        )
        values["source_file"] = xlsx_path.name
        values["imported_at"] = now

        conn.execute(sql, [values.get(c, "") for c in cols])
        imported += 1

    conn.execute(
        "INSERT INTO import_log (file, records, skipped, imported_at) VALUES (?,?,?,?)",
        (xlsx_path.name, imported, skipped, now),
    )
    conn.commit()
    return imported, skipped


def main(argv: list[str]) -> None:
    cfg = load_config()
    db_path = Path(cfg.get("db_path", "qc.db"))

    if argv:
        files = [Path(a) for a in argv]
    else:
        folder = Path(cfg.get("excel_folder", "excel_exports"))
        if not folder.exists():
            print(f"[!] Folder {folder}/ not found. Create it and save your Dalux Excel exports there.")
            sys.exit(1)
        files = sorted(f for f in folder.glob("*.xlsx") if not f.name.startswith("~$"))

    print(f"Config: {cfg['_path']}  |  Database: {db_path}  |  Files: {len(files)}")
    conn = init_db(db_path)
    total = 0
    for f in files:
        n, s = import_file(conn, f, cfg)
        note = f"  ({s} rows skipped: number prefix not in config)" if s else ""
        print(f"  {f.name}: {n} records{note}")
        total += n
    conn.close()
    print(f"\nDone — {total} records imported.")


if __name__ == "__main__":
    main(sys.argv[1:])
