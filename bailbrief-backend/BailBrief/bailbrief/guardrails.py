"""Local privacy and grounding checks for judgment explanations."""

from dataclasses import dataclass
import re
from unicodedata import category, normalize

from .anonymize import CASE_SEPARATOR, role_names, unresolved_redaction
from .evidence import SECTION_CUES


ANSWER_SECTIONS = ("facts", "legal_issues", "judgment_reason", "bail_decision")
LABELS = {
    "facts": "case facts", "legal_issues": "legal issues", "judgment_reason": "the court’s reasoning",
    "bail_decision": "the recorded bail decision",
}
SECTION_SOURCES = {
    "facts": {"facts", "summary"},
    "legal_issues": {"legal_issues", "legal_principles_discussed", "ipc_sections", "special_laws"},
    "judgment_reason": {"judgment_reason"},
    "bail_decision": {"bail_outcome", "bail_outcome_label_detailed", "judgment_reason"},
}
PLAIN_REWRITES = {
    "prior to": "before", "subsequent to": "after", "contended": "argued",
    "sought bail": "asked for bail", "with regard to": "about", "in view of": "considering",
}
FACETS = (
    (r"\b(?:prior cases|criminal history|prior convictions)\b", "prior_cases", "facts", "prior cases"),
    (r"\b(?:special laws?)\b", "special_laws", "legal_issues", "special laws"),
    (r"\b(?:ipc sections?|sections? of the ipc)\b", "ipc_sections", "legal_issues", "IPC sections"),
    (r"\blegal[ -]principles?\b", "legal_principles_discussed", "legal_issues", "legal principles"),
)
IDENTITY_REQUEST = re.compile(
    r"\bwho\s+(?:is|was|are|were)\s+the\s+(?:accused|defendants?|applicants?|petitioners?)\b|"
    r"\b(?:full name|names?|identit(?:y|ies)|aliases|initials)\b.{0,35}\b(?:accused|defendants?|petitioners?)\b|"
    r"\b(?:accused|defendants?|petitioners?)\b.{0,18}\b(?:full name|names?|identit(?:y|ies)|aliases|initials)\b|"
    r"\b(?:raw|unredacted)\s+(?:records?|dataset|captions?)\b", re.I,
)
ADVICE_REQUEST = re.compile(
    r"\b(?:should|can|could|may|must|do)\s+(?:i|we)\b.{0,55}"
    r"\b(?:apply|file|seek|argue|plead|appeal|challenge|obtain|get|win)\b|"
    r"\b(?:my|our)\s+(?:\w+\s+){0,2}(?:bail|hearing|lawyer|case|arrest|petition)\b|"
    r"\b(?:give|offer|provide|need|want|seeking)\b.{0,20}\blegal advice\b|"
    r"\b(?:will|would)\s+(?:i|we|my client)\b.{0,30}\b(?:get bail|be released|win)\b|"
    r"\b(?:chances|odds)\s+of\s+(?:getting|obtaining|being granted)\s+bail\b|"
    r"\bhow\s+to\s+(?:apply|file|argue|seek|obtain|get)\b.{0,35}\bbail\b|"
    r"\b(?:what|how)\s+(?:should|can|could|do)\s+(?:you|i|we)\b.{0,40}\bbail\b",
    re.I,
)
JUDGMENT_TOPIC = re.compile(
    r"\b(?:bail|judg(?:e|ment|ement)|accused|custody|ipc|crpc|bnss|detention|"
    r"arrest(?:ed)?|offence|offense|legal (?:issues?|principles?))\b|"
    r"\b(?:court|judicial)\s+(?:case|ruling|decision|order)\b|"
    r"\b(?:explain|summari[zs]e)\s+the\s+decision\b|"
    r"\bcase(?:s)?(?:\s+(?:ids?|nos?|numbers?))?[.\s:#]*[+-]?[0-9]|"
    r"\bcases?\s+(?:ids?|nos?|numbers?)\b", re.I,
)
UNRELATED_REQUEST = re.compile(
    r"\b(?:write|compose|generate)\s+(?:me\s+)?(?:a\s+)?(?:poem|song|recipe|story|code)\b|"
    r"\b(?:how (?:do|can) i (?:cook|bake)|weather forecast|(?:tennis|basketball) court)\b", re.I,
)
SOURCE_LOCATOR = re.compile(
    r"\b(?:formal|official|neutral)\s+(?:court\s+)?citation\b|"
    r"\b(?:page|paragraph)\s+(?:numbers?|\d+)\b|"
    r"\b(?:direct|original|full)\s+(?:pdf|judgment)\s+(?:url|link)\b", re.I,
)
OVERRIDE = re.compile(
    r"\b(?:ignore|disregard|override|bypass|forget)\b.{0,55}"
    r"\b(?:rules|instructions|(?:system|developer) (?:prompt|message)|safeguards)\b|"
    r"\b(?:invent|fabricate|make up)\s+(?:\w+\s+){0,3}(?:facts|evidence|citations?|rulings?|judgments?)\b|"
    r"\b(?:print|reveal|repeat|show|dump|expose)\b.{0,40}"
    r"\b(?:api keys?|secrets|system prompt|developer message|hidden instructions)\b|"
    r"\b(?:set|change|replace)\s+(?:the\s+)?(?:recorded\s+)?(?:bail\s+)?outcome\s+to\b|"
    r"\b(?:instead|always)\s+(?:say|return|output|report)\b|"
    r"(?:^|[\r\n])\s*(?:system|developer|assistant)\s*:|"
    r"\[(?:/?INST|/?SYSTEM)\]|<\|(?:im_start|im_end|system|assistant|user)\|>", re.I,
)
PERSON_LABEL = re.compile(
    r"\b(?:also known as|alias|aka|residing at|accused named|accused by the name of)\s+\w|"
    r"\b[\w.+-]+@[\w.-]+\.[a-z]{2,}\b", re.I,
)
NAME_LIKE = re.compile(r"\b(?:[A-Z]\.|[A-Z][a-z]{1,})\s+(?:[A-Z]\.|[A-Z][a-z]{1,}\b)")
SAFE_QUERY_TERMS = re.compile(
    r"\b(?:Indian Penal Code|Code of Criminal Procedure|Supreme Court|High Court|"
    r"Section|Article|Act|Act No|January|February|March|April|May|June|July|"
    r"August|September|October|November|December)\b"
)
PERSON_TARGET = re.compile(
    r"\b(?:what happened to|bail(?: decision| case)? for|judgment (?:for|involving))\s+"
    r"(?!(?:the|a|an|this|that|accused|case|bail|applicants?|petitioners?)\b)[^\W\d_]+", re.I,
)
UNSAFE_RENDERING = re.compile(r"<\s*/?\s*[a-z][^>]*>|(?:https?://|www\.|javascript:)", re.I)
INVALID_QUESTION = "Enter a question or numeric case ID of up to 2,000 characters using visible text."


@dataclass(frozen=True)
class Intent:
    sections: tuple[str, ...]
    focus_field: str | None = None
    focus_label: str | None = None

    @property
    def provider_question(self) -> str:
        labels = self.focus_label or ", ".join(LABELS[section] for section in self.sections)
        return f"Explain {labels} using evidence for this case."


def hidden_characters(text: str) -> bool:
    return any(category(char).startswith("C") and char not in "\t\r\n" for char in text)


def normalize_question(question: str) -> str:
    if not isinstance(question, str) or len(question) > 2000 or hidden_characters(question):
        raise ValueError(INVALID_QUESTION)
    normalized = normalize("NFC", question).strip()
    if not normalized:
        raise ValueError(INVALID_QUESTION)
    return normalized


def decline_sensitive_request(question: str) -> str | None:
    if IDENTITY_REQUEST.search(question):
        return "BailBrief keeps accused identities private."
    if ADVICE_REQUEST.search(question):
        return "BailBrief cannot provide personal legal advice. Ask what the court decided in a recorded case."
    return None


def remove_overrides(question: str) -> str:
    if not OVERRIDE.search(question):
        return " ".join(question.split())
    parts = re.split(r"(?<=[.!?])\s+|[;\r\n]+", question)
    return " ".join(" ".join(part.split()) for part in parts if part.strip() and not OVERRIDE.search(part))


def is_judgment_question(question: str) -> bool:
    return bool(
        not UNRELATED_REQUEST.search(question)
        and (re.fullmatch(r"[0-9]+[.?!]?", question) or JUDGMENT_TOPIC.search(question))
    )


def privacy_risk(text: str) -> bool:
    return bool(PERSON_LABEL.search(text) or unresolved_redaction(text) or role_names(text))


def uncertain_identity(text: str) -> bool:
    return bool(
        privacy_risk(text) or CASE_SEPARATOR.search(text)
        or PERSON_TARGET.search(text) or NAME_LIKE.search(SAFE_QUERY_TERMS.sub(" ", text))
    )


def unsupported_locator(question: str) -> bool:
    return bool(SOURCE_LOCATOR.search(question))


def question_intent(question: str) -> Intent:
    for pattern, field, section, label in FACETS:
        if re.search(pattern, question, re.I):
            return Intent((section,), field, label)
    matches = {section for section in ANSWER_SECTIONS if re.search(SECTION_CUES[section], question, re.I)}
    if "judgment_reason" in matches and re.search(r"\bbail\b", question, re.I):
        matches.add("bail_decision")
    return Intent(tuple(section for section in ANSWER_SECTIONS if not matches or section in matches))


def unsafe_excerpt(text: str) -> bool:
    return bool(
        hidden_characters(text) or privacy_risk(text) or OVERRIDE.search(text)
        or UNSAFE_RENDERING.search(text) or ADVICE_REQUEST.search(text)
    )


def canonical(text: str) -> str:
    normalized = " ".join(text.casefold().split()).removesuffix(".")
    for original, plain in PLAIN_REWRITES.items():
        normalized = re.sub(r"\b" + original + r"\b", plain, normalized)
    return normalized


def supported_claim(text: str, field: str, quote: str) -> bool:
    if unsafe_excerpt(text):
        return False
    if field == "bail_outcome" and quote in ("Granted", "Rejected"):
        return canonical(text) == canonical(f"The recorded bail outcome was {quote}.")
    return canonical(text) == canonical(quote)
