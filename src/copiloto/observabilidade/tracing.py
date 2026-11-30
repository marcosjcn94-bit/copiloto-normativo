"""Langfuse tracing for node latency, token counts and system identity. Tracing is optional
and the application can serve requests when it is unavailable.
"""

from __future__ import annotations

import json
import logging
import os
import re
from collections.abc import Generator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol

from copiloto.llm.provedor import (
    EspecificacaoDeTool,
    Mensagem,
    ProvedorLLM,
    RespostaLLM,
)

logger = logging.getLogger(__name__)

RAIZ_PADRAO = Path(__file__).resolve().parents[3]

# Fallback governance version for deployments
# without a declared system record.
FICHA_NAO_DECLARADA = "nao-declarada"

# Use Langfuse observation types to support
# cost tracking for generation events, filtering
# tool calls during evaluation, and rendering
# the agent graph.
TipoDeObservacao = Literal["span", "agent", "tool", "chain", "retriever", "evaluator", "guardrail"]

# Read only the version within the identification block.
# The original dependency set did not include a YAML parser.
# Line scanning keeps this narrow lookup independent
# of the governance parser.
_VERSAO = re.compile(r"^\s{2,}versao\s*:\s*['\"]?([^'\"#\s]+)")
_IDENTIFICACAO = re.compile(r"^identificacao\s*:")


def versao_da_ficha(raiz: Path = RAIZ_PADRAO) -> str:
    """Read the declared governance version or return the existing fallback identifier."""
    caminho = raiz / "config" / "governanca.yaml"
    try:
        linhas = caminho.read_text(encoding="utf-8").splitlines()
    except OSError:
        return FICHA_NAO_DECLARADA

    dentro = False
    for linha in linhas:
        if _IDENTIFICACAO.match(linha):
            dentro = True
            continue
        if dentro:
            achado = _VERSAO.match(linha)
            if achado:
                return achado.group(1)
            # Left the identification block without finding the version.
            if linha.strip() and not linha.startswith((" ", "\t")):
                break
    return FICHA_NAO_DECLARADA


# Tracing protocol


class Observacao(Protocol):
    """An open span that accepts backend-specific updates."""

    def atualizar(self, **campos: Any) -> None: ...


class Sessao(Protocol):
    """Trace one graph execution. Register the final sanitized state when it becomes available."""

    def no(self, nome: str, *, tipo: TipoDeObservacao = "span") -> Any: ...

    def geracao(self, *, nome: str, modelo: str, id_sistema: str) -> Any: ...

    def registrar(self, **campos: Any) -> None: ...

    def id_do_trace(self) -> str: ...


class Rastreador(Protocol):
    """Open trace sessions and flush pending events. The read-only active flag indicates
    whether the tracker exports observations.
    """

    @property
    def ativo(self) -> bool: ...

    def sessao(self, *, nome: str, thread_id: str, id_sistema: str) -> Any: ...

    def descarregar(self) -> None: ...


# No-op implementation


class _ObservacaoNula:
    __slots__ = ()

    def atualizar(self, **campos: Any) -> None:
        return None


class _SessaoNula:
    __slots__ = ()

    @contextmanager
    def no(
        self, nome: str, *, tipo: TipoDeObservacao = "span"
    ) -> Generator[_ObservacaoNula, None, None]:
        yield _ObservacaoNula()

    @contextmanager
    def geracao(
        self, *, nome: str, modelo: str, id_sistema: str
    ) -> Generator[_ObservacaoNula, None, None]:
        yield _ObservacaoNula()

    def registrar(self, **campos: Any) -> None:
        return None

    def id_do_trace(self) -> str:
        return ""


def sessao_nula() -> Sessao:
    """Default graph session when no tracker is configured."""
    return _SessaoNula()


@dataclass(frozen=True, slots=True)
class RastreadorNulo:
    """Accept tracing calls without exporting observations. This is a supported operating mode."""

    motivo: str = ""
    ativo: bool = False

    @contextmanager
    def sessao(
        self, *, nome: str, thread_id: str, id_sistema: str
    ) -> Generator[_SessaoNula, None, None]:
        yield _SessaoNula()

    def descarregar(self) -> None:
        return None


# Langfuse implementation


@dataclass(frozen=True, slots=True)
class _Observacao:
    """Adapt a Langfuse span to the local interface."""

    span: Any

    def atualizar(self, **campos: Any) -> None:
        try:
            self.span.update(**campos)
        except Exception:  # noqa: BLE001 — trace quebrado não pode quebrar a consulta
            logger.warning("falha ao atualizar observação no trace", exc_info=False)


@dataclass(frozen=True, slots=True)
class _SessaoLangfuse:
    cliente: Any
    raiz: Any

    @contextmanager
    def no(
        self, nome: str, *, tipo: TipoDeObservacao = "span"
    ) -> Generator[_Observacao, None, None]:
        """Record one observation per step for node and tool latency."""
        try:
            gerenciador = self.cliente.start_as_current_observation(name=nome, as_type=tipo)
        except Exception:  # noqa: BLE001
            logger.warning("falha ao abrir span do nó %s", nome)
            yield _Observacao(span=None)
            return
        with gerenciador as span:
            yield _Observacao(span=span)

    @contextmanager
    def geracao(
        self, *, nome: str, modelo: str, id_sistema: str
    ) -> Generator[_Observacao, None, None]:
        """Record a model generation and its token usage."""
        try:
            gerenciador = self.cliente.start_as_current_observation(
                name=nome,
                as_type="generation",
                model=modelo,
                metadata={"id_sistema": id_sistema},
            )
        except Exception:  # noqa: BLE001
            logger.warning("falha ao abrir geração no trace")
            yield _Observacao(span=None)
            return
        with gerenciador as span:
            yield _Observacao(span=span)

    def registrar(self, **campos: Any) -> None:
        """Record the sanitized input and output of the trace."""
        if self.raiz is None:
            return
        try:
            self.raiz.update(**campos)
        except Exception:  # noqa: BLE001
            logger.warning("falha ao registrar entrada/saída no trace")

    def id_do_trace(self) -> str:
        """Return the trace ID so the HTTP response can link to the dashboard."""
        try:
            return str(self.cliente.get_current_trace_id() or "")
        except Exception:  # noqa: BLE001
            logger.warning("falha ao obter o id do trace")
            return ""


class RastreadorLangfuse:
    """Create the Langfuse-backed tracker through the factory, which handles the optional SDK
    dependency.
    """

    ativo = True

    def __init__(self, cliente: Any, *, versao_ficha: str, propagar: Any) -> None:
        self._cliente = cliente
        self._versao_ficha = versao_ficha
        self._propagar = propagar

    @contextmanager
    def sessao(
        self, *, nome: str, thread_id: str, id_sistema: str
    ) -> Generator[Sessao, None, None]:
        """Open a trace with system and governance-version attributes available to child
        observations.
        """
        atributos = {
            "session_id": thread_id,
            "trace_name": nome,
            "metadata": {"id_sistema": id_sistema, "versao_ficha": self._versao_ficha},
            "tags": [f"id_sistema:{id_sistema}", f"versao_ficha:{self._versao_ficha}"],
        }
        # Only catch exceptions while opening the trace.
        # contextlib throws exceptions from the with body back into
        # the generator. Catching them around yield would hide
        # the original exception and could trigger a second yield.
        # Python would then report a context-manager failure
        # in place of the underlying service error.
        # An HTTP 413 returned by the provider previously
        # surfaced as a tracing error through this path.
        try:
            gerenciadores = (
                self._propagar(**atributos),
                self._cliente.start_as_current_observation(name=nome, as_type="span"),
            )
        except Exception:  # noqa: BLE001 — ver docstring do módulo
            logger.warning("trace indisponível nesta execução", exc_info=False)
            yield _SessaoNula()
            return

        propagacao, observacao = gerenciadores
        with propagacao, observacao as raiz:
            yield _SessaoLangfuse(cliente=self._cliente, raiz=raiz)

    def descarregar(self) -> None:
        """Flush queued observations before a short-lived process exits."""
        try:
            self._cliente.flush()
        except Exception:  # noqa: BLE001
            logger.warning("falha ao descarregar o trace")


def abrir_rastreador(
    ambiente: Mapping[str, str] | None = None,
    *,
    raiz: Path = RAIZ_PADRAO,
    release: str = "",
) -> Rastreador:
    """Choose the tracker supported by this environment and record why a no-op tracker is used."""
    amb = ambiente if ambiente is not None else os.environ
    publica = amb.get("LANGFUSE_PUBLIC_KEY", "").strip()
    secreta = amb.get("LANGFUSE_SECRET_KEY", "").strip()
    if not publica or not secreta:
        return RastreadorNulo(motivo="chaves_ausentes")

    try:
        from langfuse import Langfuse, propagate_attributes
    except ImportError:
        # Warn when credentials exist but the SDK is missing.
        # Continue serving requests with tracing disabled.
        logger.warning("LANGFUSE_* definido mas o pacote não está instalado; use .[obs]")
        return RastreadorNulo(motivo="pacote_ausente")

    # Earlier SDK versions used LANGFUSE_HOST. Version 4 prefers
    # LANGFUSE_BASE_URL. Accept either environment variable
    # to preserve existing deployments. Pass the selected URL
    # as base_url to the constructor because host
    # is deprecated in version 4.
    base = amb.get("LANGFUSE_HOST", "").strip() or amb.get("LANGFUSE_BASE_URL", "").strip()
    try:
        cliente = Langfuse(
            public_key=publica,
            secret_key=secreta,
            base_url=base or None,
            environment=amb.get("LANGFUSE_ENVIRONMENT", "").strip() or None,
            release=release or None,
            timeout=int(amb.get("LANGFUSE_TIMEOUT", "10") or 10),
        )
    except Exception as erro:  # noqa: BLE001
        logger.warning("cliente do langfuse não subiu", extra={"erro": str(erro)})
        return RastreadorNulo(motivo="cliente_indisponivel")

    return autenticar(cliente, propagate_attributes, raiz=raiz, host=base)


def autenticar(
    cliente: Any, propagar: Any, *, raiz: Path = RAIZ_PADRAO, host: str = ""
) -> Rastreador:
    """Verify the credentials and return a tracker. Keeping this separate from startup allows
    tests to supply a client.
    """
    try:
        autenticado = bool(cliente.auth_check())
    except Exception as erro:  # noqa: BLE001
        logger.warning(
            "credenciais do langfuse recusadas; seguindo sem trace",
            extra={"host": host, "erro": type(erro).__name__},
        )
        return RastreadorNulo(motivo="credenciais_invalidas")
    if not autenticado:
        logger.warning("langfuse não autenticou; seguindo sem trace", extra={"host": host})
        return RastreadorNulo(motivo="credenciais_invalidas")

    return RastreadorLangfuse(cliente, versao_ficha=versao_da_ficha(raiz), propagar=propagar)


# Instrumented language-model provider


def mensagem_para_openai(mensagem: Mensagem) -> dict[str, Any]:
    """Encode the conversation in OpenAI message format so Langfuse recognizes roles, content
    and tool calls.
    """
    corpo: dict[str, Any] = {"role": mensagem.papel, "content": mensagem.conteudo}
    if mensagem.chamadas:
        corpo["tool_calls"] = [
            {
                "id": chamada.id,
                "type": "function",
                "function": {
                    "name": chamada.nome,
                    # The provider sends arguments as a string.
                    # Keep that representation for dashboard rendering.
                    "arguments": json.dumps(chamada.argumentos, ensure_ascii=False),
                },
            }
            for chamada in mensagem.chamadas
        ]
    if mensagem.id_chamada:
        corpo["tool_call_id"] = mensagem.id_chamada
    return corpo


@dataclass(slots=True)
class ProvedorRastreado:
    """Wrap a provider to record one generation per call. Provider implementations stay
    independent of the optional tracing dependency.
    """

    provedor: ProvedorLLM
    sessao: Sessao = field(default_factory=_SessaoNula)
    id_sistema: str = field(init=False)

    def __post_init__(self) -> None:
        self.id_sistema = self.provedor.id_sistema

    def gerar(
        self,
        mensagens: Sequence[Mensagem],
        *,
        tools: Sequence[EspecificacaoDeTool] = (),
        temperatura: float | None = None,
    ) -> RespostaLLM:
        with self.sessao.geracao(
            nome="llm.gerar", modelo="", id_sistema=self.id_sistema
        ) as observacao:
            observacao.atualizar(
                input=[mensagem_para_openai(m) for m in mensagens],
                model_parameters={"temperature": temperatura},
                metadata={"tools_ofertadas": [t.nome for t in tools]},
            )
            resposta = self.provedor.gerar(mensagens, tools=tools, temperatura=temperatura)
            observacao.atualizar(
                model=resposta.modelo,
                output=mensagem_para_openai(
                    Mensagem.assistente(resposta.conteudo, resposta.chamadas)
                ),
                # Langfuse expects these usage field names to match
                # tokens to its price table. Different names would
                # prevent the dashboard from deriving a cost.
                usage_details={
                    "input": resposta.uso.tokens_entrada,
                    "output": resposta.uso.tokens_saida,
                    "total": resposta.uso.tokens_entrada + resposta.uso.tokens_saida,
                },
                metadata={
                    "id_sistema": resposta.id_sistema or self.id_sistema,
                    "motivo_parada": resposta.motivo_parada,
                },
            )
            return resposta
