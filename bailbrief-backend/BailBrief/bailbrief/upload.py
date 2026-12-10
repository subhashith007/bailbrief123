"""Temporary, session-scoped PDF/text upload validation, anonymization, and sectioning."""

from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from io import BytesIO
import re
from threading import Lock
from time import monotonic
from typing import BinaryIO

from pypdf import PdfReader

from .anonymize import REDACTION, CaseRedactor, role_names
from .guardrails import hidden_characters


MAX_UPLOAD_BYTES = 5 * 1024 * 1024  # 5 MB
MIN_UPLOAD_TEXT_CHARS = 40
MAX_UPLOAD_TEXT_CHARS = 200_000
MAX_STORED_UPLOADS = 5  # per visitor
MAX_UPLOAD_OWNERS = 500
UPLOAD_TTL_SECONDS = 2 * 60 * 60

HEADING_MAP = {
    "summary": "summary",
    "brief": "summary",
    "facts": "facts",
    "background": "facts",
    "legal issues": "issues",
    "issues": "issues",
    "question": "issues",
    "questions": "issues",
    "reasoning": "reasoning",
    "analysis": "reasoning",
    "discussion": "reasoning",
    "order": "verdict",
    "outcome": "verdict",
    "verdict": "verdict",
    "held": "verdict",
    "conclusion": "verdict",
    "applicant's grounds": "applicantGrounds",
    "applicant's grounds for bail": "applicantGrounds",
    "applicant grounds": "applicantGrounds",
    "grounds for bail": "applicantGrounds",
    "prosecution's objections": "prosecutionObjections",
    "prosecution objections": "prosecutionObjections",
    "custody timeline": "custodyTimeline",
}

FIELD_NAME_PATTERNS = (
    re.compile(r"(?:the\s+)?accused\s+(?:person\s+)?(?:named|name[d]?|called|is|:|-)\s*", re.I),
    re.compile(r"(?:name\s+of\s+the\s+accused|accused\s+name)\s*[:\-]\s*", re.I),
    re.compile(r"(?:accused|applicant|petitioner)\s*[:\-]\s*(?:Mr\.?|Mrs\.?|Ms\.?|Miss|Shri|Smt\.?|Dr\.?)?\s*", re.I),
    re.compile(
        r"\b(?i:the\s+)?(?i:applicants?|petitioners?|accused|appellants?)(?:\s+(?i:no)\.?\s*\d+)?"
        r"[ \t]+(?i:namely[ \t]+)?(?:(?:Mr|Mrs|Ms|Miss|Shri|Sri|Smt|Dr)\.?[ \t]+)?(?=[A-Z])"
    ),
)
# Any remaining "Mr./Shri/Smt. Name" is a person we have not classified; withhold it.
# Judges ("Mr. Justice ...") are public office holders and are left as they are.
HONORIFIC_NAME = re.compile(
    r"\b(?:Mr|Mrs|Ms|Miss|Shri|Sri|Smt|Kumari|Sh)\.?[ \t]+(?!Justice\b)"
    r"[A-Z][A-Za-z'.-]+(?:[ \t]+(?:[A-Z][A-Za-z'.-]+|[A-Z]\.?)){0,3}"
)
NAME_AT_START = re.compile(r"^[A-Z][A-Za-z'.-]+(?:[ \t]+[A-Z][A-Za-z'.-]+){0,2}")
ACCUSED_SUFFIX = re.compile(r"(?:,?[ \t]+)(?:the[ \t]+)?accused\b", re.I)
ACCUSED_PREFIX_CANDIDATE = re.compile(r"([A-Z][A-Za-z'.-]+(?:[ \t]+[A-Z][A-Za-z'.-]+){0,2})[ \t]*,?[ \t]*$")
NAMED_SUBJECT = re.compile(
    r"\b([A-Z][A-Za-z'.-]+(?:[ \t]+[A-Z][A-Za-z'.-]+){1,2})\b"
    r"(?=\s+(?:was|is|has\s+been|had\s+been)\s+"
    r"(?:arrested|accused|charged|booked|remanded|detained|released|seeking\s+bail|seeks\s+bail))"
)
EMAIL_PATTERN = re.compile(r"\b[\w.+-]+@[\w.-]+\.[a-z]{2,}\b", re.I)
PHONE_PATTERN = re.compile(r"(?<!\d)(?:\+91[\s-]?)?[6-9]\d{9}(?!\d)")
NON_PERSON_CANDIDATES = {"the", "a", "an", "he", "she", "they", "this", "that", "accused"}

# Other people who appear in bail orders: relatives, counsel, victims and witnesses.
HONORIFIC_PREFIX = r"(?:(?:Mr|Mrs|Ms|Miss|Shri|Sri|Smt|Kumari|Km|Late|Dr|Sh)\.?\s+)*"
PERSON_NAME = r"([A-Z][A-Za-z'.-]+(?:[ \t]+(?:[A-Z][A-Za-z'.-]+|[A-Z]\.?)){0,3})"
RELATIVE_NAME = re.compile(
    r"\b(?:[SDWHC]\s*/\s*[Oo]|son\s+of|daughter\s+of|wife\s+of|husband\s+of|father\s+of|mother\s+of"
    r"|brother\s+of|sister\s+of|widow\s+of|guardian\s+of)\.?[ \t]*[:,-]?[ \t]*" + HONORIFIC_PREFIX + PERSON_NAME,
    re.I,
)
COUNSEL_BEFORE_NAME = re.compile(
    r"\b(?:(?:Senior|Sr\.?|Ld\.?|Learned)\s+)?(?:Advocates?|Adv\.|Counsel|Public\s+Prosecutor|"
    r"Addl\.?\s+Public\s+Prosecutor|Additional\s+Public\s+Prosecutor|APP|PP|AGA|AAG|"
    r"Additional\s+Advocate\s+General|Advocate\s+General|Standing\s+Counsel|Special\s+Public\s+Prosecutor|"
    r"Amicus\s+Curiae)\b[ \t]*[:,-]?[ \t]*(?:for\s+the\s+\w+[ \t]*[:,-]?[ \t]*)?" + HONORIFIC_PREFIX + PERSON_NAME,
)
NAME_BEFORE_COUNSEL = re.compile(
    HONORIFIC_PREFIX + PERSON_NAME + r"\s*,?\s+(?:the\s+)?(?:learned|ld\.?)\s+(?:senior\s+|sr\.?\s+|additional\s+|addl\.?\s+)?"
    r"(?:counsel|advocate|public\s+prosecutor|prosecutor|APP|PP)\b",
    re.I,
)
ADVOCATE_SUFFIX = re.compile(PERSON_NAME + r",?\s+(?:Senior\s+)?Advocates?\b")
OTHER_ROLE_NAME = re.compile(
    r"\b(?:complainant|informant|victim|prosecutrix|deceased|injured|witness|PW[- ]?\d+|DW[- ]?\d+|"
    r"co-accused|surety|guarantor)\b[ \t]*(?:no\.?\s*\d+)?[ \t]*[:,-]?[ \t]*(?:namely|named|viz\.?)?[ \t]*"
    + HONORIFIC_PREFIX + PERSON_NAME,
    re.I,
)
ADDRESS_PATTERN = re.compile(
    r"(\b(?:R\s*/\s*[Oo]|r/at|resident\s+of|residing\s+at|presently\s+residing\s+at|permanent\s+address|"
    r"address(?:\s+of\s+the\s+\w+)?\s*[:-])\.?\s*[:,-]?\s*)"
    r"[^;\n()]{3,160}?(?=(?:[;\n()]|\.\s+(?=[a-z])|\.?\s+(?:who|and\s+(?:was|is)|was|is|has|had)\b|\.?$))",
    re.I,
)
AADHAAR_PATTERN = re.compile(r"(?<![\d/-])[2-9]\d{3}[ -]?\d{4}[ -]?\d{4}(?![\d/-])")
AADHAAR_LABEL = re.compile(r"\b(?:aadha?ar|UID|UIDAI)\s*(?:card\s*)?(?:no\.?|number|#)?\s*[:-]?\s*[\dXx][\dXx \-]{7,16}\d", re.I)
PAN_PATTERN = re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b")
VEHICLE_PATTERN = re.compile(r"\b[A-Z]{2}[ -]?\d{1,2}[ -]?[A-Z]{1,3}[ -]?\d{4}\b")
PIN_PATTERN = re.compile(r"\b(?:PIN|Pin\s*Code|Pincode|Postal\s+Code)\s*[:-]?\s*\d{3}\s?\d{3}\b", re.I)
LANDLINE_PATTERN = re.compile(r"(?<!\d)0\d{2,4}[ -]\d{6,8}(?!\d)")
NAME_STOPWORDS = NON_PERSON_CANDIDATES | {
    "court", "hon'ble", "honble", "justice", "learned", "state", "union", "india", "the state", "police",
    "station", "district", "village", "high", "supreme", "sessions", "public", "prosecutor", "counsel",
    "advocate", "applicant", "petitioner", "respondent", "complainant", "informant", "victim", "deceased",
    "witness", "his", "her", "their", "him", "late", "for", "on", "behalf", "is", "was", "who",
    "heard", "mr", "mrs", "ms", "miss", "shri", "sri", "smt", "sh", "dr", "kumari", "km", "also", "and",
}
OTHER_REDACTION = "[name withheld]"
COUNSEL_REDACTION = "[counsel]"


class UploadValidationError(ValueError):
    """Raised when an uploaded file or text fails validation."""


def extract_text_from_upload(filename: str, stream: BinaryIO) -> str:
    """Validate file type/size and extract text from a .pdf or .txt upload."""
    name = (filename or "").strip()
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if ext not in {"pdf", "txt"}:
        raise UploadValidationError("Choose a .pdf or .txt judgment file.")

    raw = stream.read(MAX_UPLOAD_BYTES + 1)
    if not raw:
        raise UploadValidationError("The uploaded file is empty.")
    if len(raw) > MAX_UPLOAD_BYTES:
        raise UploadValidationError("Uploaded file exceeds the 5 MB limit.")

    if ext == "txt":
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError:
            return raw.decode("latin-1", errors="replace")

    if not raw.lstrip().startswith(b"%PDF-"):
        raise UploadValidationError("The uploaded file is not a valid PDF document.")

    try:
        reader = PdfReader(BytesIO(raw))
    except Exception as exc:
        raise UploadValidationError("The PDF could not be parsed. Try a text-based PDF or .txt file.") from exc

    if getattr(reader, "is_encrypted", False):
        raise UploadValidationError("Encrypted PDFs are not supported. Upload an unlocked text-based PDF.")

    pages: list[str] = []
    for page in reader.pages:
        extracted = page.extract_text() or ""
        if extracted.strip():
            pages.append(extracted)
    text = "\n\n".join(pages).strip()
    if not text:
        raise UploadValidationError("No readable text was found in the PDF. Try a text-based PDF or .txt file.")
    return text


def validate_upload_text(raw_text: str) -> str:
    """Validate raw uploaded judgment text before anonymization."""
    if not isinstance(raw_text, str):
        raise UploadValidationError("Uploaded judgment text must be a string.")
    if hidden_characters(raw_text):
        raise UploadValidationError("Uploaded text contains unsupported control characters.")
    cleaned = raw_text.strip()
    if len(cleaned) < MIN_UPLOAD_TEXT_CHARS:
        raise UploadValidationError("The selected document does not contain enough readable text.")
    if len(cleaned) > MAX_UPLOAD_TEXT_CHARS:
        raise UploadValidationError("The uploaded document exceeds the maximum supported text length.")
    return cleaned


def _clean_person(candidate: str) -> str | None:
    words = candidate.strip(" .,-").split()
    while words and words[-1].casefold().strip(".") in NAME_STOPWORDS:
        words.pop()
    while words and words[0].casefold().strip(".") in NAME_STOPWORDS:
        words.pop(0)
    if not words:
        return None
    name = " ".join(words).strip(" .,-")
    if len(name) < 3 or name.casefold() in NAME_STOPWORDS:
        return None
    return name


CAPTION_ROLE_LINE = re.compile(r"(?:\.{2,}|…|-{2,}|:)\s*(?:the\s+)?(?:applicants?|petitioners?|appellants?|accused)(?:\(s\))?(?:\s+no\.?\s*\d+)?\s*$", re.I)
CAPTION_SKIP = re.compile(r"^\s*(?:r\s*/\s*o|s\s*/\s*o|d\s*/\s*o|w\s*/\s*o|through|address|aged?|in\s+the|bail|crl|criminal|case|fir|no\.|versus|vs\.?)\b", re.I)


def caption_party_names(text: str) -> set[str]:
    """Names in a court caption block, such as "Ramesh Kumar ..... Applicant"."""
    names: set[str] = set()
    lines = text.splitlines()
    for index, line in enumerate(lines):
        if not CAPTION_ROLE_LINE.search(line):
            continue
        for back in range(index, max(-1, index - 4), -1):
            candidate_line = lines[back].strip()
            if back < index and (not candidate_line or CAPTION_ROLE_LINE.search(candidate_line)):
                break
            if CAPTION_SKIP.match(candidate_line):
                continue
            head = CAPTION_ROLE_LINE.split(candidate_line)[0]
            head = re.split(r"\s+(?:[SDW]\s*/\s*[Oo]|son\s+of|daughter\s+of|wife\s+of|aged?)\b|[,(]", head, maxsplit=1)[0]
            head = re.sub(r"^(?:\d+\.\s*)?(?:(?:Mr|Mrs|Ms|Shri|Sri|Smt|Dr)\.?\s+)*", "", head).strip(" .")
            match = re.fullmatch(r"[A-Za-z][A-Za-z'.-]+(?:\s+[A-Za-z][A-Za-z'.-]+){0,4}", head)
            if match and head.casefold() not in NAME_STOPWORDS and not re.search(
                r"\b(?:state|union|government|police|directorate|bureau|agency|investigation|nct)\b", head, re.I
            ):
                names.add(head)
                break
    return names


def detect_other_people(text: str) -> tuple[set[str], set[str]]:
    """Find names of relatives, victims, witnesses (first set) and counsel (second set)."""
    others: set[str] = set()
    counsel: set[str] = set()
    for pattern in (RELATIVE_NAME, OTHER_ROLE_NAME):
        for match in pattern.finditer(text):
            if name := _clean_person(match.group(1)):
                others.add(name)
    for pattern in (COUNSEL_BEFORE_NAME, NAME_BEFORE_COUNSEL, ADVOCATE_SUFFIX):
        for match in pattern.finditer(text):
            if name := _clean_person(match.group(1)):
                counsel.add(name)
    return others, counsel


def anonymize_uploaded_text(raw_text: str) -> str:
    """Redact accused names, roles, and personal contact details from uploaded text."""
    text = raw_text
    detected_names: set[str] = set()

    for pattern in FIELD_NAME_PATTERNS:
        for match in pattern.finditer(text):
            candidate = NAME_AT_START.match(text[match.end():])
            if candidate:
                word = candidate.group(0).strip()
                if word.casefold() not in NON_PERSON_CANDIDATES:
                    detected_names.add(word)

    for match in ACCUSED_SUFFIX.finditer(text):
        candidate = ACCUSED_PREFIX_CANDIDATE.search(text[:match.start()])
        if candidate:
            word = candidate.group(1).strip()
            if word.casefold() not in NON_PERSON_CANDIDATES:
                detected_names.add(word)

    for match in NAMED_SUBJECT.finditer(text):
        detected_names.add(match.group(1).strip())

    for role_parts in role_names(text):
        detected_names.add(" ".join(role_parts))

    for name in caption_party_names(text):
        detected_names.add(name)
        # Single-word parts (first name, surname) also identify the person in the order body.
        for part in name.split():
            if len(part) > 3 and part.casefold() not in NAME_STOPWORDS:
                detected_names.add(part)

    other_names, counsel_names = detect_other_people(text)
    counsel_names -= detected_names

    # Relatives, counsel, victims and witnesses are not "the accused", so they get
    # their own placeholders.
    for person in sorted(other_names - {name for name in detected_names}, key=len, reverse=True):
        text = re.sub(rf"(?<!\w){re.escape(person)}(?!\w)", OTHER_REDACTION, text, flags=re.I)
    for person in sorted(counsel_names, key=len, reverse=True):
        text = re.sub(rf"(?<!\w){re.escape(person)}(?!\w)", COUNSEL_REDACTION, text, flags=re.I)

    # Apply backend CaseRedactor using detected names as annotation hints.
    redactor = CaseRedactor(", ".join(sorted(detected_names)), "", [text], cancellation=False)
    text = redactor.redact(text, include_fragments=False)

    for person in sorted(detected_names, key=len, reverse=True):
        escaped = re.escape(person)
        text = re.sub(rf"\b{escaped}\b", REDACTION, text, flags=re.I)

    text = HONORIFIC_NAME.sub(OTHER_REDACTION, text)
    text = ADDRESS_PATTERN.sub(lambda m: m.group(1) + "[address withheld]", text)
    text = EMAIL_PATTERN.sub("[redacted-email]", text)
    text = AADHAAR_LABEL.sub("[redacted-id]", text)
    text = AADHAAR_PATTERN.sub("[redacted-id]", text)
    text = PAN_PATTERN.sub("[redacted-id]", text)
    text = PHONE_PATTERN.sub("[redacted-phone]", text)
    text = LANDLINE_PATTERN.sub("[redacted-phone]", text)
    text = PIN_PATTERN.sub("[redacted-pin]", text)
    text = VEHICLE_PATTERN.sub("[redacted-vehicle]", text)
    text = re.sub(
        r"((?:the\s+)?accused\s+(?:person\s+)?(?:named|name[d]?|called|is|:|-)\s*)the accused",
        REDACTION,
        text,
        flags=re.I,
    )
    text = re.sub(
        r"((?:name\s+of\s+the\s+accused|accused\s+name)\s*[:\-]\s*)the accused",
        REDACTION,
        text,
        flags=re.I,
    )
    text = re.sub(r"\bthe accused,\s+the accused\b", REDACTION, text, flags=re.I)
    return text.strip()


def split_uploaded_sections(text: str) -> dict[str, str]:
    """Split anonymized uploaded judgment text into structured bail sections."""
    sections: dict[str, list[str]] = {}
    current: str | None = None
    for line in text.splitlines():
        clean = re.sub(r"^#+\s*", "", line.strip()).rstrip(".: ")
        target = HEADING_MAP.get(clean.lower())
        if target:
            current = target
            sections.setdefault(current, [])
            continue
        if current and line.strip():
            sections[current].append(line.strip())

    extracted = {k: "\n".join(v).strip() for k, v in sections.items() if v}
    paragraphs = [part.strip() for part in re.split(r"\n\s*\n", text) if part.strip()]
    collapsed = re.sub(r"\s+", " ", text).strip()
    sentences = re.findall(r"[^.!?]+[.!?]+|[^.!?]+$", collapsed)
    sentences = [s.strip() for s in sentences if s.strip()] or [collapsed]

    def pick(pattern: str, fallback: str | None) -> str:
        compiled = re.compile(pattern, re.I)
        for sentence in sentences:
            if compiled.search(sentence):
                return sentence
        return fallback or sentences[0] or collapsed

    fallback_facts = paragraphs[0] if paragraphs else " ".join(sentences[:2])
    facts = extracted.get("facts") or extracted.get("summary") or fallback_facts
    issues = extracted.get("issues") or pick(
        r"\b(issue|question|whether|consider(?:ation)?)\b",
        sentences[1] if len(sentences) > 1 else sentences[0],
    )
    reasoning = extracted.get("reasoning") or pick(
        r"\b(court|reason(?:ing)?|observed|noted|because|therefore|considered|finding)\b",
        " ".join(sentences[2:4]) if len(sentences) > 2 else sentences[0],
    )
    verdict = extracted.get("verdict") or pick(
        r"\b(grant(?:ed)?|reject(?:ed)?|dismiss(?:ed)?|allow(?:ed)?|order(?:ed)?|released|bail)\b",
        " ".join(sentences[-2:]),
    )
    return {
        "summary": facts,
        "facts": facts,
        "issues": issues,
        "reasoning": reasoning,
        "verdict": verdict,
        "applicantGrounds": extracted.get("applicantGrounds", ""),
        "prosecutionObjections": extracted.get("prosecutionObjections", ""),
        "custodyTimeline": extracted.get("custodyTimeline", ""),
    }


@dataclass
class UploadStore:
    """In-memory temporary store for user-uploaded judgments, isolated from the dataset.

    Uploads are private: every record belongs to one visitor (a random browser
    session ID), and only that visitor can list, open or ask about it. Old
    visitors and old uploads are evicted so memory stays bounded.
    """

    max_items: int = MAX_STORED_UPLOADS
    max_owners: int = MAX_UPLOAD_OWNERS
    ttl_seconds: float = UPLOAD_TTL_SECONDS
    _owners: "OrderedDict[str, dict]" = field(default_factory=OrderedDict)
    _lock: Lock = field(default_factory=Lock)

    def _bucket(self, owner: str, *, create: bool) -> dict | None:
        now = monotonic()
        for key in [key for key, bucket in self._owners.items() if now - bucket["touched"] > self.ttl_seconds]:
            self._owners.pop(key, None)
        bucket = self._owners.get(owner)
        if bucket is None and create:
            bucket = {"counter": 0, "records": {}, "order": [], "touched": now}
            self._owners[owner] = bucket
            while len(self._owners) > self.max_owners:
                self._owners.popitem(last=False)
        if bucket is not None:
            bucket["touched"] = now
            self._owners.move_to_end(owner)
        return bucket

    def add(self, raw_text: str, owner: str = "local") -> dict:
        validated = validate_upload_text(raw_text)
        anonymized = anonymize_uploaded_text(validated)
        sections = split_uploaded_sections(anonymized)

        with self._lock:
            bucket = self._bucket(owner, create=True)
            bucket["counter"] += 1
            num = bucket["counter"]
            record_id = f"upload-{num}"
            reference = f"Uploaded Order #{num}"
            sources = {
                key: (anonymized[:5000] if sections[key].startswith("No separately labeled") else sections[key])
                for key in ("facts", "issues", "reasoning", "verdict")
            }
            sources["summary"] = sources["facts"]
            for key in ("applicantGrounds", "prosecutionObjections", "custodyTimeline"):
                if sections[key]:
                    sources[key] = sections[key]

            record = {
                "id": record_id,
                "reference": reference,
                "court": "User-uploaded judgment",
                "year": datetime.now(timezone.utc).year,
                "outcome": "Outcome in source",
                "bailType": "Uploaded bail judgment",
                "statutorySection": "As stated in uploaded source",
                "summary": sections["facts"][:260],
                "comparisonFacts": sections["facts"],
                "sections": sections,
                "sources": sources,
                "private": True,
            }
            bucket["records"][record_id] = record
            bucket["order"].append(record_id)
            while len(bucket["order"]) > self.max_items:
                evict_id = bucket["order"].pop(0)
                bucket["records"].pop(evict_id, None)
            return dict(record)

    def list_all(self, owner: str = "local") -> list[dict]:
        with self._lock:
            bucket = self._bucket(owner, create=False)
            if bucket is None:
                return []
            return [dict(bucket["records"][key]) for key in bucket["order"] if key in bucket["records"]]

    def get(self, identifier: str, owner: str = "local") -> dict | None:
        key = str(identifier or "").strip()
        if not key:
            return None
        with self._lock:
            bucket = self._bucket(owner, create=False)
            if bucket is None:
                return None
            records = bucket["records"]
            if key in records:
                return dict(records[key])
            lowered = key.lower()
            for record in records.values():
                if record["reference"].lower() == lowered:
                    return dict(record)
            match = re.search(r"uploaded\s+order\s*#?\s*(\d+)", key, re.I)
            if match and f"upload-{match.group(1)}" in records:
                return dict(records[f"upload-{match.group(1)}"])
        return None
