import pytest

from bailbrief.catalog import CATALOG_NAME, EVIDENCE_FIELDS, write_catalog
from bailbrief.retrieval import BackendUnavailable, Retriever, case_ids


@pytest.fixture
def bundle(tmp_path):
    cases, chunks = {}, []
    for case_id, decision_date in (("0245", "2023-09-06"), ("0246", "2023-09-07")):
        cases[case_id] = {
            **dict.fromkeys(EVIDENCE_FIELDS), "case_id": case_id,
            "source_filename": f"case{case_id}.PDF", "court": "Delhi High Court", "date": decision_date,
            "bail_outcome": "Rejected", "unavailable_fields": {"prior_cases": "placeholder"},
        }
        chunks.append({
            "chunk_id": f"{case_id}:bail_decision:1", "case_id": case_id,
            "section": "bail_decision", "ordinal": 1, "token_count": 7,
            "source_fields": ["bail_outcome"], "source_spans": [
                {"field": "bail_outcome", "item_index": None, "start": 0, "end": 8},
            ],
        })
    write_catalog(tmp_path / CATALOG_NAME, cases, chunks)
    return tmp_path


@pytest.mark.parametrize(("question", "expected"), [
    ("0245", {"0245"}), ("Explain case no. 245.", {"0245"}),
    ("Compare cases 245 and 246.", {"0245", "0246"}), ("case 2023-09-06", set()),
    ("What did the court say about Section 245?", set()),
])
def test_case_id_context(question, expected):
    assert case_ids(question) == expected


def test_exact_lookup_and_errors_stay_on_catalog(bundle, monkeypatch):
    def unexpected():
        pytest.fail("Exact lookup opened the semantic index.")

    retriever = Retriever(bundle)
    monkeypatch.setattr(retriever, "_open_semantic", unexpected)
    result = retriever.retrieve("Why was bail rejected in case 245?")
    assert result["status"] == "ok" and result["route"] == "exact"
    assert result["case_reference"]["case_id"] == "0245"
    assert result["chunks"][0]["text"] == "Rejected"
    assert result["chunks"][0]["similarity"] is None
    assert result["unavailable_fields"] == {"prior_cases": "placeholder"}
    absent = retriever.retrieve("Explain case 1201.")
    assert absent["status"] == "case_not_found" and absent["message"] == "Case not found"
    assert retriever.retrieve("Explain case 12x.")["status"] == "invalid_input"
    assert retriever.retrieve("Compare cases 245 and 246.")["status"] == "clarification_needed"


def test_broad_court_query_asks_for_details(bundle, monkeypatch):
    retriever = Retriever(bundle)
    monkeypatch.setattr(retriever, "_open_semantic", lambda: pytest.fail("Ambiguous query embedded"))
    assert retriever.retrieve("Explain the Delhi High Court bail decision.")["status"] == "clarification_needed"


@pytest.mark.parametrize(("distances", "expected"), [
    ([0.18], "ok"), ([0.18, 0.24], "ok"), ([0.31], "insufficient_evidence"),
    ([0.18, 0.20], "ok"),
])
def test_semantic_thresholds_and_metadata(bundle, monkeypatch, distances, expected):
    query = "What did the Delhi High Court decide about bail on 6 September 2023?" if len(distances) == 1 else "Explain the decision after repeated delays."

    class Embedder:
        def embed(self, texts, batch_size):
            assert texts == [f"query: {query}"] and batch_size == 1
            return [[1.0] + [0.0] * 383]

    class Collection:
        def query(self, *, where, n_results, **kwargs):
            filters = {"$and": [{"court": "Delhi High Court"}, {"date": "2023-09-06"}]}
            assert where == (filters if len(distances) == 1 else None) and n_results == 20
            ids = [f"{case_id:04}" for case_id in range(245, 245 + len(distances))]
            return {"ids": [[f"{case_id}:bail_decision:1" for case_id in ids]],
                    "metadatas": [[{"case_id": case_id} for case_id in ids]], "distances": [distances]}

    retriever = Retriever(bundle)
    monkeypatch.setattr(retriever, "_open_semantic", lambda: (bundle / CATALOG_NAME, Collection(), Embedder()))
    result = retriever.retrieve(query)
    assert result["status"] == expected
    if expected == "ok":
        assert result["case_reference"]["case_id"] == "0245"
        assert result["chunks"][0]["similarity"] == pytest.approx(0.82)
        assert result["related_case_ids"] == (["0246"] if len(distances) > 1 else [])
    else:
        assert result["chunks"] == []


def test_semantic_failure_does_not_disable_exact_lookup(bundle, monkeypatch):
    retriever = Retriever(bundle)

    def offline():
        raise BackendUnavailable("Test dependency failed")

    monkeypatch.setattr(retriever, "_open_semantic", offline)
    assert retriever.retrieve("Explain whether the accused cooperated.")["status"] == "temporarily_unavailable"
    assert retriever.retrieve("245")["status"] == "ok"


def test_near_tie_with_court_filter_still_asks_which_case(bundle, monkeypatch):
    # A court in the question points at one judgment, so two equally close cases stay ambiguous.
    query = "What did the Delhi High Court decide about repeated delays in the trial?"

    class Embedder:
        def embed(self, texts, batch_size):
            return [[1.0] + [0.0] * 383]

    class Collection:
        def query(self, *, where, n_results, **kwargs):
            ids = ["0245", "0246"]
            return {"ids": [[f"{case_id}:bail_decision:1" for case_id in ids]],
                    "metadatas": [[{"case_id": case_id} for case_id in ids]], "distances": [[0.18, 0.19]]}

    retriever = Retriever(bundle)
    monkeypatch.setattr(retriever, "_open_semantic", lambda: (bundle / CATALOG_NAME, Collection(), Embedder()))
    assert retriever.retrieve(query)["status"] == "clarification_needed"
