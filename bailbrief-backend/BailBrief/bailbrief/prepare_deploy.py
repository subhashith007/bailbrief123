"""Make a deploy ship real data: fetch the pinned model and build the verified index.

Render runs this during the build step (see render.yaml). It is safe to re-run:
an existing verified bundle is reused, and each stage skips work that is done.

Order of preference for the judgment index:
1. A verified bundle already present in artifacts/bundle (for example a release
   asset you unpacked, or one committed after an offline build).
2. A fresh build from the dataset in data/. Missing dataset files are downloaded
   from the public Hugging Face dataset (CC BY 4.0) and the JSON is rebuilt from
   the CSV when needed.
"""

import argparse
import json
from pathlib import Path
import subprocess
import sys

from .catalog import CATALOG_NAME
from .dataset_files import ensure_dataset
from .embeddings import MODEL_DIR, prepare_model


def bundle_ready(bundle: Path) -> bool:
    manifest = bundle / "manifest.json"
    if not (manifest.is_file() and (bundle / CATALOG_NAME).is_file()):
        return False
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
    except ValueError:
        return False
    return bool(data.get("artifact_sha256"))


def run(*args: str) -> None:
    print("+ python -m", " ".join(args), flush=True)
    subprocess.run([sys.executable, "-m", *args], check=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument("--bundle-dir", type=Path, default=Path("artifacts/bundle"))
    parser.add_argument("--model-dir", type=Path, default=MODEL_DIR)
    parser.add_argument("--threads", type=int, default=2)
    parser.add_argument("--batch-size", type=int, default=16)
    parser.add_argument("--no-download", action="store_true", help="Fail instead of downloading missing data.")
    args = parser.parse_args()

    print("Preparing the pinned embedding model...", flush=True)
    prepare_model(args.model_dir)

    if bundle_ready(args.bundle_dir):
        print(f"Using the verified bundle in {args.bundle_dir}.", flush=True)
        return 0

    how = ensure_dataset(args.data_dir, allow_download=not args.no_download)
    print(f"Dataset ready ({how}). Building the index; this takes a few minutes.", flush=True)
    run("bailbrief.ingestion", "--data-dir", str(args.data_dir))
    run("bailbrief.chunking", "--data-dir", str(args.data_dir))
    run("bailbrief.build_index", "--bundle-dir", str(args.bundle_dir), "--model-dir", str(args.model_dir),
        "--threads", str(args.threads), "--batch-size", str(args.batch_size))
    if not bundle_ready(args.bundle_dir):
        print("The index build finished without a verified bundle.", file=sys.stderr)
        return 1
    print("Index ready.", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
