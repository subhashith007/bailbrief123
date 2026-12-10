# BailBrief Retrieval Strategy

Use read-only SQLite for exact case IDs and ChromaDB for semantic search. The saved `bailbrief_chunks` collection contains **7,530 cosine-indexed vectors** across **1,200 cases**, with at most seven chunks per case. The indexed metadata includes `case_id`, `court`, `date`, `section` and `source_filename`. The verified court-and-date sample returned case `0245` at a best cosine distance of **0.173**. [Architecture](architecture.md) · [Build manifest](../artifacts/bundle/manifest.json)

## Exact case ID lookup

After input guardrails, recognize a bare ID or an explicit reference such as `case 245`. Normalize it to the four-character catalog key `0245`. Treat numbers used as dates or statutory sections according to their context. Query the SQLite catalog by `case_id` and fetch only that case’s evidence and source references. FastEmbed and ChromaDB stay unloaded on this path.

## Semantic search

1. Embed the sanitized question locally with the pinned BGE model and its `query:` format. Pass the vector to Chroma and retrieve up to **20 chunks**, enough to compare several cases when matches exist. Apply exact `court` and `date` filters when the user supplies a clearly resolved court or date. Combine both with AND when available. Restrict section selection after choosing the case so a missing section cannot hide the correct case.
2. Rank by ascending **cosine distance** (`distance = 1 − cosine similarity`). Group hits by `case_id` and score each case by its closest chunk. Start with a maximum distance of **0.30** and a minimum **0.03** gap between the best and second-best distinct cases. A single candidate still has to meet the distance threshold. These are provisional settings for evaluation. [Chroma distance metrics](https://cookbook.chromadb.dev/core/collections/#collection-properties)
3. Select up to **five evidence chunks** from the chosen case for either route. Prioritize the requested sections and include the recorded disposition for outcome questions, even when the summary ranked first. Deduplicate overlapping evidence, resolve source spans through SQLite, and cite the verified case ID, source filename and contributing fields. Report missing or withheld sections as unavailable.

## Uncertain results

| Condition | Response |
| --- | --- |
| Well-formed explicit ID absent from the catalog | Return `Case not found`. End the lookup on the exact route. |
| Malformed ID or multiple distinct case IDs | Ask for a valid ID or for the user to choose one case. |
| Several plausible cases or a score gap below 0.03 | Ask for a case ID, court, date or distinguishing detail. Court and date may still identify several cases. |
| No filtered hits or best distance above 0.30 | Report insufficient matching evidence and invite a more specific question. Keep the user’s explicit filters. |
| Catalog, model or index failure | Return temporary unavailability for the affected route. Exact lookup remains available when its catalog is healthy. |

Calibrate top-k and both thresholds on labeled no-ID questions, ambiguous prompts and weak matches. Measure case and evidence recall, incorrect selections and abstentions, and verify citations on held-out questions. The filtered sample confirms search behavior, while the evaluation set will establish suitable thresholds. [Implementation plan](implementation.md) · [Edge-case tests](edgecases.md)
