"""Select and reconstruct evidence from one verified case in the catalog."""

import json
import re

from .chunking import SECTIONS


SECTION_ORDER = (
    "facts", "legal_issues", "judgment_reason", "bail_decision", "summary",
    "legal_principles_discussed", "statutes",
)
SECTION_CUES = {
    "facts": r"\bfacts?\b|\bwhat happened\b|\bcase background\b",
    "legal_issues": r"\blegal (?:issues?|questions?)\b|\bissues?\b",
    "judgment_reason": r"\b(?:why|reason(?:s|ing)?|rationale)\b",
    "bail_decision": r"\b(?:outcome|decision|disposition|grant(?:ed)?|reject(?:ed)?|refus(?:ed|al)|cancel(?:led|ed|lation))\b",
    "summary": r"\b(?:summary|summari[sz]e|overview)\b",
    "legal_principles_discussed": r"\b(?:legal principles?|precedents?)\b",
    "statutes": r"\b(?:statutes?|ipc|special laws?|statutory|sections?)\b",
}
REFERENCE_FIELDS = ("case_id", "source_filename", "court", "date")


def case_reference(row) -> dict:
    return {field: row[field] for field in REFERENCE_FIELDS}


def source_parts(values: dict, section: str, spans: list[dict]) -> list[tuple[str, str]]:
    parts = []
    for span in spans:
        field, index = span["field"], span["item_index"]
        if field not in SECTIONS[section][1]:
            raise ValueError("The catalog contains an unexpected evidence field.")
        entries = values[field]
        if index is not None and (not isinstance(entries, list) or not 0 <= index < len(entries)):
            raise ValueError("The catalog contains an invalid list item index.")
        value = entries if index is None else entries[index]
        start, end = span["start"], span["end"]
        if not isinstance(value, str) or not 0 <= start < end <= len(value):
            raise ValueError("The catalog contains an invalid source span.")
        parts.append((field, value[start:end]))
    return parts


def spans_contained(spans: list[dict], selected: list[dict]) -> bool:
    return all(any(
        previous["field"] == span["field"] and previous["item_index"] == span["item_index"]
        and previous["start"] <= span["start"] and previous["end"] >= span["end"]
        for previous in selected
    ) for span in spans)


def select_evidence(case, rows, question: str, distances: dict[str, float] | None = None) -> list[dict]:
    values = json.loads(case["fields_json"])
    reference = case_reference(case)
    requested = {section for section, pattern in SECTION_CUES.items() if re.search(pattern, question, re.I)}
    section_order = {section: position for position, section in enumerate(SECTION_ORDER)}

    def priority(row):
        section = row["section"]
        distance = distances.get(row["chunk_id"], float("inf")) if distances is not None else 0
        outcome = section == "bail_decision" and "bail_decision" in requested
        return not outcome, section not in requested, distance, section_order[section], row["ordinal"]

    selected = []
    seen_spans = []
    for row in sorted(rows, key=priority):
        chunk_id, section = row["chunk_id"], row["section"]
        spans = json.loads(row["source_spans_json"])
        if row["case_id"] != case["case_id"] or not spans:
            raise ValueError("The catalog contains evidence from an unexpected case.")
        if distances is not None and chunk_id not in distances:
            continue
        if spans_contained(spans, seen_spans):
            continue
        parts = source_parts(values, section, spans)
        distance = distances[chunk_id] if distances is not None else None
        selected.append({
            "chunk_id": chunk_id, "section": section, "text": "\n".join(text for _, text in parts),
            "source_fields": list(dict.fromkeys(span["field"] for span in spans)),
            "source_spans": spans, "case_reference": reference,
            "cosine_distance": distance, "similarity": 1 - distance if distance is not None else None,
        })
        seen_spans.extend(spans)
        if len(selected) == 5:
            break
    if distances is not None:
        selected.sort(key=lambda chunk: (chunk["cosine_distance"], chunk["chunk_id"]))
    return [{"rank": rank, **chunk} for rank, chunk in enumerate(selected, 1)]
