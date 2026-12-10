"""Build token-budgeted judgment chunks from the verified cleaned dataset."""

import argparse
from bisect import bisect_left, bisect_right
from collections import Counter
from collections.abc import Iterator
import csv
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
from statistics import median
import sys
import tempfile
from urllib.request import urlopen

from tokenizers import Tokenizer

from .anonymize import CASE_SEPARATOR, unresolved_redaction
from .ingestion import (
    EXPECTED_IDS,
    source_files,
    FIELDS,
    NARRATIVE_FIELDS,
    case_redactor,
    digest,
    index_records,
    load_records,
    normalize_record,
    reference_name_pattern,
    text_values,
    validate_record,
)


MODEL = "BAAI/bge-small-en-v1.5"
TOKENIZER_REPO = "Qdrant/bge-small-en-v1.5-onnx-Q"
TOKENIZER_REVISION = "aa8f8b060edb00e03bfdd08813a2949946c8ba55"
TOKENIZER_SHA256 = "d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66"
TOKENIZER_PATH = Path("artifacts/tokenizers/bge-small-en-v1.5/tokenizer.json")
TARGET_TOKENS = 160
MAX_TOKENS = 256
OVERLAP_TOKENS = 24
SECTIONS = {
    "facts": ("Case facts", ("facts",)),
    "legal_issues": ("Legal issues", ("legal_issues",)),
    "judgment_reason": ("Judgment reasoning", ("judgment_reason",)),
    "bail_decision": ("Bail decision", ("bail_outcome", "bail_outcome_label_detailed")),
    "summary": ("Summary", ("summary",)),
    "legal_principles_discussed": ("Legal principles", ("legal_principles_discussed",)),
    "statutes": ("Statutory references", ("ipc_sections", "special_laws")),
}
SECTION_BREAK = re.compile(r"\n|[.!?]+[\"'\u201d\u2019)\]]*[^\S\n]+(?=\S)")
ABBREVIATION = re.compile(
    r"(?:\b(?:v|vs|no|nos|sec|art|dr|mr|mrs|ms|smt|rs|para|pp|vol|etc|pvt|ltd)\."
    r"|\b[A-Z]\.)$", re.IGNORECASE,
)


@dataclass(frozen=True)
class SourceItem:
    field: str
    item_index: int | None
    start: int
    end: int


def load_tokenizer(path: Path = TOKENIZER_PATH) -> Tokenizer:
    if not path.exists():
        url = f"https://huggingface.co/{TOKENIZER_REPO}/resolve/{TOKENIZER_REVISION}/tokenizer.json"
        with urlopen(url, timeout=30) as response:
            content = response.read(1_000_000)
        if hashlib.sha256(content).hexdigest() != TOKENIZER_SHA256:
            raise ValueError("The downloaded BGE tokenizer does not match the pinned checksum.")
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
            staged_path = Path(stream.name)
            stream.write(content)
        try:
            staged_path.replace(path)
        finally:
            staged_path.unlink(missing_ok=True)
    if digest(path) != TOKENIZER_SHA256:
        raise ValueError("The local BGE tokenizer does not match the pinned checksum.")
    tokenizer = Tokenizer.from_file(str(path))
    tokenizer.no_truncation()
    tokenizer.no_padding()
    return tokenizer


def token_count(tokenizer: Tokenizer, text: str, *, special: bool = True) -> int:
    return len(tokenizer.encode(text, add_special_tokens=special).ids)


def section_input(record: dict, fields: tuple[str, ...]) -> tuple[str, list[SourceItem]]:
    texts = []
    items = []
    offset = 0
    for field in fields:
        value = record[field]
        for index, text in enumerate(text_values(value)):
            texts.append(text)
            end = offset + len(text)
            items.append(SourceItem(field, index if isinstance(value, list) else None, offset, end))
            offset = end + 1  # Newline between source items.
    return "\n".join(texts), items


def section_boundaries(text: str) -> list[int]:
    return [0, *(
        match.end() for match in SECTION_BREAK.finditer(text)
        if match.end() < len(text) and (
            match[0] == "\n" or not ABBREVIATION.search(text[:match.start() + 1])
        )
    ), len(text)]


def split_long_unit(
    text: str, start: int, end: int, prefix: str, tokenizer: Tokenizer,
) -> tuple[list[tuple[int, int]], list[int]]:
    """Tile one oversized sentence or list item at tokenizer offsets."""
    offsets = tokenizer.encode(text[start:end], add_special_tokens=False).offsets
    starts = {start + left for left, right in offsets if left < right}
    stops = sorted({start + right for left, right in offsets if left < right and start + right < end} | {end})
    content_target = TARGET_TOKENS - token_count(tokenizer, prefix)
    ranges = []
    while start < end:
        first = bisect_right(stops, start)
        stop_index = min(first + content_target - 1, len(stops) - 1)
        if stops[stop_index] < end:
            # Prefer whole words near the target, including for legal identifiers.
            for candidate in range(stop_index, max(first - 1, stop_index - 8), -1):
                if text[stops[candidate]].isspace():
                    stop_index = candidate
                    break
        while stop_index >= first and token_count(tokenizer, prefix + text[start:stops[stop_index]]) > MAX_TOKENS:
            stop_index -= 1
        if stop_index < first:
            raise ValueError("A sentence could not be split within the BGE token limit.")
        stop = stops[stop_index]
        if not text[start:stop].strip():
            # An empty tail consists only of whitespace outside any source span.
            if not ranges or stop != end:
                raise ValueError("An oversized sentence has an invalid token offset.")
            ranges[-1] = (ranges[-1][0], end)
            break
        ranges.append((start, stop))
        start = stop
    return ranges, sorted(starts)


def chunk_ranges(text: str, prefix: str, tokenizer: Tokenizer) -> list[tuple[int, int, int]]:
    """Return section offsets and overlap lengths, preserving short sections intact."""
    if token_count(tokenizer, prefix + text) <= MAX_TOKENS:
        return [(0, len(text), 0)]

    boundaries = section_boundaries(text)
    overlap_starts = set(boundaries)
    cores = []
    index = 0
    while index < len(boundaries) - 1:
        start, end = boundaries[index:index + 2]
        count = token_count(tokenizer, prefix + text[start:end])
        if count > MAX_TOKENS:
            windows, starts = split_long_unit(text, start, end, prefix, tokenizer)
            cores.extend(windows)
            overlap_starts.update(starts)
        else:
            while count < TARGET_TOKENS and index + 2 < len(boundaries):
                following = boundaries[index + 2]
                candidate = token_count(tokenizer, prefix + text[start:following])
                if candidate > MAX_TOKENS or abs(candidate - TARGET_TOKENS) > TARGET_TOKENS - count:
                    break
                index += 1
                end, count = following, candidate
            cores.append((start, end))
        index += 1

    ranges = []
    starts = sorted(overlap_starts)
    previous_core_start = 0
    for start, end in cores:
        left, overlap = start, 0
        for candidate in reversed(starts[bisect_left(starts, previous_core_start):bisect_left(starts, start)]):
            count = token_count(tokenizer, text[candidate:start], special=False)
            if count > OVERLAP_TOKENS or token_count(tokenizer, prefix + text[candidate:end]) > MAX_TOKENS:
                break
            if count:
                left, overlap = candidate, count
        ranges.append((left, end, overlap))
        previous_core_start = start
    return ranges


def case_chunks(record: dict, tokenizer: Tokenizer) -> Iterator[tuple[dict, str]]:
    case_id = record["case_id"]
    metadata = {key: record[key] for key in ("case_id", "source_filename", "court", "date") if record[key] is not None}
    for section, (label, fields) in SECTIONS.items():
        text, items = section_input(record, fields)
        if not text:
            continue
        prefix = f"passage: {label}\n"
        covered = 0
        for ordinal, (start, end, overlap) in enumerate(chunk_ranges(text, prefix, tokenizer), 1):
            if start > covered or end <= covered:
                raise ValueError(f"Incomplete {section} coverage for case {case_id}.")
            covered = end
            piece = text[start:end]
            start += len(piece) - len(piece.lstrip())
            end -= len(piece) - len(piece.rstrip())
            spans = []
            slices = []
            for item in items:
                left, right = max(start, item.start), min(end, item.end)
                if left < right:
                    spans.append({
                        "field": item.field, "item_index": item.item_index,
                        "start": left - item.start, "end": right - item.start,
                    })
                    value = record[item.field]
                    source = value if item.item_index is None else value[item.item_index]
                    slices.append(source[left - item.start:right - item.start])
            body = text[start:end]
            if not spans or body != "\n".join(slices):
                raise ValueError(f"Unverifiable {section} source spans for case {case_id}.")
            formatted = prefix + body
            count = token_count(tokenizer, formatted)
            if count > MAX_TOKENS or overlap > OVERLAP_TOKENS:
                raise ValueError(f"Chunk token budget exceeded in {section} for case {case_id}.")
            chunk = {
                "chunk_id": f"{case_id}:{section}:{ordinal}", **metadata,
                "section": section, "ordinal": ordinal,
                "source_fields": list(dict.fromkeys(span["field"] for span in spans)),
                "source_spans": spans, "text": formatted,
                "token_count": count, "overlap_tokens": overlap,
            }
            if section == "bail_decision":
                chunk["bail_outcome"] = record["bail_outcome"]
            yield chunk, body
        if covered != len(text):
            raise ValueError(f"Incomplete {section} coverage for case {case_id}.")


def build_chunks(staging: Path, data_dir: Path, tokenizer_path: Path) -> dict:
    staging, data_dir = staging.resolve(), data_dir.resolve()
    if staging.is_relative_to(data_dir):
        raise ValueError("The staging directory must be outside the original data directory.")
    cleaned_path = staging / "sanitized.jsonl"
    input_hash = digest(cleaned_path)
    cleaning_report = json.loads((staging / "cleaning_report.json").read_text(encoding="utf-8"))
    if input_hash != cleaning_report.get("sanitized_sha256") or cleaning_report.get("validation", {}).get("status") != "passed":
        raise ValueError("The cleaned dataset does not match its verified cleaning report.")
    sources = tuple(data_dir / f"indian_bail_judgments.{extension}" for extension in ("json", "csv"))
    hashed_sources = source_files(data_dir)
    source_hashes = {path.name: digest(path) for path in hashed_sources}
    if source_hashes != cleaning_report.get("source_sha256"):
        raise ValueError("The original files do not match the cleaning report for the anonymization audit.")
    originals, _ = load_records(*sources)
    with cleaned_path.open(encoding="utf-8") as stream:
        cleaned, duplicates = index_records(map(json.loads, stream), "cleaned")
    if duplicates or cleaned.keys() != EXPECTED_IDS:
        raise ValueError("The cleaned dataset must contain exactly one record per verified case ID.")
    normalized = {case_id: normalize_record(record, Counter()) for case_id, record in originals.items()}
    references = reference_name_pattern(normalized.values())
    tokenizer = load_tokenizer(tokenizer_path)

    seen_ids = set()
    covered_cases = set()
    section_sizes = Counter()
    counts_by_section = Counter()
    token_counts = []
    overlapped = 0
    with tempfile.TemporaryDirectory(prefix="chunk-", dir=staging) as folder:
        scratch = Path(folder).resolve()
        if scratch.parent != staging:
            raise ValueError("The temporary build directory must be inside the staging directory.")
        chunk_path = scratch / "chunks.jsonl"
        with chunk_path.open("w", encoding="utf-8", newline="\n") as stream:
            for case_id, record in sorted(cleaned.items()):
                if record.keys() != {*FIELDS, "unavailable_fields"} or not isinstance(record["unavailable_fields"], dict):
                    raise ValueError(f"Unexpected cleaned fields for case {case_id}.")
                redactor = case_redactor(normalized[case_id])
                validate_record(record, originals[case_id], redactor, references)
                for chunk, body in case_chunks(record, tokenizer):
                    chunk_id = chunk["chunk_id"]
                    if chunk_id in seen_ids:
                        raise ValueError(f"Duplicate chunk ID {chunk_id}.")
                    narrative = bool(NARRATIVE_FIELDS.intersection(chunk["source_fields"]))
                    # Newlines delimit independent source items, including separate legal issues.
                    for line in body.split("\n"):
                        if redactor.matches(line, include_fragments=narrative) or (narrative and unresolved_redaction(line)):
                            raise ValueError(f"A known or unresolved name remains in chunk {chunk_id}.")
                        if references and narrative and CASE_SEPARATOR.search(line) and references.search(line):
                            raise ValueError(f"A cited reference retains a known name in chunk {chunk_id}.")
                    seen_ids.add(chunk_id)
                    covered_cases.add(case_id)
                    section_sizes[case_id, chunk["section"]] += 1
                    counts_by_section[chunk["section"]] += 1
                    token_counts.append(chunk["token_count"])
                    overlapped += bool(chunk["overlap_tokens"])
                    stream.write(json.dumps(chunk, ensure_ascii=False) + "\n")

        if covered_cases != EXPECTED_IDS:
            raise ValueError("The generated chunks do not cover all verified case IDs.")
        if digest(cleaned_path) != input_hash or {path.name: digest(path) for path in hashed_sources} != source_hashes:
            raise ValueError("A dataset input changed during chunking.")
        report = {
            "cases_covered": len(covered_cases), "chunks_written": len(seen_ids),
            "chunks_by_section": dict(counts_by_section),
            "intact_sections": sum(size == 1 for size in section_sizes.values()),
            "split_sections": sum(size > 1 for size in section_sizes.values()),
            "chunks_with_overlap": overlapped,
            "token_counts": {"min": min(token_counts), "median": median(token_counts), "max": max(token_counts)},
            "policy": {"target_tokens": TARGET_TOKENS, "max_tokens": MAX_TOKENS, "max_overlap_tokens": OVERLAP_TOKENS},
            "tokenizer": {"model": MODEL, "repository": TOKENIZER_REPO, "revision": TOKENIZER_REVISION, "sha256": TOKENIZER_SHA256},
            "validation": {"status": "passed", "known_name_matches_remaining": 0},
            "sanitized_sha256": input_hash, "chunks_sha256": digest(chunk_path),
        }
        report_path = scratch / "chunking_report.json"
        report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        chunk_path.replace(staging / chunk_path.name)
        report_path.replace(staging / report_path.name)
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--staging-dir", type=Path, default=Path("artifacts/staging"))
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument("--tokenizer", type=Path, default=TOKENIZER_PATH)
    args = parser.parse_args()
    try:
        report = build_chunks(args.staging_dir, args.data_dir, args.tokenizer)
    except (OSError, ValueError, csv.Error) as error:
        print(f"Chunking failed. {error}", file=sys.stderr)
        return 1
    print(f"Validated {report['chunks_written']:,} chunks across {report['cases_covered']:,} cases.")
    print(f"Longest chunk has {report['token_counts']['max']} tokens. Outputs are in {args.staging_dir}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
