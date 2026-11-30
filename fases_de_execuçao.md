# Execution phases

Follow the phases in order and require a passing acceptance check before advancing. Close each phase with a commit and a report of up to five lines. Work on one phase per session to keep context and token use bounded. These are the original plan gates. See the README and REPORT.md for the documented evidence.

## Phase 0 — Setup

Set up the virtual environment, dependencies, Git, a public GitHub repository for CI, `CLAUDE.md` (briefing section 11), path-scoped `.claude/rules/`, and the Ruff hook.

**Done when** `python -c "import langgraph, fastembed, flashrank; print('ok')"` runs, the repository exists, and `ruff check .` passes.

## Phase 1 — Thin slice

Download only three regulations. Extract article boundaries, index in Chroma, and run one query.

**Done when** extracted accents are preserved and the retrieved chunk carries the correct article number. Repair text or metadata before continuing if that check fails.

## Phase 2 — Full corpus and SQL catalog

Use idempotent collection with retry and backoff. Skip existing downloads. Build dense and BM25 indexes and the SQL table `normas` with `tipo, numero, ano, data, tema, status_vigencia, url`.

**Done when** `SELECT count(*) FROM normas` agrees with `corpus.toml`, at least one regulation is marked revoked, and a rerun downloads zero existing inputs.

## Phase 3 — Hybrid retrieval

Combine dense search and BM25 through RRF, then rerank with FlashRank. Prepare 40 annotated questions in `evals/golden.jsonl`.

**Done when** a measurement fills out the ablation below. Report the measured effect of reranking, including a negative result if observed.

| Configuration | recall@5 | MRR |
|---|---|---|
| Vector only | | |
| Hybrid (RRF) | | |
| Hybrid with reranking | | |

## Phase 4 — Strict tool contracts

Implement the three tools in briefing section 7 with Pydantic `extra='forbid'`, regex for strings, `ge` and `le` for numbers, and `Literal` for closed choices. Descriptions specify each tool's boundary.

**Done when** a test shows a structured error for invalid input, the model correcting on its second attempt, and fallback on a third failed attempt.

## Phase 5 — Graph, HITL, and guardrails

Build a typed `StateGraph` with `max_steps = 8`, a checkpointer, and `interrupt()` before `registrar_consulta_crm`. Implement the briefing's input and output guardrails.

**Done when** the graph pauses before a write and resumes from a checkpoint after process termination without repeating charged LLM calls.

## Phase 6 — API, webhook, and mock CRM

Expose `/perguntar`, `/aprovar`, and `/saude` through FastAPI. Run `crm_falso` in a separate process. An n8n workflow receives a webhook, calls the agent, and posts the approved result to the CRM.

**Done when** the webhook produces a mock CRM record and a visible trace.

## Phase 7 — Observability, evaluation, and CI

Instrument the full graph with Langfuse. Implement the evaluation layers in `evals/rodar.py` per section 4.2 of `ENGENHARIA_DE_SISTEMAS_IA_ESPECIFICACAO.md`. Run lint, tests, and deterministic evaluation in GitHub Actions.

Include `id_sistema` and `versao_ficha` on each trace. These fields connect the phase 9 inventory to cost by system. Adding them in `tracing.py` when the traces are generated avoids reprocessing.

**Done when** CI passes, a trace shows latency, tokens, and cost by node with both fields, and the evaluation records faithfulness of at least 0.95 and tool-validation error rate of at most 0.02, or documents any missed target.

## Phase 8 — Azure deployment and portfolio README

The original deploy plan used scale-to-zero Container Apps, Key Vault or Container App secrets, and GitHub Actions via `deploy.yml`.

**Done when** a public endpoint answers `/saude`, the Azure portal confirms R$0 cost, and the portfolio README presents the ablation, scope boundaries, and role-coverage table. A deployment or billing claim requires the associated evidence.

## Phase 9 — AI governance

Implement the system record in `config/governanca.yaml`, `governanca/`, `/governanca/*`, an offline panel, and the two documents under `docs/`. See briefing section 16.

**Done when**

1. `GET /governanca/coerencia` returns 200 and zero discrepancies.
2. Changing `max_passos` without updating the record fails the CI check, and reverting passes. Record the reproducible check in the README.
3. `painel.html` opens offline using the latest measured results. The original plan anticipated four systems. Phase 9 found two implemented systems and two planned providers.
4. `docs/GOVERNANCA_IA.md` and `docs/GABBI_READY.md` exist, with the latter documenting that the mapping was inferred.
5. Ruff and pytest pass.
