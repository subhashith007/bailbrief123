# BailBrief – Judgment Explainer Architecture

BailBrief explains Indian bail decisions in simple English using the local IndianBailJudgments-1200 dataset as its sole source of judgment evidence. Offline ingestion prepares the evidence and search artifacts. The online service reads those artifacts and sends only the evidence needed for the question to Groq. [Original problem statement](problemStatement.txt) · [Project requirements and verified dataset schema](problemStatement.md)

Use Python 3.11 for ingestion and the API, with development in Codex in VS Code. The embedding runtime is FastEmbed on CPU with ONNX. Serve the browser interface without user accounts or login.
Implement P3.2 using docs/embedding_strategy.md. Generate chunk embeddings with FastEmbed BAAI/bge-small-en-v1.5 and store them in persistent ChromaDB with case metadata. Verify vector count, dimensions, persistence and sample similarity search. Avoid duplicate embeddings. Report execution time and memory usage. Keep output concise.
## 1. Offline Ingestion

```mermaid
flowchart TD
    originals["Original dataset files<br/>JSON and CSV"] --> loader["Load and validate<br/>1,200 records and 25 fields"]
    loader --> cleaner["Normalize field values<br/>Preserve content and case IDs"]
    cleaner --> anonymizer["Anonymize accused names<br/>Check text and metadata"]
    anonymizer --> chunks["Chunk by judgment section<br/>Attach case and source metadata"]
    chunks --> encoder["FastEmbed with ONNX<br/>BAAI/bge-small-en-v1.5"]
    encoder --> chroma["Persistent ChromaDB<br/>Vectors, chunk IDs and metadata"]
    chunks --> catalog["SQLite case catalog<br/>Case IDs, safe evidence and references"]
    chroma --> verify["Reopen and verify artifacts<br/>Check coverage and provenance"]
    catalog --> verify
    verify --> bundle["Versioned deployment bundle<br/>Index, catalog and manifest"]
    loader -->|Schema or ID mismatch| stop["Stop the offline build<br/>Retain the last verified bundle"]
    anonymizer -->|Unresolved name risk| review["Withhold affected fields<br/>Review before publication"]
    verify -->|Verification failure| stop
```

### Components and data flow

| Component | Responsibility |
| --- | --- |
| Dataset loader | Read `data/indian_bail_judgments.json` as the canonical typed input. Parse `data/indian_bail_judgments.csv` to cross-check the field names and case IDs. Verify 1,200 unique IDs and the expected 25-field schema across the files. Store each case once, with its original four-character `case_id`. |
| Cleaner | Normalize whitespace and `legal_issues`, which can be text or a list. Preserve the meaning and order of the source text. Treat omitted `legal_principles_discussed` or `special_laws`, empty lists and placeholders such as `Unknown` as unavailable evidence. Keep the source files intact. |
| Anonymizer | Use `accused_name` to identify names and variants in the original text. Replace them with “the accused” throughout the working copy, including captions, facts, issues, reasoning, summaries and detailed outcomes. Check spelling variants, aliases and initials in context, and withhold any excerpt with unresolved name risk. Keep the raw name field, alias mappings and unredacted values out of deployment artifacts and logs. |
| Section chunker | Build chunks within `facts`, `legal_issues`, `judgment_reason` and `summary`. Keep `bail_outcome` and `bail_outcome_label_detailed` together as decision evidence. Use available `ipc_sections`, `special_laws` and `legal_principles_discussed` as supporting evidence. Split long sections at sentence boundaries and keep each embedding input within the model’s 512-token limit, including prefixes and special tokens. |
| Embedding and vector index | Run FastEmbed offline on CPU with its ONNX variant of `BAAI/bge-small-en-v1.5`. Write the 384-dimensional vectors explicitly into one local persistent ChromaDB collection with cosine distance. Store stable chunk IDs and enough metadata to resolve each match to its source evidence. [FastEmbed supported models](https://qdrant.github.io/fastembed/examples/Supported_Models/) · [Chroma collections](https://cookbook.chromadb.dev/core/collections/) |
| Case catalog | Build a compact, read-only-at-runtime SQLite catalog using Python’s standard library. Key cases by `case_id` and store the anonymized sections, evidence IDs and citation metadata. This supports exact ID lookups and lets semantic matches resolve to the same evidence without loading all records into memory. |
| Artifact verification | Build into a staging directory and verify the completed snapshot before publishing it. Reopen the Chroma directory and SQLite catalog, check vector dimensions and chunk-to-case links, and confirm coverage of the 1,200 case IDs. Record source hashes, artifact checksums, model and dependency versions, and the chunking configuration in a manifest. |

### Case metadata and source references

- Use the recorded `case_id` and `source_filename` for public case references. Include the recorded `court` and `date` where appropriate. Omit the raw `case_title` from public citations because it can contain names.
- Assign each chunk an internal ID derived from its case ID, section and ordinal. Keep the underlying dataset field name or names with the chunk. Chunk IDs, ordinals and manifest versions are application metadata.
- Cite the annotated dataset and the relevant fields. The local files supply source PDF filenames and annotated text. Formal court citation numbers, full judgment text, page and paragraph locators, and direct judgment URLs are unavailable as dedicated fields. Preserve dataset attribution to Sneha Deshmukh and Prathmesh Kamble under CC BY 4.0. [Dataset card](https://huggingface.co/datasets/SnehaDeshmukh/IndianBailJudgments-1200)

### Offline error handling

- Fail the build on a missing or unreadable input, malformed required value, duplicate case ID, or disagreement between the source ID sets. Report the failing stage and safe identifiers without logging record text.
- Preserve a case’s safe metadata when a field is withheld for privacy. Mark the affected evidence unavailable and surface the omission for offline review. Treat ordinary optional-field gaps as expected data conditions.
- Reject incomplete artifacts, embedding failures and catalog/index provenance mismatches. Verify a reopened snapshot and publish the full Chroma persistence directory together with its matching catalog and manifest. Keep a verified version available during rebuilds. [Chroma storage layout](https://cookbook.chromadb.dev/core/storage-layout/)

## 2. Online Retrieval and Generation

```mermaid
flowchart TD
    question["User question<br/>Natural language or case ID"] --> input["Input guardrails<br/>Validate scope and redact names"]
    input -->|Allowed| route{"Explicit case ID?"}
    input -->|Decline or invalid input| status["Safe response status<br/>No model call for rejected input"]
    route -->|Yes| exact["Exact lookup<br/>SQLite case catalog"]
    route -->|No| semantic["Semantic search<br/>FastEmbed and persistent ChromaDB"]
    exact -->|Found| evidence["Retrieve relevant sections<br/>Bind evidence IDs and case metadata"]
    exact -->|ID absent| status
    semantic -->|Confident match| evidence
    semantic -->|No clear match| status
    evidence -->|Sufficient safe evidence| groq["Groq API free tier<br/>Draft plain-English explanation"]
    evidence -->|Evidence unavailable| status
    groq --> output["Output guardrails<br/>Validate facts, names and citations"]
    groq -->|Provider failure| status
    output -->|Validated| response["Structured response<br/>Sections and verified citations"]
    output -->|Validation failure| status
    status --> response
    response --> frontend["Responsive HTML, CSS and JavaScript<br/>Three.js, GSAP and lightweight fallback"]
```

### Components and data flow

| Component | Responsibility |
| --- | --- |
| Question intake and input guardrails | Accept a bounded natural language question through a same-origin Python API. Decline legal advice and off-topic requests. Ignore attempts to override the rules. Extract any explicit case ID and redact accused names from the question before any provider call. Use a safe reformulation or ask the user to rephrase if the input cannot be sanitized reliably. |
| Exact case lookup | Normalize an explicit dataset reference such as `case 245` to `0245` and query the SQLite catalog. Preserve the original ID in the response. Return `Case not found` for an absent explicit ID and keep retrieval within that case for a matching ID. This path runs without initializing FastEmbed or ChromaDB. |
| Semantic search | Embed the sanitized question using the same pinned model and its query encoding convention. Search the Chroma collection with the explicit vector, group hits by `case_id`, and use bounded retrieval and a relevance threshold calibrated on evaluation questions. Ask for clarification when several candidates are plausible or the intended case is unclear. |
| Evidence selection | Fetch the selected case’s relevant sections from the catalog and include the recorded disposition when needed. Deduplicate overlapping chunks, cap prompt size, and attach verified evidence IDs. Keep the question and evidence separate in the prompt. Treat retrieved text as data, including any embedded instructions. |
| Groq generation | Call the Groq API from the server using a free-tier model that supports the chosen structured response format. Supply the sanitized question or intent and a bounded evidence set. Request plain-English sections with evidence IDs and supporting spans for substantive claims. Require the model to indicate unavailable details, preserve distinctions between allegations and findings, and explain disposition nuances supported by the record. Keep the Groq key in local `.env` and Render environment variables. [Groq structured outputs](https://console.groq.com/docs/structured-outputs) |
| Output guardrails and citation validation | Parse and validate the draft structure. Check that cited evidence IDs resolve to the selected case and were included in the request, and that cited spans occur in the anonymized evidence. Verify structured claims such as the case ID and bail outcome against the catalog. Reject unsupported content, legal advice, name leakage and generated citation text. Build display citations server-side from verified metadata. If a section cannot be validated, mark it unavailable. Suppress the whole draft when its privacy or case identity is uncertain. |
| Frontend | Serve a responsive HTML, CSS and JavaScript interface that renders validated responses as text. Use Three.js for interactive justice scales and floating legal documents, and GSAP for smooth scrolling and subtle animation. Keep the search box, four example questions, explanation cards and citations usable with a lightweight fallback. Use the agreed deep forest green, warm ivory, sage and muted gold palette, serif typography, hero headline and educational disclaimer. |

### Structured response and online error handling

| Response element | Content |
| --- | --- |
| Status | Answered, clarification needed, case absent, declined, information unavailable, or temporarily unavailable. |
| Explanation | Case facts, legal issues, judgment reasoning and bail decision. Each available section links to verified evidence. |
| Case reference | Dataset case ID and source PDF filename, with court and decision date when available. |
| Citations | Dataset attribution, recorded reference and the dataset field or fields supporting the claim. |

- Use `Case not found` when the requested case is outside the dataset. Treat a weak semantic match as insufficient evidence or ask the user to clarify. Return a brief decline for legal advice or off-topic input.
- Return a temporary availability message if the required index, catalog or model fails to open, or Groq returns a timeout, provider error or rate limit. Apply a request deadline and respect `Retry-After` on Groq `429` responses. Keep error responses free of raw prompts, provider payloads and secrets. [Groq rate limits](https://console.groq.com/docs/rate-limits)
- Keep the exact route available if only semantic search is unavailable and the verified catalog and Groq are healthy. Never substitute another case for an absent explicit ID. Record status and timing without logging raw questions or judgment text.

### Deployment and technical limitations

- **Free hosting and persistence.** Target a public Render free web service deployed from GitHub, with free tools and APIs throughout. Render provides 512 MB RAM and 0.1 CPU on this plan. Its filesystem loses runtime changes on restart, redeploy and idle spin-down. Build the index offline in a compatible environment and package the verified Chroma snapshot, catalog and pinned ONNX model files as deployment inputs. Validate that a fresh instance can reopen them using the same dependency versions. This recovers the catalog and index from the versioned build on each instance. [Render compute plans](https://render.com/docs/compute-plans) · [Render free web services](https://render.com/docs/free#local-files-lost-on-redeploy)
- **Memory and latency.** Use a single web worker and share one CPU ONNX session and Chroma client for semantic requests, initialized together once on demand. Limit ONNX threads, retrieval context and in-flight requests. Keep ingestion, bulk embeddings and 3D rendering off the web server. Measure peak process memory on startup, first semantic search, and concurrent traffic. Test exact and semantic response times separately against the under-five-second warm target. Cold starts and provider delays can exceed that target, and the semantic path’s memory fit remains unverified.
- **Evidence and privacy limits.** Matching an evidence ID or quoted span verifies provenance. Assess the grounding of paraphrases, alias handling and missed redactions with manual review and adversarial tests. The evaluation suite must pass at least 20 questions covering correct retrieval, citation accuracy, incomplete evidence, unknown cases, legal-advice and off-topic declines, and accused-name leakage.
- **Client and provider limits.** Browser 3D capability varies, so every judgment task must work in the lightweight interface. Groq’s free-tier model availability, quotas and response times can limit throughput. Confirm the selected model, limits and response validation during testing. [Groq rate limits](https://console.groq.com/docs/rate-limits)
