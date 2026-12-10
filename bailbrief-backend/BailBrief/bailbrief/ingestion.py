"""Validate the local dataset and write normalized, anonymized staging records."""

import argparse
from collections import Counter
from collections.abc import Iterable
import csv
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import unicodedata

from .anonymize import (
    CASE_SEPARATOR,
    REDACTION,
    CaseRedactor,
    name_parts,
    name_pattern,
    safe_caption,
    uncertain_names,
    unresolved_redaction,
)


FIELDS = (
    "case_id", "case_title", "court", "date", "judge", "ipc_sections", "bail_type",
    "bail_cancellation_case", "landmark_case", "accused_name", "accused_gender",
    "prior_cases", "bail_outcome", "bail_outcome_label_detailed", "crime_type", "facts",
    "legal_issues", "judgment_reason", "summary", "bias_flag", "parity_argument_used",
    "legal_principles_discussed", "region", "source_filename", "special_laws",
)
OPTIONAL_FIELDS = {"legal_principles_discussed", "special_laws"}
LIST_FIELDS = {"ipc_sections", "legal_issues", *OPTIONAL_FIELDS}
BOOLEAN_FIELDS = {"bail_cancellation_case", "landmark_case", "bias_flag", "parity_argument_used"}
NARRATIVE_FIELDS = {
    "facts", "legal_issues", "judgment_reason", "summary", "bail_outcome_label_detailed",
    "legal_principles_discussed",
}
PROTECTED_FIELDS = {"case_id", "date", "source_filename", "bail_outcome", *BOOLEAN_FIELDS}
NON_ACCUSED_METADATA = {"court", "judge", "region"}
PLACEHOLDERS = {"unknown", "not specified", "not available", "n/a", "unspecified", "-"}
BASE_IDS = frozenset(f"{number:04d}" for number in range(1, 1201))
# Extra judgments (see bailbrief/expand_dataset.py) use IDs 2001-9999 so that IDs
# 1201-2000 stay absent and "Case 1201" keeps returning "Case not found".
EXTRA_ID_MIN, EXTRA_ID_MAX = 2001, 9999
EXTRA_NAME = "extra_bail_judgments.jsonl"
EXTRA_SOURCE = re.compile(r"[A-Z]{4}[0-9A-Z]{8,16}_[0-9]{1,3}_[0-9]{4}-[0-9]{2}-[0-9]{2}\.pdf")


def extra_cases_path() -> Path:
    return Path(os.environ.get("BAILBRIEF_EXTRA_CASES", f"data/{EXTRA_NAME}"))


def is_extra_id(case_id) -> bool:
    return isinstance(case_id, str) and bool(re.fullmatch(r"[0-9]{4}", case_id)) and (
        EXTRA_ID_MIN <= int(case_id) <= EXTRA_ID_MAX
    )


def valid_source_filename(case_id: str, filename) -> bool:
    if case_id in BASE_IDS:
        return filename == f"case{case_id}.PDF"
    return is_extra_id(case_id) and isinstance(filename, str) and bool(EXTRA_SOURCE.fullmatch(filename))


def read_extra_records(path: Path | None = None) -> list[dict]:
    path = path or extra_cases_path()
    if not path.is_file():
        return []
    with path.open(encoding="utf-8") as stream:
        return [json.loads(line) for line in stream if line.strip()]


def _extra_ids() -> set[str]:
    try:
        return {record.get("case_id") for record in read_extra_records() if is_extra_id(record.get("case_id"))}
    except (OSError, ValueError):
        return set()


# Every case ID the pipeline must cover: the 1,200 originals plus any verified extras.
EXPECTED_IDS = set(BASE_IDS) | _extra_ids()


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def source_files(data_dir: Path) -> list[Path]:
    """The raw inputs whose hashes the cleaning and chunking reports record."""
    files = [data_dir / "indian_bail_judgments.json", data_dir / "indian_bail_judgments.csv"]
    if extra_cases_path().is_file():
        files.append(extra_cases_path())
    return files


def index_records(records: Iterable, source: str) -> tuple[dict, int]:
    indexed = {}
    duplicates = 0
    for position, record in enumerate(records, 1):
        case_id = record.get("case_id") if isinstance(record, dict) else None
        allowed = is_extra_id(case_id) if source == "extra" else case_id in (BASE_IDS if source in ("JSON", "CSV") else EXPECTED_IDS)
        if not isinstance(case_id, str) or not allowed:
            raise ValueError(f"Invalid case ID in {source} record {position}.")
        if case_id in indexed:
            if indexed[case_id] != record:
                raise ValueError(f"Conflicting {source} records for case {case_id}.")
            duplicates += 1
        else:
            indexed[case_id] = record
    return indexed, duplicates


def load_records(json_path: Path, csv_path: Path, extra_path: Path | None = None) -> tuple[dict, dict]:
    with json_path.open(encoding="utf-8-sig") as stream:
        records = json.load(stream)
    if not isinstance(records, list):
        raise ValueError("The JSON source must contain a list of records.")
    with csv_path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, strict=True)
        if (
            reader.fieldnames is None
            or set(reader.fieldnames) != set(FIELDS)
            or len(reader.fieldnames) != len(FIELDS)
        ):
            raise ValueError("The CSV header does not match the verified schema.")
        companion, csv_duplicates = index_records(reader, "CSV")
    indexed, json_duplicates = index_records(records, "JSON")
    if indexed.keys() != BASE_IDS or companion.keys() != BASE_IDS:
        raise ValueError("The dataset files must contain the same 1,200 verified case IDs.")
    extra_records = read_extra_records(extra_path)
    extras, extra_duplicates = index_records(extra_records, "extra")
    if extras.keys() & BASE_IDS or not all(is_extra_id(case_id) for case_id in extras):
        raise ValueError("Extra judgments must use case IDs from 2001 to 9999.")
    if set(extras) != EXPECTED_IDS - BASE_IDS:
        raise ValueError("The extra judgments changed after the pipeline started. Re-run the command.")

    for case_id, record in indexed.items():
        if set(record) - set(FIELDS) or set(FIELDS) - record.keys() - OPTIONAL_FIELDS:
            raise ValueError(f"Unexpected JSON fields for case {case_id}.")
        csv_record = companion[case_id]
        if None in csv_record or None in csv_record.values():
            raise ValueError(f"Incorrect CSV row width for case {case_id}.")
        for field in ("case_id", "court", "date", "source_filename", "bail_outcome"):
            if record[field] != csv_record[field]:
                raise ValueError(f"The source files disagree on {field} for case {case_id}.")
        if (
            not valid_source_filename(case_id, record["source_filename"])
            or record["bail_outcome"] not in ("Granted", "Rejected")
        ):
            raise ValueError(f"Invalid source reference or bail outcome for case {case_id}.")
    for case_id, record in extras.items():
        if set(record) - set(FIELDS) or set(FIELDS) - record.keys() - OPTIONAL_FIELDS:
            raise ValueError(f"Unexpected fields for extra case {case_id}.")
        if not valid_source_filename(case_id, record["source_filename"]) or record["bail_outcome"] not in (
            "Granted", "Rejected"
        ):
            raise ValueError(f"Invalid source reference or bail outcome for extra case {case_id}.")
    indexed.update(extras)
    return indexed, {"json": json_duplicates, "csv": csv_duplicates, "extra": extra_duplicates}


def normalize_text(value: str, stats: Counter) -> str:
    normalized = " ".join(unicodedata.normalize("NFC", value).split())
    if normalized != value:
        stats["text_values_reformatted"] += 1
    return normalized


def normalize_record(record: dict, stats: Counter) -> dict:
    normalized = {}
    unavailable = {}
    for field in FIELDS:
        value = record.get(field)
        if value is None:
            unavailable[field] = "missing" if field not in record else "null"
        elif field in BOOLEAN_FIELDS:
            if type(value) is not bool:
                raise ValueError(f"Invalid {field} type for case {record['case_id']}.")
        elif field in LIST_FIELDS:
            if field == "legal_issues" and isinstance(value, str):
                value = [value]
                stats["legal_issue_strings_converted"] += 1
            if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
                raise ValueError(f"Invalid {field} type for case {record['case_id']}.")
            values = [normalize_text(item, stats) for item in value]
            available = [item for item in values if item and item.casefold() not in PLACEHOLDERS]
            stats["unavailable_list_items_removed"] += len(values) - len(available)
            if not available:
                unavailable[field] = "placeholder" if any(values) else "empty_list"
            value = list(dict.fromkeys(available))
            stats["duplicate_list_items_removed"] += len(available) - len(value)
        elif isinstance(value, str):
            value = normalize_text(value, stats)
            if not value or value.casefold() in PLACEHOLDERS:
                unavailable[field] = "blank" if not value else "placeholder"
        else:
            raise ValueError(f"Invalid {field} type for case {record['case_id']}.")
        normalized[field] = None if field in unavailable else value
    normalized["unavailable_fields"] = unavailable
    return normalized


def text_values(value) -> list[str]:
    if isinstance(value, str):
        return [value]
    return value if isinstance(value, list) else []


def case_redactor(record: dict) -> CaseRedactor:
    return CaseRedactor(
        record["accused_name"] or "", record["case_title"] or "",
        (text for field in NARRATIVE_FIELDS for text in text_values(record[field])),
        record["bail_cancellation_case"],
    )


def reference_name_pattern(records: Iterable[dict]) -> re.Pattern | None:
    return name_pattern(
        alias for record in records for alias in name_parts(record["accused_name"] or "")
        if len(alias) > 1
    )


def anonymize_record(record: dict, references: re.Pattern | None, redacted_fields: Counter) -> tuple[dict, CaseRedactor]:
    redactor = case_redactor(record)
    clean = dict(record)
    unavailable = clean["unavailable_fields"].copy()
    clean["unavailable_fields"] = unavailable
    for field in FIELDS:
        value = record[field]
        if value is None or field in PROTECTED_FIELDS or not text_values(value):
            continue
        if field == "accused_name":
            clean[field] = REDACTION if redactor.has_annotation else None
            if clean[field] is None:
                unavailable[field] = "privacy_withheld"
            else:
                redacted_fields[field] += 1
            continue

        changed = []
        for text in text_values(value):
            current = redactor.redact(text, include_fragments=field in NARRATIVE_FIELDS or field == "case_title")
            if references and field in NARRATIVE_FIELDS and CASE_SEPARATOR.search(current):
                current = references.sub(REDACTION, current)
            changed.append(current)

        needs_review = (
            (field == "case_title" and not safe_caption(changed[0]))
            or (field in NON_ACCUSED_METADATA and changed != text_values(value))
            or (field in NARRATIVE_FIELDS and any(map(unresolved_redaction, changed)))
            or (field in NARRATIVE_FIELDS and not redactor.has_annotation and any(map(uncertain_names, changed)))
        )
        if needs_review:
            clean[field] = None
            unavailable[field] = "privacy_withheld"
        elif changed != text_values(value):
            clean[field] = changed if isinstance(value, list) else changed[0]
            redacted_fields[field] += 1
    return clean, redactor


def validate_record(record: dict, original: dict, redactor: CaseRedactor, references: re.Pattern | None) -> None:
    case_id = original["case_id"]
    if any(record[field] != original[field] for field in PROTECTED_FIELDS):
        raise ValueError(f"An invariant field changed for case {case_id}.")
    for field in FIELDS:
        value = record[field]
        if (value is None) != (field in record["unavailable_fields"]):
            raise ValueError(f"Inconsistent availability for {field} in case {case_id}.")
        if field == "accused_name" and value not in {None, REDACTION}:
            raise ValueError(f"Unsanitized accused metadata in case {case_id}.")
        if field in PROTECTED_FIELDS or field == "accused_name":
            continue
        for text in text_values(value):
            if redactor.matches(text, include_fragments=field in NARRATIVE_FIELDS or field == "case_title"):
                raise ValueError(f"A known name remains in {field} for case {case_id}.")
            if field in NARRATIVE_FIELDS and unresolved_redaction(text):
                raise ValueError(f"An unresolved name fragment remains in {field} for case {case_id}.")
            if references and field in NARRATIVE_FIELDS and CASE_SEPARATOR.search(text) and references.search(text):
                raise ValueError(f"An evidence reference retains a known name in case {case_id}.")
    if record["case_title"] is not None and not safe_caption(record["case_title"]):
        raise ValueError(f"Unresolved caption in case {case_id}.")


def clean_dataset(data_dir: Path, output_dir: Path) -> dict:
    data_dir = data_dir.resolve()
    output_dir = output_dir.resolve()
    if output_dir.is_relative_to(data_dir):
        raise ValueError("Choose a staging directory outside the original data folder.")
    json_path = data_dir / "indian_bail_judgments.json"
    csv_path = data_dir / "indian_bail_judgments.csv"
    source_hashes = {path.name: digest(path) for path in source_files(data_dir)}
    records, duplicates = load_records(json_path, csv_path)
    counts = Counter(dict.fromkeys((
        "text_values_reformatted", "legal_issue_strings_converted",
        "duplicate_list_items_removed", "unavailable_list_items_removed",
    ), 0))
    redacted_fields = Counter()
    availability = Counter()
    withheld_fields = Counter()
    normalized = {case_id: normalize_record(record, counts) for case_id, record in records.items()}
    references = reference_name_pattern(normalized.values())
    output_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="clean-", dir=output_dir) as scratch_dir:
        scratch = Path(scratch_dir).resolve()
        if scratch.parent != output_dir:
            raise ValueError("The temporary build directory must be inside the staging directory.")
        data_path = scratch / "sanitized.jsonl"
        redactors = {}
        with data_path.open("w", encoding="utf-8", newline="\n") as stream:
            for case_id, record in sorted(normalized.items()):
                clean, redactors[case_id] = anonymize_record(record, references, redacted_fields)
                availability.update(clean["unavailable_fields"].values())
                withheld_fields.update(
                    field for field, reason in clean["unavailable_fields"].items() if reason == "privacy_withheld"
                )
                stream.write(json.dumps(clean, ensure_ascii=False) + "\n")

        with data_path.open(encoding="utf-8") as stream:
            verified_ids = []
            for line in stream:
                record = json.loads(line)
                case_id = record["case_id"]
                validate_record(record, records[case_id], redactors[case_id], references)
                verified_ids.append(case_id)
        if verified_ids != sorted(records):
            raise ValueError("The output case IDs do not match the original dataset.")
        if {path.name: digest(path) for path in source_files(data_dir)} != source_hashes:
            raise ValueError("An original dataset file changed during cleaning.")

        report = {
            "cases_written": len(verified_ids),
            "duplicate_records_removed": duplicates,
            **counts,
            "unavailable_by_reason": dict(availability),
            "privacy_withheld_by_field": dict(withheld_fields),
            "redacted_by_field": dict(redacted_fields),
            "validation": {
                "status": "passed",
                "known_name_matches_remaining": 0,
                "scope": "Known names and aliases, dataset references, case IDs and disposition labels.",
            },
            "source_sha256": source_hashes,
            "sanitized_sha256": digest(data_path),
        }
        report_path = scratch / "cleaning_report.json"
        report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        data_path.replace(output_dir / data_path.name)
        report_path.replace(output_dir / report_path.name)
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument("--output-dir", type=Path, default=Path("artifacts/staging"))
    args = parser.parse_args()
    try:
        report = clean_dataset(args.data_dir, args.output_dir)
    except (OSError, ValueError, csv.Error) as error:
        print(f"Cleaning failed. {error}", file=sys.stderr)
        return 1
    duplicates = sum(report["duplicate_records_removed"].values())
    redacted = sum(report["redacted_by_field"].values())
    withheld = sum(report["privacy_withheld_by_field"].values())
    print(f"Validated {report['cases_written']:,} cases in {args.output_dir}.")
    print(f"Removed {duplicates:,} duplicate records and {report['duplicate_list_items_removed']:,} repeated list items.")
    print(f"Redacted {redacted:,} fields and withheld {withheld:,} fields for privacy review.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
