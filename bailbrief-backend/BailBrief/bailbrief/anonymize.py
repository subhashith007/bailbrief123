"""Redact accused names before evidence leaves the offline cleaning stage."""

import re
from collections.abc import Iterable


REDACTION = "the accused"
WORD = re.compile(r"[^\W\d_]+")
CASE_SEPARATOR = re.compile(r"\s+v(?:s)?\.?\s+|\s+versus\s+", re.IGNORECASE)
AUTHORITY = re.compile(
    r"^(?:the\s+)?(?:state|union|govt|government|central|national|directorate|"
    r"director|superintendent|commissioner|police|cbi|nia|ncb|ed)\b",
    re.IGNORECASE,
)
NAME_SEPARATOR = re.compile(r"\s*(?:@|\balias\b|\baka\b|\band\b|[,;&])\s*", re.IGNORECASE)
NAME_DETAIL = re.compile(
    r"\s+(?:[sdw]\s*/\s*o\b|son of\b|daughter of\b|wife of\b|through\b|"
    r"represented by\b|aged?\b|et al\b|no\.?\s*\d+|a\s*-\s*\d+|\d+\b)|\s*\(",
    re.IGNORECASE,
)
HONORIFIC = re.compile(r"^(?:(?:mr|mrs|ms|smt|shri|sri|dr)\.?\s+)+", re.IGNORECASE)
NON_NAMES = set(
    "accused appellant appellants applicant applicants petitioner petitioners respondent "
    "respondents unspecified unknown unnamed juvenile minor child adult others other ors "
    "anr another specified not name withheld multiple several persons person number nos no "
    "all et al x xx xxx age aged state court judge police officer lawyer complainant witness "
    "prosecution prosecutor government india union through bail case section may will "
    "granted rejected challenged applied arrested denied charges special public district "
    "high supreme learned counsel regular anticipatory act criminal legal documentary "
    "alleged allegedly investigation offence warrants "
    "of the a an in on at for out order thereafter after before during this that and both "
    "was were is has had have who whose s d w o vs v aka alias".split()
)
ROLE_WORD = r"(?:[A-Z][a-z]+(?:[-'’][A-Z]?[a-z]+)?|[A-Z]{2,}|[A-Z]\.)"
ROLE_NAME = rf"(?P<name>{ROLE_WORD}(?:\s+{ROLE_WORD}){{0,4}})"
ROLE_BEFORE_NAME = re.compile(
    rf"\b(?i:(?:the\s+)?(?:co[- ]accused|accused))"
    rf"(?:\s+(?i:no)\.?\s*\d+)?\s*(?:,\s*|\s+){ROLE_NAME}"
    r"(?=\s*(?:[,;.]|\b(?i:was|were|is|had|has|allegedly|sought|and)\b))"
)
NAME_BEFORE_ROLE = re.compile(
    rf"\b{ROLE_NAME}\s+(?i:(?:was|were|is|had been)\s+"
    r"(?:arrested|accused|charged|booked|convicted)\b)"
)
PROPER_WORD = re.compile(r"\b[A-Z][a-z]{2,}\b|\b[A-Z]{3,}\b")
ALIAS_JOIN = r"\s*(?:@|(?i:\balias\b|\baka\b))\s*|\s+"
REDACTION_NEIGHBOR = re.compile(
    rf"\b(?P<left>{ROLE_WORD})(?:{ALIAS_JOIN})(?i:the accused)\b|"
    rf"\b(?i:the accused)(?:{ALIAS_JOIN})(?P<right>{ROLE_WORD})"
)
SAFE_UNLABELED_WORDS = NON_NAMES | set(
    "ipc crpc bnss bns ndps pocso fir karnataka delhi acts schedule "
    "scheduled session sessions years sections rule application evidence "
    "grounds judicial judgment procedure code indian penal "
    "however although therefore despite after ultimately additionally furthermore "
    "similarly whether granting rejection held magistrate prosecutrix".split()
)
AUTHORITY_SUFFIX = re.compile(r"\b(?:and|through|thru|represented by|rep\.? by)\b|[,&]", re.I)
OTHER_PARTY = re.compile(r"\s+(?:and|&)\s+(?:another|others|anr|ors)\.?$", re.I)


def name_parts(value: str) -> set[tuple[str, ...]]:
    """Extract names and aliases while excluding annotations about a person's role."""
    names = set()
    for part in NAME_SEPARATOR.split(value):
        part = HONORIFIC.sub("", NAME_DETAIL.split(part.strip(), maxsplit=1)[0])
        words = tuple(word.casefold() for word in WORD.findall(part))
        substantive = tuple(word for word in words if len(word) > 1)
        if substantive and not NON_NAMES.intersection(substantive):
            names.add(words)
    return names


def name_pattern(names: Iterable[tuple[str, ...]], *, ignore_case: bool = True) -> re.Pattern | None:
    alternatives = []
    for name in sorted(set(names), key=lambda parts: (-len(parts), -sum(map(len, parts)), parts)):
        pattern = re.escape(name[0])
        for previous, word in zip(name, name[1:]):
            separator = r"[ .’'‐‑–-]*" if len(previous) == 1 else r"[ .’'‐‑–-]+"
            pattern += separator + re.escape(word)
        alternatives.append(pattern)
    if not alternatives:
        return None
    return re.compile(r"(?<!\w)(?:" + "|".join(alternatives) + r")(?!\w)", re.I if ignore_case else 0)


def caption_sides(title: str) -> list[str]:
    return CASE_SEPARATOR.split(title, maxsplit=1)


def role_names(text: str) -> set[tuple[str, ...]]:
    names = set()
    for pattern in (ROLE_BEFORE_NAME, NAME_BEFORE_ROLE):
        for match in pattern.finditer(text):
            names.update(name_parts(match["name"]))
    return names


def uncertain_names(text: str) -> bool:
    return any(match[0].casefold() not in SAFE_UNLABELED_WORDS for match in PROPER_WORD.finditer(text))


def unresolved_redaction(text: str) -> bool:
    """Flag a name-like token still attached to a redacted reference."""
    return any(
        (match["left"] or match["right"]).casefold() not in SAFE_UNLABELED_WORDS
        for match in REDACTION_NEIGHBOR.finditer(text)
    )


class CaseRedactor:
    """Case-local names and name variants derived from the dataset itself."""

    def __init__(self, annotation: str, title: str, narratives: Iterable[str], cancellation: bool):
        annotated = name_parts(annotation)
        identified = set(annotated)
        for text in narratives:
            identified.update(role_names(text))

        sides = caption_sides(title)
        if len(sides) == 2:
            agencies = [bool(AUTHORITY.match(side)) for side in sides]
            if agencies.count(True) == 1:
                party = name_parts(sides[agencies.index(False)])
                identified_words = {word for name in identified for word in name if len(word) > 2}
                for name in party:
                    if (not annotated and not cancellation) or identified_words.intersection(name):
                        identified.add(name)

        variants = set(identified)
        fragments = set()
        for name in identified:
            if len(name) >= 3 and len(name[0]) > 1 and len(name[-1]) > 1:
                variants.add((name[0], name[-1]))
                variants.add(name[:-1])
                variants.add(name[1:])
            if len(name) > 1:
                fragments.update(word for word in (name[0], name[-1]) if len(word) >= 3)

        self.has_annotation = bool(annotated)
        self.known = name_pattern(variants)
        self.fragments = name_pattern(
            ((form,) for word in fragments for form in (word.title(), word.upper())),
            ignore_case=False,
        )

    def matches(self, text: str, *, include_fragments: bool) -> bool:
        return bool(
            (self.known and self.known.search(text))
            or (include_fragments and self.fragments and self.fragments.search(text))
        )

    def redact(self, text: str, *, include_fragments: bool) -> str:
        if self.known:
            text = self.known.sub(REDACTION, text)
        if include_fragments and self.fragments:
            text = self.fragments.sub(REDACTION, text)
        if REDACTION in text:
            text = re.sub(
                r"\b(?:mr|mrs|ms|smt|shri|sri|dr)\.?\s+the accused\b",
                REDACTION, text, flags=re.IGNORECASE,
            )
            text = re.sub(
                r"\bthe accused(?:\s*@\s*|\s+(?:alias|aka)\s+|\s+)"
                r"the accused\b", REDACTION, text, flags=re.IGNORECASE,
            )
        return text


def safe_caption(title: str) -> bool:
    """Keep captions only when any unresolved party can safely be omitted."""
    sides = caption_sides(title)
    if len(sides) != 2:
        return False
    for side in sides:
        if AUTHORITY.match(side):
            # An authority's suffix can name an additional litigant.
            if AUTHORITY_SUFFIX.search(OTHER_PARTY.sub("", side)):
                return False
            continue
        words = {word.casefold() for word in WORD.findall(side)}
        if words - NON_NAMES:
            return False
    return True
