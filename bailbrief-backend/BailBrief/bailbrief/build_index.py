"""Build and reopen BailBrief's persistent Chroma index and SQLite catalog."""

import argparse
from contextlib import closing
from importlib.metadata import version
from itertools import islice
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from time import perf_counter
from uuid import uuid4

from filelock import FileLock

from .catalog import CATALOG_NAME, EVIDENCE_FIELDS, open_catalog, write_catalog
from .chunking import MAX_TOKENS, MODEL, SECTIONS, TOKENIZER_REVISION, TOKENIZER_SHA256
from .embeddings import DIMENSIONS, MODEL_DIR, MODEL_FILES, checked_vectors, load_embedder, prepare_model
from .ingestion import EXPECTED_IDS, digest, valid_source_filename


COLLECTION_NAME = "bailbrief_chunks"
MANIFEST_NAME = "manifest.json"
BUNDLE_FORMAT = 1
ROUTING_FIELDS = ("case_id", "section", "source_filename", "court", "date")
SAMPLE_QUESTION = "Why was bail rejected by the Delhi High Court on 2023-09-06 in the dataset?"


def input_spec(staging: Path) -> dict:
    files = {name: digest(staging / name) for name in (
        "chunks.jsonl", "sanitized.jsonl", "chunking_report.json", "cleaning_report.json",
    )}
    report = json.loads((staging / "chunking_report.json").read_text(encoding="utf-8"))
    cleaning = json.loads((staging / "cleaning_report.json").read_text(encoding="utf-8"))
    tokenizer = report["tokenizer"]
    if (
        report["chunks_sha256"] != files["chunks.jsonl"]
        or report["sanitized_sha256"] != files["sanitized.jsonl"]
        or cleaning["sanitized_sha256"] != files["sanitized.jsonl"]
        or report["validation"]["status"] != "passed"
        or report["validation"]["known_name_matches_remaining"] != 0
        or report["cases_covered"] != len(EXPECTED_IDS)
        or tokenizer["model"] != MODEL
        or tokenizer["revision"] != TOKENIZER_REVISION
        or tokenizer["sha256"] != TOKENIZER_SHA256
    ):
        raise ValueError("The cleaned cases and chunks must match the verified chunking report and model.")
    return {
        "format_version": BUNDLE_FORMAT, "input_sha256": files, "source_sha256": cleaning["source_sha256"],
        "model": {"name": MODEL, "revision": TOKENIZER_REVISION, "files_sha256": MODEL_FILES},
        "libraries": {name: version(name) for name in ("fastembed", "onnxruntime", "chromadb", "tokenizers", "numpy")},
        "chunking_policy": report["policy"], "dimensions": DIMENSIONS, "distance": "cosine",
        "cases_expected": report["cases_covered"], "chunks_expected": report["chunks_written"],
    }


def load_input(staging: Path, expected_chunks: int) -> tuple[dict, list[dict]]:
    cases = {}
    with (staging / "sanitized.jsonl").open(encoding="utf-8") as stream:
        for row in map(json.loads, stream):
            case_id = row["case_id"]
            if case_id in cases or not valid_source_filename(case_id, row["source_filename"]):
                raise ValueError("Duplicate case ID or invalid source reference in the cleaned data.")
            cases[case_id] = row
    if cases.keys() != EXPECTED_IDS:
        raise ValueError("The cleaned data must contain all verified case IDs.")

    chunks = []
    seen = set()
    with (staging / "chunks.jsonl").open(encoding="utf-8") as stream:
        for chunk in map(json.loads, stream):
            chunk_id, case_id, section = chunk["chunk_id"], chunk["case_id"], chunk["section"]
            row = cases[case_id]
            if (
                chunk_id in seen or chunk_id != f"{case_id}:{section}:{chunk['ordinal']}"
                or any(chunk.get(key) != row[key] for key in ("source_filename", "court", "date"))
                or not 0 < chunk["token_count"] <= MAX_TOKENS
            ):
                raise ValueError(f"Duplicate ID or invalid metadata for chunk {chunk_id}.")
            label, allowed_fields = SECTIONS[section]
            pieces = []
            for span in chunk["source_spans"]:
                field, index = span["field"], span["item_index"]
                if field not in allowed_fields or field in row["unavailable_fields"]:
                    raise ValueError(f"Unavailable or disallowed source field in chunk {chunk_id}.")
                value = row[field] if index is None else row[field][index]
                if not 0 <= span["start"] < span["end"] <= len(value):
                    raise ValueError(f"Invalid source span in chunk {chunk_id}.")
                pieces.append(value[span["start"]:span["end"]])
            if (
                not pieces or chunk["text"] != f"passage: {label}\n" + "\n".join(pieces)
                or chunk["source_fields"] != list(dict.fromkeys(span["field"] for span in chunk["source_spans"]))
            ):
                raise ValueError(f"The cleaned evidence does not reproduce chunk {chunk_id}.")
            seen.add(chunk_id)
            chunks.append(chunk)
    if len(chunks) != expected_chunks or {chunk["case_id"] for chunk in chunks} != EXPECTED_IDS:
        raise ValueError("The chunk count or case coverage does not match the chunking report.")
    return cases, chunks


def peak_rss_bytes() -> int:
    if sys.platform != "win32":
        import resource

        value = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return value if sys.platform == "darwin" else value * 1024
    import ctypes
    from ctypes import wintypes

    class MemoryCounters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD)] + [
            (name, ctypes.c_size_t) for name in (
                "peak_working_set", "working_set", "peak_paged_pool", "paged_pool",
                "peak_nonpaged_pool", "nonpaged_pool", "pagefile", "peak_pagefile",
            )
        ]

    counters = MemoryCounters(cb=ctypes.sizeof(MemoryCounters))
    current_process = ctypes.WinDLL("kernel32", use_last_error=True).GetCurrentProcess
    current_process.restype = wintypes.HANDLE
    memory_info = ctypes.WinDLL("psapi", use_last_error=True).GetProcessMemoryInfo
    memory_info.argtypes = (wintypes.HANDLE, ctypes.POINTER(MemoryCounters), wintypes.DWORD)
    memory_info.restype = wintypes.BOOL
    if not memory_info(current_process(), ctypes.byref(counters), counters.cb):
        raise ctypes.WinError(ctypes.get_last_error())
    return counters.peak_working_set


def persistent_client(bundle: Path):
    from chromadb import PersistentClient
    from chromadb.config import Settings

    return PersistentClient(path=str(bundle / "chroma"), settings=Settings(anonymized_telemetry=False))


def metadata(chunk) -> dict:
    return {field: chunk[field] for field in ROUTING_FIELDS if field in chunk.keys() and chunk[field] is not None}


def write_bundle(staging: Path, bundle: Path, model: Path, batch_size: int, threads: int) -> dict:
    started = perf_counter()
    cases, chunks = load_input(staging, input_spec(staging)["chunks_expected"])
    write_catalog(bundle / CATALOG_NAME, cases, chunks)
    client = persistent_client(bundle)
    collection = client.create_collection(
        COLLECTION_NAME, embedding_function=None, configuration={"hnsw": {"space": "cosine", "num_threads": 1}},
    )
    by_passage = {}
    for chunk in chunks:
        by_passage.setdefault(chunk["text"], []).append(chunk)
    # Similar lengths reduce ONNX padding. Equal passages share one inference, with separate citation IDs.
    passages = sorted(by_passage, key=lambda text: by_passage[text][0]["token_count"])
    embedder = load_embedder(model, threads=threads)
    add_size = min(512, client.get_max_batch_size())
    embeddings_started = perf_counter()
    for offset in range(0, len(passages), batch_size):
        batch = passages[offset:offset + batch_size]
        vectors = checked_vectors(embedder, batch)
        rows = []
        for text, vector in zip(batch, vectors, strict=True):
            rows.extend((chunk, vector.tolist()) for chunk in by_passage[text])
        for start in range(0, len(rows), add_size):
            additions = rows[start:start + add_size]
            collection.add(
                ids=[chunk["chunk_id"] for chunk, _ in additions],
                embeddings=[vector for _, vector in additions],
                metadatas=[metadata(chunk) for chunk, _ in additions],
            )
        if offset and offset % (batch_size * 32) == 0:
            print(f"Embedded {min(offset + len(batch), len(passages)):,} of {len(passages):,} distinct passages.", flush=True)
    return {
        "vectors_written": len(chunks), "distinct_passages_embedded": len(passages),
        "reused_passage_embeddings": len(chunks) - len(passages),
        "embedding_and_insert_seconds": round(perf_counter() - embeddings_started, 3),
        "worker_seconds": round(perf_counter() - started, 3), "peak_rss_bytes": peak_rss_bytes(),
    }


def verify_bundle(staging: Path, bundle: Path, model: Path, threads: int) -> dict:
    import numpy as np

    started = perf_counter()
    spec = input_spec(staging)
    cases, chunks = load_input(staging, spec["chunks_expected"])
    collection = persistent_client(bundle).get_collection(COLLECTION_NAME, embedding_function=None)
    if collection.count() != len(chunks) or collection.configuration["hnsw"]["space"] != "cosine":
        raise ValueError("The persisted collection count or distance metric is incorrect.")
    with closing(open_catalog(bundle / CATALOG_NAME)) as db:
        if db.execute("PRAGMA quick_check").fetchone()[0] != "ok" or db.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("The reopened SQLite catalog failed validation.")
        if {row[0] for row in db.execute("SELECT case_id FROM cases")} != EXPECTED_IDS:
            raise ValueError("The reopened catalog is missing verified case IDs.")
        if db.execute("SELECT count(*) FROM chunks").fetchone()[0] != len(chunks):
            raise ValueError("The reopened catalog has an unexpected chunk count.")
        for row in db.execute("SELECT * FROM cases"):
            expected = cases[row["case_id"]]
            if (
                any(row[field] != expected[field] for field in ("source_filename", "court", "date"))
                or json.loads(row["fields_json"]) != {field: expected[field] for field in EVIDENCE_FIELDS}
                or json.loads(row["unavailable_fields_json"]) != {
                    field: reason for field, reason in expected["unavailable_fields"].items()
                    if field in EVIDENCE_FIELDS or field in {"court", "date"}
                }
            ):
                raise ValueError(f"The persisted case metadata does not match case {row['case_id']}.")
        by_id = {chunk["chunk_id"]: chunk for chunk in chunks}
        cursor = db.execute("SELECT * FROM chunks ORDER BY chunk_id")
        while batch := list(islice(cursor, 256)):
            requested = {row["chunk_id"]: by_id[row["chunk_id"]] for row in batch}
            persisted = collection.get(ids=list(requested), include=["embeddings", "metadatas"])
            vectors = np.asarray(persisted["embeddings"], dtype=np.float32)
            if (
                set(persisted["ids"]) != requested.keys() or len(persisted["ids"]) != len(requested)
                or vectors.shape != (len(requested), DIMENSIONS) or not np.isfinite(vectors).all()
            ):
                raise ValueError("The reopened collection has missing, duplicate or invalid vectors.")
            for chunk_id, stored_meta in zip(persisted["ids"], persisted["metadatas"], strict=True):
                if stored_meta != metadata(requested[chunk_id]):
                    raise ValueError(f"Persisted vector metadata disagrees with chunk {chunk_id}.")
            for row in batch:
                chunk = requested[row["chunk_id"]]
                if (
                    any(row[key] != chunk[key] for key in ("case_id", "section", "ordinal", "token_count"))
                    or json.loads(row["source_fields_json"]) != chunk["source_fields"]
                    or json.loads(row["source_spans_json"]) != chunk["source_spans"]
                ):
                    raise ValueError(f"Catalog provenance disagrees with chunk {row['chunk_id']}.")

    embedder = load_embedder(model, threads=threads)
    vector = checked_vectors(embedder, [f"query: {SAMPLE_QUESTION}"])[0]
    sample = collection.query(
        query_embeddings=[vector.tolist()], n_results=3,
        where={"$and": [{"court": "Delhi High Court"}, {"date": "2023-09-06"}]},
        include=["distances", "metadatas"],
    )
    hits = []
    distances = sample["distances"][0]
    if len(distances) != 3 or not np.isfinite(distances).all() or distances != sorted(distances):
        raise ValueError("The persisted similarity search returned invalid scores.")
    for chunk_id, row, distance in zip(sample["ids"][0], sample["metadatas"][0], distances, strict=True):
        if row["case_id"] != "0245" or chunk_id not in by_id:
            raise ValueError("The sample search did not resolve to verified case 0245.")
        hits.append({"chunk_id": chunk_id, "case_id": row["case_id"], "cosine_distance": round(distance, 6)})
    return {
        "cases_verified": len(cases), "vectors_verified": len(chunks), "dimensions": DIMENSIONS,
        "sample_search": {"question": SAMPLE_QUESTION, "filtered": True, "hits": hits},
        "worker_seconds": round(perf_counter() - started, 3), "peak_rss_bytes": peak_rss_bytes(),
    }


def artifact_hashes(bundle: Path) -> dict:
    return {
        path.relative_to(bundle).as_posix(): digest(path)
        for path in sorted(bundle.rglob("*"))
        if path.is_file() and path != bundle / MANIFEST_NAME
    }


def run_worker(mode: str, staging: Path, bundle: Path, model: Path, report: Path, batch: int, threads: int) -> dict:
    subprocess.run([
        sys.executable, "-B", "-m", "bailbrief.build_index", "--worker", mode,
        "--staging-dir", str(staging), "--bundle-dir", str(bundle), "--model-dir", str(model),
        "--worker-report", str(report), "--batch-size", str(batch), "--threads", str(threads),
    ], check=True)
    return json.loads(report.read_text(encoding="utf-8"))


def publish_bundle(candidate: Path, bundle: Path) -> None:
    backup = None
    if bundle.exists():
        if (bundle / MANIFEST_NAME).is_file():
            backup = bundle.with_name(f"{bundle.name}.previous-{uuid4().hex[:8]}")
            bundle.rename(backup)
        else:
            bundle.rmdir()  # Only an empty scaffold can be replaced without a manifest.
    try:
        candidate.rename(bundle)
    except OSError:
        if backup is not None:
            backup.rename(bundle)
        raise


def build_index(staging: Path, bundle: Path, model: Path, *, batch_size: int, threads: int, verify_only: bool = False) -> dict:
    started = perf_counter()
    staging, bundle, model = staging.resolve(), bundle.resolve(), model.resolve()
    if any(path == bundle or path.is_relative_to(bundle) or bundle.is_relative_to(path) for path in (staging, model)):
        raise ValueError("Use a bundle directory separate from the staging and model directories.")
    bundle.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(str(bundle.with_name(f".{bundle.name}.lock")), timeout=600):
        spec = input_spec(staging)
        manifest_path = bundle / MANIFEST_NAME
        if bundle.exists() and any(bundle.iterdir()) and not manifest_path.is_file():
            raise ValueError("The nonempty bundle directory has no BailBrief manifest.")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.is_file() else {}
        verification = manifest.get("verification", {})
        current = (
            manifest.get("spec") == spec
            and verification.get("vectors_verified") == spec["chunks_expected"]
            and verification.get("cases_verified") == spec["cases_expected"]
            and verification.get("dimensions") == DIMENSIONS
            and (bundle / CATALOG_NAME).is_file()
            and (bundle / "chroma" / "chroma.sqlite3").is_file()
            and manifest.get("artifact_sha256") == artifact_hashes(bundle)
        )
        if current and not verify_only:
            return {**manifest, "action": "reused", "run_seconds": round(perf_counter() - started, 3)}
        if verify_only and not current:
            raise ValueError("The bundle manifest or artifact checksums do not match the current inputs.")

        prepare_model(model)
        with tempfile.TemporaryDirectory(prefix="index-", dir=bundle.parent) as directory:
            scratch = Path(directory).resolve()
            if scratch.parent != bundle.parent:
                raise ValueError("The temporary build directory must be next to the bundle.")
            if verify_only:
                # Chroma may update internal SQLite state during a query.
                inspection = scratch / "bundle"
                shutil.copytree(bundle, inspection)
                result = run_worker("verify", staging, inspection, model, scratch / "verify.json", batch_size, threads)
                return {**manifest, "action": "verified", "verification": result,
                        "run_seconds": round(perf_counter() - started, 3)}
            candidate = scratch / "bundle"
            candidate.mkdir()
            write = run_worker("write", staging, candidate, model, scratch / "build.json", batch_size, threads)
            verified = run_worker("verify", staging, candidate, model, scratch / "verify.json", batch_size, threads)
            if input_spec(staging) != spec:
                raise ValueError("A chunking input changed during the build.")
            manifest = {
                "spec": spec, "artifact_sha256": artifact_hashes(candidate),
                "build": write, "verification": verified,
                "run_seconds": round(perf_counter() - started, 3),
                "peak_worker_rss_bytes": max(write["peak_rss_bytes"], verified["peak_rss_bytes"]),
                "platform": sys.platform, "batch_size": batch_size, "onnx_threads": threads,
            }
            (candidate / MANIFEST_NAME).write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
            publish_bundle(candidate, bundle)
        return {**manifest, "action": "built"}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--staging-dir", type=Path, default=Path("artifacts/staging"))
    parser.add_argument("--bundle-dir", type=Path, default=Path("artifacts/bundle"))
    parser.add_argument("--model-dir", type=Path, default=MODEL_DIR)
    parser.add_argument("--batch-size", type=int, default=32)
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--verify", action="store_true", help="Reopen and query an existing verified bundle.")
    parser.add_argument("--worker", choices=("write", "verify"), help=argparse.SUPPRESS)
    parser.add_argument("--worker-report", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.threads < 1 or not 1 <= args.batch_size <= 128:
        parser.error("Threads must be positive and batch size must be between 1 and 128.")
    if args.worker and args.worker_report is None:
        parser.error("Internal workers require a report path.")
    try:
        if args.worker:
            result = (
                write_bundle(args.staging_dir, args.bundle_dir, args.model_dir, args.batch_size, args.threads)
                if args.worker == "write" else
                verify_bundle(args.staging_dir, args.bundle_dir, args.model_dir, args.threads)
            )
            args.worker_report.write_text(json.dumps(result), encoding="utf-8")
            return 0
        report = build_index(
            args.staging_dir, args.bundle_dir, args.model_dir,
            batch_size=args.batch_size, threads=args.threads, verify_only=args.verify,
        )
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        print(f"Index build failed. {error}", file=sys.stderr)
        return 1
    verified = report["verification"]
    print(f"{report['action'].capitalize()} {verified['vectors_verified']:,} vectors in {report['run_seconds']:.2f} s.")
    print(f"Verified {verified['dimensions']} dimensions and {verified['cases_verified']:,} case references.")
    peak = verified["peak_rss_bytes"] if args.verify else report["peak_worker_rss_bytes"]
    if report["action"] != "reused":
        print(f"Peak worker RSS was {peak / (1024 ** 2):.1f} MiB.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
