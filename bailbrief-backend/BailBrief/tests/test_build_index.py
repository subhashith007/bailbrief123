import json

import pytest

from bailbrief import build_index as index
from bailbrief.embeddings import DIMENSIONS, checked_vectors


def test_reuse_verified_bundle_without_embedding(tmp_path, monkeypatch):
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    (bundle / index.CATALOG_NAME).write_bytes(b"test artifact")
    (bundle / "chroma").mkdir()
    (bundle / "chroma" / "chroma.sqlite3").write_bytes(b"test artifact")
    spec = {"format_version": index.BUNDLE_FORMAT, "chunks_expected": 1, "cases_expected": 1}
    manifest = {
        "spec": spec, "artifact_sha256": index.artifact_hashes(bundle),
        "verification": {"vectors_verified": 1, "cases_verified": 1, "dimensions": DIMENSIONS},
    }
    (bundle / index.MANIFEST_NAME).write_text(json.dumps(manifest), encoding="utf-8")
    monkeypatch.setattr(index, "input_spec", lambda _: spec)
    monkeypatch.setattr(index, "prepare_model", lambda _: pytest.fail("Reused bundle prepared the model"))
    result = index.build_index(tmp_path / "stage", bundle, tmp_path / "model", batch_size=1, threads=1)
    assert result["action"] == "reused"


def test_explicit_verification_preserves_bundle(tmp_path, monkeypatch):
    bundle = tmp_path / "bundle"
    (bundle / "chroma").mkdir(parents=True)
    (bundle / index.CATALOG_NAME).write_bytes(b"test catalog")
    database = bundle / "chroma" / "chroma.sqlite3"
    database.write_bytes(b"test index")
    spec = {"format_version": index.BUNDLE_FORMAT, "chunks_expected": 1, "cases_expected": 1}
    verification = {"vectors_verified": 1, "cases_verified": 1, "dimensions": DIMENSIONS}
    manifest = {"spec": spec, "artifact_sha256": index.artifact_hashes(bundle), "verification": verification}
    (bundle / index.MANIFEST_NAME).write_text(json.dumps(manifest), encoding="utf-8")
    monkeypatch.setattr(index, "input_spec", lambda _: spec)
    monkeypatch.setattr(index, "prepare_model", lambda _: None)

    def verify(mode, staging, inspection, model, report, batch, threads):
        assert mode == "verify" and inspection != bundle
        (inspection / "chroma" / "chroma.sqlite3").write_bytes(b"query-related SQLite write")
        return verification

    monkeypatch.setattr(index, "run_worker", verify)
    result = index.build_index(tmp_path / "stage", bundle, tmp_path / "model", batch_size=1, threads=1, verify_only=True)
    assert result["action"] == "verified"
    assert index.artifact_hashes(bundle) == manifest["artifact_sha256"]


@pytest.mark.parametrize("vector", [[1.0], [float("nan")] * DIMENSIONS, [0.0] * DIMENSIONS])
def test_reject_invalid_vectors(vector):
    class InvalidEmbedder:
        def embed(self, texts, batch_size):
            return [vector]

    with pytest.raises(ValueError):
        checked_vectors(InvalidEmbedder(), ["passage: example"])
