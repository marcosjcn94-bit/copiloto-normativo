---
paths: ["src/copiloto/grafo/**"]
---

# Graph rules

## Autonomy level 2

The agent retrieves source text and proposes actions. Every external mutation requires human confirmation. Permitted answers locate and cite the source. Legal interpretation, legal opinions, and compliance determinations are outside scope.

## State

`estado.py` defines a typed `AgentState` with `TypedDict`. Nodes only add declared keys and return partial state updates.

## Hard limits

`max_passos` and `max_autocorrecao` come from `config/parametros.toml` under `[grafo]`. End with the explicit fallback when either limit is reached. Changing these settings should require only TOML edits.

## Human approval

Use LangGraph's `interrupt()` with a checkpointer. Approval must survive a process restart and resume from the checkpoint. A boolean flag or busy wait is insufficient.

## Guardrails

`guardrails.py` checks input and output. The deterministic citation validator blocks any response citing an article absent from retrieved text. Enforce verifiable constraints in code. Conditional edges choose the next node, keeping nodes from calling each other directly.
