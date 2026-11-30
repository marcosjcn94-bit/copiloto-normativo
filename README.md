# BCB Regulatory Copilot

An auditable retrieval system for questions about Banco Central do Brasil (BCB) regulations. It returns the regulation, article, and current status in Portuguese. A deterministic validator checks the cited article against retrieved context before releasing the answer. The corpus covers cybersecurity, cloud computing, continuity, and operational risk.

In the recorded retrieval ablation, hybrid search with reranking and regulation-level scoping reached **0.844 recall@5 and 0.694 MRR**, compared with **0.625 and 0.511** for vector-only retrieval. The evaluation covered 32 Portuguese questions with annotated relevant passages. [Ablation](evals/ablacao.md)

## Reproduce

From the repository root in PowerShell, with Python 3.11–3.13 installed:

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -e ".[dev]"
.venv\Scripts\python.exe -m pytest -m "not rede and not corpus"
.venv\Scripts\python.exe evals/rodar.py --camada 1
```

The default test and deterministic evaluation commands require neither a provider key nor a downloaded corpus. The evaluator records checks it skips and rewrites the local files under `evals/`. For a complete local run, copy `.env.example` to `.env`, set `GROQ_API_KEY` locally, then run:

```powershell
Copy-Item .env.example .env
# Set GROQ_API_KEY in .env before starting the API.
.venv\Scripts\python.exe -m copiloto.ingestao.indexacao
.venv\Scripts\python.exe -m uvicorn copiloto.api.main:criar_app --factory --port 8000
```

Indexing downloads the public BCB corpus and model artifacts. The API documents its routes at `http://localhost:8000/docs`. Run the retrieval ablation after indexing with `.venv\Scripts\python.exe evals/ablacao.py`. The corpus configuration documents 22 regulations, including six revoked regulations intentionally included so queries can distinguish in-force and revoked text. The project recorded 344 articles.

## Design

- Hybrid retrieval combines FastEmbed/ONNX vector search, BM25, reciprocal rank fusion, and FlashRank reranking. SQLite supplies exact catalog metadata such as regulation status.
- LangGraph controls the retrieval and tool loop. FastAPI validates requests, and an optional n8n workflow drives human approval before a proposed write to the mock CRM. SQLite checkpoints retain approval state and idempotency keys protect repeated writes.
- The governance layer exposes model inventory, configuration coherence, and measurement provenance. The optional offline HTML export summarizes the same evidence. Azure Bicep defines a scale-to-zero deployment option. Live provider or cloud charges depend on the services, quotas, and deployment used.

## Evidence

- [Report and limitations](REPORT.md)
- [Retrieval ablation](evals/ablacao.md) and [parameter sweep](evals/varredura.md)
- [Operational governance](docs/GOVERNANCA_IA.md) and [architecture source](docs/diagramas/arquitetura.architecture.json)

The system supports retrieval and citation checking. Legal interpretation, compliance certification, and a production availability guarantee are outside the demonstrated scope. Model instructions, regulatory text, evaluation inputs, and stable API fields retain their original Portuguese.

## License

The [MIT license](LICENSE) covers the original source code and documentation. Regulatory text, data and exports, the contents of `evals/golden.jsonl`, and the generated diagrams under `docs/diagramas/` are outside this license. Data, images, PDFs, model weights, and other third-party materials retain their applicable terms.
