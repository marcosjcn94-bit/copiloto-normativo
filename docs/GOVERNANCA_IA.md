# AI governance for the BCB Regulatory Copilot

The governance design uses public vocabulary from the **NIST AI RMF**, **ISO/IEC 42001**, **EU AI Act**, and **LGPD**. The separate [GABBI mapping](GABBI_READY.md) relates this project to SPREAD's public positioning.

## Check the system record against implementation

The testable premise is that the system record must agree with code and settings whenever the check runs. Differences between `config/governanca.yaml`, `parametros.toml`, and the provider inventory fail CI. The citation guardrail and retrieval ablation use the same evidence-first approach.

```bash
# Change max_passos in config/parametros.toml to a value other than 8.
.venv/Scripts/python.exe -m pytest tests/test_coerencia.py::test_ficha_atual_e_coerente_com_o_codigo
# The test fails.
# Restore the original value.
.venv/Scripts/python.exe -m pytest tests/test_coerencia.py::test_ficha_atual_e_coerente_com_o_codigo
# The test passes.
```

## NIST AI RMF functions

### GOVERN — Accountability and purpose

`config/governanca.yaml::identificacao` and `::proposito` record the owner, contact, domain, and scope boundaries. The graph supports retrieval, citations, and status reporting. Legal interpretation, legal opinions, and compliance decisions are outside scope. See the phase 5 controls in `.claude/rules/grafo.md`.

`::classificacao_risco` records the project's own risk classification as limited risk under its stated EU AI Act rationale. Credit, employment, and justice systems appear in the project's discussion of Annex III. This copilot retrieves and cites text and requires human approval for its external write. The rationale is documented for review.

### MAP — Implemented and planned systems

| System | Role | Evidence |
|---|---|---|
| `groq` | Primary user-facing LLM | `llm/groq.py` |
| `eval-judge/camada-3` | LLM that evaluates model answers | `evals/rodar.py` |
| `azure_openai` | Planned provider | Listed as unimplemented in the record |
| `ollama` | Planned provider | Listed as unimplemented in the record |

The code inventory in `governanca/inventario.py` identifies implemented systems. The evaluation judge has its own purpose, cost, error modes, and reevaluation triggers, although it uses the same provider. `api/main.py::provedor_do_ambiente` rejects requests to use either planned provider.

### MEASURE — Measurement sources

`config/governanca.yaml::metricas` mirrors the thresholds in `parametros.toml::[evals]`. `onde_medido` identifies the corresponding layer of `evals/rodar.py`. `GET /governanca/metricas` reads the last actual run. The ablation and dashboard must use the same calculation for recall@5.

Measured cost per query, p95 latency, orphan citation rate in production, and the HITL approval ratio require a Langfuse read integration. The dashboard labels these metrics as unimplemented and `governanca/metricas.py` records the reason. The phase 3 ablation also records reranking outcomes directly, including a negative result.

### MANAGE — Fallback and reevaluation

`::incidentes` documents the fallback response when the agent lacks sufficient source support. `::ciclo_de_vida` requires reevaluation after a primary-provider change, corpus change, new write tool, or change to external source descriptions cited by the project. [GABBI mapping](GABBI_READY.md)

## Controls with test evidence

| Control | Stage | Deterministic | Test |
|---|---|---|---|
| PII and prompt injection | Input | Yes | `tests/test_guardrails.py::test_tentativa_de_sobrescrever_instrucao_bloqueia_a_entrada` |
| Citation validation | Output | Yes | `tests/test_guardrails.py::test_citacao_orfa_reprova_mesmo_com_artigo_plausivel` |

`governanca/coerencia.py::verificar_controles_com_prova` runs both tests each time `GET /governanca/coerencia` is called. The result reflects that execution.

## LGPD

The index contains public regulatory material. The user's question is the identified PII exposure point. `grafo/guardrails.py::sanear_pergunta` masks CPF, email, and phone patterns before question text enters graph state, traces, or the third-party LLM. `config/governanca.yaml::dados` records the project's legal basis and checkpoint retention policy. The regex controls cover the specified patterns.

## Scope

The governance layer publishes a record, test evidence, and inventory. Integration with a governance platform would require a documented external API. Role-based access for governance consumers, model registry, and drift detection are beyond this prototype's static-corpus, pretrained-model scope.
