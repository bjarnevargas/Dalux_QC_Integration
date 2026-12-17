"""
Shared configuration helpers for the importer and the dashboard.

All project-specific settings (record number prefixes, column names, area names)
live in config.json, which is not committed. Copy config.example.json to
config.json and adapt it to your project.
"""

import json
from pathlib import Path

CONFIG_PATH = Path("config.json")
EXAMPLE_CONFIG_PATH = Path("config.example.json")


def load_config() -> dict:
    """Load config.json, falling back to config.example.json."""
    path = CONFIG_PATH if CONFIG_PATH.exists() else EXAMPLE_CONFIG_PATH
    with open(path, encoding="utf-8") as f:
        cfg = json.load(f)
    cfg["_path"] = str(path)
    return cfg


def record_type_for(number: str, cfg: dict) -> dict | None:
    """Return the record-type entry whose prefix matches the record number."""
    n = (number or "").strip()
    # Longest prefix first, so "TA-X-" wins over "TA-" if both exist
    for rt in sorted(cfg["record_types"], key=lambda r: len(r["prefix"]), reverse=True):
        if n.startswith(rt["prefix"]):
            return rt
    return None


def area_lookup(cfg: dict) -> dict[str, str]:
    """Map every raw area variant (lower case) to its canonical area code."""
    lookup: dict[str, str] = {}
    for canon, variants in cfg.get("areas", {}).items():
        lookup[canon.strip().lower()] = canon
        for v in variants:
            lookup[v.strip().lower()] = canon
    return lookup
