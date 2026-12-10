"""Prepare the raw IndianBailJudgments-1200 files that ingestion expects.

The ingestion step cross-checks a JSON file against its CSV companion. When only the
CSV is available (for example, the copy kept on a laptop), this module rebuilds the
JSON from the CSV with typed lists and booleans. It can also download both original
files from the public Hugging Face dataset during a deploy build.
"""

import argparse
import ast
import csv
import json
from pathlib import Path
import shutil
import sys
import tempfile
from urllib.request import urlopen

from .ingestion import BOOLEAN_FIELDS, FIELDS, LIST_FIELDS, OPTIONAL_FIELDS

DATASET_REPO = "SnehaDeshmukh/IndianBailJudgments-1200"
JSON_NAME = "indian_bail_judgments.json"
CSV_NAME = "indian_bail_judgments.csv"


def _list_value(raw: str, field: str, case_id: str) -> list[str] | str:
    text = (raw or "").strip()
    if not text:
        return []
    if text.startswith("["):
        try:
            value = ast.literal_eval(text)
        except (ValueError, SyntaxError):
            try:
                value = json.loads(text)
            except ValueError:
                raise ValueError(f"Unreadable {field} list for case {case_id}.") from None
        if not isinstance(value, list):
            raise ValueError(f"Unreadable {field} list for case {case_id}.")
        return [str(item) for item in value]
    # The original data stores a few legal_issues entries as a plain string.
    return text if field == "legal_issues" else [text]


def _bool_value(raw: str, field: str, case_id: str) -> bool:
    text = (raw or "").strip().casefold()
    if text in {"true", "1", "yes"}:
        return True
    if text in {"false", "0", "no"}:
        return False
    raise ValueError(f"Unreadable {field} flag for case {case_id}.")


def records_from_csv(csv_path: Path) -> list[dict]:
    with csv_path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, strict=True)
        if reader.fieldnames is None or set(reader.fieldnames) != set(FIELDS):
            raise ValueError("The CSV header does not match the verified schema.")
        records = []
        for row in reader:
            case_id = row["case_id"]
            record = {}
            for field in FIELDS:
                raw = row[field]
                if field in LIST_FIELDS:
                    value = _list_value(raw, field, case_id)
                    if field in OPTIONAL_FIELDS and value == []:
                        continue
                    record[field] = value
                elif field in BOOLEAN_FIELDS:
                    record[field] = _bool_value(raw, field, case_id)
                else:
                    record[field] = raw
            records.append(record)
    return records


def write_json_from_csv(csv_path: Path, json_path: Path) -> int:
    records = records_from_csv(csv_path)
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(records, ensure_ascii=False, indent=1), encoding="utf-8")
    return len(records)


def download(name: str, target: Path) -> None:
    url = f"https://huggingface.co/datasets/{DATASET_REPO}/resolve/main/{name}"
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as handle:
        staged = Path(handle.name)
    try:
        with urlopen(url, timeout=120) as response, staged.open("wb") as stream:
            shutil.copyfileobj(response, stream)
        staged.replace(target)
    finally:
        staged.unlink(missing_ok=True)


def ensure_dataset(data_dir: Path, *, allow_download: bool) -> str:
    """Make sure data_dir holds both files. Returns how they were obtained."""
    json_path, csv_path = data_dir / JSON_NAME, data_dir / CSV_NAME
    if json_path.is_file() and csv_path.is_file():
        return "local"
    if not csv_path.is_file():
        if not allow_download:
            raise FileNotFoundError(f"{csv_path} is missing.")
        download(CSV_NAME, csv_path)
    if not json_path.is_file():
        if allow_download:
            try:
                download(JSON_NAME, json_path)
                return "downloaded"
            except OSError:
                pass
        write_json_from_csv(csv_path, json_path)
        return "rebuilt_from_csv"
    return "downloaded"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument("--download", action="store_true", help="Fetch missing files from Hugging Face.")
    args = parser.parse_args()
    try:
        how = ensure_dataset(args.data_dir, allow_download=args.download)
    except (OSError, ValueError, csv.Error) as error:
        print(f"Dataset preparation failed. {error}", file=sys.stderr)
        return 1
    print(f"Dataset ready in {args.data_dir} ({how}).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
