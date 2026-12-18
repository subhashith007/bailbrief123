"""Backend service adapter connecting BailBrief RAG, SQLite catalog, and upload store to the UI."""

from contextlib import closing
from dataclasses import dataclass, field
import os
import threading
import json
from pathlib import Path
import re

from .catalog import CATALOG_NAME, open_catalog
from .embeddings import MODEL_DIR
from .embeddings import MODEL_FILES
from .generation import Explainer, Settings
from .guardrails import decline_sensitive_request, is_judgment_question, normalize_question
from .languages import DEFAULT_LANGUAGE, LANGUAGE_NAMES, Translator, needs_english, pick_language
from .ratelimit import GroqBudget
from .retrieval import Retriever
from .upload import UploadStore


DISCLAIMER = (
    "BailBrief is an educational tool, not legal advice. It explains recorded bail judgments in simple "
    "language and can make mistakes. Do not rely on it for any real case; consult a qualified lawyer or "
    "your nearest Legal Services Authority (free legal aid, NALSA helpline 15100)."
)
SAMPLE_NOTICE = (
    "Demo mode: the full judgment index is not loaded, so only five synthetic teaching examples are shown."
)


BAIL_BOOKS = [
    {
        "id": "regular",
        "title": "Regular Bail",
        "statutory_provision": "Sections 478, 480 & 483 BNSS",
        "plain_english": "Release from custody while a criminal case is pending. The applicable provision depends on the offence, court and procedural posture.",
        "key_factors": [
            "Nature and seriousness of the accusation",
            "Risk of flight or interference",
            "Investigation stage and need for custody",
            "Whether conditions can address identified risks",
        ],
        "judicial_principles": [
            "Bail discretion calls for an individualized, reasoned assessment.",
            "Pre-trial release does not decide guilt.",
        ],
        "educational_note": "A high-level study note only. Confirm the current provision and its application.",
    },
    {
        "id": "anticipatory",
        "title": "Anticipatory Bail",
        "statutory_provision": "Section 482 BNSS",
        "plain_english": "A direction for pre-arrest bail where a person has reason to believe they may be arrested for a non-bailable offence.",
        "key_factors": [
            "Circumstances supporting apprehension of arrest",
            "Nature of the accusation and alleged role",
            "Need for custodial investigation",
            "Cooperation and risk of interference",
        ],
        "judicial_principles": [
            "The power is discretionary and depends on the circumstances.",
            "Conditions may support cooperation and protect the investigation.",
        ],
        "educational_note": "This is a procedural overview, not an assessment of an individual's eligibility.",
    },
    {
        "id": "default",
        "title": "Default Bail",
        "statutory_provision": "Section 187(3) BNSS",
        "plain_english": "A statutory right may arise if the investigation is not completed within the applicable period and procedural requirements are met.",
        "key_factors": [
            "The offence-specific investigation period",
            "Whether the final report was filed before the right was invoked",
            "Timely application",
            "Readiness to furnish bail",
        ],
        "judicial_principles": [
            "The right depends on statutory timelines and valid invocation.",
            "Applicable deadlines are not universal.",
        ],
        "educational_note": "Check current law and the case-specific timeline; this is not legal advice.",
    },
    {
        "id": "interim",
        "title": "Interim Bail",
        "statutory_provision": "Temporary judicial protection; no separate general BNSS section",
        "plain_english": "Short-term release or protection that may operate while a court considers a pending bail request or another appropriate application.",
        "key_factors": [
            "Urgency and purpose of temporary protection",
            "The record available at that stage",
            "Duration and conditions",
            "Whether relief should continue after a hearing",
        ],
        "judicial_principles": [
            "Interim relief is temporary and does not predetermine a final decision.",
            "A court may tailor its duration and conditions.",
        ],
        "educational_note": "A common procedural description, not a standalone statutory category.",
    },
    {
        "id": "medical",
        "title": "Medical Bail",
        "statutory_provision": "Proviso to Section 480 BNSS, where applicable",
        "plain_english": "Health circumstances may be considered under the applicable bail provision; medical material and the full record require judicial assessment.",
        "key_factors": [
            "Reliable medical records",
            "Availability of treatment in custody",
            "Investigation stage and concrete risks",
            "Whether conditions address relevant concerns",
        ],
        "judicial_principles": [
            "Medical circumstances are assessed with the statutory text and full record.",
            "A health-related claim does not itself guarantee release.",
        ],
        "educational_note": "Confirm the current statutory text and its application.",
    },
    {
        "id": "special-act",
        "title": "Special-Act Bail",
        "statutory_provision": "Section 37 NDPS Act; special statutory conditions may apply",
        "plain_english": "Some special statutes impose additional bail conditions that operate alongside general bail principles.",
        "key_factors": [
            "Whether a special statute applies",
            "Its additional statutory conditions",
            "Material relevant to those conditions",
            "Any statutory exclusions or restrictions",
        ],
        "judicial_principles": [
            "Special statutory restrictions must be applied in addition to general principles.",
            "The exact requirements depend on the statute.",
        ],
        "educational_note": "A high-level study aid; special-act bail rules vary.",
    },
]

SAMPLE_CASES = [
    {
        "id": 245,
        "reference": "Case 245",
        "court": "High Court of Delhi",
        "year": 2023,
        "outcome": "Bail Rejected",
        "bailType": "Regular Bail",
        "statutorySection": "Section 439 CrPC",
        "summary": "Bail was refused at this stage while the court considered the alleged role and ongoing financial-fraud inquiry.",
        "comparisonFacts": "The prosecution alleged coordinated transfers in a wider financial-fraud inquiry. Call-detail material and disputed transactions remained under consideration.",
        "sections": {
            "summary": "In this synthetic teaching example, bail was rejected at the current stage. The explanation is limited to the fixture and does not determine guilt.",
            "facts": "The prosecution in this synthetic fixture alleged that the accused coordinated repeated transfers connected to a wider financial-fraud inquiry. The demo record refers to call-detail material and disputed transactions.",
            "issues": "Whether the alleged role and investigation record justified continued custody at this stage.",
            "reasoning": "The sample reasoning emphasizes the alleged role, connected transactions and need to examine the investigation material. It declines release in the fixture without treating allegations as proof of guilt.",
            "verdict": "Bail was rejected in this synthetic fixture. This is an example of a decision at one stage, not a finding of guilt or an indication of what a court would decide in another case.",
        },
        "sources": {
            "summary": "Synthetic educational source excerpt (not verbatim and not from a real court): The sample fixture records a rejection of regular bail at this stage.",
            "facts": "Synthetic educational source excerpt (not verbatim and not from a real court): The prosecution alleged that the accused coordinated repeated transfers connected to a wider financial-fraud inquiry. The demo record refers to call-detail material and disputed transactions.",
            "issues": "Synthetic educational source excerpt (not verbatim and not from a real court): The question was whether the alleged role and investigation record justified continued custody at this stage.",
            "reasoning": "Synthetic educational source excerpt (not verbatim and not from a real court): The sample reasoning emphasizes the alleged role, connected transactions and need to examine the investigation material. It declines release in the fixture without treating allegations as proof of guilt.",
            "verdict": "Synthetic educational source excerpt (not verbatim and not from a real court): Bail was rejected in the teaching fixture at this stage; the allegations were not treated as proof of guilt.",
        },
    },
    {
        "id": 118,
        "reference": "Case 118",
        "court": "High Court of Bombay",
        "year": 2022,
        "outcome": "Bail Granted",
        "bailType": "Regular Bail",
        "statutorySection": "Section 439 CrPC",
        "summary": "Bail was granted with conditions after considering prolonged custody and slow trial progress.",
        "comparisonFacts": "The accused had spent a substantial period in custody in this synthetic fixture. Witnesses were identified, and trial progress was described as slow.",
        "sections": {
            "summary": "In this synthetic teaching example, bail was granted with conditions. The court's illustrative reasoning considered the time already spent in custody and the expected pace of trial.",
            "facts": "The accused had spent a substantial period in custody in this synthetic fixture. The prosecution witnesses were identified, and trial progress was described as slow.",
            "issues": "Whether prolonged pre-trial detention and expected trial delay support conditional release.",
            "reasoning": "The example weighs custody duration, trial progress and conditions intended to secure attendance. It treats the bail question as distinct from the final merits.",
            "verdict": "Bail was granted in this synthetic fixture, subject to conditions. The example does not decide the underlying allegations.",
        },
        "sources": {
            "summary": "Synthetic educational source excerpt (not verbatim and not from a real court): The example weighs prolonged custody and slow trial progress in granting bail with conditions.",
            "facts": "Synthetic educational source excerpt (not verbatim and not from a real court): The accused had spent a substantial period in custody in this synthetic fixture. The prosecution witnesses were identified, and trial progress was described as slow.",
            "issues": "Synthetic educational source excerpt (not verbatim and not from a real court): The issue was whether prolonged pre-trial detention and expected trial delay supported conditional release.",
            "reasoning": "Synthetic educational source excerpt (not verbatim and not from a real court): The example weighs custody duration, trial progress and conditions intended to secure attendance. It treats the bail question as distinct from the final merits.",
            "verdict": "Synthetic educational source excerpt (not verbatim and not from a real court): Bail was granted in the teaching fixture subject to conditions intended to secure attendance.",
        },
    },
    {
        "id": 167,
        "reference": "Case 167",
        "court": "High Court of Rajasthan",
        "year": 2020,
        "outcome": "Bail Rejected",
        "bailType": "Anticipatory Bail",
        "statutorySection": "Section 438 CrPC",
        "summary": "Anticipatory bail was refused while the accused had not joined an inquiry and custodial questioning remained outstanding.",
        "comparisonFacts": "Investigators said the accused had not joined the inquiry despite repeated notices. Custodial questioning and verification of related records remained outstanding in the synthetic record.",
        "sections": {
            "summary": "This synthetic teaching example concerns anticipatory bail. The request was rejected while the inquiry had not been joined and investigative steps remained.",
            "facts": "This synthetic fixture alleges that the accused had not joined the inquiry despite repeated notices. Investigators said custodial questioning and verification of related records remained outstanding.",
            "issues": "Whether pre-arrest protection was appropriate before the accused participated in the inquiry.",
            "reasoning": "The example places weight on the uncompleted inquiry and the recorded non-appearance. It is an educational illustration only and not a statement of an actual court's decision.",
            "verdict": "Anticipatory bail was rejected in this synthetic fixture at this stage. No conclusion about guilt is expressed.",
        },
        "sources": {
            "summary": "Synthetic educational source excerpt (not verbatim and not from a real court): The fixture describes an anticipatory bail request declined while inquiry steps remained outstanding.",
            "facts": "Synthetic educational source excerpt (not verbatim and not from a real court): The synthetic fixture alleges that the accused had not joined the inquiry despite repeated notices. Investigators said custodial questioning and verification of related records remained outstanding.",
            "issues": "Synthetic educational source excerpt (not verbatim and not from a real court): The question was whether pre-arrest protection was appropriate before the accused participated in the inquiry.",
            "reasoning": "Synthetic educational source excerpt (not verbatim and not from a real court): The example places weight on the uncompleted inquiry and the recorded non-appearance. The fixture makes no finding of guilt.",
            "verdict": "Synthetic educational source excerpt (not verbatim and not from a real court): Anticipatory bail was rejected in the educational fixture while inquiry steps remained outstanding.",
        },
    },
    {
        "id": 312,
        "reference": "Case 312",
        "court": "High Court of Madras",
        "year": 2021,
        "outcome": "Bail Granted",
        "bailType": "Medical Bail",
        "statutorySection": "Section 437 CrPC",
        "summary": "Medical bail was granted conditionally after considering documented treatment needs and the investigation stage.",
        "comparisonFacts": "The synthetic record describes a serious ongoing medical condition supported by treatment records. The investigation had progressed beyond initial evidence collection.",
        "sections": {
            "summary": "This synthetic teaching example concerns medical bail. Bail was granted with conditions after the court considered documented health needs and the investigation stage.",
            "facts": "The synthetic record describes the accused as having a serious ongoing medical condition supported by treatment records. The investigation was stated to have progressed beyond initial evidence collection.",
            "issues": "Whether documented medical needs and the investigation stage support conditional release.",
            "reasoning": "The illustrative analysis considers continuity of care alongside attendance and evidence-preservation safeguards. The conditions are examples, not recommendations for a real person.",
            "verdict": "Medical bail was granted in this synthetic fixture with conditions. This example does not suggest that a medical concern guarantees bail.",
        },
        "sources": {
            "summary": "Synthetic educational source excerpt (not verbatim and not from a real court): The teaching example records conditional medical bail after consideration of treatment needs and investigation progress.",
            "facts": "Synthetic educational source excerpt (not verbatim and not from a real court): The synthetic record describes the accused as having a serious ongoing medical condition supported by treatment records. The investigation was stated to have progressed beyond initial evidence collection.",
            "issues": "Synthetic educational source excerpt (not verbatim and not from a real court): The issue was whether documented medical needs and the investigation stage supported conditional release.",
            "reasoning": "Synthetic educational source excerpt (not verbatim and not from a real court): The illustrative analysis considers continuity of care alongside attendance and evidence-preservation safeguards. The conditions are examples, not recommendations for a real person.",
            "verdict": "Synthetic educational source excerpt (not verbatim and not from a real court): Medical bail was granted in the teaching fixture with conditions after the record's treatment needs were considered.",
        },
    },
    {
        "id": 344,
        "reference": "Case 344",
        "court": "High Court of Gujarat",
        "year": 2024,
        "outcome": "Bail Granted",
        "bailType": "Default Bail",
        "statutorySection": "Section 187(3) BNSS",
        "summary": "Default bail was granted in the synthetic example after the statutory investigation period elapsed and the right was invoked.",
        "comparisonFacts": "The synthetic record states that the applicable investigation period had elapsed before the final report was filed. The accused invoked the statutory right and expressed readiness to furnish bail.",
        "sections": {
            "summary": "This synthetic teaching example concerns default bail, a procedural right tied to the applicable statutory investigation period. The fixture records that the right was invoked in time.",
            "facts": "The synthetic record states that the applicable investigation period had elapsed before the final report was filed. The accused invoked the statutory right and expressed readiness to furnish bail.",
            "issues": "Whether the statutory investigation deadline had elapsed and the right to default bail was properly invoked before the final report.",
            "reasoning": "The example focuses on the procedural timeline and the invocation of the statutory right, rather than a prediction about the merits of the accusation. Actual time limits depend on the applicable law and case details.",
            "verdict": "Default bail was granted in this synthetic fixture after the statutory right was invoked. The applicable deadlines and procedure can vary; this is not legal advice.",
        },
        "sources": {
            "summary": "Synthetic educational source excerpt (not verbatim and not from a real court): The fixture illustrates default bail after an applicable statutory investigation period elapsed and the right was invoked.",
            "facts": "Synthetic educational source excerpt (not verbatim and not from a real court): The synthetic record states that the applicable investigation period had elapsed before the final report was filed. The accused invoked the statutory right and expressed readiness to furnish bail.",
            "issues": "Synthetic educational source excerpt (not verbatim and not from a real court): The question was whether the statutory investigation deadline had elapsed and the right to default bail was properly invoked before the final report.",
            "reasoning": "Synthetic educational source excerpt (not verbatim and not from a real court): The example focuses on the procedural timeline and the invocation of the statutory right, rather than the merits of the accusation. Actual time limits depend on applicable law and case details.",
            "verdict": "Synthetic educational source excerpt (not verbatim and not from a real court): Default bail was granted in the fixture after the statutory right was invoked within the applicable process.",
        },
    },
]

PLAIN_REPLACEMENTS = (
    (re.compile(r"pre-trial detention", re.I), "time in custody before trial"),
    (re.compile(r"custodial interrogation", re.I), "police questioning in custody"),
    (re.compile(r"custodial questioning", re.I), "police questioning in custody"),
    (re.compile(r"prima facie", re.I), "at first glance"),
    (re.compile(r"statutory", re.I), "set by law"),
    (re.compile(r"prosecution", re.I), "state"),
    (re.compile(r"parity", re.I), "similar treatment"),
)


def _to_plain_text(value: str) -> str:
    text = str(value)
    for pattern, replacement in PLAIN_REPLACEMENTS:
        text = pattern.sub(replacement, text)
    return text


def _join_field(value) -> str:
    if isinstance(value, list):
        return "; ".join(str(item) for item in value if item)
    return str(value or "").strip()


def _map_catalog_row(row) -> dict:
    """Convert a SQLite cases row into the frontend Case Library record shape."""
    fields = json.loads(row["fields_json"])
    raw_id = str(row["case_id"])
    numeric_id = int(raw_id) if raw_id.isdigit() else raw_id
    reference = f"Case {int(raw_id)}" if raw_id.isdigit() else raw_id
    year = 2023
    if row["date"] and len(str(row["date"])) >= 4 and str(row["date"])[:4].isdigit():
        year = int(str(row["date"])[:4])

    raw_outcome = str(fields.get("bail_outcome") or "").strip()
    if raw_outcome == "Granted":
        outcome = "Bail Granted"
    elif raw_outcome == "Rejected":
        outcome = "Bail Rejected"
    else:
        outcome = "Outcome in source"

    ipc = _join_field(fields.get("ipc_sections"))
    special = _join_field(fields.get("special_laws"))
    statutory = ", ".join(part for part in (ipc, special) if part) or "As recorded in source"

    facts = _join_field(fields.get("facts")) or "Facts are not separately recorded in this entry."
    issues = _join_field(fields.get("legal_issues")) or "Legal issues are not separately listed in this entry."
    reasoning = _join_field(fields.get("judgment_reason")) or "Court reasoning is not separately recorded in this entry."
    summary = _join_field(fields.get("summary")) or facts[:260]
    verdict = _join_field(fields.get("bail_outcome_label_detailed")) or (
        f"The recorded bail outcome was {raw_outcome.lower()}." if raw_outcome else "Outcome recorded in source."
    )

    sections = {
        "summary": summary,
        "facts": facts,
        "issues": issues,
        "reasoning": reasoning,
        "verdict": verdict,
    }
    return {
        "id": numeric_id,
        "reference": reference,
        "court": row["court"] or "Court not specified",
        "year": year,
        "outcome": outcome,
        "bailType": _join_field(fields.get("bail_type")) or "Regular Bail",
        "statutorySection": statutory,
        "summary": summary[:260],
        "comparisonFacts": facts,
        "sections": sections,
        "sources": dict(sections),
    }


def format_answer(record: dict, mode: str = "plain", rag_sections: dict | None = None) -> dict:
    """Format a case record (and optional RAG section claims) into the 9-page UI response."""
    selected_mode = "student" if mode == "student" else "plain"
    uploaded = str(record["id"]).startswith("upload-")
    citation = f"{record['reference']} · {record['court']} · {record['year']}"

    def rag_text(key: str, fallback: str) -> str:
        if not rag_sections:
            return fallback
        section = rag_sections.get(key) or {}
        claims = section.get("claims") or []
        joined = " ".join(c.get("text", "").strip() for c in claims if c.get("text")).strip()
        return joined or fallback

    facts_text = rag_text("facts", record["sections"]["facts"])
    issues_text = rag_text("legal_issues", record["sections"]["issues"])
    reasoning_text = rag_text("judgment_reason", record["sections"]["reasoning"])
    verdict_text = rag_text("bail_decision", record["sections"]["verdict"])

    sentences = [s.strip() for s in re.findall(r"[^.!?]+[.!?]+|[^.!?]+$", reasoning_text) if s.strip()] or [reasoning_text]
    split_at = max(1, (len(sentences) + 1) // 2)
    reasoning_part_one = " ".join(sentences[:split_at])
    reasoning_part_two = " ".join(sentences[split_at:]) or (
        "The source does not separately set out additional flight-risk, evidence-tampering, or parity findings."
    )

    custody_source_key = "custodyTimeline" if record["sources"].get("custodyTimeline") else "facts"
    applicant_source_key = "applicantGrounds" if record["sources"].get("applicantGrounds") else "issues"
    prosecution_source_key = "prosecutionObjections" if record["sources"].get("prosecutionObjections") else "facts"

    custody = record["sections"].get("custodyTimeline") or "The source does not provide a separate custody timeline."
    grounds = record["sections"].get("applicantGrounds") or (
        "The record does not separately list the applicant's grounds. No additional ground is inferred beyond the stated facts and issue."
    )
    objections = record["sections"].get("prosecutionObjections") or (
        "The record does not separately label the prosecution's objections. Review the linked facts passage for the stated prosecution position."
    )

    source_note = (
        "This is an uploaded document, not a reported case citation."
        if uploaded
        else "This is an indexed educational record, not a substitute for an official law report."
    )
    anticipatory_note = (
        " Any Section 41A CrPC compliance question requires the actual notice record and is not resolved here."
        if record["bailType"] == "Anticipatory Bail"
        else ""
    )
    verdict_plain_note = (
        "The linked passage is verbatim text from the uploaded document."
        if uploaded
        else "The linked passage is grounded in the indexed case record."
    )
    verdict_student_note = (
        "The passage below is quoted from the uploaded text."
        if uploaded
        else "This passage is grounded in the indexed case record."
    )

    page_specs = [
        (
            "Case Citation & Court Bench",
            f"{citation}. This record concerns {record['bailType']}; the listed provision is {record['statutorySection']}.",
            f"Record citation: {citation}. Bail category: {record['bailType']}. Statutory hook recorded in the source: {record['statutorySection']}. {source_note}",
            "summary",
        ),
        (
            "Accused Identity Shield (the accused) & Statutory Provisions",
            f"The person seeking bail is referred to as “the accused.” The record lists {record['statutorySection']}.",
            f"Identity shield: the applicant is anonymized as “the accused.” Applicable provision recorded for this matter: {record['statutorySection']}. No additional statutory test is assumed.",
            "summary",
        ),
        (
            "Factual Background & Custody Timeline",
            f"{_to_plain_text(facts_text)} {_to_plain_text(custody)}",
            f"Factual background: {facts_text} Custody timeline: {custody} Article 21 personal-liberty lens: custody duration is source-specific context, not a separate constitutional ruling in this record.",
            custody_source_key,
        ),
        (
            "Core Legal Issues Framed",
            _to_plain_text(issues_text),
            f"Issue for determination: {issues_text} The issue is framed at the bail stage and is not a final merits determination. No statutory embargo beyond the provision listed in the record is assumed.",
            "issues",
        ),
        (
            "Applicant's Grounds for Bail",
            _to_plain_text(grounds),
            f"Applicant's submissions: {grounds} The record does not supply any unrecorded ground or argument.",
            applicant_source_key,
        ),
        (
            "Prosecution's Objections",
            _to_plain_text(objections),
            f"State's objections: {objections} Only objections stated in the linked record are included.",
            prosecution_source_key,
        ),
        (
            "Judicial Reasoning (Part I: Prima Facie & Offence Gravity)",
            _to_plain_text(reasoning_part_one),
            f"Reasoning in the source: {reasoning_part_one} Study lens: identify any prima facie assessment and offence-gravity discussion that the source actually states; distinguish the ratio decidendi from passing observations.",
            "reasoning",
        ),
        (
            "Judicial Reasoning (Part II: Flight, Tampering & Parity)",
            _to_plain_text(reasoning_part_two),
            f"Further reasoning in the source: {reasoning_part_two} Triple-test lens: flight risk, evidence tampering, and parity are considered only where the linked source addresses them.{anticipatory_note}",
            "reasoning",
        ),
        (
            "Final Bail Decision & Verbatim Citation",
            f"{_to_plain_text(verdict_text)} {verdict_plain_note}",
            f"Decision recorded: {verdict_text} Citation note: {verdict_student_note}",
            "verdict",
        ),
    ]

    pages = [
        {
            "key": "outcome" if idx == 8 else f"page-{idx + 1:02d}",
            "label": label,
            "sourceKey": source_key,
            "text": technical if selected_mode == "student" else plain,
        }
        for idx, (label, plain, technical, source_key) in enumerate(page_specs)
    ]

    passages = []
    seen = set()
    for section in (rag_sections or {}).values():
        for claim in section.get("claims") or []:
            for citation in claim.get("citations") or []:
                quote = citation.get("quote")
                if quote and (citation.get("chunk_id"), quote) not in seen:
                    seen.add((citation.get("chunk_id"), quote))
                    passages.append({
                        "chunkId": citation.get("chunk_id"),
                        "field": (citation.get("source_fields") or [None])[0],
                        "text": quote,
                        "sourceFile": citation.get("source_filename"),
                        "dataset": citation.get("dataset"),
                        "datasetUrl": citation.get("dataset_url"),
                    })

    return {
        "kind": "answer",
        "mode": selected_mode,
        "case": record,
        "sections": pages,
        "sources": [
            {
                "key": page["sourceKey"],
                "label": page["label"],
                "text": record["sources"].get(page["sourceKey"]) or record["sources"]["facts"],
            }
            for page in pages
        ],
        # Exact evidence passages the verified explanation quoted (empty when no model was used).
        "passages": passages,
        "verified": bool(passages),
        "disclaimer": DISCLAIMER,
        "lang": DEFAULT_LANGUAGE,
    }


def _sample_case(identifier: str) -> dict | None:
    value = str(identifier or "").strip()
    for record in SAMPLE_CASES:
        if str(record["id"]) == value or record["reference"].lower() == value.lower():
            return {**record, "demo": True}
    digits = re.search(r"\d+", value)
    if digits:
        num = int(digits.group(0))
        for record in SAMPLE_CASES:
            if record["id"] == num:
                return {**record, "demo": True}
    return None


def related_note(related, case_id) -> str | None:
    """Explain that a general question is answered from the closest case, and list near matches."""
    def shown(item) -> str:
        text = str(item)
        return (text.lstrip("0") or "0") if text.isdigit() else text

    others = [shown(item) for item in (related or []) if shown(item) != shown(case_id)]
    case_id = shown(case_id)
    if not others:
        return None
    listed = ", ".join(f"case {item}" for item in others)
    return (
        f"Several judgments relate to this question. This answer explains the closest match (case {case_id}). "
        f"Similar judgments: {listed}. Ask about one by its case number to see it."
    )


@dataclass
class BailBriefService:
    """Facade coordinating the RAG pipeline, SQLite catalog, and temporary uploads."""

    bundle_dir: Path
    model_dir: Path = MODEL_DIR
    uploads: UploadStore = field(default_factory=UploadStore)
    retriever: Retriever | None = None
    explainer: Explainer | None = None
    translator: Translator = field(default_factory=Translator)
    settings: Settings | None = None
    load_error: str | None = None

    @classmethod
    def from_config(cls, config: dict) -> "BailBriefService":
        bundle_dir = Path(config.get("BUNDLE_DIR", "artifacts/bundle"))
        model_dir = Path(config.get("MODEL_DIR", MODEL_DIR))
        service = cls(bundle_dir=bundle_dir, model_dir=model_dir)
        try:
            settings = Settings.from_env()
        except ValueError:
            settings = Settings()
        service.settings = settings
        budget = GroqBudget.from_env()
        service.translator = Translator(settings.api_key, settings.model, budget=budget)
        if (bundle_dir / "manifest.json").exists() and (bundle_dir / CATALOG_NAME).exists():
            try:
                service.retriever = Retriever(bundle_dir, model_dir)
                service.explainer = Explainer(service.retriever, settings, budget=budget)
                if os.environ.get("BAILBRIEF_WARM_START", "").strip().lower() in {"1", "true", "yes"}:
                    threading.Thread(target=service.warm_up, name="bailbrief-warm-up", daemon=True).start()
            except Exception as error:  # noqa: BLE001 - reported by /health
                service.retriever = None
                service.explainer = None
                service.load_error = type(error).__name__
        return service

    def warm_up(self) -> None:
        """Load the search index and embedding model in the background after start-up,
        so the first visitor's question does not pay for it."""
        retriever = self.retriever
        if retriever is None:
            return
        try:
            with retriever._lock:
                retriever._open_semantic()
        except Exception:  # noqa: BLE001 - the first real question reports the problem
            pass

    def has_catalog(self) -> bool:
        return (self.bundle_dir / CATALOG_NAME).exists()

    def _staging_rows(self) -> dict:
        """Cleaned, anonymized cases from ingestion (artifacts/staging/sanitized.jsonl).

        Used when the search index has not been built yet, so the Case library and
        case-number lookups still show every case instead of the 5 demo examples.
        """
        path = self.bundle_dir.parent / "staging" / "sanitized.jsonl"
        try:
            stamp = path.stat().st_mtime
        except OSError:
            return {}
        cached = getattr(self, "_staging_cache", None)
        if cached and cached[0] == stamp:
            return cached[1]
        rows: dict = {}
        try:
            with path.open(encoding="utf-8") as stream:
                for line in stream:
                    if not line.strip():
                        continue
                    record = json.loads(line)
                    case_id = str(record.get("case_id") or "")
                    if case_id:
                        rows[case_id] = {"case_id": case_id, "court": record.get("court"), "date": record.get("date"),
                                         "fields_json": json.dumps(record, ensure_ascii=False)}
        except (OSError, ValueError):
            return {}
        object.__setattr__(self, "_staging_cache", (stamp, rows))
        return rows

    def has_cases(self) -> bool:
        return self.has_catalog() or bool(self._staging_rows())

    def case_count(self) -> int:
        if not self.has_catalog():
            return len(self._staging_rows())
        try:
            with closing(open_catalog(self.bundle_dir / CATALOG_NAME)) as catalog:
                return int(catalog.execute("SELECT COUNT(*) FROM cases").fetchone()[0])
        except Exception:  # noqa: BLE001
            return 0

    def model_ready(self) -> bool:
        return all((self.model_dir / name).is_file() for name in MODEL_FILES)

    def health(self) -> dict:
        """Report honestly what is loaded. status is ok, degraded or unavailable."""
        cases = self.case_count()
        groq_ready = bool(self.settings and self.settings.api_key)
        checks = {
            "catalog_ready": cases > 0,
            "indexed_cases": cases,
            "semantic_search_ready": self.retriever is not None and self.model_ready(),
            "groq_configured": groq_ready,
            "rag_ready": self.explainer is not None and groq_ready,
            "translation_ready": self.translator.ready,
        }
        problems = []
        if not checks["catalog_ready"]:
            problems.append("The judgment index is not loaded; only 5 synthetic demo cases are available.")
        if checks["catalog_ready"] and not checks["semantic_search_ready"]:
            problems.append("Semantic search model files are missing; only case-number lookups work.")
        if not groq_ready:
            problems.append("GROQ_API_KEY is not set; answers use stored case text without AI explanations.")
        if self.load_error:
            problems.append(f"The index failed to load ({self.load_error}).")
        if not checks["catalog_ready"]:
            status = "unavailable"
        elif problems:
            status = "degraded"
        else:
            status = "ok"
        return {"status": status, "data_source": "index" if cases else "demo_samples", **checks,
                "groq_model": self.settings.model if self.settings else None,
                "request_timeout_seconds": self.settings.timeout if self.settings else None,
                "last_ai_error": getattr(self.explainer, "last_error", None),
                "last_ai_timing_ms": getattr(self.explainer, "last_timing", None),
                "problems": problems}

    def list_cases(self, limit: int = 100, owner: str = "local") -> list[dict]:
        records: list[dict] = []
        if self.has_catalog():
            with closing(open_catalog(self.bundle_dir / CATALOG_NAME)) as catalog:
                rows = catalog.execute(
                    "SELECT case_id, court, date, fields_json FROM cases ORDER BY case_id LIMIT ?",
                    (limit,),
                ).fetchall()
            records.extend(_map_catalog_row(row) for row in rows)
        elif staged := self._staging_rows():
            records.extend(_map_catalog_row(row) for row in sorted(staged.values(), key=lambda r: r["case_id"])[:limit])
        else:
            records.extend({**case, "demo": True} for case in SAMPLE_CASES)
        records.extend(self.uploads.list_all(owner))
        return records

    def get_case(self, identifier: str, owner: str = "local") -> dict | None:
        uploaded = self.uploads.get(identifier, owner)
        if uploaded is not None:
            return uploaded

        value = str(identifier or "").strip()
        if not value or value.lower().startswith("upload"):
            return None

        if self.has_catalog():
            digits = re.search(r"\d+", value)
            if digits:
                padded = digits.group(0).zfill(4)
                with closing(open_catalog(self.bundle_dir / CATALOG_NAME)) as catalog:
                    row = catalog.execute(
                        "SELECT case_id, court, date, fields_json FROM cases WHERE case_id = ?",
                        (padded,),
                    ).fetchone()
                if row is not None:
                    return _map_catalog_row(row)
            return None

        if staged := self._staging_rows():
            digits = re.search(r"\d+", value)
            row = staged.get(digits.group(0).zfill(4)) if digits else None
            return _map_catalog_row(row) if row is not None else None

        return _sample_case(value)

    def get_bail_books(self) -> list[dict]:
        return [dict(book) for book in BAIL_BOOKS]

    # ----- language support -------------------------------------------------

    def localize(self, response: dict, lang: str) -> dict:
        """Translate the user-facing text of a response. Source passages stay in English."""
        lang = pick_language(lang)
        if lang == DEFAULT_LANGUAGE:
            return response
        result = dict(response)
        result["lang"] = DEFAULT_LANGUAGE
        result["requestedLang"] = lang
        texts: list[str] = []
        slots: list[tuple] = []
        for key in ("title", "message"):
            if isinstance(result.get(key), str) and result[key]:
                slots.append(("top", key))
                texts.append(result[key])
        for index, page in enumerate(result.get("sections") or []):
            slots.append(("label", index))
            texts.append(page["label"])
            slots.append(("text", index))
            texts.append(page["text"])
        slots.append(("top", "disclaimer"))
        texts.append(result.get("disclaimer") or DISCLAIMER)
        translated = self.translator.translate_texts(texts, lang)
        if translated is None:
            result["translationUnavailable"] = True
            result["translationNote"] = (
                f"{LANGUAGE_NAMES[lang]} translation is unavailable right now, so this answer is in English. "
                "Add a GROQ_API_KEY to the .env file to turn translation on."
            )
            return result
        sections = [dict(page) for page in result.get("sections") or []]
        for (kind, key), text in zip(slots, translated):
            if kind == "top":
                result[key] = text
            elif kind == "label":
                sections[key]["label"] = text
            else:
                sections[key]["text"] = text
        if sections:
            result["sections"] = sections
        result["lang"] = lang
        result["translationNote"] = (
            "Machine-translated from the verified English explanation. Source passages are shown in the "
            "original English."
        )
        return result

    # ----- question answering ------------------------------------------------

    def ask(self, question: str, mode: str = "plain", owner: str = "local", lang: str = DEFAULT_LANGUAGE) -> dict:
        raw = str(question or "").strip()
        response = self._ask(raw, mode, owner, lang)
        response.setdefault("disclaimer", DISCLAIMER)
        if not self.has_cases():
            response.setdefault("notice", SAMPLE_NOTICE)
        return self.localize(response, lang)

    def _ask(self, raw: str, mode: str, owner: str, lang: str) -> dict:
        selected_mode = "student" if mode == "student" else "plain"
        if not raw:
            return {"kind": "empty", "message": "Add a question to get started."}

        if needs_english(raw):
            english = self.translator.to_english(raw[:1000])
            if not english:
                return {
                    "kind": "off_topic",
                    "title": "Please ask in English for now",
                    "message": "Questions in Indian languages need the translation service, which is unavailable right now.",
                }
            raw = english

        # 1. Check this visitor's temporary uploaded orders first (kept separate from the dataset).
        upload_ref = re.search(r"\buploaded\s+order\s*#?\s*(\d+)\b|\bupload-(\d+)\b", raw, re.I)
        if upload_ref:
            upload_num = upload_ref.group(1) or upload_ref.group(2)
            uploaded_record = self.uploads.get(f"upload-{upload_num}", owner)
            if uploaded_record is not None:
                return format_answer(uploaded_record, selected_mode)
            return {
                "kind": "case_not_found",
                "title": "Case not found",
                "message": "That uploaded order is not in your current session. Uploads are private and expire after two hours.",
            }

        # 2. Input & safety guardrails.
        try:
            normalized = normalize_question(raw)
        except ValueError as exc:
            return {"kind": "off_topic", "title": "Invalid question", "message": str(exc)}

        demo = not self.has_cases()
        if advice_msg := decline_sensitive_request(normalized):
            return {
                "kind": "legal_advice",
                "title": "We can’t advise on a personal case",
                "message": advice_msg,
                "suggestedCase": 118 if demo else None,
            }

        if not is_judgment_question(normalized):
            return {
                "kind": "off_topic",
                "title": "Let’s keep this focused",
                "message": "BailBrief only explains bail judgments and related legal terms. Try asking about a case number or a term in the glossary.",
            }

        # 3. Full RAG pipeline when bundle + explainer are ready.
        if self.explainer is not None:
            rag_result = self.explainer.explain(normalized)
            status = rag_result.get("status")
            if status == "ok" and rag_result.get("case_reference"):
                case_id = rag_result["case_reference"]["case_id"]
                record = self.get_case(case_id, owner)
                if record is not None:
                    answer = format_answer(record, selected_mode, rag_sections=rag_result.get("sections"))
                    if note := related_note(rag_result.get("related_case_ids"), case_id):
                        answer["notice"] = note
                    return answer
            if status in {"case_not_found", "insufficient_evidence"}:
                return {
                    "kind": "case_not_found",
                    "title": "Case not found",
                    "message": rag_result.get("message") or "That reference is not in the indexed dataset.",
                }
            if status == "declined":
                return {
                    "kind": "legal_advice",
                    "title": "We can’t advise on a personal case",
                    "message": rag_result.get("message") or "BailBrief cannot provide personal legal advice.",
                    "suggestedCase": None,
                }
            if status in {"clarification_needed", "information_unavailable", "invalid_input"}:
                return {
                    "kind": "off_topic",
                    "title": "More detail needed",
                    "message": rag_result.get("message") or "Please clarify your question.",
                }
            # Groq is missing or temporarily unavailable: use retrieval alone, which still
            # picks the case from the real index and shows its stored text.
            if self.retriever is not None:
                try:
                    retrieved = self.retriever.retrieve(normalized)
                except Exception:  # noqa: BLE001
                    retrieved = {}
                if retrieved.get("status") == "ok" and retrieved.get("case_reference"):
                    record = self.get_case(retrieved["case_reference"]["case_id"], owner)
                    if record is not None:
                        answer = format_answer(record, selected_mode)
                        answer["notice"] = "AI explanation is unavailable right now, so this shows the stored case summary."
                        if note := related_note(retrieved.get("related_case_ids"), record.get("id")):
                            answer["notice"] += " " + note
                        return answer

        # 4. An explicit case number can always be looked up directly.
        explicit = re.search(r"\bcase\s*#?\s*(\d+)\b", normalized, re.I)
        if explicit:
            record = self.get_case(explicit.group(1), owner)
            if record is not None:
                return format_answer(record, selected_mode)
            return {
                "kind": "case_not_found",
                "title": "Case not found",
                "message": "That reference is not in the index. BailBrief will not invent a judgment or its reasoning.",
            }

        # 5. Topic shortcuts exist only for the five synthetic demo cases. With the real
        # index loaded, these fixed numbers would point at unrelated real judgments.
        if demo:
            topic = None
            if re.search(r"\b(default|statutory)\b", normalized, re.I):
                topic = "344"
            elif re.search(r"\b(medical|health|treatment)\b", normalized, re.I):
                topic = "312"
            elif re.search(r"\b(anticipatory|pre[- ]arrest)\b", normalized, re.I):
                topic = "167"
            elif re.search(r"\b(prolonged custody|slow trial|trial delay)\b", normalized, re.I):
                topic = "118"
            record = _sample_case(topic) if topic else None
            if record is not None:
                return format_answer(record, selected_mode)

        return {
            "kind": "case_not_found",
            "title": "Case not found",
            "message": "Name a case number, or choose a record from the Case Library so the explanation can stay grounded.",
        }
