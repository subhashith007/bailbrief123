"""Local CPU embeddings using the pinned BGE model and tokenizer."""

from pathlib import Path
import shutil
import tempfile
from urllib.request import urlopen

from .chunking import MODEL, TOKENIZER_REPO, TOKENIZER_REVISION, TOKENIZER_SHA256
from .ingestion import digest


DIMENSIONS = 384
MODEL_DIR = Path("artifacts/models/bge-small-en-v1.5")
MODEL_FILES = {
    "model_optimized.onnx": "51f1bd0addd6e859e42c2c8021a5e5461385bb676a649f4b269aa445449f2431",
    "config.json": "13582bcf2effc85b7bf3d3f5532e686bc1c9ce86bb009d10f0ec33cbe92299dd",
    "tokenizer.json": TOKENIZER_SHA256,
    "tokenizer_config.json": "0b29c7bfc889e53b36d9dd3e686dd4300f6525110eaa98c76a5dafceb2029f53",
    "special_tokens_map.json": "5d5b662e421ea9fac075174bb0688ee0d9431699900b90662acd44b2a350503a",
}


def prepare_model(directory: Path) -> None:
    """Cache the pinned export and reject files with mismatched checksums."""
    directory.mkdir(parents=True, exist_ok=True)
    for name, expected in MODEL_FILES.items():
        path = directory / name
        if not path.exists():
            url = f"https://huggingface.co/{TOKENIZER_REPO}/resolve/{TOKENIZER_REVISION}/{name}"
            with tempfile.NamedTemporaryFile(dir=directory, delete=False) as stream:
                staged = Path(stream.name)
            try:
                with urlopen(url, timeout=60) as response, staged.open("wb") as stream:
                    shutil.copyfileobj(response, stream)
                if digest(staged) != expected:
                    raise ValueError(f"The downloaded BGE model file {name} failed checksum verification.")
                staged.replace(path)
            finally:
                staged.unlink(missing_ok=True)
        if not path.is_file() or digest(path) != expected:
            raise ValueError(f"The BGE model file {name} does not match its pinned checksum.")


def load_embedder(directory: Path, *, threads: int):
    from fastembed import TextEmbedding

    return TextEmbedding(
        model_name=MODEL,
        specific_model_path=str(directory.resolve()),
        local_files_only=True,
        providers=["CPUExecutionProvider"],
        threads=threads,
    )


def checked_vectors(embedder, texts: list[str]):
    """Embed already formatted text and return a finite float32 matrix."""
    import numpy as np

    vectors = np.asarray(list(embedder.embed(texts, batch_size=len(texts))), dtype=np.float32)
    if vectors.shape != (len(texts), DIMENSIONS) or not np.isfinite(vectors).all():
        raise ValueError("FastEmbed returned an unexpected vector count, dimension or value.")
    if np.any(np.linalg.norm(vectors, axis=1) == 0):
        raise ValueError("An embedding has zero norm and cannot be used for cosine search.")
    return vectors
