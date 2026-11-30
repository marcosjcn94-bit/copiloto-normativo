"""The `StateGraph`, checkpointer, and conditional edges.

The graph sanitizes input, deliberates, and verifies the answer. It pauses
for human approval before performing an external write.

```
        START
          │
        sanear ──(blocked)───────────────────────────► END
          │
          ▼
   ┌── deliberar ──(insufficient support / step limit)► END
   │      │  ▲
   │      │  └──────────────┬─────────────┐
   │   (proposes write)     │             │
   │      ▼                 │             │
   │   aprovar ── interrupt()             │
   │    │     └──(rejected)──► recusar ───┘
   │    └──(approved)────────► escrever ──┘
   │
   └──(answered)──► verificar ──(passes)─────────────► END
                         └──(fails, retries remain)──► deliberar
```

Nodes write state. Conditional edges determine the next step, so stopping
criteria can change independently of node implementations.

The checkpointer makes `interrupt()` resumable. SQLite persists conversation
state so a restarted process can resume without repeating paid model calls
that already completed.

In Phase 7, `montar_grafo` wraps each node function in its own span before
registering it. This keeps instrumentation in the graph assembly and gives
new nodes the same trace coverage automatically.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.errors import GraphBubbleUp
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from copiloto.grafo.estado import EstadoDoAgente
from copiloto.grafo.nos import (
    Atualizacao,
    Dependencias,
    No,
    ParametrosDoGrafo,
    aprovar,
    carregar_parametros,
    criar_deliberar,
    criar_escrever,
    criar_verificar,
    recusar,
    rumo_apos_aprovar,
    rumo_apos_deliberar,
    rumo_apos_sanear,
    rumo_apos_verificar,
    sanear,
)
from copiloto.observabilidade.tracing import TipoDeObservacao

__all__ = [
    "Dependencias",
    "ParametrosDoGrafo",
    "carregar_parametros",
    "checkpointer_sqlite",
    "compilar",
    "montar_grafo",
]


# Only explicitly allowlisted state updates enter the trace. Regulation
# text, transcripts, and questions are available in the local checkpoint.
# The trace is sent to a third party.
CHAVES_OBSERVAVEIS = (
    "passo",
    "encerramento",
    "motivo",
    "tentativa_resposta",
    "achados_pii",
)


def _observavel(atualizacao: Mapping[str, Any]) -> dict[str, Any]:
    """Summarize the node's decisions without including the text it processed."""
    resumo = {k: atualizacao[k] for k in CHAVES_OBSERVAVEIS if k in atualizacao}
    if "trechos" in atualizacao:
        resumo["trechos_acumulados"] = len(atualizacao["trechos"])
    if "citacoes" in atualizacao:
        resumo["citacoes"] = list(atualizacao["citacoes"])
    if "proposta" in atualizacao:
        resumo["propos_escrita"] = atualizacao["proposta"] is not None
    if "registro" in atualizacao:
        registro = atualizacao["registro"] or {}
        resumo["registrado"] = bool(registro.get("registrado"))
    return resumo


# Observation types reflect node responsibilities. Langfuse can filter
# `sanear` and `verificar` as `guardrail` to measure output rejections.
# `deliberar` is the `agent` that decides and calls tools. The `tool` node
# `escrever` is the only action that reaches outside the process.
TIPO_DO_NO: dict[str, TipoDeObservacao] = {
    "sanear": "guardrail",
    "deliberar": "agent",
    "verificar": "guardrail",
    "aprovar": "span",
    "escrever": "tool",
    "recusar": "span",
}


def _observado(no: No, *, nome: str, deps: Dependencias) -> No:
    """Wrap a node in a span while preserving its signature.

    LangGraph uses `GraphBubbleUp` as a control signal for the `interrupt()` in
    `aprovar`. Human approval pauses are expected control flow and should stay
    out of span error reporting.
    """

    def envolvido(estado: EstadoDoAgente) -> Atualizacao:
        with deps.sessao.no(nome, tipo=TIPO_DO_NO.get(nome, "span")) as observacao:
            try:
                atualizacao = no(estado)
            except GraphBubbleUp:
                observacao.atualizar(output={"pausado": True, "motivo": "aguardando_humano"})
                raise
            except Exception as erro:
                observacao.atualizar(level="ERROR", status_message=str(erro))
                raise
            observacao.atualizar(output=_observavel(atualizacao))
            return atualizacao

    envolvido.__name__ = nome
    return envolvido


def montar_grafo(deps: Dependencias) -> StateGraph:
    """Build the graph without a checkpointer for inspection and diagrams."""
    grafo: StateGraph = StateGraph(EstadoDoAgente)

    for nome, no in (
        ("sanear", sanear),
        ("deliberar", criar_deliberar(deps)),
        ("verificar", criar_verificar(deps)),
        ("aprovar", aprovar),
        ("escrever", criar_escrever(deps)),
        ("recusar", recusar),
    ):
        grafo.add_node(nome, _observado(no, nome=nome, deps=deps))

    grafo.add_edge(START, "sanear")
    grafo.add_conditional_edges("sanear", rumo_apos_sanear, {"deliberar": "deliberar", "fim": END})
    grafo.add_conditional_edges(
        "deliberar",
        rumo_apos_deliberar,
        {"deliberar": "deliberar", "verificar": "verificar", "aprovar": "aprovar", "fim": END},
    )
    grafo.add_conditional_edges(
        "verificar", rumo_apos_verificar, {"deliberar": "deliberar", "fim": END}
    )
    grafo.add_conditional_edges(
        "aprovar", rumo_apos_aprovar, {"escrever": "escrever", "recusar": "recusar"}
    )
    # After the write is resolved, the agent answers the user with the
    # recorded write outcome.
    grafo.add_edge("escrever", "deliberar")
    grafo.add_edge("recusar", "deliberar")
    return grafo


def compilar(deps: Dependencias, *, checkpointer: SqliteSaver) -> CompiledStateGraph:
    """Build a runnable graph with a checkpointer for `interrupt()`."""
    return montar_grafo(deps).compile(checkpointer=checkpointer)


def checkpointer_sqlite(caminho: Path) -> tuple[SqliteSaver, sqlite3.Connection]:
    """Return a file-backed checkpointer and its connection for the caller to close.

    The Phase 6 API serves requests on worker threads. `check_same_thread=False`
    allows workers to share the checkpointer. Returning the connection assigns
    explicit ownership and avoids garbage collection order issues or locked files
    on Windows.

    Azure Files mounts over SMB. SQLite file locking uses fcntl and was observed
    to fail at the initial `setup()` with `database is locked` even without a
    competing process. The `nolock=1` URI parameter relies on the deployment's
    single-process invariant, enforced by `maxReplicas: 1` in Bicep. The parameter
    is harmless in local development.
    """
    caminho.parent.mkdir(parents=True, exist_ok=True)
    conexao = sqlite3.connect(f"file:{caminho}?nolock=1", uri=True, check_same_thread=False)
    checkpointer = SqliteSaver(conexao)
    checkpointer.setup()
    return checkpointer, conexao
