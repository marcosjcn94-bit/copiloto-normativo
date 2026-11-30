---
paths: ["src/copiloto/observabilidade/**", "evals/**"]
---

# Observability and evaluation rules

## Tracing availability

A missing Langfuse package, invalid key, or unavailable service falls back to `RastreadorNulo` with a populated `motivo`. The copilot should still answer. `GET /saude` reports the reason. Langfuse is optional via `pip install -e ".[obs]"`. The hermetic test suite and CI omit it.

The SDK constructor can accept bad credentials, and spans then disappear. Check `auth_check` at startup before reporting `ativo: true`.

## Trace fields

Every trace carries `id_sistema` and `versao_ficha`, allowing phase 9 to attribute cost to systems. Use `nao-declarada` if the record version is unavailable. Capture these fields during execution.

Observation types carry different information. `generation` records cost and tokens, `tool` identifies an operation for evaluation, `agent` creates a graph node, and `guardrail` records output validation. Create one tool observation per call, as a sibling of the generation that requested it.

## Trace content

- Record the messages the model received in OpenAI format so reviewers can reconstruct the context.
- Read the sanitized question from state after graph execution. The raw question must stay out of third-party tracing.
- Use counts and names in node summaries. Full regulatory passages are confined to the nested context where appropriate.

## Evaluation provenance

Centralize metric calculations in `evals/metricas.py`. The ablation and phase 7 report must calculate recall@5 the same way.

CI has no corpus because `/data` and `/indices` are ignored. A check requiring that corpus must be marked skipped with the reason. Use `nao_medido` when a metric was unmeasured.

Every stored measurement includes its commit, date, model, and provider. Compare only measurements with enough provenance to interpret differences.

## Long measurements

Parameter sweeps can take tens of minutes. Write each row when it is computed. The first phase 7 sweep lost 20 minutes when a buffered `grep` in the pipeline withheld intermediate output. Use line-buffered filters for long runs and preserve partial artifacts.

## Negative results and settings

Record tested failures with the measured result, including the RRF tie-break in `evals/ablacao.md`. Future sessions can then reuse the evidence. Change `[recuperacao]` settings only when the sweep supports it. Document the measurement beside a changed or retained setting, and label an unverified value accordingly.
