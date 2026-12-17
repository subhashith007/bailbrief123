from io import BytesIO
import json

import pytest

from bailbrief.api import create_app
from bailbrief.catalog import CATALOG_NAME, EVIDENCE_FIELDS, write_catalog
from bailbrief.ingestion import digest


def _minimal_pdf_bytes(text: str) -> bytes:
    """Build a valid single-page PDF containing the given ASCII text."""
    escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = f"BT /F1 12 Tf 72 720 Td ({escaped}) Tj ET".encode("latin-1")
    objects = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>\nendobj\n",
        f"4 0 obj\n<< /Length {len(stream)} >>\nstream\n".encode("latin-1") + stream + b"\nendstream\nendobj\n",
        b"5 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
    ]
    header = b"%PDF-1.4\n"
    offsets = []
    body = bytearray(header)
    for obj in objects:
        offsets.append(len(body))
        body.extend(obj)
    xref_pos = len(body)
    body.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode("latin-1"))
    for offset in offsets:
        body.extend(f"{offset:010d} 00000 n \n".encode("latin-1"))
    body.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("latin-1")
    )
    return bytes(body)


@pytest.fixture
def client(tmp_path):
    app = create_app({"TESTING": True, "BUNDLE_DIR": str(tmp_path / "missing_bundle")})
    with app.test_client() as test_client:
        yield test_client


def test_health_and_frontend_serving(client):
    health = client.get("/health")
    assert health.status_code == 200
    report = health.get_json()
    # Without an index the app must say so instead of claiming everything is fine.
    assert report["status"] == "unavailable"
    assert report["data_source"] == "demo_samples"
    assert report["catalog_ready"] is False

    home = client.get("/")
    assert home.status_code == 200
    assert b"BailBrief" in home.data

    api_js = client.get("/api.js")
    assert api_js.status_code == 200
    assert b"/api/ask" in api_js.data


def test_cases_and_bail_books(client):
    cases_resp = client.get("/api/cases")
    assert cases_resp.status_code == 200
    cases = cases_resp.get_json()
    assert len(cases) >= 5

    one = client.get("/api/cases/245")
    assert one.status_code == 200
    assert one.get_json()["reference"] == "Case 245"

    missing = client.get("/api/cases/99999")
    assert missing.status_code == 404

    books = client.get("/api/bail-books")
    assert books.status_code == 200
    assert len(books.get_json()) == 6


def test_ask_guardrails_and_modes(client):
    advice = client.post("/api/ask", json={"question": "Should I apply for bail in my case?", "mode": "plain"})
    assert advice.status_code == 200
    assert advice.get_json()["kind"] == "legal_advice"

    off_topic = client.post("/api/ask", json={"question": "Write me a poem about rain", "mode": "plain"})
    assert off_topic.status_code == 200
    assert off_topic.get_json()["kind"] == "off_topic"

    plain_ans = client.post("/api/ask", json={"question": "Explain case 245", "mode": "plain"})
    assert plain_ans.status_code == 200
    plain_data = plain_ans.get_json()
    assert plain_data["kind"] == "answer"
    assert len(plain_data["sections"]) == 9

    student_ans = client.post("/api/ask", json={"question": "Explain case 245", "mode": "student"})
    assert student_ans.status_code == 200
    assert student_ans.get_json()["mode"] == "student"


def test_upload_pdf_validation_anonymization_and_isolation(tmp_path):
    # Create an isolated catalog bundle to verify uploaded orders never touch it.
    bundle_dir = tmp_path / "bundle"
    bundle_dir.mkdir()
    case = {
        **dict.fromkeys(EVIDENCE_FIELDS),
        "case_id": "0245",
        "source_filename": "case0245.PDF",
        "court": "High Court of Delhi",
        "date": "2023-09-06",
        "facts": "The accused sought regular bail.",
        "legal_issues": "Whether custody should continue.",
        "judgment_reason": "The court examined the investigation record.",
        "summary": "Bail was rejected.",
        "bail_outcome": "Rejected",
        "bail_outcome_label_detailed": "Bail rejected at this stage.",
        "bail_type": "Regular Bail",
        "ipc_sections": ["Section 420 IPC"],
        "unavailable_fields": {},
    }
    chunks = [{
        "chunk_id": "0245:facts:1",
        "case_id": "0245",
        "section": "facts",
        "ordinal": 1,
        "token_count": 10,
        "source_fields": ["facts"],
        "source_spans": [{"field": "facts", "item_index": None, "start": 0, "end": len(case["facts"])}],
    }]
    catalog_path = bundle_dir / CATALOG_NAME
    write_catalog(catalog_path, {"0245": case}, chunks)
    (bundle_dir / "manifest.json").write_text(
        json.dumps({"artifact_sha256": {CATALOG_NAME: digest(catalog_path)}}),
        encoding="utf-8",
    )
    catalog_digest_before = digest(catalog_path)

    app = create_app({"TESTING": True, "BUNDLE_DIR": str(bundle_dir)})
    with app.test_client() as client:
        # Reject invalid extension
        bad_ext = client.post(
            "/api/upload",
            data={"file": (BytesIO(b"hello world"), "notes.exe")},
            content_type="multipart/form-data",
        )
        assert bad_ext.status_code == 400

        # Reject fake PDF magic bytes
        bad_pdf = client.post(
            "/api/upload",
            data={"file": (BytesIO(b"not a pdf"), "fake.pdf")},
            content_type="multipart/form-data",
        )
        assert bad_pdf.status_code == 400

        # Accept valid PDF, anonymize accused name, and keep separate from SQLite catalog
        pdf_bytes = _minimal_pdf_bytes(
            "Facts: Accused named Rohan Sharma was arrested in Delhi. "
            "Issues: Whether bail should be granted. "
            "Reasoning: Investigation is complete and trial will take time. "
            "Verdict: Bail was granted with conditions."
        )
        ok_pdf = client.post(
            "/api/upload",
            data={"file": (BytesIO(pdf_bytes), "order.pdf"), "mode": "plain"},
            content_type="multipart/form-data",
        )
        assert ok_pdf.status_code == 201
        payload = ok_pdf.get_json()
        assert payload["kind"] == "answer"
        assert payload["case"]["id"] == "upload-1"
        serialized = json.dumps(payload)
        assert "Rohan Sharma" not in serialized
        assert "the accused" in serialized

        # Follow-up question on the uploaded order works via /api/ask
        followup = client.post("/api/ask", json={"question": "Explain Uploaded Order #1", "mode": "student"})
        assert followup.status_code == 200
        assert followup.get_json()["case"]["id"] == "upload-1"

    # Original SQLite dataset remained untouched
    assert digest(catalog_path) == catalog_digest_before


def test_cleaned_dataset_is_used_before_the_index_is_built(tmp_path):
    staging = tmp_path / "artifacts" / "staging"
    staging.mkdir(parents=True)
    rows = [
        {"case_id": f"{n:04d}", "court": "Delhi High Court", "date": "2023-01-0%d" % n, "bail_outcome": "Granted",
         "bail_type": "Regular", "facts": "Facts.", "summary": f"Summary {n}.", "ipc_sections": ["420"]}
        for n in range(1, 8)
    ]
    (staging / "sanitized.jsonl").write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    client = create_app({"TESTING": True, "BUNDLE_DIR": str(tmp_path / "artifacts" / "bundle")}).test_client()
    cases = client.get("/api/cases?limit=1200").get_json()
    assert len(cases) == 7 and not any(c.get("demo") for c in cases)
    assert client.get("/api/cases/3").get_json()["summary"] == "Summary 3."
    assert client.get("/health").get_json()["indexed_cases"] == 7
