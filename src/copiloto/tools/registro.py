"""Register tools, validate calls and return structured errors for the model to correct."""

from __future__ import annotations

import json
import logging
import sqlite3
import tomllib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import httpx
from pydantic import BaseModel, ValidationError

from copiloto.llm.provedor import (
    ChamadaDeTool,
    EspecificacaoDeTool,
    Mensagem,
    ProvedorLLM,
    RespostaLLM,
)
from copiloto.observabilidade.tracing import Sessao, sessao_nula
from copiloto.tools import buscar_normativo as mod_busca
from copiloto.tools import consultar_catalogo as mod_catalogo
from copiloto.tools import registrar_crm as mod_crm
from copiloto.tools.buscar_normativo import FonteDeTrechos
from copiloto.tools.schemas import (
    EntradaBuscarNormativo,
    EntradaConsultarCatalogo,
    EntradaRegistrarCrm,
)

logger = logging.getLogger(__name__)

TipoDeErro = Literal["tool_desconhecida", "schema_invalido", "falha_de_execucao"]


@dataclass(frozen=True, slots=True)
class ParametrosDeTools:
    """Tool configuration plus the graph limit on schema correction attempts."""

    limite_catalogo: int
    fator_sobrebusca: int
    timeout_crm: float
    max_autocorrecao: int


def carregar_parametros(caminho: Path) -> ParametrosDeTools:
    """Load tool settings from the project TOML file and validate the keys."""
    dados = tomllib.loads(caminho.read_text(encoding="utf-8"))
    return ParametrosDeTools(
        **dados["tools"],
        max_autocorrecao=dados["grafo"]["max_autocorrecao"],
    )


@dataclass(frozen=True, slots=True)
class Problema:
    """A rejected field expressed in the terms used by the model."""

    campo: str
    problema: str
    recebido: Any = None
    permitidos: str = ""

    def para_dicionario(self) -> dict[str, Any]:
        corpo: dict[str, Any] = {"campo": self.campo, "problema": self.problema}
        if self.recebido is not None:
            corpo["recebido"] = self.recebido
        if self.permitidos:
            corpo["permitidos"] = self.permitidos
        return corpo


@dataclass(frozen=True, slots=True)
class ErroDeTool:
    """An actionable validation error returned to the model."""

    tool: str
    tipo: TipoDeErro
    mensagem: str
    problemas: tuple[Problema, ...] = ()

    def para_modelo(self) -> str:
        """Use compact JSON to keep validation feedback structured."""
        return json.dumps(
            {
                "erro": self.tipo,
                "tool": self.tool,
                "mensagem": self.mensagem,
                "problemas": [p.para_dicionario() for p in self.problemas],
                "como_corrigir": (
                    "Chame a tool outra vez corrigindo apenas os campos listados. "
                    "Não invente campos: argumento fora do schema é recusado."
                ),
            },
            ensure_ascii=False,
        )


@dataclass(frozen=True, slots=True)
class ResultadoDeTool:
    """Return either typed output or a structured error."""

    tool: str
    saida: BaseModel | None = None
    erro: ErroDeTool | None = None

    @property
    def ok(self) -> bool:
        return self.erro is None

    def para_modelo(self) -> str:
        if self.erro is not None:
            return self.erro.para_modelo()
        assert self.saida is not None
        return self.saida.model_dump_json()


@dataclass(frozen=True, slots=True)
class ToolRegistrada:
    """A registered tool with its contract, description and handler."""

    nome: str
    descricao: str
    entrada: type[BaseModel]
    executar: Callable[[Any], BaseModel]
    escrita: bool = False

    def especificacao(self) -> EspecificacaoDeTool:
        return EspecificacaoDeTool(
            nome=self.nome,
            descricao=self.descricao,
            parametros=self.entrada.model_json_schema(),
        )


def montar_registro(
    *,
    recuperador: FonteDeTrechos,
    catalogo: sqlite3.Connection,
    parametros: ParametrosDeTools,
    thread_id: str,
    passo_atual: Callable[[], int] = lambda: 1,
) -> dict[str, ToolRegistrada]:
    """Bind dependencies to the three tools. The CRM handler proposes a write for approval."""
    return {
        mod_busca.NOME: ToolRegistrada(
            nome=mod_busca.NOME,
            descricao=mod_busca.DESCRICAO,
            entrada=EntradaBuscarNormativo,
            executar=lambda entrada: mod_busca.buscar_normativo(
                entrada,
                recuperador=recuperador,
                catalogo=catalogo,
                fator_sobrebusca=parametros.fator_sobrebusca,
            ),
        ),
        mod_catalogo.NOME: ToolRegistrada(
            nome=mod_catalogo.NOME,
            descricao=mod_catalogo.DESCRICAO,
            entrada=EntradaConsultarCatalogo,
            executar=lambda entrada: mod_catalogo.consultar_catalogo(
                entrada,
                catalogo=catalogo,
                limite_padrao=parametros.limite_catalogo,
            ),
        ),
        mod_crm.NOME: ToolRegistrada(
            nome=mod_crm.NOME,
            descricao=mod_crm.DESCRICAO,
            entrada=EntradaRegistrarCrm,
            executar=lambda entrada: mod_crm.propor_registro(
                entrada,
                thread_id=thread_id,
                passo=passo_atual(),
            ),
            escrita=True,
        ),
    }


def especificacoes(registro: Mapping[str, ToolRegistrada]) -> list[EspecificacaoDeTool]:
    """Serialize tool definitions in stable order for the provider."""
    return [registro[nome].especificacao() for nome in sorted(registro)]


def despachar(chamada: ChamadaDeTool, registro: Mapping[str, ToolRegistrada]) -> ResultadoDeTool:
    """Validate raw arguments and execute the handler or return a model-facing error."""
    tool = registro.get(chamada.nome)
    if tool is None:
        return ResultadoDeTool(
            tool=chamada.nome,
            erro=ErroDeTool(
                tool=chamada.nome,
                tipo="tool_desconhecida",
                mensagem=f"não existe tool chamada {chamada.nome!r}",
                problemas=(
                    Problema(
                        campo="nome_da_tool",
                        problema="tool inexistente",
                        recebido=chamada.nome,
                        permitidos=", ".join(sorted(registro)),
                    ),
                ),
            ),
        )

    try:
        entrada = tool.entrada.model_validate(chamada.argumentos)
    except ValidationError as erro:
        logger.info("schema recusado", extra={"tool": tool.nome, "erros": erro.error_count()})
        return ResultadoDeTool(
            tool=tool.nome,
            erro=ErroDeTool(
                tool=tool.nome,
                tipo="schema_invalido",
                mensagem="os argumentos não passam no contrato da tool",
                problemas=tuple(_problemas(erro)),
            ),
        )

    try:
        saida = tool.executar(entrada)
    except Exception as erro:  # noqa: BLE001 - a falha vira erro tipado, não sobe crua
        logger.exception("tool falhou na execução", extra={"tool": tool.nome})
        return ResultadoDeTool(
            tool=tool.nome,
            erro=ErroDeTool(
                tool=tool.nome,
                tipo="falha_de_execucao",
                mensagem=f"{type(erro).__name__}: {erro}",
            ),
        )
    return ResultadoDeTool(tool=tool.nome, saida=saida)


def _despachar_observado(
    chamada: ChamadaDeTool, registro: Mapping[str, ToolRegistrada], sessao: Sessao
) -> ResultadoDeTool:
    """Trace dispatch using the observation type associated with the read or write operation."""
    tool = registro.get(chamada.nome)
    tipo = "tool" if tool is None or tool.escrita else "retriever"
    with sessao.no(chamada.nome, tipo=tipo) as observacao:
        observacao.atualizar(input=chamada.argumentos)
        resultado = despachar(chamada, registro)
        if resultado.erro is not None:
            observacao.atualizar(
                output=resultado.erro.para_modelo(),
                level="WARNING",
                status_message=resultado.erro.tipo,
            )
        else:
            observacao.atualizar(output=resultado.para_modelo())
        return resultado


def _problemas(erro: ValidationError) -> list[Problema]:
    """Translate validation failures into structured feedback."""
    problemas = []
    for detalhe in erro.errors():
        contexto = detalhe.get("ctx") or {}
        problemas.append(
            Problema(
                campo=".".join(str(parte) for parte in detalhe["loc"]) or "(raiz)",
                problema=detalhe.get("msg", detalhe["type"]),
                recebido=_recebido(detalhe.get("input")),
                permitidos=str(contexto.get("expected", "")),
            )
        )
    return problemas


def _recebido(valor: Any) -> Any:
    """Echo a bounded representation of the rejected value."""
    if isinstance(valor, str):
        return valor if len(valor) <= 120 else valor[:117] + "..."
    if isinstance(valor, dict | list | tuple):
        return f"<{type(valor).__name__} com {len(valor)} itens>"
    return valor


@dataclass(frozen=True, slots=True)
class CicloDeAutocorrecao:
    """Return the transcript, results and abort status to the graph."""

    mensagens: tuple[Mensagem, ...] = ()
    resultados: tuple[ResultadoDeTool, ...] = ()
    resposta: RespostaLLM | None = None
    tentativas: int = 0
    abortado: bool = False
    motivo: str = ""

    @property
    def concluiu(self) -> bool:
        return not self.abortado and all(r.ok for r in self.resultados)


def executar_com_autocorrecao(
    provedor: ProvedorLLM,
    mensagens: Sequence[Mensagem],
    *,
    registro: Mapping[str, ToolRegistrada],
    max_autocorrecao: int,
    temperatura: float | None = None,
    sessao: Sessao | None = None,
) -> CicloDeAutocorrecao:
    """Request tool calls, validate them and allow bounded correction of invalid arguments."""
    if max_autocorrecao < 0:
        raise ValueError("max_autocorrecao precisa ser >= 0")

    transcricao = list(mensagens)
    specs = especificacoes(registro)
    resposta: RespostaLLM | None = None

    for tentativa in range(1, max_autocorrecao + 2):
        resposta = provedor.gerar(transcricao, tools=specs, temperatura=temperatura)

        if not resposta.pediu_tool:
            return CicloDeAutocorrecao(
                mensagens=tuple(transcricao),
                resposta=resposta,
                tentativas=tentativa,
                motivo="modelo respondeu sem pedir tool",
            )

        transcricao.append(Mensagem.assistente(resposta.conteudo, resposta.chamadas))
        resultados = [
            _despachar_observado(chamada, registro, sessao or sessao_nula())
            for chamada in resposta.chamadas
        ]
        for chamada, resultado in zip(resposta.chamadas, resultados, strict=True):
            transcricao.append(Mensagem.resultado_de_tool(chamada.id, resultado.para_modelo()))

        corrigiveis = [r for r in resultados if r.erro and r.erro.tipo != "falha_de_execucao"]
        if not corrigiveis:
            return CicloDeAutocorrecao(
                mensagens=tuple(transcricao),
                resultados=tuple(resultados),
                resposta=resposta,
                tentativas=tentativa,
                abortado=any(not r.ok for r in resultados),
                motivo="tool falhou na execução" if any(not r.ok for r in resultados) else "",
            )

        logger.warning(
            "autocorreção de schema",
            extra={"tentativa": tentativa, "reprovadas": len(corrigiveis)},
        )

    return CicloDeAutocorrecao(
        mensagens=tuple(transcricao),
        resposta=resposta,
        tentativas=max_autocorrecao + 1,
        abortado=True,
        motivo=(
            f"schema inválido em {max_autocorrecao + 1} tentativas seguidas; abortado para fallback"
        ),
    )


def cliente_de_crm(base_url: str, timeout: float) -> httpx.Client:
    """HTTP client for the local CRM simulator."""
    return httpx.Client(base_url=base_url, timeout=timeout)
