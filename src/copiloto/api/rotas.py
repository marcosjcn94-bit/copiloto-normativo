"""HTTP contracts for questions, approvals and health checks. Routes validate requests, map
domain errors to HTTP status codes and return JSON. A protocol allows tests to replace the
service without constructing its graph, indexes or CRM.
"""

from __future__ import annotations

import logging
from typing import Annotated, Any, Literal, Protocol

from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from copiloto.llm.provedor import ErroDeProvedor
from copiloto.tools.schemas import PADRAO_THREAD

logger = logging.getLogger(__name__)

# Include graph termination states and the HTTP response state
# for a graph that paused before reaching termination.
Estado = Literal[
    "respondida",
    "aguardando_aprovacao",
    "bloqueada_na_entrada",
    "sem_base_normativa",
    "limite_de_passos",
    "falha_de_tool",
]


class Corpo(BaseModel):
    """Base model for strict HTTP contracts."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


# Request models


class Pergunta(Corpo):
    """Request body for POST /perguntar."""

    pergunta: Annotated[str, Field(min_length=5, max_length=500)]
    # Omit thread_id to start a conversation or supply an existing ID
    # to continue from its checkpoint, including when called from n8n.
    thread_id: Annotated[str, Field(pattern=PADRAO_THREAD)] | None = None


class Decisao(Corpo):
    """Request body for POST /aprovar."""

    thread_id: Annotated[str, Field(pattern=PADRAO_THREAD)]
    aprovado: bool
    revisor: Annotated[str, Field(min_length=2, max_length=80)]
    observacao: Annotated[str, Field(max_length=500)] = ""


# Response models


class SaidaConsulta(Corpo):
    """Question response. When tracing is enabled, trace_id links the response to its trace."""

    thread_id: str
    trace_id: str = ""
    estado: Estado
    resposta: str = ""
    citacoes: list[str] = Field(default_factory=list)
    proposta: dict[str, Any] | None = None
    achados_pii: list[str] = Field(default_factory=list)
    passos: int = 0
    motivo: str = ""


class SaidaDecisao(Corpo):
    """Approval response. It gets a new trace within the existing conversation."""

    thread_id: str
    trace_id: str = ""
    estado: Estado
    resposta: str = ""
    citacoes: list[str] = Field(default_factory=list)
    registro: dict[str, Any] | None = None
    passos: int = 0
    motivo: str = ""


class SaidaSaude(Corpo):
    """Local health response. Report integration configuration separately so an optional CRM
    does not trigger restarts of a healthy question service.
    """

    status: Literal["ok", "degradado"]
    versao: str
    componentes: dict[str, Any] = Field(default_factory=dict)


# Domain errors


class ErroDeApi(RuntimeError):
    """Domain exception mapped to the HTTP status provided by each subclass."""

    status = 500
    codigo = "erro_interno"


class ConsultaNaoEncontrada(ErroDeApi):
    """The conversation ID has no checkpoint."""

    status = 404
    codigo = "consulta_inexistente"


class NadaAAprovar(ErroDeApi):
    """The conversation exists but is not waiting for approval."""

    status = 409
    codigo = "sem_aprovacao_pendente"


# Service protocol used by the routes


class Copiloto(Protocol):
    """Operations implemented by the service and the test doubles."""

    def responder(self, pergunta: str, *, thread_id: str) -> SaidaConsulta: ...

    def decidir(self, decisao: Decisao) -> SaidaDecisao: ...

    def saude(self) -> SaidaSaude: ...

    def nova_thread(self) -> str: ...


def copiloto_de(request: Request) -> Copiloto:
    servico: Copiloto = request.app.state.copiloto
    return servico


# HTTP routes


def criar_router() -> APIRouter:
    """Create synchronous routes. The graph is synchronous and runs in a worker thread."""
    router = APIRouter()

    @router.post("/perguntar", response_model=SaidaConsulta)
    def perguntar(pedido: Pergunta, request: Request) -> SaidaConsulta:
        copiloto = copiloto_de(request)
        thread_id = pedido.thread_id or copiloto.nova_thread()
        logger.info("consulta recebida", extra={"thread_id": thread_id})
        return copiloto.responder(pedido.pergunta, thread_id=thread_id)

    @router.post("/aprovar", response_model=SaidaDecisao)
    def aprovar(decisao: Decisao, request: Request) -> SaidaDecisao:
        logger.info(
            "decisão humana recebida",
            extra={"thread_id": decisao.thread_id, "aprovado": decisao.aprovado},
        )
        return copiloto_de(request).decidir(decisao)

    @router.get("/saude", response_model=SaidaSaude)
    def saude(request: Request) -> SaidaSaude:
        return copiloto_de(request).saude()

    return router


def registrar_tratadores(app: FastAPI) -> None:
    """Map domain exceptions to their status codes and provider outages to HTTP 503 so
    operators can distinguish upstream outages from internal errors.
    """

    @app.exception_handler(ErroDeApi)
    def _erro_de_api(_: Request, erro: ErroDeApi) -> JSONResponse:
        return JSONResponse(
            status_code=erro.status, content={"erro": erro.codigo, "detalhe": str(erro)}
        )

    @app.exception_handler(ErroDeProvedor)
    def _erro_de_provedor(_: Request, erro: ErroDeProvedor) -> JSONResponse:
        logger.error("provedor de llm indisponível", extra={"erro": str(erro)})
        return JSONResponse(
            status_code=503, content={"erro": "provedor_indisponivel", "detalhe": str(erro)}
        )
