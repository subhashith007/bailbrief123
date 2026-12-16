"""Summarise the original IndianBailJudgments-1200 CSV for the Insights page.

Writes only aggregate counts (no names, no case text) to
``bailbrief-v3-frontend/assets/dataset_insights.json`` so the Insights tab can
describe the full original dataset even when the local index is not built.

    python -m bailbrief.dataset_insights [path/to/indian_bail_judgments.csv]
"""

from __future__ import annotations

import ast
import csv
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

from .config import BACKEND_ROOT, WORKSPACE_ROOT

DEFAULT_CSV = BACKEND_ROOT / "data" / "indian_bail_judgments.csv"
OUTPUT = WORKSPACE_ROOT / "bailbrief-v3-frontend" / "assets" / "dataset_insights.json"

IPC_MEANINGS = {
    "120B": "Criminal conspiracy", "34": "Common intention", "420": "Cheating", "506": "Criminal intimidation",
    "471": "Using a forged document", "498A": "Cruelty to a married woman", "468": "Forgery for cheating",
    "467": "Forgery of valuable security", "302": "Murder", "323": "Voluntarily causing hurt",
    "307": "Attempt to murder", "406": "Criminal breach of trust", "376": "Rape", "304B": "Dowry death",
    "149": "Unlawful assembly", "504": "Insult to provoke breach of peace", "201": "Destroying evidence",
    "379": "Theft", "409": "Breach of trust by public servant", "147": "Rioting", "363": "Kidnapping",
    "366": "Kidnapping a woman", "384": "Extortion", "354": "Assault on a woman", "341": "Wrongful restraint",
    "395": "Dacoity", "392": "Robbery", "465": "Forgery", "148": "Rioting with deadly weapon", "306": "Abetment of suicide",
}

FIELD_GROUPS = [
    ("Case details", ["case title", "court", "date", "judge", "region", "source file"]),
    ("The accusation", ["IPC sections", "special laws", "crime type", "accused gender", "prior cases"]),
    ("The decision", ["bail type", "bail outcome", "detailed outcome", "bail cancellation case", "landmark case"]),
    ("The reasoning", ["facts", "legal issues", "judgment reason", "summary", "legal principles discussed",
                       "parity argument used", "bias flag"]),
]


def _list(value: str) -> list[str]:
    value = (value or "").strip()
    if not value.startswith("["):
        return [value] if value else []
    try:
        items = ast.literal_eval(value)
    except (ValueError, SyntaxError):
        return []
    return [str(item).strip() for item in items if str(item).strip()]


def _court(name: str) -> str:
    # "Karnataka High Court, Dharwad Bench" counts under Karnataka High Court.
    return re.sub(r",.*$", "", (name or "").strip()) or "Unknown"


def summarise(rows: list[dict]) -> dict:
    total = len(rows)
    granted = sum(1 for r in rows if r["bail_outcome"] == "Granted")
    years = [int(r["date"][:4]) for r in rows if r.get("date", "")[:4].isdigit()]

    def grant_rate(key, top=12, transform=lambda v: v):
        groups = defaultdict(lambda: [0, 0])
        for r in rows:
            g = groups[transform(r[key]) or "Unknown"]
            g[0] += 1
            g[1] += r["bail_outcome"] == "Granted"
        ranked = sorted(groups.items(), key=lambda kv: -kv[1][0])[:top]
        return [{"label": k, "cases": n, "granted": gr, "grantedPercent": round(100 * gr / n, 1)} for k, (n, gr) in ranked]

    ipc = Counter(s for r in rows for s in _list(r["ipc_sections"]))
    words = sum(len(" ".join([r["facts"], r["judgment_reason"], r["summary"]]).split()) for r in rows)
    by_year = Counter(years)
    return {
        "name": "IndianBailJudgments-1200",
        "credit": "Sneha Deshmukh and Prathmesh Kamble, CC BY 4.0",
        "url": "https://huggingface.co/datasets/SnehaDeshmukh/IndianBailJudgments-1200",
        "totals": {
            "judgments": total, "granted": granted, "rejected": total - granted,
            "grantedPercent": round(100 * granted / total, 1),
            "courts": len({_court(r["court"]) for r in rows}),
            "states": len({r["region"] for r in rows if r["region"]}),
            "fields": len(rows[0]) if rows else 0,
            "firstYear": min(years) if years else None, "lastYear": max(years) if years else None,
            "landmark": sum(r["landmark_case"] == "True" for r in rows),
            "cancellation": sum(r["bail_cancellation_case"] == "True" for r in rows),
            "parity": sum(r["parity_argument_used"] == "True" for r in rows),
            "biasFlag": sum(r["bias_flag"] == "True" for r in rows),
            "words": words,
        },
        "byCrime": grant_rate("crime_type"),
        "byCourt": grant_rate("court", 10, _court),
        "byRegion": grant_rate("region", 10),
        "byBailType": grant_rate("bail_type", 6),
        "byGender": grant_rate("accused_gender", 4),
        "byPriorCases": grant_rate("prior_cases", 3),
        "byYear": [{"year": y, "cases": by_year[y]} for y in sorted(by_year) if y >= 2000],
        "before2000": sum(n for y, n in by_year.items() if y < 2000),
        "topIpc": [{"section": s, "meaning": IPC_MEANINGS.get(s, ""), "cases": n} for s, n in ipc.most_common(10)],
        "fieldGroups": [{"group": g, "fields": f} for g, f in FIELD_GROUPS],
    }


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    source = Path(argv[0]) if argv else DEFAULT_CSV
    with source.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    OUTPUT.write_text(json.dumps(summarise(rows), indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Wrote {OUTPUT} from {len(rows)} judgments.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
