# BCB Regulatory Copilot — implementation briefing

> Read this portfolio implementation record before editing. Prefer the simpler implementation when two approaches meet the requirement. Ask before adding a dependency. A technical reviewer is the intended reader, so explain each inclusion and exclusion. The plan below preserves original decisions and records later corrections in section 15.

## 1. Objective

Answer questions about BCB regulations with the **regulation, article, and current status**. Verify the citation in code before delivery.

The agent receives a question over an n8n webhook or REST API, retrieves relevant passages with hybrid search and reranking, queries a SQL catalog for status, and answers with a citation. A proposed CRM write requires human approval.

**Autonomy level 2.** The agent reads and proposes. Every external mutation requires confirmation. It retrieves and cites sources, with legal interpretation, opinions, and compliance determinations outside scope.

Four properties motivate the design:

1. A reference such as *"o que diz a Resolução 4.658?"* calls for exact matching of `4.658` versus `4.568`. A conceptual query such as *"requisitos para contratação de computação em nuvem"* calls for semantic matching. Hybrid retrieval and reciprocal rank fusion address both needs.
2. Annotated regulation and article targets make retrieval measurable with `recall@k` and `MRR`.
3. Code can reject a citation absent from the retrieved passages. This deterministic check is separate from correctness judgments that require stronger evidence.
4. The corpus is free, public, substantive, and written in Portuguese. Use the source material directly and keep the indexed corpus free of personal data.

## 2. Scope exclusions

| Excluded | Reason |
|---|---|
| CrewAI | A bounded eight-node graph is sufficient for this workflow. Conversational multi-agent coordination would add cost and complexity. |
| LlamaIndex | The retrieval responsibilities are already handled by LangGraph and project retrievers. |
| LangChain agents and chains | The design requires a bounded state machine. The original plan used `langchain-core` only for document and retriever types. |
| Pinecone and Weaviate | The vector adapter is the portability boundary. Extra hosted services add cost. |
| Fine-tuning | Citation traceability and retrieval are the objectives. |
| Product frontend and React | Swagger UI is sufficient to demonstrate the API. |
| AKS and Kubernetes | Container Apps provides horizontal autoscaling and scale-to-zero without a cluster to operate. |
| Multi-tenant authentication and OAuth | The original design used one API key header. Full authentication is separate work. |
| Local models larger than 3B | A 7B model would consume the 8 GB development budget. The portability plan uses `qwen2.5:3b`. |
| Legal interpretation | The agent presents sources and the status recorded by those sources. |
| MCP server | No other AI host needs these tools. |
| HTTP client for a governance platform | A genuine integration requires a published GABBI contract. Phase 9 labels the exported format as inferred. |
| Governance RBAC and multiple users | These responsibilities belong to an inventory consumer. |
| Model registry and drift detection | This scope uses a static corpus and pretrained models. |
| A fourth tool for governance | Governance is exposed through endpoints and CI artifacts. The agent cannot write or consult its own assessment through a tool. |

Document these choices for the portfolio review.

### 2.1 Offline panel

The phase 9 `painel.html` is an evidence artifact generated from measured data by Python. A single self-contained file opens offline and requires no React, build, CDN, CSS framework, or new dependency. The product UI remains Swagger. Reevaluate scope if rendering the evidence requires a new UI dependency.

## 3. Stack

The target was free tooling, 8 GB RAM, and CPU only.

| Layer | Choice | Rationale |
|---|---|---|
| Language | Python 3.11+ | |
| Orchestration | LangGraph | Typed `StateGraph`, checkpoints, and `interrupt()` for HITL |
| Primary LLM | Groq free tier | OpenAI-compatible API. The original portability design anticipated Azure OpenAI via endpoint configuration. The project replaced GitHub Models after the recorded July 30, 2026 closure. See section 15. |
| Local portability | Ollama with `qwen2.5:3b` (about 2 GB) | Fit the memory budget and demonstrate the planned open model path |
| Embeddings | FastEmbed, ONNX/CPU, about 130 MB | Local reindexing |
| Sparse search | `rank_bm25` | Pure Python |
| Reranking | FlashRank, about 34 MB | Local cross-encoder within the memory budget |
| Vector storage | Local Chroma and Azure AI Search adapter | Provider boundary |
| State and catalog | SQLite for development, PostgreSQL in original Azure plan | LangGraph checkpointer interface. See revised section 15. |
| API | FastAPI and `httpx` | |
| Contracts | Pydantic v2 | |
| Workflow | Self-hosted n8n in Docker | Avoid hosted workflow fees |
| Observability | Langfuse Cloud free tier | The documented self-hosted v3 stack requires ClickHouse, Redis, and MinIO |
| Tests | pytest and Ruff | |
| Deploy | Azure Container Apps with scale-to-zero | The original plan targeted zero charges within the service allowance |
| CI/CD | GitHub Actions | Public repository CI |

Ask before adding a dependency beyond the approved list.

### 3.1 Development machine

During development, use Python, embedded Chroma, and SQLite locally. The full Compose stack has four services and exceeds the intended development footprint. Start n8n and the mock CRM for a demo, then stop them. Load one ONNX model at a time. FastEmbed and FlashRank share CPU `onnxruntime`. GPU variants fall outside the plan.

### 3.2 LLM provider interface

The original plan proposed one interface and three implementations for OpenAI-compatible hosted inference and Ollama portability. Section 15 records implementations actually present.

```
src/copiloto/llm/provedor.py     # Protocol: gerar(mensagens, tools) -> RespostaLLM
                ├── groq.py             # default free-tier provider
                ├── azure_openai.py     # planned endpoint and header variation
                └── ollama.py           # planned qwen2.5:3b portability path
```

Select with `LLM_PROVIDER` in `.env`. The original cross-provider test would run the same case and report measured quality differences after implementing all providers.

## 4. Corpus

### 4.1 Verify before implementation

Verify regulation numbers and API URLs at their source. A prior project saw the federal revenue open data URL change during implementation.

1. Verify the BCB search and JSON endpoints. The confirmed URLs and `verificado_em` are in `config/corpus.toml` under `[fonte]`. Section 15.1 records the contract and pagination requirements.
2. Verify the LLM API. Phase 4 recorded the GitHub Models closure on 2026-07-30 and moved the primary provider to `https://api.groq.com/openai/v1`.
3. Select 20–40 related regulations on cybersecurity, cloud, and business continuity to keep evaluation coherent.
4. Record type, number, year, URL, topic, and current or revoked status for each regulation in `config/corpus.toml`.

Report the verification before advancing to phase 2.

### 4.2 Extraction requirements

1. Preserve article, paragraph, and item metadata. Split by article structure so passages remain citable.
2. Store validity status in SQL and test revoked regulations.
3. Verify accents such as `Ç`, `Ã`, and `É` in phase 1 before indexing.
4. The original normalization plan covered HTML and PDF, using at least one fixture per format before corpus processing.
5. Index each document's own text without recursively following references.
6. Vectorize child paragraphs and give the LLM the parent article for sufficient context.

## 5. Repository layout

```
copiloto-normativo/
├── CLAUDE.md                       # project conventions (see §11)
├── README.md                       # portfolio (phase 8)
├── pyproject.toml
├── .env.example
├── .gitignore                      # ignore /data, /indices, and .env
├── .claude/
│   ├── settings.json
│   ├── hooks.json                  # Ruff on PostToolUse
│   ├── rules/
│   │   ├── recuperacao.md          # paths: ["src/copiloto/recuperacao/**"]
│   │   ├── tools.md                # paths: ["src/copiloto/tools/**"]
│   │   └── grafo.md                # paths: ["src/copiloto/grafo/**"]
│   └── skills/
│       ├── rodar-evals/SKILL.md
│       ├── deploy-azure/SKILL.md
│       └── gerar-painel-governanca/SKILL.md
├── config/
│   ├── corpus.toml                 # regulations and validity status
│   ├── parametros.toml             # k, thresholds, max_steps, and RRF weight
│   └── governanca.yaml             # AI system record (phase 9)
├── docs/
│   ├── GOVERNANCA_IA.md            # standards: NIST AI RMF, ISO 42001, EU AI Act
│   └── GABBI_READY.md              # appendix: mapping to NEXT.AI / GABBI
├── src/copiloto/
│   ├── ingestao/
│   │   ├── coleta.py               # download with retry and backoff
│   │   ├── extracao.py             # HTML/PDF -> text with article structure
│   │   ├── chunking.py             # article parent and child chunks
│   │   └── indexacao.py            # Chroma + BM25 + catálogo SQL
│   ├── recuperacao/
│   │   ├── denso.py                # fastembed + Chroma
│   │   ├── esparso.py              # BM25
│   │   ├── fusao.py                # RRF
│   │   ├── rerank.py               # FlashRank
│   │   ├── retriever.py            # coordinates retrieval
│   │   └── adapters/
│   │       ├── base.py             # vector adapter Protocol
│   │       ├── chroma.py
│   │       └── azure_ai_search.py
│   ├── tools/
│   │   ├── schemas.py              # Pydantic, extra='forbid'
│   │   ├── buscar_normativo.py
│   │   ├── consultar_catalogo.py
│   │   └── registrar_crm.py
│   ├── grafo/
│   │   ├── estado.py               # typed AgentState
│   │   ├── nos.py
│   │   ├── guardrails.py           # input, output, and citation checks
│   │   └── grafo.py                # StateGraph + checkpointer
│   ├── llm/
│   │   ├── provedor.py
│   │   ├── groq.py
│   │   ├── azure_openai.py
│   │   └── ollama.py
│   ├── resiliencia.py              # backoff, circuit breaker, idempotency
│   ├── governanca/                 # phase 9
│   │   ├── ficha.py                # Pydantic v2 — typed system record
│   │   ├── inventario.py           # discovers implemented systems
│   │   ├── coerencia.py            # declared vs measured
│   │   ├── metricas.py             # metrics from evaluation and Langfuse
│   │   ├── exportador.py           # inventario.json + painel.html
│   │   └── rotas.py                # APIRouter /governanca/*
│   ├── api/
│   │   ├── main.py
│   │   └── rotas.py                # /perguntar, /aprovar, /saude
│   └── observabilidade/tracing.py  # Langfuse
├── evals/
│   ├── golden.jsonl                # 40 questions with expected regulations and articles
│   ├── rodar.py
│   └── metricas.py                 # recall@k, MRR, faithfulness
├── crm_falso/main.py               # minimal FastAPI mock CRM
├── n8n/workflow-triagem.json
├── infra/
│   ├── Dockerfile
│   ├── docker-compose.yml
│   └── main.bicep
├── .github/workflows/
│   ├── ci.yml
│   └── deploy.yml
├── data/                           # gitignored
└── tests/
```


Phases own the paths below and extend tests alongside the code. Ask before adding a path outside the approved layout.

| Path | Owning phase |
|---|---:|
| `CLAUDE.md`, `.claude/settings.json`, `.claude/hooks.json`, `.claude/rules/` | 0 |
| `pyproject.toml`, `.env.example`, `.gitignore` | 0 |
| `ingestao/extracao.py`, `ingestao/chunking.py` | 1 |
| `ingestao/coleta.py`, `ingestao/indexacao.py`, `resiliencia.py`, `config/corpus.toml` | 2 |
| `recuperacao/`, `config/parametros.toml`, `evals/golden.jsonl` | 3 |
| `tools/`, `llm/` | 4 |
| `grafo/` | 5 |
| `api/`, `crm_falso/`, `n8n/`, `infra/docker-compose.yml` | 6 |
| `observabilidade/tracing.py`, `evals/rodar.py`, `evals/metricas.py`, `.github/workflows/ci.yml`, `.claude/skills/rodar-evals/` | 7 |
| `infra/Dockerfile`, `infra/main.bicep`, `.github/workflows/deploy.yml`, `.claude/skills/deploy-azure/`, `README.md` | 8 |
| `config/governanca.yaml`, `src/copiloto/governanca/`, `docs/GOVERNANCA_IA.md`, `docs/GABBI_READY.md`, `.claude/skills/gerar-painel-governanca/` | 9 |
| `tests/` | Every phase |

## 7. Tool contracts

The plan requires three tools. Ask before adding a fourth. Original design names appear below. See the runtime tool registry for implemented names.

| Tool | Requirement | Design |
|---|---|---|
| `buscar_normativo` | RAG, embeddings, reranking, context window | Return passage, regulation, article, and score |
| `consultar_catalogo_normas` | SQL | Return complete and exact metadata, such as currently applicable cloud regulations |
| `registrar_consulta_crm` | REST, webhooks, CRM | Human approval before write |

Use the contract in section 2.1 of `ENGENHARIA_DE_SISTEMAS_IA_ESPECIFICACAO.md`. A CRM write requires `idempotency_key` derived from `thread_id + passo + argumentos` to prevent duplicate records during retry. Keep governance on HTTP and CI surfaces so the agent cannot use a tool to audit itself.

## 8. Guardrails

- **Input.** Detect CPF, email, and phone patterns before tracing and detect attempts to override system instructions. Keep the input check on the public-corpus workflow.
- **Output.** Parse citations such as `Resolução X, art. Y` and validate each against retrieved passages from the current run. Reject an orphan citation and retry within the configured limit of two attempts. The fallback remains *"não encontrei base normativa para isso"*.
- **Status.** A citation to text marked `status_vigencia = 'revogada'` must carry an explicit warning. Test this behavior.

## 9. Evaluation

The original plan in section 4.2 of `ENGENHARIA_DE_SISTEMAS_IA_ESPECIFICACAO.md` defined these layers. The implemented CI runs deterministic checks. Retrieval and judge runs depend on a corpus or provider.

| Layer | Measurement | Planned environment |
|---|---|---|
| 1 — Deterministic | Valid schema, citation present in context, token budget, tool HTTP 200 | CI on pushes |
| 2 — Retrieval | `recall@5` and `MRR` against `golden.jsonl` | CI in the draft |
| 3 — LLM judge | Faithfulness, relevance, and tool selection | Manual provider call |

The draft specifies 40 questions with expected regulations and articles. Include five no-answer questions, three revoked-regulation questions, and three exact SQL catalog questions.

## 10. Azure deployment plan

The recorded deployment gates require separate operator authorization and live verification when used.

1. Create the free account and confirm the applicable allowance. Container Apps targets scale-to-zero within the portfolio budget.
2. The original `infra/main.bicep` design used Container Apps, a registry, and PostgreSQL Flexible Server's planned 12-month free tier. If unavailable, use a persistent SQLite volume and document the result. See the resolved storage and registry decisions in section 15.
3. Use `min_replicas = 0`.
4. Supply secrets through Container Apps secrets. Keep plaintext secrets outside versioned Bicep.
5. Use OIDC in `deploy.yml`.
6. After an authorized first deploy, check Cost Analysis for the expected R$0 and record evidence.
7. Configure a R$5 budget notification.

## 11. Working conventions

Keep `CLAUDE.md` under 200 lines as described in `how-to-CLAUDE.md`.

- Report counts, `LIMIT 3`, or IDs in chat. Keep embeddings, chunks, and passages out of chat.
- Develop against three regulations. Start full-corpus work after the thin slice passes.
- Make focused changes. Share only the last traceback line for errors.
- Use one phase per session. Commit and report in up to five lines.
- Ask before adding dependencies or paths outside section 5.
- Develop without launching all Docker Compose services.
- Ignore `/data` and `.env` in Git.
- Use path-scoped module rules under `.claude/rules/` and multistep skills under `.claude/skills/`.

## 12. Portfolio role coverage

This table records the originally proposed mapping. Phase 9 confirmed that the Azure OpenAI and Ollama provider modules were never implemented, and live cost per request remains unmeasured.

| Requirement | Planned evidence | Phase |
|---|---|---|
| Agents and LLM systems | `src/copiloto/grafo/` | 5 |
| Workflow orchestration | LangGraph and n8n | 5, 6 |
| Cloud deployment, monitoring, scaling | `infra/main.bicep`, Container Apps, Langfuse | 7, 8 |
| REST API | `src/copiloto/api/` | 6 |
| Webhooks | `n8n/workflow-triagem.json` | 6 |
| CRM integration | `tools/registrar_crm.py` and `crm_falso/` | 4, 6 |
| SQL | `tools/consultar_catalogo.py` | 2, 4 |
| Python | Throughout the project | All |
| LangGraph | `src/copiloto/grafo/` | 5 |
| n8n | `n8n/` | 6 |
| LangChain | `langchain-core` types and retriever | 3 |
| RAG chunking | `ingestao/chunking.py`, parent and child by article | 1, 2 |
| Embeddings | `recuperacao/denso.py`, FastEmbed | 2 |
| Reranking | `recuperacao/rerank.py` and ablation | 3 |
| Context window | `config/parametros.toml` and context budget | 3, 5 |
| Chroma | `recuperacao/adapters/chroma.py` | 2 |
| Azure AI Search | `recuperacao/adapters/azure_ai_search.py` | 3 |
| OpenAI-compatible interface and Azure OpenAI | `llm/groq.py` and planned `llm/azure_openai.py` | 4 |
| Open model via Ollama | Planned `llm/ollama.py` with `qwen2.5:3b` | 4 |
| End-to-end architecture | Adapters, providers, resilience, evaluation, CI/CD | All |
| System record and risk classification | `config/governanca.yaml`, `docs/GOVERNANCA_IA.md` | 9 |
| Inventory | `governanca/inventario.py`, `/governanca/inventario` | 9 |
| Verified governance controls | `governanca/coerencia.py` and CI discrepancy test | 9 |
| Observability and monitoring | Langfuse, `/governanca/metricas`, and panel | 7, 9 |
| Value and ROI per request | `governanca/metricas.py`, estimated manual comparison and planned trace measurement | 9 |
| NIST AI RMF, ISO/IEC 42001, EU AI Act, LGPD | `docs/GOVERNANCA_IA.md` | 9 |
| CrewAI, LlamaIndex, Pinecone, Weaviate | Scope choices in section 2 | — |

## 13. Initial parameters

Initial `config/parametros.toml` from the plan:

```toml
[recuperacao]
k_denso          = 30      # vector search candidates
k_esparso        = 30      # BM25 candidates
k_rrf            = 60      # reciprocal rank fusion constant
k_final          = 5       # passages passed to the LLM after reranking
score_minimo     = 0.5     # drop scores below this value

[grafo]
max_passos       = 8       # hard loop limit
max_autocorrecao = 2       # schema repair attempts before fallback

[llm]
temperatura      = 0.0     # deterministic sampling for the regulatory domain
max_tokens_ctx   = 8000    # context budget

[evals]
faithfulness_min = 0.95
relevancia_min   = 0.85
erro_tool_max    = 0.02
recall_5_min     = 0.80
```


Configuration changes should require no Python edits. Evaluation thresholds come from section 4.2 of `ENGENHARIA_DE_SISTEMAS_IA_ESPECIFICACAO.md` and are fixed. Retrieval settings are starting points. Let the phase 3 measurements drive revisions, and document them.

## 14. Operator steps

1. Open `copiloto-normativo` in VS Code and put this file in the project root.
2. Ask Claude Code to read `BRIEFING_COPILOTO_NORMATIVO.md` and execute phase 0.
3. Work one phase per session. Review the diff, run pytest, commit, and close the session before starting the next phase.
4. Before phase 2, confirm the BCB endpoint, LLM endpoint, and corpus list in section 4.1.
5. Before any authorized phase 8 deployment, set up the Azure account and budget notification. After deploying, check Cost Analysis and save evidence.
6. Before phase 9, reread the SPREAD material in section 15 and check the NEXT.AI and GABBI terminology.
7. After phase 9, rehearse the coherence check. Change `max_passos` in `parametros.toml`, observe the failing test, restore the value, and observe it passing.

## 15. Resolved questions and implementation corrections

1. **BCB endpoint.** Resolved in phase 2 and rechecked on 2026-09-10. `api/conteudo/app/normativos/exibenormativo?p1=<type>&p2=<number>` returns `conteudo[]` with `Texto`, `Revogado`, and `Data`. The catalog takes status from the source. The curation-only search endpoint `api/search/app/normativos/buscanormativos` expects `querytext`, `startrow`, and `rowlimit`. Missing parameters yielded HTTP 500 with Latin-1 HTML. Both URLs and the verification date appear in `config/corpus.toml`. The `rede` tests in `tests/test_coleta.py` check the live contract.
2. **GitHub Models.** Resolved in phase 4 on 2026-09-10. The project record reports that GitHub Models' playground, catalog, and inference API ended on 2026-07-30. Groq became the primary provider through an OpenAI-style API and a free tier without a card. Only `llm/groq.py` changed because callers depend on `llm/provedor.py`'s `Protocol`.
3. **Azure PostgreSQL and registry.** Resolved in phase 8 on 2026-09-11. The original record found that trial eligibility was checked in the portal, the benefit was limited to 12 months, and the existing `SqliteSaver` would require an extra package to migrate. The fallback mounts SQLite on Azure Files at `/mnt/estado`. Set `maxReplicas: 1` because reliable SQLite locking across machines is unavailable on that SMB layout. The public package moved to GHCR because Azure Container Registry charged for its Basic tier and offered no free tier at that point.
4. **SPREAD public descriptions.** Rechecked in phase 9 on 2026-09-11. Direct access to `spread.com.br/next-ai/` presented `sgcaptcha`. The check used indexed public descriptions and left the challenge alone. The descriptions supported Strategy & Alignment, Governance & Compliance, Operations, Observability & Monitoring, and Value Generation, plus inventory, policy, monitoring, compliance, and ROI. `docs/GABBI_READY.md` describes the verification method and inferred mapping.

Verify each dependency before using it and report results before proceeding.

**Phase 9 correction.** The operator approved an inventory of actual implementations. `azure_openai.py` and `ollama.py` never existed, and `api/main.py::provedor_do_ambiente` rejects those provider selections. `governanca/inventario.py` finds only `groq` and `eval-judge/camada-3`. The system record marks the other two as `implementado: false`.

## 16. AI governance layer

This layer consolidates autonomy, scope choices, deterministic citation validation, evaluation thresholds, and trace measurement into a system record and inventory. CI checks that the declarations match the implementation.

### 16.1 Original inventory and discovered inventory

| Planned system | Source | Purpose |
|---|---|---|
| `copiloto/groq` | `llm/groq.py` | Primary |
| `copiloto/azure-openai` | `llm/azure_openai.py` | Planned provider with a different cost profile |
| `copiloto/ollama-qwen2.5-3b` | `llm/ollama.py` | Planned local open model with a different risk profile |
| `eval-judge/camada-3` | `evals/rodar.py` | LLM that evaluates LLM output |

The evaluator has its own supplier, cost, failure modes, and impact on release decisions. Inventory it as a separate system. `inventario.py` scans implemented code. The other two proposed providers remain explicitly unimplemented per section 15.

### 16.2 `config/governanca.yaml`

Use NIST AI RMF's GOVERN, MAP, MEASURE, and MANAGE functions:

- `identificacao` records ID, name, version, owner, contact, and registration date.
- `proposito` records description, domain, audience, and prohibited legal interpretation, opinion, or compliance use.
- `classificacao_risco` records the project's stated EU AI Act classification and rationale.
- `autonomia` documents level 2, independent actions, and the approval path for CRM writes.
- `modelos[]` describes provider, model, supplier, hosting, and role (primary, fallback, or judge).
- `dados` records the public corpus, absence of indexed PII, LGPD basis, and retention.
- `limites_operacionais` mirrors `parametros.toml` and is verified by `coerencia.py`.
- `controles[]` records ID, input or output, whether the check is deterministic, and the test path.
- `metricas` records evaluation thresholds and their measurements.
- `incidentes` records the fallback *"não encontrei base normativa para isso"*.
- `ciclo_de_vida` records status, last assessment date, and reassessment triggers.

Validate the record in `ficha.py` with Pydantic v2 and `extra='forbid'`.

### 16.3 Coherence checks

| Check | Declared | Source of truth |
|---|---|---|
| Operating limits | `governanca.yaml` | `[grafo]` and `[llm]` in `parametros.toml` |
| Evaluation thresholds | `governanca.yaml` | `[evals]` in `parametros.toml` |
| Inventoried models | `governanca.yaml` | Implemented providers and judge |
| Controls with evidence | `controles[].teste` | Existing test that passes |

`GET /governanca/coerencia` returns 200 with an empty discrepancy list or 409 with differences. `tests/test_coerencia.py` fails CI when discrepancies appear.

### 16.4 Endpoints

Mount an `APIRouter` in `api/main.py`.

- `GET /governanca/ficha` returns the validated record.
- `GET /governanca/inventario` returns implemented systems.
- `GET /governanca/metricas` reports evidence for faithfulness and `recall@5` and labels unavailable cost per request, p95 latency, orphan citation rate, and HITL approval ratio.
- `GET /governanca/coerencia` returns the coherence result.

### 16.5 Offline panel

`exportador.py` emits `inventario.json` in the inferred platform format and a self-contained `painel.html`. It uses `string.Template` to assemble real data without a UI stack. The panel displays the inventory, metrics, coherence, and record version history offline.

### 16.6 ROI evidence

The original plan proposed measuring actual per-query cost from Langfuse traces. The implemented governance layer labels this metric unavailable pending read integration. The assumed time for a manual search is presented as an estimate in the panel. Keep assumptions and measurements explicit.

### 16.7 Governance documentation

- `docs/GOVERNANCA_IA.md` provides the neutral mapping to NIST AI RMF, ISO/IEC 42001, EU AI Act, and LGPD.
- `docs/GABBI_READY.md` maps artifacts to the five NEXT.AI pillars and publicly described GABBI capabilities, including inventory, policies and roles, monitoring, and ROI. It labels the mapping as inferred. A production integration would require an official contract.
