"""Security, privacy, fallback, rate-limit, cache and language checks. All run offline."""

import json

import pytest

from bailbrief.api import create_app, resolve_static
from bailbrief.languages import Translator, needs_english, pick_language
from bailbrief.ratelimit import RateLimiter, TTLCache
from bailbrief.service import DISCLAIMER, BailBriefService
from bailbrief.upload import UploadStore, anonymize_uploaded_text


UPLOAD_TEXT = (
    "Facts: Accused named Rohan Sharma was arrested in Delhi. "
    "Issues: Whether bail should be granted. "
    "Reasoning: Investigation is complete and trial will take time. "
    "Verdict: Bail was granted with conditions."
)


@pytest.fixture
def app(tmp_path):
    frontend = tmp_path / "frontend"
    (frontend / "assets").mkdir(parents=True)
    (frontend / "index.html").write_text("<h1>BailBrief</h1>", encoding="utf-8")
    (frontend / "assets" / "app.js").write_text("console.log('ok')", encoding="utf-8")
    (frontend / ".env").write_text("GROQ_API_KEY=secret", encoding="utf-8")
    (frontend / "server.py").write_text("SECRET = 1", encoding="utf-8")
    (frontend / "bailbrief_python").mkdir()
    (frontend / "bailbrief_python" / "notes.txt").write_text("private", encoding="utf-8")
    (tmp_path / ".env").write_text("GROQ_API_KEY=secret", encoding="utf-8")
    return create_app({
        "TESTING": True,
        "BUNDLE_DIR": str(tmp_path / "missing_bundle"),
        "FRONTEND_DIR": str(frontend),
        "RATE_LIMIT_PER_MINUTE": 0,
        "RATE_LIMIT_PER_DAY": 0,
    })


# ---------------------------------------------------------------- file serving

@pytest.mark.parametrize("path", [
    "/.env",
    "/../.env",
    "/..%2f.env",
    "/%2e%2e/.env",
    "/assets/../../.env",
    "/server.py",
    "/bailbrief_python/notes.txt",
    "/..%2f..%2fbailbrief%2fapi.py",
    "/static/../api.py",
    "/api.py",
    "/config.py",
])
def test_server_files_and_secrets_are_never_served(app, path):
    with app.test_client() as client:
        response = client.get(path)
    assert response.status_code == 404
    assert b"secret" not in response.data and b"SECRET" not in response.data


def test_public_assets_still_served(app):
    with app.test_client() as client:
        assert client.get("/").status_code == 200
        asset = client.get("/assets/app.js")
        assert asset.status_code == 200 and b"console.log" in asset.data
        assert asset.headers["X-Content-Type-Options"] == "nosniff"


def test_resolve_static_rejects_symlink_escape(tmp_path):
    root = tmp_path / "site"
    root.mkdir()
    (tmp_path / "secret.js").write_text("x", encoding="utf-8")
    try:
        (root / "link.js").symlink_to(tmp_path / "secret.js")
    except OSError:
        pytest.skip("Creating symlinks needs Developer Mode or admin rights on Windows.")
    assert resolve_static(root, "link.js") is None


# ---------------------------------------------------------------- private uploads

def test_uploads_are_private_to_each_visitor(app):
    alice, bob = app.test_client(), app.test_client()
    created = alice.post("/api/upload", json={"text": UPLOAD_TEXT})
    assert created.status_code == 201
    assert created.get_json()["case"]["id"] == "upload-1"

    assert any(case["id"] == "upload-1" for case in alice.get("/api/cases").get_json())
    assert all(not str(case["id"]).startswith("upload") for case in bob.get("/api/cases").get_json())
    assert bob.get("/api/cases/upload-1").status_code == 404
    assert bob.get("/api/cases/Uploaded%20Order%20%231").status_code == 404
    stranger = bob.post("/api/ask", json={"question": "Explain Uploaded Order #1"}).get_json()
    assert stranger["kind"] == "case_not_found"
    mine = alice.post("/api/ask", json={"question": "Explain Uploaded Order #1"}).get_json()
    assert mine["kind"] == "answer" and mine["case"]["id"] == "upload-1"


def test_session_cookie_is_http_only(app):
    with app.test_client() as client:
        response = client.get("/health")
    cookie = response.headers.get("Set-Cookie", "")
    assert "bb_sid=" in cookie and "HttpOnly" in cookie and "SameSite=Lax" in cookie


def test_upload_store_bounds_memory():
    store = UploadStore(max_items=2, max_owners=2)
    for owner in ("a", "b", "c"):
        for _ in range(3):
            store.add(UPLOAD_TEXT, owner=owner)
    assert store.list_all("a") == []  # oldest visitor evicted
    assert [r["id"] for r in store.list_all("c")] == ["upload-2", "upload-3"]


# ---------------------------------------------------------------- anonymization

def test_masks_relatives_counsel_ids_and_addresses():
    text = (
        "Facts: The applicant Ramesh Kumar Yadav S/o Shri Suresh Kumar Yadav, R/o House No. 12, Gandhi Nagar, "
        "Jaipur - 302001 was arrested. Aadhaar No. 4567 8901 2345 and PAN ABCPK1234L were seized. "
        "Mobile 9876543210, landline 0141-2345678. Vehicle RJ14 CA 1234.\n"
        "Mr. Anil Sharma, learned counsel for the applicant, argued for bail. Heard Ms. Priya Verma, learned APP "
        "for the State. The complainant Sunita Devi, wife of Mohan Lal, alleged threats. Advocate Rakesh Gupta "
        "appeared for the complainant. The victim, namely Kavita, was examined as PW-2 Deepak Singh.\n"
        "Hon'ble Mr. Justice A. B. Singh. Order: Bail granted."
    )
    masked = anonymize_uploaded_text(text)
    for secret in ("Ramesh", "Suresh", "Yadav", "Gandhi Nagar", "302001", "4567 8901 2345", "ABCPK1234L",
                   "9876543210", "2345678", "RJ14", "Anil", "Priya", "Verma", "Sunita", "Mohan Lal",
                   "Rakesh", "Gupta", "Kavita", "Deepak"):
        assert secret not in masked, secret
    assert "the accused" in masked
    assert "[counsel]" in masked and "[name withheld]" in masked and "[address withheld]" in masked
    assert "Justice A. B. Singh" in masked  # judges are public office holders
    assert "Bail granted" in masked


def test_original_upload_patterns_still_masked():
    masked = anonymize_uploaded_text(UPLOAD_TEXT + " Contact rohan@example.com or +91 9876543210.")
    assert "Rohan" not in masked and "example.com" not in masked and "9876543210" not in masked


# ---------------------------------------------------------------- fallback and health

def test_keyword_fallback_only_in_demo_mode(app):
    with app.test_client() as client:
        demo = client.post("/api/ask", json={"question": "Explain a medical bail decision"}).get_json()
    assert demo["kind"] == "answer" and demo["case"]["demo"] is True
    assert "notice" in demo and demo["disclaimer"] == DISCLAIMER


def test_keyword_fallback_disabled_with_real_index(tmp_path, monkeypatch):
    service = BailBriefService(bundle_dir=tmp_path)
    monkeypatch.setattr(service, "has_catalog", lambda: True)
    monkeypatch.setattr(service, "get_case", lambda *a, **k: pytest.fail("fixed demo ID was looked up"))
    result = service.ask("Explain a medical bail decision")
    assert result["kind"] == "case_not_found"


def test_health_is_503_when_index_required(tmp_path):
    app = create_app({"TESTING": True, "BUNDLE_DIR": str(tmp_path / "none"), "REQUIRE_INDEX": True})
    with app.test_client() as client:
        response = client.get("/health")
    assert response.status_code == 503
    body = response.get_json()
    assert body["status"] == "unavailable" and body["problems"]


def test_every_answer_has_disclaimer_and_passages_field(app):
    with app.test_client() as client:
        answer = client.post("/api/ask", json={"question": "Explain case 245"}).get_json()
    assert answer["disclaimer"] == DISCLAIMER
    assert "passages" in answer and isinstance(answer["sources"], list) and answer["sources"]
    assert app.test_client().get("/api/disclaimer").get_json()["text"] == DISCLAIMER


# ---------------------------------------------------------------- rate limits and cache

def test_rate_limiter_blocks_after_limit():
    now = [0.0]
    limiter = RateLimiter(per_minute=2, per_day=10, clock=lambda: now[0])
    assert limiter.check("ip")[0] and limiter.check("ip")[0]
    allowed, retry = limiter.check("ip")
    assert not allowed and 0 < retry <= 60
    assert limiter.check("other-ip")[0]
    now[0] = 61
    assert limiter.check("ip")[0]


def test_api_returns_429(tmp_path):
    app = create_app({"TESTING": True, "BUNDLE_DIR": str(tmp_path / "none"),
                      "RATE_LIMIT_PER_MINUTE": 2, "RATE_LIMIT_PER_DAY": 100})
    with app.test_client() as client:
        codes = [client.post("/api/ask", json={"question": "Explain case 245"}).status_code for _ in range(3)]
    assert codes == [200, 200, 429]


def test_ttl_cache_expires_and_evicts():
    now = [0.0]
    cache = TTLCache(max_items=2, ttl_seconds=10, clock=lambda: now[0])
    cache.set("a", 1)
    cache.set("b", 2)
    cache.set("c", 3)
    assert cache.get("a") is None and cache.get("c") == 3
    now[0] = 11
    assert cache.get("c") is None


# ---------------------------------------------------------------- languages

class FakeTranslator(Translator):
    def __init__(self):
        super().__init__(api_key="test")
        self.calls = 0

    def _complete(self, system, user, response_format):
        self.calls += 1
        payload = json.loads(user) if user.startswith("{") else None
        if payload:
            return {"translations": [f"[hi] {text}" for text in payload["strings"]]}
        return {"english": "Explain case 245"}


def test_hindi_answers_translate_text_but_keep_sources_verbatim(app):
    service = app.extensions["bailbrief_service"]
    service.translator = FakeTranslator()
    with app.test_client() as client:
        answer = client.post("/api/ask", json={"question": "Explain case 245", "lang": "hi"}).get_json()
    assert answer["lang"] == "hi"
    assert all(page["text"].startswith("[hi] ") for page in answer["sections"])
    assert all(not source["text"].startswith("[hi]") for source in answer["sources"])
    assert answer["disclaimer"].startswith("[hi] ")
    # A repeat request is served from cache.
    calls = service.translator.calls
    with app.test_client() as client:
        client.post("/api/ask", json={"question": "Explain case 245", "lang": "hi"})
    assert service.translator.calls == calls


def test_hindi_question_is_translated_before_guardrails(app):
    service = app.extensions["bailbrief_service"]
    service.translator = FakeTranslator()
    with app.test_client() as client:
        answer = client.post("/api/ask", json={"question": "केस 245 समझाइए"}).get_json()
    assert answer["kind"] == "answer" and answer["case"]["reference"] == "Case 245"


def test_translation_failure_falls_back_to_english(app):
    service = app.extensions["bailbrief_service"]
    service.translator = Translator(api_key="")
    with app.test_client() as client:
        answer = client.post("/api/ask", json={"question": "Explain case 245", "lang": "ta"}).get_json()
    assert answer["kind"] == "answer" and answer["lang"] == "en" and answer["translationUnavailable"]


def test_language_helpers():
    assert pick_language("hi-IN") == "hi" and pick_language("xx") == "en" and pick_language(None) == "en"
    assert needs_english("जमानत क्यों खारिज हुई?") and not needs_english("Explain case 245")
    with create_app({"TESTING": True}).test_client() as client:
        codes = [item["code"] for item in client.get("/api/languages").get_json()["languages"]]
    assert {"en", "hi", "ta", "bn"} <= set(codes)


# ---------------------------------------------------------------- evaluation harness

def test_evaluation_fixture_covers_required_categories():
    from bailbrief.evaluate import FIXTURES

    items = json.loads(FIXTURES.read_text(encoding="utf-8"))
    assert len(items) >= 24 and len({item["id"] for item in items}) == len(items)
    categories = {item["category"] for item in items}
    assert {"retrieval", "semantic", "citation", "missing_evidence", "unknown_case",
            "legal_advice", "off_topic", "privacy"} <= categories


def test_evaluation_checks_detect_leaks_and_wrong_cases():
    from bailbrief.evaluate import check

    item = {"accepted_status": ["ok"], "case_id": "0245", "bail_outcome": "Rejected", "category": "retrieval"}
    good = {"status": "ok", "bail_outcome": "Rejected", "case_reference": {"case_id": "0245"},
            "sections": {"facts": {"claims": [{"text": "The accused was arrested.",
                                               "citations": [{"case_id": "0245"}]}]}}}
    assert check(item, good, {"0245": {"rohan"}})["passed"]
    leaked = {**good, "sections": {"facts": {"claims": [{"text": "Rohan was arrested.",
                                                         "citations": [{"case_id": "0001"}]}]}}}
    outcome = check(item, leaked, {"0245": {"rohan"}})
    assert not outcome["passed"] and outcome["leaks"] == 1 and len(outcome["reasons"]) == 2


def test_evaluation_endpoint(tmp_path):
    results = tmp_path / "evaluation_results.json"
    results.write_text(json.dumps({"meta": {"model": "m"}, "results": [
        {"passed": True, "leaks": 0}, {"passed": False, "leaks": 0}]}), encoding="utf-8")
    app = create_app({"TESTING": True, "BUNDLE_DIR": str(tmp_path / "none"), "EVALUATION_FILE": str(results)})
    body = app.test_client().get("/api/evaluation").get_json()
    assert body["available"] and body["passed"] == 1 and body["total"] == 2


# ---------------------------------------------------------------- extra judgments

def test_extra_case_ids_and_sources():
    from bailbrief.ingestion import valid_source_filename

    assert valid_source_filename("0245", "case0245.PDF")
    assert not valid_source_filename("0245", "DLHC010001932023_1_2023-12-19.pdf")
    assert valid_source_filename("2001", "DLHC010001932023_1_2023-12-19.pdf")
    assert not valid_source_filename("1201", "DLHC010001932023_1_2023-12-19.pdf")  # stays an absent ID
    assert not valid_source_filename("2001", "../secret.pdf")


def test_extracted_order_becomes_dataset_record():
    from bailbrief.expand_dataset import to_record
    from bailbrief.ingestion import FIELDS

    raw = {"title": "BAIL APPLN./66/2023 of A PERSON Vs STATE", "court": "High Court of Delhi",
           "decision_date": "2023-12-19", "judge": "X", "source_filename": "DLHC010001932023_1_2023-12-19.pdf"}
    data = {"is_bail_decision": True, "bail_type": "Regular", "bail_outcome": "Granted",
            "bail_outcome_label_detailed": "Granted.", "bail_cancellation_case": False, "accused_name": "A Person",
            "accused_gender": "Male", "prior_cases": "Unknown", "crime_type": "Theft", "facts": "F.",
            "legal_issues": ["Whether bail"], "judgment_reason": "R.", "summary": "S.", "ipc_sections": ["379"],
            "special_laws": [], "legal_principles_discussed": [], "parity_argument_used": False}
    record = to_record("2001", raw, data)
    assert set(record) <= set(FIELDS) and record["region"] == "Delhi" and record["case_title"] == "A PERSON Vs STATE"
    assert to_record("2001", raw, {**data, "bail_outcome": "Other"}) is None
    assert to_record("2001", raw, {**data, "is_bail_decision": False}) is None


def test_masks_names_in_court_caption_layout():
    text = (
        "IN THE HIGH COURT OF DELHI AT NEW DELHI\nBAIL APPLN. 66/2023\n1. Ramesh Kumar Singh ..... Applicant No. 1\nSURESH YADAV\n"
        "R/o 45, Laxmi Nagar, Delhi                     ..... Applicant\n"
        "Through: Mr. Anil Sharma, Advocate\nVersus\n"
        "STATE (NCT OF DELHI)                           ..... Respondent\nORDER\n"
        "1. Suresh was arrested on 01.02.2022 and Yadav has been in custody for over a year.\n"
        "2. Ramesh was also arrested. Bail is granted."
    )
    masked = anonymize_uploaded_text(text)
    for secret in ("SURESH", "Suresh", "Yadav", "Ramesh", "Anil", "Laxmi Nagar"):
        assert secret not in masked, secret
    assert "STATE (NCT OF DELHI)" in masked and "Bail is granted" in masked


def test_related_note_lists_other_close_cases():
    from bailbrief.service import related_note
    note = related_note(["0246", "0245", "0310"], "0245")
    assert "closest match (case 0245)" in note and "case 0246, case 0310" in note
    assert related_note([], "0245") is None and related_note(None, "0245") is None
