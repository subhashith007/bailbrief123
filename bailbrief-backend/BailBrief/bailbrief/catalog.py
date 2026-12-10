"""SQLite case catalog and chunk-to-source mappings."""

from contextlib import closing
import json
from pathlib import Path
import sqlite3

from .chunking import SECTIONS


CATALOG_NAME = "cases.sqlite3"
EVIDENCE_FIELDS = tuple(dict.fromkeys(
    [field for _, fields in SECTIONS.values() for field in fields]
    + ["bail_cancellation_case", "bail_type", "prior_cases"]
))


def write_catalog(path: Path, cases: dict, chunks: list[dict]) -> None:
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.executescript("""
            PRAGMA user_version = 1;
            CREATE TABLE cases (
                case_id TEXT PRIMARY KEY,
                source_filename TEXT NOT NULL UNIQUE,
                court TEXT,
                date TEXT,
                fields_json TEXT NOT NULL,
                unavailable_fields_json TEXT NOT NULL
            );
            CREATE TABLE chunks (
                chunk_id TEXT PRIMARY KEY,
                case_id TEXT NOT NULL REFERENCES cases(case_id),
                section TEXT NOT NULL,
                ordinal INTEGER NOT NULL CHECK (ordinal > 0),
                source_fields_json TEXT NOT NULL,
                source_spans_json TEXT NOT NULL,
                token_count INTEGER NOT NULL CHECK (token_count > 0),
                UNIQUE (case_id, section, ordinal)
            );
        """)
        connection.executemany("INSERT INTO cases VALUES (?, ?, ?, ?, ?, ?)", (
            (
                record["case_id"], record["source_filename"], record["court"], record["date"],
                json.dumps({field: record[field] for field in EVIDENCE_FIELDS}, ensure_ascii=False),
                json.dumps({
                    field: reason for field, reason in record["unavailable_fields"].items()
                    if field in EVIDENCE_FIELDS or field in {"court", "date"}
                }),
            )
            for _, record in sorted(cases.items())
        ))
        connection.executemany("INSERT INTO chunks VALUES (?, ?, ?, ?, ?, ?, ?)", (
            (
                chunk["chunk_id"], chunk["case_id"], chunk["section"], chunk["ordinal"],
                json.dumps(chunk["source_fields"]), json.dumps(chunk["source_spans"]), chunk["token_count"],
            )
            for chunk in chunks
        ))


def open_catalog(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    return connection
