import json

import pytest

from bailbrief.chunking import (
    MAX_TOKENS,
    OVERLAP_TOKENS,
    SECTIONS,
    build_chunks,
    case_chunks,
    chunk_ranges,
    load_tokenizer,
    section_boundaries,
    token_count,
)


def offline_tokenizer():
    """A small BERT-style tokenizer used when the pinned BGE tokenizer cannot be downloaded.

    It splits like the real tokenizer (lowercase, punctuation-aware word pieces with
    character offsets), which is all the chunking logic depends on.
    """
    from tokenizers import Tokenizer, normalizers, pre_tokenizers
    from tokenizers.models import WordLevel
    from tokenizers.processors import TemplateProcessing

    tok = Tokenizer(WordLevel({"[UNK]": 0, "[CLS]": 1, "[SEP]": 2}, unk_token="[UNK]"))
    tok.normalizer = normalizers.BertNormalizer(lowercase=True)
    tok.pre_tokenizer = pre_tokenizers.BertPreTokenizer()
    tok.post_processor = TemplateProcessing(single="[CLS] $A [SEP]", special_tokens=[("[CLS]", 1), ("[SEP]", 2)])
    tok.no_truncation()
    tok.no_padding()
    return tok


@pytest.fixture(scope="module")
def tokenizer():
    try:
        return load_tokenizer()
    except OSError:
        # No network (CI sandboxes, offline laptops): fall back to the local tokenizer.
        return offline_tokenizer()


def test_keep_short_section_intact(tokenizer):
    text = "The court considered Sec. 439(2), and distinguished an allegation from a finding."
    assert chunk_ranges(text, "passage: Judgment reasoning\n", tokenizer) == [(0, len(text), 0)]


def test_sentence_boundaries_preserve_legal_abbreviations():
    first = "The record refers to Sec. 439(2) of the Cr.P.C. for cancellation. "
    second = "The next issue concerns respondent No. 3."
    assert section_boundaries(first + second) == [0, len(first), len(first + second)]


@pytest.mark.parametrize("sentence", [
    "The court examined each recorded circumstance. ",
    "the court examined each recorded circumstance including the sum of ₹5,000 ",
])
def test_long_sections_cover_all_text_with_bounded_overlap(tokenizer, sentence):
    text = (sentence * 70).strip()
    prefix = "passage: Case facts\n"
    ranges = chunk_ranges(text, prefix, tokenizer)
    assert len(ranges) > 1
    assert any(overlap for _, _, overlap in ranges)
    covered = 0
    for start, stop, overlap in ranges:
        assert start <= covered < stop
        assert overlap == token_count(tokenizer, text[start:covered], special=False)
        assert overlap <= OVERLAP_TOKENS
        assert token_count(tokenizer, prefix + text[start:stop]) <= MAX_TOKENS
        covered = stop
    assert covered == len(text)
    if "." in sentence:
        boundaries = section_boundaries(text)
        assert all(start in boundaries and stop in boundaries for start, stop, _ in ranges)


def test_source_spans_exclude_withheld_fields_and_private_metadata(tokenizer):
    record = dict.fromkeys(field for _, fields in SECTIONS.values() for field in fields)
    record.update({
        "case_id": "0000", "source_filename": "test-fixture.PDF", "court": None, "date": None,
        "legal_issues": ["Scope of the application.", "Whether notice was given."],
        "bail_outcome": "Rejected", "unavailable_fields": {"bail_outcome_label_detailed": "privacy_withheld"},
        "case_title": "Internal caption", "accused_name": "the accused",
    })
    chunks = {chunk["section"]: chunk for chunk, _ in case_chunks(record, tokenizer)}
    assert set(chunks) == {"legal_issues", "bail_decision"}
    decision = chunks["bail_decision"]
    assert decision["source_fields"] == ["bail_outcome"]
    assert decision["bail_outcome"] == record["bail_outcome"]
    issues = chunks["legal_issues"]
    assert issues["chunk_id"] == "0000:legal_issues:1"
    assert [(span["item_index"], span["start"], span["end"]) for span in issues["source_spans"]] == [
        (index, 0, len(text)) for index, text in enumerate(record["legal_issues"])
    ]
    assert issues["text"] == "passage: Legal issues\n" + "\n".join(record["legal_issues"])
    assert all("case_title" not in chunk and "accused_name" not in chunk for chunk in chunks.values())


def test_reject_unverified_cleaned_dataset(tmp_path):
    (tmp_path / "sanitized.jsonl").write_text("{}\n", encoding="utf-8")
    (tmp_path / "cleaning_report.json").write_text(json.dumps({
        "sanitized_sha256": "incorrect", "validation": {"status": "passed"},
    }), encoding="utf-8")
    with pytest.raises(ValueError, match="does not match its verified cleaning report"):
        build_chunks(tmp_path, tmp_path / "data", tmp_path / "tokenizer.json")
    assert not (tmp_path / "chunks.jsonl").exists()
