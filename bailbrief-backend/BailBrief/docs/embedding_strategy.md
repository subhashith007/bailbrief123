# BailBrief Embedding and Vector Store Strategy

Use **FastEmbed with the CPU ONNX export of `BAAI/bge-small-en-v1.5`** and **one local persistent ChromaDB collection** for semantic search. Keep exact case ID lookup and citation metadata in SQLite. The current dataset has **7,530 chunks across 1,200 cases**, with a maximum formatted length of **135 tokens**. [Architecture](architecture.md) · [Local chunking report](../artifacts/staging/chunking_report.json)

## Embedding options

| Option | Cost, quality and resource trade-offs |
| --- | --- |
| **FastEmbed** | Local CPU inference keeps embedding inputs on the host and avoids per-request charges. The quantized BGE small export produces 384-dimensional vectors and supports 512 input tokens. It fits the corpus’s input lengths and keeps vectors compact. [FastEmbed supported models](https://qdrant.github.io/fastembed/examples/Supported_Models/) |
| Sentence Transformers | Free local inference with broad model choice. PyTorch is the default backend, and ONNX and OpenVINO are available for CPU optimization. Retrieval quality depends on the model and export. FastEmbed provides the required BGE export within the agreed CPU-only stack. [Sentence Transformers inference backends](https://www.sbert.net/docs/sentence_transformer/usage/efficiency.html) |
| API-based embeddings | Hosted models reduce local inference CPU and RAM. Model quality varies by provider, and calls send text to an external service and introduce network latency, quotas or usage charges. Local inference better fits the free-only budget and the privacy requirements for judgment text. [Example embedding API](https://developers.openai.com/api/docs/guides/embeddings) · [Rate limits](https://developers.openai.com/api/docs/guides/rate-limits) |

BAAI reports an MTEB retrieval score of **51.68** for BGE small v1.5 and **53.25** for BGE base v1.5, which uses twice as many vector dimensions. These scores support the size trade-off on general retrieval tasks. Measure the accuracy of the pinned ONNX export on BailBrief’s questions. [BAAI model card](https://huggingface.co/BAAI/bge-small-en-v1.5#evaluation)

## Vector store options

| Option | Fit for BailBrief |
| --- | --- |
| **Persistent ChromaDB** | The local `PersistentClient` stores the collection on disk and supports cosine search and metadata filters in the application process, with zero separate service fees. Keep only the chunk ID and routing fields needed for search. Resolve evidence spans and citations from the matching SQLite catalog. [Chroma persistent client](https://cookbook.chromadb.dev/core/clients/#persistent-client) · [Chroma collections](https://cookbook.chromadb.dev/core/collections/) |
| FAISS | A CPU flat index can perform exact cosine search on normalized vectors and can be saved to disk. The app would manage case metadata, filters and index-to-catalog consistency separately. Exact cosine search is a useful reference for checking approximate search recall. [FAISS indexes](https://github.com/facebookresearch/faiss/wiki/Faiss-indexes) · [Index I/O](https://github.com/facebookresearch/faiss/wiki/Index-IO%2C-cloning-and-hyper-parameter-tuning) |
| Qdrant | The Python client supports persistent local mode, and server deployments offer indexed payload filtering and storage tuning. Local mode is a viable alternative. A separate server or hosted cluster adds operational or network dependencies for this small corpus. [Qdrant local mode](https://github.com/qdrant/qdrant-client#local-mode) · [Qdrant indexing](https://qdrant.tech/documentation/indexing/) |

## Build and verification plan

- Generate vectors offline in bounded CPU batches. Pin the model and library versions and match the tokenizer revision in the chunking report. Store one finite 384-dimensional vector per chunk and configure the collection for cosine distance. Verify counts and chunk-to-catalog links after reopening the snapshot. Use the same model and its query and passage formatting conventions for retrieval. [Implementation plan](implementation.md)
- The raw float32 vectors total about **11.0 MiB**. Peak memory also includes the ONNX session, Chroma graph and buffers, SQLite, and the web process. On Render’s **512 MB RAM and 0.1 CPU** free plan, use one worker and initialize one ONNX session and Chroma client only on the semantic path. Package the prebuilt index and matching catalog with the deployment because runtime filesystem changes are lost on restart or redeploy. [Render compute plans](https://render.com/docs/compute-plans) · [Render filesystem behavior](https://render.com/docs/free#local-files-lost-on-redeploy)
- Measure case and evidence recall on labeled questions, verify source citations, and compare Chroma’s results with exact cosine search on the same vectors. Measure peak memory at startup, first semantic request and under concurrent traffic. Measure cold and warm latency separately against the **under-five-second warm target**. Memory fit and retrieval quality remain to be verified. [Edge-case tests](edgecases.md)
