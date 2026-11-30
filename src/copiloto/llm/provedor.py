"""The shared LLM provider contract from section 3.2 of the briefing.

The `Protocol` lets the graph call `gerar` without depending on a concrete
provider or inheriting a base class. This enabled the provider switch after
the recorded GitHub Models shutdown on 2026-07-30.

The types cover roles, text, tool calls, and usage, which are shared across
OpenAI-style APIs and Ollama. Provider-specific details stay in adapters.

Phase 7 attaches `id_sistema` to traces. Phase 9 uses it to attribute costs
per system. Capturing it at trace time avoids reprocessing traces later.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, runtime_checkable

Papel = Literal["system", "user", "assistant", "tool"]


class ErroDeProvedor(RuntimeError):
    """The provider returned no usable response.

    This covers network failures, HTTP errors, and unexpected response bodies.
    Invalid tool arguments come from the model and are handled separately by
    `tools/registro.py`.
    """


@dataclass(frozen=True, slots=True)
class ChamadaDeTool:
    """A model's request to execute a tool, before argument validation.

    `argumentos` preserves the raw model output. The tool's Pydantic schema
    validates it and supplies feedback for the correction loop.
    """

    id: str
    nome: str
    argumentos: dict[str, Any]


@dataclass(frozen=True, slots=True)
class Mensagem:
    """A conversation message in the format shared across providers."""

    papel: Papel
    conteudo: str = ""
    chamadas: tuple[ChamadaDeTool, ...] = ()
    id_chamada: str | None = None

    @classmethod
    def sistema(cls, conteudo: str) -> Mensagem:
        return cls(papel="system", conteudo=conteudo)

    @classmethod
    def usuario(cls, conteudo: str) -> Mensagem:
        return cls(papel="user", conteudo=conteudo)

    @classmethod
    def assistente(cls, conteudo: str = "", chamadas: Sequence[ChamadaDeTool] = ()) -> Mensagem:
        return cls(papel="assistant", conteudo=conteudo, chamadas=tuple(chamadas))

    @classmethod
    def resultado_de_tool(cls, id_chamada: str, conteudo: str) -> Mensagem:
        """A tool result, including any structured validation error."""
        return cls(papel="tool", conteudo=conteudo, id_chamada=id_chamada)


@dataclass(frozen=True, slots=True)
class EspecificacaoDeTool:
    """A tool's public name, description, and schema for the model.

    This type lives in the LLM layer so the tools can depend on the provider
    contract independently of concrete tools.
    """

    nome: str
    descricao: str
    parametros: dict[str, Any]


@dataclass(frozen=True, slots=True)
class Uso:
    """Token counts for the call, or zero when the provider omits them."""

    tokens_entrada: int = 0
    tokens_saida: int = 0


@dataclass(frozen=True, slots=True)
class RespostaLLM:
    """The response returned to the agent by any provider."""

    conteudo: str = ""
    chamadas: tuple[ChamadaDeTool, ...] = ()
    modelo: str = ""
    id_sistema: str = ""
    uso: Uso = field(default_factory=Uso)
    motivo_parada: str = ""

    @property
    def pediu_tool(self) -> bool:
        return bool(self.chamadas)


@runtime_checkable
class ProvedorLLM(Protocol):
    """Generate a response from conversation messages, optionally with tools.

    `id_sistema` identifies the Phase 9 inventory entry in traces, for example
    `groq`, `azure_openai`, or `ollama`.
    """

    id_sistema: str

    def gerar(
        self,
        mensagens: Sequence[Mensagem],
        *,
        tools: Sequence[EspecificacaoDeTool] = (),
        temperatura: float | None = None,
    ) -> RespostaLLM: ...
