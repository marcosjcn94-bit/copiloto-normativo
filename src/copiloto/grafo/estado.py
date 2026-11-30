"""Typed agent state and the serialization needed to resume it.

LangGraph uses a `TypedDict` with declared keys. Nodes update individual
keys and the checkpointer persists them separately.

`Mensagem` is a slotted dataclass. The checkpoint stores its contents as
plain dictionaries so state stays readable if the LLM layer changes. The
conversion is reversible and covered by tests.

Nodes receive the provider, tool registry, and CRM client as dependencies
through `Dependencias`. Keeping connections out of state allows checkpoint
resumption, which is the Phase 5 acceptance criterion.
"""

from __future__ import annotations

from typing import Any, TypedDict

from copiloto.llm.provedor import ChamadaDeTool, Mensagem, Papel


class EstadoDoAgente(TypedDict, total=False):
    """State that passes between graph nodes.

    Conditional edges use `encerramento` to determine when a run ends. An empty
    value keeps the graph running. Terminal values are `respondida`,
    `bloqueada_na_entrada`, `sem_base_normativa`, `limite_de_passos`, and
    `falha_de_tool`.
    """

    # Input
    # Already sanitized by the input guardrail before any LLM node runs.
    pergunta: str  # já saneada — o guardrail de entrada roda antes de qualquer nó de LLM
    pergunta_original: str
    thread_id: str
    achados_pii: list[str]

    # Deliberation
    passo: int
    mensagens: list[dict[str, Any]]
    # Serialized `TrechoCitado` values accumulated during the run
    trechos: list[dict[str, Any]]  # `TrechoCitado` serializado, acumulado por execução

    # Response and validation
    resposta: str
    citacoes: list[str]
    tentativa_resposta: int

    # External write with human approval
    proposta: dict[str, Any] | None
    aprovacao: dict[str, Any] | None
    registro: dict[str, Any] | None

    # Termination
    encerramento: str
    motivo: str


def para_dicionario(mensagem: Mensagem) -> dict[str, Any]:
    """Convert `Mensagem` to the plain dictionary stored by the checkpointer."""
    return {
        "papel": mensagem.papel,
        "conteudo": mensagem.conteudo,
        "chamadas": [
            {"id": c.id, "nome": c.nome, "argumentos": c.argumentos} for c in mensagem.chamadas
        ],
        "id_chamada": mensagem.id_chamada,
    }


def de_dicionario(dados: dict[str, Any]) -> Mensagem:
    """Reconstruct `Mensagem` from the dictionary produced by `para_dicionario`."""
    papel: Papel = dados["papel"]
    return Mensagem(
        papel=papel,
        conteudo=dados.get("conteudo", ""),
        chamadas=tuple(
            ChamadaDeTool(id=c["id"], nome=c["nome"], argumentos=c["argumentos"])
            for c in dados.get("chamadas", ())
        ),
        id_chamada=dados.get("id_chamada"),
    )


def transcricao(estado: EstadoDoAgente) -> list[Mensagem]:
    """Decode the stored conversation into the provider's message type."""
    return [de_dicionario(m) for m in estado.get("mensagens", [])]


def gravar(mensagens: list[Mensagem]) -> list[dict[str, Any]]:
    """Return the conversation in checkpoint format."""
    return [para_dicionario(m) for m in mensagens]
