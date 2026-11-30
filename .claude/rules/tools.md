---
paths: ["src/copiloto/tools/**"]
---

# Tool rules

## Registry

The three tools are `buscar_normativo`, `consultar_catalogo`, and `registrar_crm`. A fourth requires explicit approval. Governance uses HTTP routes and CI artifacts.

## Contracts

Keep schemas in `schemas.py` with Pydantic v2 and `model_config = ConfigDict(extra='forbid')`. Reject unknown fields so schema correction remains measurable. Type both inputs and outputs.

## Reads and writes

`buscar_normativo` and `consultar_catalogo` are reads and execute directly. `registrar_crm` proposes a write and requires human approval via the graph's `interrupt()`. Use an idempotency key to prevent duplicate records on retries.

## Errors

Use backoff and the circuit breaker in `resiliencia.py` for network failures. Return typed errors to the graph. Keep tool functions deterministic over validated inputs, without hidden side effects, global state, or LLM calls.

## Dispatch and correction

`registro.py` alone converts model calls into execution. It validates inputs using the tool's Pydantic model and returns `ResultadoDeTool` with typed output or `ErroDeTool`. Model-originated validation errors stay inside this contract.

Return JSON identifying the field, received value, and permitted values. Read `max_autocorrecao` from `[grafo]`. Retry schema failures within the configured limit. Execution failures on valid arguments follow the system error path.
