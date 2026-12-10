"""Retrieve anonymized evidence from the local BailBrief bundle."""

import argparse
from collections import defaultdict
from contextlib import ExitStack, closing
from dataclasses import dataclass
from datetime import date
import json
from math import isfinite
from pathlib import Path
import re
import shutil
import sqlite3
from tempfile import TemporaryDirectory
from threading import Lock
from time import perf_counter

from filelock import FileLock

from .build_index import COLLECTION_NAME, artifact_hashes, persistent_client
from .catalog import CATALOG_NAME, open_catalog
from .chunking import MODEL, TOKENIZER_REVISION
from .embeddings import DIMENSIONS, MODEL_DIR, MODEL_FILES, checked_vectors, load_embedder
from .evidence import case_reference, select_evidence
from .guardrails import uncertain_identity
from .ingestion import digest


TOP_K = 20
MAX_DISTANCE = 0.30
MIN_CASE_GAP = 0.03
MAX_RELATED = 3
CASE_REFERENCE = re.compile(
    r"\bcases?(?P<cue>\s+(?:ids?|nos?|numbers?)\b\.?\s*[:#]?\s*|\s*[:#]\s*|\s+)"
    r"(?P<token>[+-]?\w[\w./-]*)", re.I,
)
RELATED_ID = re.compile(r"(?:\s*,\s*|\s+(?:and|or)\s+)([0-9]+)(?![\w/-])", re.I)
BARE_ID = re.compile(r"[0-9]+")
ISO_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
MONTHS = {
    name: number for number, month in enumerate((
        "january", "february", "march", "april", "may", "june", "july", "august",
        "september", "october", "november", "december",
    ), 1) for name in {month, month[:3]}
}
DATE_REFERENCE = re.compile(
    r"\b(?:[0-9]{4}-[0-9]{2}-[0-9]{2}|[0-9]{1,2}\s+(?:"
    + "|".join(sorted(MONTHS, key=len, reverse=True)) + r")\s+[0-9]{4})\b", re.I,
)
GENERIC_WORDS = set(
    "a an the was were is are tell me about explain summarize summarise for from by on in of and or "
    "which what when how why at dated date decision judgment judgement bail order case cases please "
    "granted rejected denied refused outcome court high supreme bench dataset happened details".split()
)


class BackendUnavailable(Exception):
    """The local model, catalog, or index could not serve the request."""


class ClarificationNeeded(ValueError):
    """The query does not identify a single court or decision date."""


@dataclass(frozen=True)
class Hit:
    chunk_id: str
    case_id: str
    distance: float


def case_ids(question: str) -> set[str]:
    bare = question.rstrip(".?!")
    if BARE_ID.fullmatch(bare):
        return {(bare.lstrip("0") or "0").zfill(4)}

    ids = set()
    for match in CASE_REFERENCE.finditer(question):
        token = match["token"].rstrip(".")
        starts_numeric = token.startswith(("+", "-")) or token[:1].isdigit()
        if match["cue"].isspace() and (ISO_DATE.fullmatch(token) or not starts_numeric):
            continue
        if not BARE_ID.fullmatch(token):
            raise ValueError("Enter a valid numeric case ID.")
        ids.add((token.lstrip("0") or "0").zfill(4))
        end = match.end()
        while related := RELATED_ID.match(question, end):
            ids.add((related[1].lstrip("0") or "0").zfill(4))
            end = related.end()
    return ids


def words(value: str) -> str:
    return " ".join(re.findall(r"\w+", value.casefold().replace("&", " and ")))


def search_filters(catalog, question: str) -> tuple[tuple[str, ...], str | None, bool]:
    aliases = defaultdict(set)
    for (court,) in catalog.execute("SELECT DISTINCT court FROM cases WHERE court IS NOT NULL"):
        key = words(court)
        aliases[key].add(court)
    for key in list(aliases):
        if key.startswith("high court of "):
            alternate = key.removeprefix("high court of ") + " high court"
            aliases[alternate].update(aliases[key])
            aliases[key].update(aliases[alternate])
    for key in list(aliases):
        if key.endswith(" high court"):
            for variant in list(aliases):
                if variant.startswith(key + " "):
                    aliases[key].update(aliases[variant])
    normalized = f" {words(question)} "
    matches = [alias for alias in aliases if f" {alias} " in normalized]
    longest = [alias for alias in matches if not any(
        other != alias and f" {alias} " in f" {other} " for other in matches
    )]
    courts = {tuple(sorted(aliases[alias])) for alias in longest}
    if len(courts) > 1:
        raise ClarificationNeeded("Which court should I search?")

    dates = set()
    for match in DATE_REFERENCE.finditer(question):
        text = match[0]
        try:
            if ISO_DATE.fullmatch(text):
                parsed = date.fromisoformat(text)
            else:
                day, month, year = text.casefold().split()
                parsed = date(int(year), MONTHS[month], int(day))
        except ValueError as error:
            raise ClarificationNeeded("Enter a valid decision date.") from error
        dates.add(parsed.isoformat())
    if len(dates) > 1:
        raise ClarificationNeeded("Which decision date should I search?")

    identifiable = DATE_REFERENCE.sub(" ", question)
    for alias in longest:
        parts = [r"(?:and|&)" if word == "and" else re.escape(word) for word in alias.split()]
        pattern = r"\b" + r"[\W_]+".join(parts) + r"\b"
        identifiable = re.sub(pattern, " ", identifiable, flags=re.I)
    if uncertain_identity(identifiable):
        raise ClarificationNeeded("Please rephrase using a case ID, court, date, or facts without personal names.")
    return next(iter(courts), ()), next(iter(dates), None), set(words(identifiable).split()) <= GENERIC_WORDS


def candidate_count(catalog, courts: tuple[str, ...], decision_date: str | None) -> int:
    predicates, values = [], []
    if courts:
        predicates.append("court IN (" + ",".join("?" for _ in courts) + ")")
        values.extend(courts)
    if decision_date:
        predicates.append("date = ?")
        values.append(decision_date)
    where = " WHERE " + " AND ".join(predicates) if predicates else ""
    return catalog.execute("SELECT count(*) FROM cases" + where, values).fetchone()[0]


def chroma_filter(courts: tuple[str, ...], decision_date: str | None) -> dict | None:
    conditions = []
    if courts:
        conditions.append({"court": courts[0] if len(courts) == 1 else {"$in": list(courts)}})
    if decision_date:
        conditions.append({"date": decision_date})
    return {"$and": conditions} if len(conditions) == 2 else next(iter(conditions), None)


def query_hits(collection, vector: list[float], where: dict | None) -> list[Hit]:
    try:
        result = collection.query(
            query_embeddings=[vector], where=where, n_results=TOP_K, include=["metadatas", "distances"],
        )
        hits = []
        for chunk_id, metadata, distance in zip(
            result["ids"][0], result["metadatas"][0], result["distances"][0], strict=True,
        ):
            distance = float(distance)
            case_id = metadata["case_id"]
            if not isfinite(distance) or not -1e-6 <= distance <= 2.000001 or not chunk_id.startswith(f"{case_id}:"):
                raise ValueError("Invalid local search result.")
            hits.append(Hit(chunk_id, case_id, min(2.0, max(0.0, distance))))
        return sorted(hits, key=lambda hit: (hit.distance, hit.case_id, hit.chunk_id))
    except Exception as error:
        raise BackendUnavailable("Local vector search failed.") from error


def response(status: str, route: str | None, message: str, **details) -> dict:
    return {"status": status, "route": route, "message": message, "case_reference": None, "chunks": [], **details}


class Retriever:
    """Read the catalog on demand and share one lazy semantic session per instance."""

    def __init__(self, bundle: Path = Path("artifacts/bundle"), model: Path = MODEL_DIR, *, threads: int = 1):
        self.bundle = bundle.resolve()
        self.model = model.resolve()
        self.threads = threads
        self._resources = ExitStack()
        self._semantic = None
        self._lock = Lock()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self) -> None:
        with self._lock:
            self._semantic = None
            self._resources.close()

    def _open_semantic(self):
        if self._semantic is None:
            try:
                with ExitStack() as stack:
                    scratch = Path(stack.enter_context(TemporaryDirectory(prefix="bailbrief-search-")))
                    snapshot = scratch / "bundle"
                    # The Chroma client writes internal state even while serving read queries.
                    with FileLock(str(self.bundle.with_name(f".{self.bundle.name}.lock")), timeout=1):
                        shutil.copytree(self.bundle, snapshot)
                    manifest = json.loads((snapshot / "manifest.json").read_text(encoding="utf-8"))
                    spec = manifest["spec"]
                    if (
                        spec["model"] != {"name": MODEL, "revision": TOKENIZER_REVISION, "files_sha256": MODEL_FILES}
                        or spec["dimensions"] != DIMENSIONS or spec["distance"] != "cosine"
                        or artifact_hashes(snapshot) != manifest["artifact_sha256"]
                        or any(digest(self.model / name) != expected for name, expected in MODEL_FILES.items())
                    ):
                        raise ValueError("The local index or BGE model failed verification.")
                    client = stack.enter_context(persistent_client(snapshot))
                    collection = client.get_collection(COLLECTION_NAME, embedding_function=None)
                    if collection.configuration["hnsw"]["space"] != "cosine" or collection.count() != spec["chunks_expected"]:
                        raise ValueError("The local index configuration does not match its manifest.")
                    embedder = load_embedder(self.model, threads=self.threads)
                    self._resources = stack.pop_all()
                    self._semantic = (snapshot / CATALOG_NAME, collection, embedder)
            except Exception as error:
                raise BackendUnavailable("The local semantic index or BGE model is unavailable.") from error
        return self._semantic

    def _load_case(self, catalog, case_id: str):
        case = catalog.execute("SELECT * FROM cases WHERE case_id = ?", (case_id,)).fetchone()
        rows = catalog.execute("SELECT * FROM chunks WHERE case_id = ?", (case_id,)).fetchall() if case else []
        return case, rows

    def _exact(self, case_id: str, question: str) -> dict:
        with closing(open_catalog(self.bundle / CATALOG_NAME)) as catalog:
            case, rows = self._load_case(catalog, case_id)
        if case is None:
            return response("case_not_found", "exact", "Case not found")
        return response(
            "ok", "exact", "Case found.", case_reference=case_reference(case),
            case_similarity=None, chunks=select_evidence(case, rows, question),
            unavailable_fields=json.loads(case["unavailable_fields_json"]),
        )

    def _ranked(self, question: str) -> dict:
        catalog_path = self._semantic[0] if self._semantic else self.bundle / CATALOG_NAME
        with closing(open_catalog(catalog_path)) as catalog:
            courts, decision_date, generic = search_filters(catalog, question)
            count = candidate_count(catalog, courts, decision_date)
        if not count:
            return response("insufficient_evidence", "semantic", "No dataset case matches the supplied filters.")
        if generic and count > 1:
            return response("clarification_needed", "semantic", "Provide a case ID, decision date, or distinguishing detail.")

        catalog_path, collection, embedder = self._open_semantic()
        try:
            vector = checked_vectors(embedder, [f"query: {question}"])[0].tolist()
        except Exception as error:
            raise BackendUnavailable("The local query embedding failed.") from error
        hits = query_hits(collection, vector, chroma_filter(courts, decision_date))
        if not hits or hits[0].distance > MAX_DISTANCE:
            return response("insufficient_evidence", "semantic", "No sufficiently close case matched. Try a more specific question.")

        best = hits[0]
        related = list(dict.fromkeys(hit.case_id for hit in hits if hit.case_id != best.case_id))[:MAX_RELATED]
        other = next((hit for hit in hits if hit.case_id != best.case_id), None)
        if other and other.distance - best.distance < MIN_CASE_GAP and (courts or decision_date):
            # A court or date points at one particular judgment, so a near tie is a real ambiguity.
            # A general topic question (no court or date) is answered from the closest case instead.
            return response("clarification_needed", "semantic", "Several cases match. Provide a case ID, court, or decision date.")

        with closing(open_catalog(catalog_path)) as catalog:
            case, rows = self._load_case(catalog, best.case_id)
        if case is None or (courts and case["court"] not in courts) or (decision_date and case["date"] != decision_date):
            raise BackendUnavailable("The search result does not match the catalog.")
        selected = [hit for hit in hits if hit.case_id == best.case_id]
        if len(selected) < min(TOP_K, len(rows)):
            selected = query_hits(collection, vector, {"case_id": best.case_id})
        distances = {hit.chunk_id: hit.distance for hit in selected}
        if (
            any(hit.case_id != best.case_id for hit in selected)
            or not distances.keys() <= {row["chunk_id"] for row in rows}
            or best.chunk_id not in distances
        ):
            raise BackendUnavailable("Search evidence could not be linked to its case.")
        return response(
            "ok", "semantic", "Case found.", case_reference=case_reference(case),
            case_similarity=1 - best.distance, chunks=select_evidence(case, rows, question, distances),
            unavailable_fields=json.loads(case["unavailable_fields_json"]),
            related_case_ids=related,
        )

    def retrieve(self, question: str) -> dict:
        """Retrieve evidence for a question supplied by the caller's input guardrails."""
        started = perf_counter()
        result = self._retrieve(question)
        return {**result, "retrieval_ms": round((perf_counter() - started) * 1000, 3)}

    def _retrieve(self, question: str) -> dict:
        if not isinstance(question, str) or not question.strip() or len(question) > 2000:
            return response("invalid_input", None, "Enter a question or numeric case ID of up to 2,000 characters.")
        question = question.strip()
        try:
            ids = case_ids(question)
        except ValueError as error:
            return response("invalid_input", "exact", str(error))
        if len(ids) > 1:
            return response("clarification_needed", "exact", "Choose one case ID to look up.")
        if ids:
            try:
                return self._exact(next(iter(ids)), question)
            except (sqlite3.Error, ValueError, KeyError, IndexError, TypeError):
                return response("temporarily_unavailable", "exact", "The case catalog is temporarily unavailable.")
        with self._lock:
            try:
                return self._ranked(question)
            except ClarificationNeeded as error:
                return response("clarification_needed", "semantic", str(error))
            except (sqlite3.Error, BackendUnavailable, ValueError, KeyError, IndexError, TypeError):
                return response("temporarily_unavailable", "semantic", "Semantic search is temporarily unavailable.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("question", nargs="+", help="An educational question or a dataset case ID.")
    parser.add_argument("--bundle-dir", type=Path, default=Path("artifacts/bundle"))
    parser.add_argument("--model-dir", type=Path, default=MODEL_DIR)
    args = parser.parse_args()
    with Retriever(args.bundle_dir, args.model_dir) as retriever:
        results = [retriever.retrieve(question) for question in args.question]
    print(json.dumps(results[0] if len(results) == 1 else results, indent=2, ensure_ascii=True))
    return int(any(result["status"] == "temporarily_unavailable" for result in results))


if __name__ == "__main__":
    raise SystemExit(main())
