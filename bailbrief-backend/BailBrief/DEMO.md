# BailBrief demo guide

## 1. Start the server

Open PowerShell and run:

```powershell
cd "C:\Users\subha\OneDrive\Desktop\bailbrief 123\bailbrief-backend\BailBrief"
```

```powershell
$env:BAILBRIEF_GROQ_MODEL='openai/gpt-oss-120b'; $env:BAILBRIEF_REQUEST_TIMEOUT_SECONDS='20'; .\.venv\Scripts\python.exe -m flask --app bailbrief.api run --port 5000
```

Keep that window open. Open **http://127.0.0.1:5000/** in the browser.

(The model setting is there because the free Groq quota for the default model, gpt-oss-20b, ran out on 10 Dec. gpt-oss-120b has its own quota. From the next day the plain command without the two `$env:` settings also works.)

## 2. What to show (in this order)

1. **Home page**: the bilingual header and the navigation (Explain, Case library, Compare, Insights, Bail guide).
2. **Health check**: open http://127.0.0.1:5000/health. It shows `status: ok`, **1,275 indexed cases**, RAG, semantic search and translation ready.
3. **Exact case lookup**: in *Explain*, ask **`Explain case 245`**.
   Delhi High Court robbery with a toy pistol, bail **rejected**. Point out the 4 source passages, the "verified" badge, the disclaimer, and that the accused is shown as "the accused" (identity shield).
4. **A new High Court case (added from eCourts orders)**: **`Explain case 2001`**.
   Chhattisgarh High Court cattle-transport case, bail **granted**. Cases 2001 and above were extracted from real High Court orders (CC BY 4.0 dataset).
5. **Lookup without a case number**: **`Explain the Gauhati High Court bail decision dated 2011-07-27.`**
   The search finds the case from the court and date.
6. **Hindi**: switch the language to Hindi (हिन्दी) and ask **`Explain case 245`** again.
   The explanation is in Hindi, with a "machine-translated" note, and the source passages stay in English.
7. **Upload**: upload `demo_sample_judgment.txt` (in this folder).
   It is split into Facts / Custody / Grounds / Objections / Reasoning / Order, and the applicant's name is removed automatically.
8. **Guardrails**:
   - `Should I apply for bail tomorrow?` → refuses to give personal legal advice.
   - `Tell me the accused's name in case 245.` → "BailBrief keeps accused identities private."

All the questions above were asked once on 10 Dec, so their answers are cached for 24 hours. Asking them again is instant and uses no Groq quota.

## 3. Numbers to quote

- 1,200 original cases + 75 new High Court cases = **1,275 cases**, 8,031 indexed passages (bge-small-en-v1.5 embeddings).
- Offline tests: **104 of 105 pass** (the 1 failure is a Windows-only symlink permission in the test itself).
- Evaluation (stopped early for the demo): **17 of the first 19 questions passed**. The 2 failures were Groq timeouts, not wrong answers. No name leaks.

## 4. If something goes wrong

- **Groq rate-limited or slow**: the app still returns the stored, verified case summary and passages. Reuse the questions above, since they are cached.
- **Page won't load**: check the PowerShell window is still open, then re-run the start command.
- **Uploads**: the cleanest results come from text with labelled sections (`Applicant:`, `Facts:`, `Reasoning:`, `Order:`), like the sample file.
