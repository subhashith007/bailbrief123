# BailBrief – Judgment Explainer

BailBrief is a planned educational app for understanding Indian bail judgments in simple English. The local app serves a static landing page and health endpoint. Offline cleaning and chunking prepare evidence for the retrieval, generation and interactive 3D phases. [Implementation plan](docs/implementation.md)

## Run locally

Use Python 3.11. From the project root in Windows PowerShell, run these commands. The starter runs without a Groq key.

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m flask --app bailbrief.api run
```

Open `http://127.0.0.1:5000/` for the site or `http://127.0.0.1:5000/health` to see what is loaded. `/health` reports `ok`, `degraded` (for example no Groq key) or `unavailable` (no index, so only 5 demo cases), with a list of problems. For development dependencies, install `requirements-dev.txt` in the same virtual environment.

Copy `.env.example` to `.env` when you need local overrides. `BAILBRIEF_LOG_LEVEL` controls logging in the starter. Keep credentials in your local `.env` or deployment environment variables.

## Data and attribution

The original JSON and CSV in `data/` contain 1,200 unique case IDs. The implementation plan uses the JSON as typed input and the CSV to cross-check the fields and IDs. The local `data/` directory, generated `artifacts/`, logs and `.env` are Git-ignored. Only verified anonymized artifacts are intended for deployment. [Verified dataset schema](docs/problemStatement.md#verified-schema)

IndianBailJudgments-1200 is attributed to Sneha Deshmukh and Prathmesh Kamble under CC BY 4.0. [Hugging Face dataset](https://huggingface.co/datasets/SnehaDeshmukh/IndianBailJudgments-1200)

## Build judgment chunks

Use the same Python environment as the local setup. Run ingestion when the verified cleaned dataset needs to be rebuilt, then run the chunker.

```powershell
.\.venv\Scripts\python.exe -m bailbrief.ingestion
.\.venv\Scripts\python.exe -m bailbrief.chunking
```

The chunker caches the pinned BGE tokenizer JSON in `artifacts/tokenizers/` on its first run. It writes `chunks.jsonl` and `chunking_report.json` under `artifacts/staging/`. Each chunk’s `text` is the formatted embedding input. Each source span gives a field, a zero-based list item index where applicable, and half-open character offsets into the cleaned value. [Chunking strategy](docs/chunking_strategy.md)

## Build and verify the local index

From the project root in the Python 3.11 environment, run `python -m bailbrief.build_index`. The first run caches the pinned BGE files in `artifacts/models/`. The verified Chroma collection, SQLite catalog and manifest are published together to `artifacts/bundle/`.

An unchanged, verified bundle is reused on repeat runs. Use `python -m bailbrief.build_index --verify` to reopen a temporary copy of both stores and run the sample cosine search. The manifest records build times and peak worker memory on the machine that ran the build. [Embedding strategy](docs/embedding_strategy.md)

## Query the local index

Run `python -m bailbrief.retrieval "Explain case 245"` for an exact lookup, or `python -m bailbrief.retrieval "Explain the Delhi High Court bail decision dated 2023-09-06"` for a semantic lookup. Results include ranked evidence, citation metadata and retrieval time. Similarity scores are available on semantic results. The CLI accepts educational questions and uses the saved anonymized index locally. [Retrieval strategy](docs/retrieval_strategy.md)

## Generate a local explanation

With a verified index bundle in place, set `GROQ_API_KEY` in your local `.env` and run:

```powershell
python -m bailbrief.generation "Why was bail rejected in case 245?"
```

The CLI returns JSON with verified case references and citations. It uses Groq’s `openai/gpt-oss-20b` by default, and checks evidence and citations locally before returning an explanation. [Generation strategy](docs/generation_strategy.md)

## Project documents

- [Original requirements](docs/problemStatement.txt) and [detailed requirements](docs/problemStatement.md)
- [Architecture](docs/architecture.md) and [implementation phases](docs/implementation.md)
- [Edge-case test plan](docs/edgecases.md)


## Get the real data locally

Put `indian_bail_judgments.csv` in `data/` (the JSON is rebuilt from it automatically), then run:

```powershell
python -m bailbrief.prepare_deploy
```

This fetches the pinned embedding model, cleans and anonymizes the cases, chunks them and builds `artifacts/bundle/`. Render runs the same command during every deploy (`scripts/render_build.sh`), downloading the CSV from Hugging Face if it is missing, so production always has the full index.

## Add more bail judgments

`bailbrief.expand_dataset` adds High Court bail orders from the free [Indian High Court Judgments](https://registry.opendata.aws/indian-high-court-judgments/) archive (CC BY 4.0, public eCourts orders). Install `requirements-data.txt`, then:

```powershell
python -m bailbrief.expand_dataset harvest --years 2023 2024 --limit 300   # no key needed
python -m bailbrief.expand_dataset extract                                 # uses GROQ_API_KEY
python -m bailbrief.prepare_deploy                                         # rebuild the index
```

Extra cases get IDs from 2001 upward and go through the same anonymization checks. Raw order text stays in the git-ignored `data/extra/` folder. Commit `data/extra_bail_judgments.jsonl` only after reviewing it, because it is what the deploy indexes.

## Security and limits

- Only public frontend files (HTML, CSS, JS, images, fonts) are served. `.env`, Python files and data folders are never served.
- Uploaded judgments are private to the browser that uploaded them (an HttpOnly cookie), capped at 5 per visitor, and expire after 2 hours.
- Uploads are masked for accused names, relatives, counsel, complainants and witnesses, Aadhaar, PAN, phone numbers, addresses, PIN codes and vehicle numbers.
- `/api/ask` and `/api/upload` are rate limited per visitor (`BAILBRIEF_RATE_LIMIT_PER_MINUTE`, `BAILBRIEF_RATE_LIMIT_PER_DAY`). All Groq calls share a global budget (`BAILBRIEF_GROQ_CALLS_PER_MINUTE`, `BAILBRIEF_GROQ_CALLS_PER_DAY`). Verified answers and translations are cached.
- Every answer includes a not-legal-advice `disclaimer` and the exact `passages` it quoted.

## Languages

Send `"lang": "hi"` (or `bn`, `mr`, `ta`, `te`, `kn`, `ml`, `gu`, `pa`, `or`, `ur`) to `/api/ask` or `/api/upload`, or set a `bb_lang` cookie. The explanation is verified in English first and then machine-translated; source passages stay in the original English. Questions typed in these languages are translated to English before the guardrails run. `GET /api/languages` lists them.

## Evaluation

With the index built and a Groq key set, run `python -m bailbrief.evaluate`. It asks the 24 questions in `tests/fixtures/evaluation_questions.json`, checks the case, outcome, citations and accused-name leaks, writes `docs/evaluation.md`, and publishes the score at `GET /api/evaluation` for the About page.

## Tests and CI

`python -m pytest` runs fully offline. GitHub Actions (`.github/workflows/ci.yml`) runs the tests on every push and fails if a `.env`, the raw dataset or a Groq key is committed.

## Voice assistant (Nyra) and agentic AI

BailBrief is **RAG + LLM + agentic AI**:

- **RAG**: `retrieval.py` finds the right judgment passages in the Chroma index.
- **LLM**: `generation.py` asks Groq to explain only those passages, then verifies every citation.
- **Agent**: `agent.py` (`POST /api/agent`) takes a goal, plans, and calls tools one step at a time: `search_cases`, `get_case`, `explain_case` (the RAG + LLM pipeline), `compare_cases`, `case_stats`, `bail_guide` and `open_page`. With a `GROQ_API_KEY` the plan is made by Groq tool calling (a ReAct-style loop, at most 6 steps). Without a key, or if Groq fails, a built-in rule planner uses the same tools, so the agent always works. Every step (tool, reason, result, time) is returned and shown in the website. The same not-legal-advice guardrails run before any tool.

**Nyra** (`bailbrief-v3-frontend/assets/assistant.js`) is the voice assistant in the bottom-right corner and the "Ask Nyra" button in the header. She speaks with a friendly female browser voice, listens through the microphone (Chrome or Edge), and understands:

- Tab commands: "open the case library", "go to compare", "show insights", "open case 245", "go back", "scroll down".
- Explanations: "explain bail", "what is anticipatory bail", "meaning of surety", "what is this page", "read this page".
- Research goals for the agent: "compare case 245 and case 118", "how often is bail granted in Delhi", "find a case about medical bail".

Shortcut: **Alt + V** opens Nyra and starts listening. Voice uses the browser's built-in Web Speech API, so no extra key is needed.
