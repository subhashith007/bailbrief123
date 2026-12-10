# BailBrief Chunking Strategy

Use **section-based chunking** for Phase 2. It preserves the distinction between case facts, legal issues, reasoning and disposition, so retrieval can return the relevant evidence and cite the exact dataset fields. The existing sections are already short enough to favor keeping them intact. [Architecture](architecture.md) · [Implementation plan](implementation.md)

## Cleaned data profile

The cleaned JSONL contains 1,200 unique case IDs. The lengths below count whitespace-separated words in available sections. They describe the corpus and do not substitute for model token counts.

| Section | Cases with evidence | Median words | 95th percentile | Maximum |
| --- | ---: | ---: | ---: | ---: |
| Facts | 1,125 | 59 | 77 | 100 |
| Legal issues | 1,196 | 24 | 33 | 53 |
| Judgment reasoning | 1,185 | 39 | 54 | 74 |
| Bail decision, including detail where available | 1,200 | 20 | 29 | 41 |
| Summary | 1,175 | 25 | 32 | 43 |

## Strategy comparison

| Strategy | Fit for BailBrief |
| --- | --- |
| Fixed-size | A simple, reproducible baseline. Windows over a flattened case can mix allegations with findings or split a legal qualification from the statement it modifies. |
| Semantic | Detects topic changes in long prose using sentence similarity. It adds offline computation and threshold tuning, with limited expected benefit for these short, labeled fields. |
| Section-based | Preserves dataset boundaries, keeps related evidence together, and gives each result a direct citation path. Use sentence or list boundaries for the occasional long section. |

## Chunk rules

- **Boundaries.** Chunk each case separately. Keep `facts`, `legal_issues`, `judgment_reason` and `summary` as distinct groups. Combine `bail_outcome` and available `bail_outcome_label_detailed` in one decision group. Keep `legal_principles_discussed` and the available statute lists (`ipc_sections` and `special_laws`) as supporting groups.
- **Size.** Start with a **160-token target** for sections that need splitting and a **256-token maximum** per formatted embedding input. Keep any complete section that fits the maximum intact per case. Count the section label, passage formatting and special tokens using the pinned BGE tokenizer. Use a token window only when one sentence or list entry exceeds the maximum. The model supports 512 tokens. [BGE model card](https://huggingface.co/BAAI/bge-small-en-v1.5)
- **Overlap.** Use **zero overlap** for intact sections. When splitting, carry over up to **24 tokens** from the previous chunk within the same section, using whole sentences or list entries where they fit. Deduplicate overlapping evidence before generation.
- **Missing and private text.** Chunk retained anonymized text only. Keep missing or withheld field reasons in the case catalog. When the detailed disposition is withheld, keep the available outcome label and cite only the evidence present. Exclude accused-name fields and case captions from chunk text and metadata.

## Metadata and validation

Use a deterministic `chunk_id` built from `case_id`, section and ordinal. Preserve the zero-padded `case_id`, verified `source_filename`, and sanitized `court` and `date` where available. Record contributing `source_fields` and spans within the cleaned text or list entries in the SQLite catalog. Use `case_id`, `source_filename` and the contributing fields in displayed citations. Keep the chunking configuration and cleaned input hash in the build manifest.

During Phase 2, verify stable IDs, complete coverage of retained sections, token limits and exact provenance. During retrieval evaluation, compare against a fixed-size baseline using the same embedding model and query set. Check case and evidence recall, citation accuracy, vector count, peak memory against Render’s 512 MB target, and warm latency against the under-five-second target. [Edge-case tests](edgecases.md)
