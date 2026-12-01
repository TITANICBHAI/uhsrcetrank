#!/usr/bin/env python3
"""Extract Round 3 Nursing allotments (B.Sc. or M.Sc.) from the source PDF.

Usage:
  python scripts/convert_nursing_round3.py 285.pdf --course bsc \
      --markdown source/nursing-round3-allotments-2026-27.md \
      --json frontend/data/nursing-round3-allotments-2026-27.json
  python scripts/convert_nursing_round3.py 287.pdf --course msc \
      --markdown source/msc-nursing-round3-allotments-2026-27.md \
      --json frontend/data/msc-nursing-round3-allotments-2026-27.json

The extractor is fail-closed: a page without exactly one 14-column candidate
table, a broken serial sequence, a duplicate roll number, or a malformed value
aborts the run before anything is written.
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

import pymupdf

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
MARKDOWN_HEADERS = (
    "Source Sr. No.", "CET Roll No.", "CET Score", "Qualifying Exam Percentage",
    "Date of Birth", "Candidate Name", "Previous Round Institute",
    "Previous Round Course", "Previous Round Category", "Previous Round Remark",
    "Round 3 Allotted Institute", "Allotted Course", "Allotted Category", "Remark",
)
ROUND_DATE_PATTERN = re.compile(r"ROUND\s*-\s*3\s+as\s+on\s+(\d{2}\.\d{2}\.\d{4})", re.I)
ROLL_PATTERN = re.compile(r"\d{6}")
ALLOWED_SELECTED_REMARKS = {"allotted", "upgraded", "no change"}

COURSES = {
    "bsc": {
        "label": "B.Sc. Nursing",
        "title": "Provisional Allotment of Seats — UG Courses, 2026–27",
        "scope": "all UG courses",
        "source_note": "Merit List cum Provisional Allotment of seats (UG Courses: B.Sc. Nursing / BPT / Allied and Healthcare), Round 3.",
        "match": lambda course: course.casefold() == "b.sc. nursing",
        "filter_text": "Final Round 3 “Allotted Course” is exactly “B.Sc. Nursing”.",
    },
    "msc": {
        "label": "M.Sc. Nursing",
        "title": "M.Sc. Nursing Candidate Allotments — Round 3",
        "scope": "M.Sc. Nursing candidates",
        "source_note": "Merit List cum Provisional Allotment of seats (M.Sc. Nursing), Round 3.",
        "match": lambda course: "nursing" in course.casefold(),
        "filter_text": "Final Round 3 “Allotted Course” contains “Nursing” (case-insensitive).",
    },
}


def clean(value: object) -> str:
    return " ".join(str(value or "").split())


def header_key(value: object) -> str:
    return re.sub(r"[^a-z0-9]", "", clean(value).casefold())


def extract_source_records(pdf_path: Path) -> tuple[list[dict], str]:
    records: list[dict] = []
    with pymupdf.open(pdf_path) as document:
        if not len(document):
            raise ValueError("The source PDF contains no pages.")
        match = ROUND_DATE_PATTERN.search(document[0].get_text("text"))
        if not match:
            raise ValueError("Page 1 does not identify a ROUND-3 as-of date.")
        as_of = match.group(1)
        datetime.strptime(as_of, "%d.%m.%Y")

        for page_number, page in enumerate(document, start=1):
            tables = []
            for table in page.find_tables().tables:
                extracted = table.extract()
                if extracted and tuple(header_key(c) for c in extracted[0]) == HEADER_KEYS:
                    tables.append(extracted)
            if len(tables) != 1:
                raise ValueError(
                    f"Page {page_number}: expected one candidate table, found {len(tables)}."
                )
            for raw_row in tables[0][1:]:
                cells = [clean(cell) for cell in raw_row]
                if not any(cells):
                    continue
                if len(cells) != len(FIELDS):
                    raise ValueError(
                        f"Page {page_number}: expected {len(FIELDS)} cells, found {len(cells)}."
                    )
                if not cells[0].isdigit():
                    raise ValueError(f"Page {page_number}: row without numeric serial: {cells[:3]}")
                record = dict(zip(FIELDS, cells, strict=True))
                record["serialNo"] = int(record["serialNo"])
                record["_page"] = page_number
                records.append(record)
    return records, as_of


def validate_source(records: list[dict]) -> None:
    if not records:
        raise ValueError("No candidate rows were extracted.")
    serials = [r["serialNo"] for r in records]
    if serials != list(range(1, len(records) + 1)):
        bad = next(i for i, (a, b) in enumerate(zip(serials, range(1, len(serials) + 1)), 1) if a != b)
        raise ValueError(f"Serial sequence breaks near row {bad}: found {serials[bad - 1]}.")
    rolls = [r["rollNo"] for r in records]
    dupes = [roll for roll, n in Counter(rolls).items() if n > 1]
    if dupes:
        raise ValueError(f"Duplicate CET roll numbers in source: {dupes[:10]}")
    for r in records:
        label = f"source serial {r['serialNo']}"
        if not ROLL_PATTERN.fullmatch(r["rollNo"]):
            raise ValueError(f"{label}: invalid roll number {r['rollNo']!r}.")
        if not r["cetScore"].isdigit():
            raise ValueError(f"{label}: invalid CET score {r['cetScore']!r}.")
        try:
            pct = Decimal(r["qualifyingPercent"])
        except InvalidOperation as error:
            raise ValueError(f"{label}: invalid percentage {r['qualifyingPercent']!r}.") from error
        if not Decimal(0) <= pct <= Decimal(100):
            raise ValueError(f"{label}: percentage out of range.")
        try:
            datetime.strptime(r["dateOfBirth"], "%d/%m/%Y")
        except ValueError as error:
            raise ValueError(f"{label}: invalid DOB {r['dateOfBirth']!r}.") from error
        for field in ("candidateName", "previousRemark", "allottedCourse", "remark"):
            if not r[field]:
                raise ValueError(f"{label}: missing {field}.")


def select_records(records: list[dict], course_key: str) -> list[dict]:
    match = COURSES[course_key]["match"]
    selected = []
    for r in records:
        if not match(clean(r["allottedCourse"])):
            continue
        if r["remark"].casefold() not in ALLOWED_SELECTED_REMARKS:
            raise ValueError(
                f"source serial {r['serialNo']}: selected row has unexpected remark {r['remark']!r}."
            )
        if r["allottedInstitute"] in ("", "-"):
            raise ValueError(f"source serial {r['serialNo']}: selected row has no Round 3 institute.")
        selected.append(r)
    if not selected:
        raise ValueError("No records matched the course filter.")
    return selected


def public_record(record: dict) -> dict:
    out = {field: record[field] for field in FIELDS}
    out["cetScore"] = int(out["cetScore"])
    return out


def markdown_cell(value: object) -> str:
    return clean(value).replace("|", r"\|")


def build_outputs(records: list[dict], selected: list[dict], as_of: str, course_key: str):
    cfg = COURSES[course_key]
    payload = {
        "title": cfg["title"],
        "department": "Department of Medical Education and Research, Haryana",
        "exam": "CET-2026",
        "round": 3,
        "asOf": as_of,
        "course": cfg["label"],
        "sourceRecordCount": len(records),
        "filter": cfg["filter_text"],
        "records": [public_record(r) for r in selected],
    }
    lines = [
        f"# {cfg['label']} Candidate Allotments — CET-2026 Round 3",
        "",
        "**Department:** Department of Medical Education and Research, Haryana",
        "",
        f"**Examination:** CET-2026 · Round 3 · as of {as_of}",
        "",
        f"**Source:** {cfg['source_note']}",
        "",
        f"**Source rows:** {len(records)} ({cfg['scope']}, including candidates not allotted).",
        f"**{cfg['label']} rows:** {len(selected)}; filter: {cfg['filter_text']}",
        "",
        "All source fields are retained, including date of birth and qualifying-exam percentage.",
        "",
        "The source serial number is preserved as printed; it is not recalculated as a merit rank.",
        "",
        "## Candidate records",
        "",
        "| " + " | ".join(MARKDOWN_HEADERS) + " |",
        "| " + " | ".join("---" for _ in MARKDOWN_HEADERS) + " |",
    ]
    for r in selected:
        lines.append("| " + " | ".join(markdown_cell(r[f]) for f in FIELDS) + " |")
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n", "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("pdf", type=Path)
    parser.add_argument("--course", choices=sorted(COURSES), required=True)
    parser.add_argument("--markdown", type=Path, required=True)
    parser.add_argument("--json", type=Path, required=True)
    args = parser.parse_args()
    if not args.pdf.is_file():
        parser.error(f"PDF not found: {args.pdf}")

    records, as_of = extract_source_records(args.pdf)
    validate_source(records)
    selected = select_records(records, args.course)
    json_text, markdown = build_outputs(records, selected, as_of, args.course)
    json.loads(json_text)  # must round-trip

    for path, content in ((args.json, json_text), (args.markdown, markdown)):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    scores = [int(r["cetScore"]) for r in selected]
    print(
        f"Validated {len(records)} source rows (serials 1–{len(records)}); wrote {len(selected)} "
        f"{COURSES[args.course]['label']} records across "
        f"{len({r['allottedInstitute'] for r in selected})} institutes; "
        f"CET {min(scores)}–{max(scores)}; as of {as_of}."
    )
    print("Remarks:", dict(sorted(Counter(r["remark"] for r in selected).items())))
    print("Courses:", dict(sorted(Counter(r["allottedCourse"] for r in selected).items())))
    print(f"JSON: {args.json}\nMarkdown: {args.markdown}")


if __name__ == "__main__":
    main()
