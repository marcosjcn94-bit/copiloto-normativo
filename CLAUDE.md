# BCB Regulatory Copilot — project conventions

The decision record is `BRIEFING_COPILOTO_NORMATIVO.md`. This file summarizes operating rules. If they conflict, follow the briefing.

## Project scope

Answer questions about BCB regulations with the regulation, article, and status. Code checks the citation before the user receives the answer. The system operates at autonomy level 2. It reads and proposes actions, and every external CRM write requires human approval. Permitted tasks are retrieval, citation, and status reporting. Legal interpretation, opinions, and compliance determinations are outside scope.

## Context management

- Keep regulatory excerpts, chunks, and embeddings out of chat. Report counts, use `LIMIT 3`, or provide only IDs.
- Develop against the three phase 1 regulations. Use the full corpus only after the small pipeline passes.
- Make focused diffs. For an error, share only the last traceback line.
- Work on one phase per session. Commit at closeout and report the result in up to five lines.

## Project rules

- Ask before adding a dependency or a file outside the approved tree. The closed stack and tree appear in briefing sections 3 and 5.
- Develop with a Python process, embedded Chroma, and SQLite. The machine has 8 GB and does not need the full Docker Compose stack for development.
- Load one ONNX model at a time. FastEmbed and FlashRank share CPU `onnxruntime`. GPU variants are outside scope.
- Keep `/data`, `/indices`, and `.env` ignored by Git.
- Put behavior settings in `config/parametros.toml`. Parameter changes should require no Python edits.
- Put module rules in a path-scoped file under `.claude/rules/`. Put multistep routines in `.claude/skills/`.

## Approved stack

Python 3.11–3.13, LangGraph, Groq as primary LLM, Ollama `qwen2.5:3b` as a portability plan, FastEmbed (ONNX/CPU), `rank_bm25`, FlashRank, local Chroma and an Azure AI Search adapter, SQLite for development and PostgreSQL in the original Azure design, FastAPI, `httpx`, Pydantic v2, self-hosted n8n, Langfuse Cloud, pytest, Ruff, Azure Container Apps, and GitHub Actions. The budget requires free CPU tooling within 8 GB of RAM. See the resolved Azure storage decision below.

## Commands

```bash
.venv/Scripts/python.exe -m pytest          # tests
.venv/Scripts/python.exe -m ruff check .    # lint
.venv/Scripts/python.exe -m ruff format .   # format

.venv/Scripts/python.exe evals/rodar.py --camada 1   # CI checks without the corpus
.venv/Scripts/python.exe evals/rodar.py --todas      # adds retrieval and judge; makes provider calls
.venv/Scripts/python.exe evals/ablacao.py            # regenerates evals/ablacao.md
.venv/Scripts/python.exe evals/ablacao.py --varredura # k x score_minimo (~35 min)
```

Langfuse tracing is optional and requires `pip install -e ".[obs]"`. The copilot still answers when the package or `LANGFUSE_*` settings are unavailable. `GET /saude` reports which is absent.

## Code style

- Keep Portuguese domain names such as `buscar_normativo` and `consultar_catalogo`. Use standard English terms such as `chunk`, `rerank`, and `checkpointer`.
- Define Pydantic v2 tool contracts with `extra='forbid'`.
- Use `Protocol` interfaces for LLM providers and vector adapters.
- Use structured logging for production code. Ruff uses line length 100 and `E,F,I,UP,B,SIM`.

## Phases

Follow [execution phases](fases_de_execuçao.md) and require each acceptance check to pass before advancing.

0 setup · 1 thin slice · 2 corpus and SQL catalog · 3 hybrid retrieval · 4 tools · 5 graph, HITL, and guardrails · 6 API, webhook, and mock CRM · 7 observability, evaluation, and CI · 8 Azure deployment and README · 9 AI governance.

## Decisions to verify before dependent work

1. **BCB endpoints.** Resolved in phase 2 and rechecked on 2026-09-10. `exibenormativo` takes type in `p1` and number in `p2`, returning `conteudo[]` with `Texto`, `Revogado`, and `Data`. `buscanormativos` expects `querytext`, `startrow`, and `rowlimit`. URLs live in `config/corpus.toml` under `[fonte]`. The network tests in `tests/test_coleta.py` record the contract.
2. **GitHub Models.** Resolved in phase 4. The original project record says the product ended on 2026-07-30. The primary provider became Groq in `llm/groq.py`.
3. **PostgreSQL free tier.** Resolved in phase 8 on 2026-09-11. The record says Microsoft's regional availability had to be checked in the creation portal and the benefit lasted 12 months. The project used SQLite on Azure Files with `maxReplicas: 1` because of SMB locking. GHCR replaced ACR. See briefing section 10.2 and `infra/main.bicep`.
4. **SPREAD public information.** Rechecked in phase 9 on 2026-09-11. An automated challenge blocked direct access to `spread.com.br/next-ai/`. Indexed public descriptions supported the existing mapping of five pillars and GABBI capabilities. See the inferred-contract note and source method in `docs/GABBI_READY.md`.

Verify and report with evidence before dependent work.

## Phase 9 inventory correction

Briefing section 16.1 anticipated four systems, `groq`, `azure_openai`, `ollama`, and `eval-judge/camada-3`. Only Groq and the evaluation judge are implemented. `api/main.py::provedor_do_ambiente` rejects requests for the other providers. The operator approved inventorying only implemented systems in `governanca/inventario.py` and recording the other two as `implementado: false` in the system record. `pyyaml` was approved as the sole addition to the original stack so `governanca/ficha.py` can load `config/governanca.yaml` into a Pydantic model.
