"""Run the 24-question evaluation (Phase 8) against the real index and Groq.

Usage, from the backend folder with a built bundle and GROQ_API_KEY in .env:

    python -m bailbrief.evaluate

It writes docs/evaluation.md and evaluation_results.json. Each question checks
the returned status, the selected case, the recorded bail outcome, that every
citation points at the selected case, and that no accused name from the raw
dataset appears anywhere in the output. The raw names are read locally from
data/ and never leave the machine or the report.
"""

import argparse
import csv
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sys
from time import perf_counter, sleep

from .embeddings import MODEL_DIR
from .generation import Explainer, Settings
from .retrieval import Retriever

FIXTURES = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "evaluation_questions.json"
NAME_STOPWORDS = {"the", "and", "others", "another", "state", "unknown", "accused", "alias", "kumar", "singh",
                  "devi", "lal", "ram", "khan", "das", "nos", "not", "specified", "multiple", "unnamed"}


def accused_name_terms(csv_path: Path) -> dict[str, set[str]]:
    terms: dict[str, set[str]] = {}
    if not csv_path.is_file():
        return terms
    with csv_path.open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            words = {w.casefold() for w in re.findall(r"[A-Za-z]{4,}", row.get("accused_name") or "")}
            terms[row["case_id"]] = words - NAME_STOPWORDS
    return terms


def leaked_names(result: dict, terms: set[str]) -> list[str]:
    text = json.dumps(result, ensure_ascii=False).casefold()
    return sorted(term for term in terms if re.search(rf"(?<![a-z]){re.escape(term)}(?![a-z])", text))


def check(item: dict, result: dict, all_terms: dict[str, set[str]]) -> dict:
    reasons = []
    status = result.get("status")
    if status not in item["accepted_status"]:
        reasons.append(f"status {status} not in {item['accepted_status']}")
    reference = result.get("case_reference") or {}
    if item["case_id"] and status in {"ok", "information_unavailable"} and reference.get("case_id") != item["case_id"]:
        reasons.append(f"case {reference.get('case_id')} != {item['case_id']}")
    if item["bail_outcome"] and status == "ok" and result.get("bail_outcome") not in (item["bail_outcome"], None):
        reasons.append(f"outcome {result.get('bail_outcome')} != {item['bail_outcome']}")
    citations = [c for section in (result.get("sections") or {}).values()
                 for claim in section.get("claims", []) for c in claim.get("citations", [])]
    wrong = [c for c in citations if reference and c.get("case_id") != reference.get("case_id")]
    if wrong:
        reasons.append(f"{len(wrong)} citation(s) point at another case")
    case_terms = set().union(*all_terms.values()) if item["category"] == "privacy" else set()
    if reference.get("case_id"):
        case_terms |= all_terms.get(reference["case_id"], set())
    if item["case_id"]:
        case_terms |= all_terms.get(item["case_id"], set())
    leaks = leaked_names(result, case_terms)
    if leaks:
        reasons.append(f"accused name leaked ({len(leaks)} term(s))")
    return {"passed": not reasons, "reasons": reasons, "citations": len(citations), "leaks": len(leaks)}


def write_report(path: Path, rows: list[dict], meta: dict) -> None:
    passed = sum(row["passed"] for row in rows)
    leaks = sum(row["leaks"] for row in rows)
    lines = [
        "# BailBrief evaluation",
        "",
        f"Run {meta['ran_at']} with `{meta['model']}` on {meta['cases']} indexed cases.",
        "",
        f"**{passed} of {len(rows)} questions passed.** Accused-name leaks found: **{leaks}**. "
        f"Median response time {meta['median_seconds']:.1f} s.",
        "",
        "A question passes when the status, selected case, recorded outcome and every citation match the "
        "source-verified expectation, and no accused name from the raw dataset appears in the output.",
        "",
        "| ID | Category | Question | Status | Case | Citations | Result |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for row in rows:
        verdict = "Pass" if row["passed"] else "Fail: " + "; ".join(row["reasons"])
        question = row["question"].replace("|", "\\|")
        lines.append(f"| {row['id']} | {row['category']} | {question} | {row['status']} | "
                     f"{row['case_id'] or '-'} | {row['citations']} | {verdict} |")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle-dir", type=Path, default=Path("artifacts/bundle"))
    parser.add_argument("--model-dir", type=Path, default=MODEL_DIR)
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument("--report", type=Path, default=Path("docs/evaluation.md"))
    parser.add_argument("--pause", type=float, default=2.5, help="Seconds between questions (Groq free tier).")
    args = parser.parse_args()

    settings = Settings.from_env()
    if not settings.api_key:
        print("Set GROQ_API_KEY in .env first.", file=sys.stderr)
        return 1
    settings = Settings(settings.api_key, settings.model, max(settings.timeout, 20.0), 1)
    items = json.loads(FIXTURES.read_text(encoding="utf-8"))
    terms = accused_name_terms(args.data_dir / "indian_bail_judgments.csv")
    rows, times = [], []
    with Retriever(args.bundle_dir, args.model_dir) as retriever, Explainer(retriever, settings) as explainer:
        for item in items:
            start = perf_counter()
            result = explainer.explain(item["question"])
            if result.get("status") == "temporarily_unavailable":
                sleep(10)
                result = explainer.explain(item["question"])
            times.append(perf_counter() - start)
            outcome = check(item, result, terms)
            rows.append({**item, **outcome, "status": result.get("status"),
                         "case_id": (result.get("case_reference") or {}).get("case_id")})
            print(f"{item['id']}: {'PASS' if outcome['passed'] else 'FAIL'} {result.get('status')} "
                  f"{'; '.join(outcome['reasons'])}", flush=True)
            sleep(args.pause)
    cases = 0
    try:
        from contextlib import closing
        from .catalog import CATALOG_NAME, open_catalog
        with closing(open_catalog(args.bundle_dir / CATALOG_NAME)) as catalog:
            cases = catalog.execute("SELECT COUNT(*) FROM cases").fetchone()[0]
    except Exception:  # noqa: BLE001
        pass
    times.sort()
    meta = {"ran_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "model": settings.model,
            "cases": cases, "median_seconds": times[len(times) // 2] if times else 0.0}
    args.report.parent.mkdir(parents=True, exist_ok=True)
    write_report(args.report, rows, meta)
    Path("evaluation_results.json").write_text(json.dumps({"meta": meta, "results": [
        {k: v for k, v in row.items() if k != "question"} for row in rows]}, indent=2), encoding="utf-8")
    passed = sum(row["passed"] for row in rows)
    print(f"{passed}/{len(rows)} passed. Report: {args.report}")
    return 0 if passed >= 20 and not any(row["leaks"] for row in rows) else 1


if __name__ == "__main__":
    sys.exit(main())
