#!/usr/bin/env python3
"""Independently compare a Round 3 Nursing JSON file with its source PDF.

Uses pdfplumber (a different extraction path from the PyMuPDF converter) and
compares every field of every selected record, in source order.

  python scripts/verify_nursing_round3_pdf.py 285.pdf frontend/data/nursing-round3-allotments-2026-27.json --course bsc
  python scripts/verify_nursing_round3_pdf.py 287.pdf frontend/data/msc-nursing-round3-allotments-2026-27.json --course msc
"""

from __future__ import annotations

import argparse
import json
import re
from decimal import Decimal
from pathlib import Path

import pdfplumber

FIELDS = (
    "serialNo", "rollNo", "cetScore", "qualifyingPercent", "dateOfBirth",
    "candidateName", "previousInstitute", "previousCourse", "previousCategory",
    "previousRemark", "allottedInstitute", "allottedCourse", "allottedCategory", "remark",
)
HEADER_KEYS = (
    "srno", "cet2026rollno", "cet2026score", "qualexampercentage", "dob",
    "candidatename", "allottedinstitutepreviousround", "allottedcoursepreviousround",
    "allottedcatprevround", "remarkprevround", "allottedinstituteround3",
    "allottedcourse", "allottedcategory", "remark",
)
COURSES = {
    "bsc": ("B.Sc. Nursing", lambda c: c.casefold() == "b.sc. nursing"),
    "msc": ("M.Sc. Nursing", lambda c: "nursing" in c.casefold()),
}


def clean(value: object) -> str:
    return " ".join(str(value or "").split())


def header_key(value: object) -> str:
    return re.sub(r"[^a-z0-9]", "", clean(value).casefold())


def independent_rows(pdf_path: Path) -> list[dict]:
    rows: list[dict] = []
    with pdfplumber.open(pdf_path) as document:
        for page_number, page in enumerate(document.pages, start=1):
            tables = [
                t for t in page.extract_tables()
                if t and tuple(header_key(c) for c in t[0]) == HEADER_KEYS
            ]
            if len(tables) != 1:
                raise ValueError(f"Page {page_number}: expected one candidate table, found {len(tables)}.")
            for raw in tables[0][1:]:
                cells = [clean(c) for c in raw]
                if not any(cells):
                    continue
                if len(cells) != len(FIELDS) or not cells[0].isdigit():
                    raise ValueError(f"Page {page_number}: malformed row {cells[:3]}.")
                rows.append(dict(zip(FIELDS, cells, strict=True)))
    return rows


def norm(field: str, value: object) -> object:
    if field in ("serialNo", "cetScore"):
        return int(Decimal(clean(value)))
    if field == "qualifyingPercent":
        return Decimal(clean(value))
    return clean(value)


def verify(pdf_path: Path, json_path: Path, course_key: str) -> None:
    label, match = COURSES[course_key]
    data = json.loads(json_path.read_text(encoding="utf-8"))
    source = independent_rows(pdf_path)
    serials = [int(r["serialNo"]) for r in source]
    if serials != list(range(1, len(source) + 1)):
        raise ValueError("Independent extraction found missing or out-of-order serials.")
    if data.get("sourceRecordCount") != len(source):
        raise ValueError(f"sourceRecordCount {data.get('sourceRecordCount')} != PDF rows {len(source)}.")
    if data.get("course") != label or int(data.get("round", 0)) != 3:
        raise ValueError("JSON metadata does not identify this course and Round 3.")

    selected = [r for r in source if match(clean(r["allottedCourse"]))]
    actual = data["records"]
    if len(selected) != len(actual):
        raise ValueError(f"Filter count mismatch: PDF={len(selected)} JSON={len(actual)}.")

    mismatches = []
    for src, rec in zip(selected, actual, strict=True):
        for field in FIELDS:
            if norm(field, src[field]) != norm(field, rec.get(field)):
                mismatches.append(
                    f"serial {src['serialNo']} {field}: PDF={src[field]!r} JSON={rec.get(field)!r}"
                )
    if mismatches:
        raise ValueError(f"{len(mismatches)} mismatches, e.g. " + "; ".join(mismatches[:10]))

    # Rows that were excluded must genuinely have no matching final course.
    selected_serials = {int(r["serialNo"]) for r in selected}
    excluded = [r for r in source if int(r["serialNo"]) not in selected_serials]
    if any(match(clean(r["allottedCourse"])) for r in excluded):
        raise ValueError("An excluded row matches the course filter.")

    print(
        f"PASS: independent pdfplumber extraction found {len(source)} source rows with contiguous "
        f"serials; all {len(selected)} {label} records match all {len(FIELDS)} fields in order; "
        f"{len(excluded)} other rows correctly excluded."
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("pdf", type=Path)
    parser.add_argument("json_data", type=Path)
    parser.add_argument("--course", choices=sorted(COURSES), required=True)
    args = parser.parse_args()
    verify(args.pdf, args.json_data, args.course)


if __name__ == "__main__":
    main()
