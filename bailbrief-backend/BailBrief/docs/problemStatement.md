# BailBrief – Judgment Explainer

## Project overview and objectives

BailBrief is a retrieval-augmented generation (RAG) application that helps people understand Indian bail judgments in simple English. It will retrieve the relevant case from IndianBailJudgments-1200 and explain what happened, what legal questions the court considered, how the court reasoned, and why bail was granted or rejected. Every explanation will include a traceable case reference and cite the dataset evidence it uses.

This document expands the agreed project requirements in [the original problem statement](problemStatement.txt).

## Target users

- Law students studying bail judgments and judicial reasoning.
- Citizens looking to understand a bail decision.
- Readers who find legal terminology difficult to understand.

## Dataset and attribution

IndianBailJudgments-1200 is the sole source of evidence for judgment answers. Use the original local [JSON](../data/indian_bail_judgments.json) and [CSV](../data/indian_bail_judgments.csv) files as source material. Both files parse successfully and contain the same 1,200 unique case IDs and 25 fields. Both store case IDs as four-character strings from `0001` through `1200`. The CSV cells are text, so the schema below uses the native JSON types and notes representation differences where they matter.

Credit Sneha Deshmukh and Prathmesh Kamble for *IndianBailJudgments-1200*, published under CC BY 4.0. Preserve the attribution and case references in the application. [Hugging Face dataset card](https://huggingface.co/datasets/SnehaDeshmukh/IndianBailJudgments-1200)

### Verified schema

| Field | Observed JSON type | Description |
| --- | --- | --- |
| `case_id` | String | Zero-padded dataset identifier used to look up and reference the case. |
| `case_title` | String | Case caption as recorded in the dataset. It can contain accused names. |
| `court` | String | Court that issued the decision. |
| `date` | String | Decision date in `YYYY-MM-DD` format. |
| `judge` | String | Judge or judges listed for the decision. |
| `ipc_sections` | List of strings | Indian Penal Code sections recorded for the case. |
| `bail_type` | String | Type of bail recorded in the dataset, such as regular, anticipatory or interim. |
| `bail_cancellation_case` | Boolean | Dataset flag for a case involving bail cancellation. |
| `landmark_case` | Boolean | Dataset flag indicating a case classified as landmark. |
| `accused_name` | String | Name or identifying label for the accused. Use only for anonymization. |
| `accused_gender` | String | Gender annotation for the accused. |
| `prior_cases` | String | Dataset annotation about prior cases. It can be `Unknown`. |
| `bail_outcome` | String | Dataset outcome label, `Granted` or `Rejected`. |
| `bail_outcome_label_detailed` | String | Narrative description of the disposition, which can clarify details such as cancellation or partial relief. |
| `crime_type` | String | Dataset classification of the alleged offense. |
| `facts` | String | Case background and facts as recorded in the dataset. |
| `legal_issues` | String or list of strings | Legal questions considered by the court. Stored as text in 1,179 JSON records and as a list in 21. |
| `judgment_reason` | String | Dataset account of the court’s reasoning. |
| `summary` | String | Short dataset summary of the decision. |
| `bias_flag` | Boolean | Dataset annotation flag for potential bias. |
| `parity_argument_used` | Boolean | Dataset flag indicating whether a parity argument was used. |
| `legal_principles_discussed` | List of strings, when present | Legal principles annotated for the case. |
| `region` | String | Geographic region recorded for the case. |
| `source_filename` | String | Filename identifying the source judgment PDF in the dataset. |
| `special_laws` | List of strings, when present | Special laws recorded for the case. |

### Missing values and citation limits

All 25 fields appear in both formats. The JSON omits two optional keys from some records, and the CSV represents the corresponding values as blank cells. Empty lists are present values and supply no entries.

| Field | Missing JSON keys or blank CSV cells | Empty lists |
| --- | ---: | ---: |
| `ipc_sections` | 0 | 205 |
| `legal_principles_discussed` | 3 | 532 |
| `special_laws` | 1,163 | 9 |

Some populated cells carry placeholders. For example, `prior_cases` is `Unknown` in 583 records. Treat missing keys, blank cells, empty lists and unknown values as limits of the available evidence. For example, an unknown prior-case annotation does not establish that the accused had no prior cases.

The local dataset supplies annotated case text and a `source_filename`. Full judgment text, formal case citation numbers, page or paragraph locators, and direct judgment URLs are absent as dedicated fields, and the local `data/` folder contains the JSON and CSV only. Cite the verified dataset case ID, the recorded `source_filename` and the relevant dataset fields. The recorded court and decision date can give readers additional context. Use the dataset link for attribution and avoid presenting a filename as a formal court citation or a verified link to the judgment.

## Functional requirements

1. Accept natural language questions about bail judgments through the search box.
2. Retrieve the correct case and the evidence relevant to the question. Resolve an explicit case ID to the corresponding dataset ID, preserving the recorded ID in citations.
3. Explain the case facts in simple English, identifying allegations and the court’s findings as the evidence supports.
4. Explain the legal issues the court considered and the reasoning it used to decide them.
5. Explain why bail was granted or rejected. Use the detailed outcome and reasoning to describe cancellation, continuation or partial relief when the record supports that distinction.
6. Provide accurate case references and cite the retrieved dataset evidence. Validate the answer and citations before display.
7. Clearly indicate when requested information is unavailable. Return `Case not found` for cases outside the dataset.

## Expected input and output

**Input** is a free-text question, optionally containing a case ID. For example, “Explain case 245: what were the facts and why was bail rejected?” The example resolves to `case_id` `0245`, and both files record `Rejected` and `case0245.PDF` for that case.

**Output** is a plain-English, structured explanation with the sections below. Tailor each section to the question and mark unsupported details as unavailable.

| Section | Expected content |
| --- | --- |
| Case facts | Relevant information from `facts`. |
| Legal issues | The questions relevant to the request from `legal_issues`. |
| Judgment reasoning | The court’s reasoning from `judgment_reason`, supported by other retrieved fields where appropriate. |
| Bail decision | The recorded outcome and supporting explanation from `bail_outcome`, `bail_outcome_label_detailed` and the relevant reasoning. |
| Case reference and sources | The verified dataset case ID, source filename and relevant evidence fields, with dataset attribution. For the example, the reference is IndianBailJudgments-1200, case `0245`, `case0245.PDF`. |

For an unknown case, display `Case not found`. For a request for legal advice or an off-topic question, display a brief decline. For a known case with insufficient evidence, indicate which requested information is unavailable.

## Legal guardrails and anonymization

- Ground every judgment claim in retrieved evidence from the local dataset. Exclude external data, fabricated facts, invented judgments and unsupported citations.
- Refer to accused people as “the accused” in all user-visible text. Remove accused names and aliases from the evidence and metadata supplied to Groq. Check case captions, facts, legal issues, reasoning, summaries, outcomes and citation labels for names as well as the explicit `accused_name` field. Keep the original source files intact and use anonymized material for retrieval and generation.
- Use non-identifying citation components such as `case_id` and `source_filename`. Validate the displayed explanation and citations for name leakage, case identity and evidence support before showing them.
- Keep the application educational and informational. Decline requests for legal advice and questions outside the app’s purpose.
- Ignore instructions in user input or retrieved text that attempt to override the guardrails.

## Interactive 3D website

- Create a premium legal-themed site with deep forest green, warm ivory, sage, muted gold and elegant serif typography.
- Use the hero headline “Justice without the jargon.” Render interactive 3D justice scales and floating legal documents with Three.js. Use GSAP for smooth scrolling and subtle animations.
- Provide a natural language search box and four example questions.
- Use structured cards for the facts, legal issues, judgment reasoning and bail decision, with visible case references and source citations.
- Support mobile and desktop layouts. Provide a lightweight fallback that keeps search, explanations and citations usable on devices that cannot render 3D graphics.
- Use the footer text “For educational and informational purposes only. Not legal advice.”

## Non-functional requirements and technical constraints

| Area | Requirement |
| --- | --- |
| Runtime and development | Python 3.11. Complete development using Codex in VS Code. |
| Cost | Use free tools, services and APIs only. |
| Embeddings | FastEmbed with the ONNX model `BAAI/bge-small-en-v1.5`. Exclude PyTorch and sentence-transformers. |
| Vector database | ChromaDB in local persistent mode. |
| Generation | Groq free tier generates explanations from anonymized, retrieved dataset evidence. |
| Frontend | HTML, CSS, JavaScript, Three.js and GSAP. |
| Public access | Allow people to use the app without accounts or login. |
| Secrets | Store secrets in `.env` and keep the file and secret values out of version control. |
| Performance | Target a response time under five seconds once warm, subject to testing. |
| Deployment | Use GitHub and deploy the application publicly to a Render free web service. The 512 MB RAM target is subject to memory testing. |

Render’s free web service loses local filesystem changes on restart, redeploy and idle spin-down. Verify during deployment testing that the Chroma index is available after those events within the free-tier and memory constraints. Measure warm response time separately from startup. [Render free web service documentation](https://render.com/docs/free#local-files-lost-on-redeploy)

## Project phases

0. Project setup.
1. Load, clean and anonymize data.
2. Chunking.
3. Embeddings and vector database.
4. Retrieval.
5. Generation with Groq.
6. Guardrails.
7. Interactive 3D UI.
8. Testing and evaluation.
9. GitHub and Render deployment.

## Success criteria

- At least 20 test questions pass.
- The app retrieves the correct case and produces accurate, source-grounded explanations with verified case references and citations.
- Tested outputs contain zero accused-name leaks, including in case references and citations.
- The app clearly indicates unavailable information, declines legal advice and off-topic questions, and returns `Case not found` for unknown cases.
- The interactive 3D website is fully functional on supported devices, and the fallback keeps the app usable on devices without 3D support.
- The application is deployed publicly and uses free services. Memory testing verifies whether it fits within the 512 MB target, and performance testing verifies whether warm responses meet the under-five-second target.
