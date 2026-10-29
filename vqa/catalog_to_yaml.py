#!/usr/bin/env python3
"""Export the schemas of the catalogue (vqa/catalog.xlsx) to vqa/templates/schemas.yaml, which the generator reads.

    python vqa/catalog_to_yaml.py [--catalog vqa/catalog.xlsx] [--out vqa/templates/schemas.yaml]

Every schema is exported with its status; the generator uses the approved ones. The workbook stays the place to edit:
rerun this after changing it, and commit the YAML so the changes show in diffs.
"""
import argparse
from pathlib import Path

import openpyxl
import yaml

HERE = Path(__file__).resolve().parent
FIELDS = {  # workbook column -> YAML key
    "Schema id": "id", "Family": "family", "Operation (A)": "operation", "Tier (C)": "tier", "Hops": "hops",
    "Parameters": "parameters", "Question (example frame)": "frame", "Program": "program",
    "Answer type": "answer_type", "Negative policy": "policy", "Data now": "data", "Notes": "notes",
    "Status": "status", "Reviewer notes": "reviewer_notes",
}


def read_schemas(catalog):
    ws = openpyxl.load_workbook(catalog, read_only=True)["Schemas"]
    rows = ws.iter_rows(values_only=True)
    header = next(rows)
    out = []
    for row in rows:
        if row[0]:
            s = {FIELDS[h]: v for h, v in zip(header, row) if h in FIELDS and v is not None}
            s["status"] = s.get("status", "proposed")
            out.append(s)
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--catalog", type=Path, default=HERE / "catalog.xlsx")
    ap.add_argument("--out", type=Path, default=HERE / "templates/schemas.yaml")
    a = ap.parse_args()
    schemas = read_schemas(a.catalog)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    with open(a.out, "w") as f:
        f.write(f"# Generated from {a.catalog.name} by catalog_to_yaml.py: edit the workbook, not this file.\n")
        yaml.safe_dump({"schemas": schemas}, f, sort_keys=False, allow_unicode=True, width=120)
    by = {}
    for s in schemas:
        by[s["status"]] = by.get(s["status"], 0) + 1
    print(f"{a.out}: {len(schemas)} schemas", by)


if __name__ == "__main__":
    main()
