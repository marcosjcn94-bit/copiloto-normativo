"""Graph nodes that read state and return partial state updates.

Conditional edges in `grafo.py` choose which node runs next. The nodes record
updates. The routing helpers (`rumo_apos_*`) live here and read state to return
a destination name.

Level 2 autonomy has one external write point, `escrever`. The path to it
passes through `aprovar` and its `interrupt()`. The model-facing tool produces
a proposal for human review.

`Dependencias` supplies the provider, tool registry, and CRM writer. State
contains serializable data so it can survive a process restart.
"""

from __future__ import annotations

import logging
import tomllib
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from langgraph.types import interrupt

from copiloto.grafo.estado import EstadoDoAgente, gravar, transcricao
from copiloto.grafo.guardrails import SEM_BASE_NORMATIVA, sanear_pergunta, validar_resposta
from copiloto.llm.provedor import Mensagem, ProvedorLLM
from copiloto.observabilidade.tracing import Sessao, sessao_nula
from copiloto.tools.buscar_normativo import NOME as TOOL_BUSCAR
from copiloto.tools.consultar_catalogo import NOME as TOOL_CATALOGO
from copiloto.tools.registrar_crm import NOME as TOOL_CRM
from copiloto.tools.registrar_crm import ErroDeCrm
from copiloto.tools.registro import ToolRegistrada, executar_com_autocorrecao
from copiloto.tools.schemas import (
    PropostaDeRegistro,
    SaidaBuscarNormativo,
    SaidaRegistrarCrm,
    TrechoCitado,
)

logger = logging.getLogger(__name__)

# The prompt describes tool responsibilities and response tone.
# Code verifies enforceable properties in `guardrails.py`.
#
# Tool names come from the tool definitions. Hard-coded names previously
# caused metadata queries to spend one turn on `tool_desconhecida` before
# self-correction. Tests used their own registries and missed the mismatch.
# The prompt and registry now use the same object. `evals/rodar.py` verifies
# the correspondence on every push.
PROMPT_SISTEMA = (
    "Você é um copiloto normativo do Banco Central do Brasil. Responde localizando a norma, "
    "o artigo e o status de vigência, sempre citando a fonte.\n"
    f"- Use {TOOL_BUSCAR} para perguntas sobre o conteúdo das normas.\n"
    f"- Use {TOOL_CATALOGO} para perguntas de metadado (quais normas, de que ano, "
    "quais estão vigentes). Metadado é consulta exata, não busca por similaridade.\n"
    f"- Se você já sabe em qual norma procurar — porque a pergunta a nomeia ou porque "
    f"{TOOL_CATALOGO} acabou de devolvê-la — passe o número dela em `numero` para "
    f"{TOOL_BUSCAR}. Buscar dentro de uma norma é mais preciso que buscar em todas.\n"
    f"- Use {TOOL_CRM} apenas quando o usuário pedir registro da consulta. "
    "A gravação depende de aprovação humana.\n"
    "- Cite exatamente como a tool devolveu, no formato "
    "'Resolução BCB nº 85, de 2021, art. 7º'. Toda citação é conferida por código contra os "
    "trechos recuperados nesta execução.\n"
    "- Se a norma citada estiver revogada, diga isso explicitamente.\n"
    "- Não interprete a norma, não emita parecer jurídico e não afirme conformidade.\n"
    f"- Sem trecho que sustente a resposta, responda exatamente: {SEM_BASE_NORMATIVA}"
)


@dataclass(frozen=True, slots=True)
class ParametrosDoGrafo:
    """The TOML `[grafo]` section and the temperature from `[llm]`.

    Exceeding a safety limit ends the graph with an explicit fallback. Values in
    TOML control the limits without changes to Python code.
    """

    max_passos: int
    max_autocorrecao: int
    max_tentativas_resposta: int
    temperatura: float | None = None


def carregar_parametros(caminho: Path) -> ParametrosDoGrafo:
    """Read `config/parametros.toml` and reject missing or unexpected keys."""
    dados = tomllib.loads(caminho.read_text(encoding="utf-8"))
    return ParametrosDoGrafo(**dados["grafo"], temperatura=dados["llm"]["temperatura"])


@dataclass(frozen=True, slots=True)
class Dependencias:
    """Dependencies that stay outside serialized state.

    `escrever` defaults to `None`. An environment without a configured CRM
    reports that the write did not occur.

    The Phase 7 `sessao` is per run and carries the `thread_id` into the trace.
    It is non-serializable, so it is injected like the provider. A null session
    allows tests and other callers to construct the graph without observability.
    """

    provedor: ProvedorLLM
    registro: Mapping[str, ToolRegistrada]
    parametros: ParametrosDoGrafo
    escrever: Callable[[PropostaDeRegistro], SaidaRegistrarCrm] | None = None
    sessao: Sessao = field(default_factory=sessao_nula)


Atualizacao = dict[str, Any]
No = Callable[[EstadoDoAgente], Atualizacao]


# --- Input -------------------------------------------------------------------


def sanear(estado: EstadoDoAgente) -> Atualizacao:
    """Apply input guardrails before making a paid call."""
    saneamento = sanear_pergunta(estado.get("pergunta", ""))
    atualizacao: Atualizacao = {
        "pergunta": saneamento.texto,
        "achados_pii": list(saneamento.achados),
    }
    if saneamento.bloqueado:
        logger.warning("entrada bloqueada", extra={"motivo": saneamento.motivo})
        return atualizacao | {
            "encerramento": "bloqueada_na_entrada",
            "motivo": saneamento.motivo,
            "resposta": SEM_BASE_NORMATIVA,
        }
    return atualizacao


def rumo_apos_sanear(estado: EstadoDoAgente) -> str:
    return "fim" if estado.get("encerramento") else "deliberar"


# --- Deliberation ------------------------------------------------------------


def criar_deliberar(deps: Dependencias) -> No:
    """Run one agent turn: generate, dispatch tool calls, and collect results."""

    def deliberar(estado: EstadoDoAgente) -> Atualizacao:
        passo = estado.get("passo", 0) + 1
        if passo > deps.parametros.max_passos:
            logger.warning("limite de passos atingido", extra={"passo": passo})
            return {
                "encerramento": "limite_de_passos",
                "motivo": f"max_passos={deps.parametros.max_passos}",
                "resposta": SEM_BASE_NORMATIVA,
            }

        mensagens = transcricao(estado) or [
            Mensagem.sistema(PROMPT_SISTEMA),
            Mensagem.usuario(estado.get("pergunta", "")),
        ]
        # The span contains the actual work. The generation span from
        # `ProvedorRastreado` nests here so the trace separates time spent in the LLM
        # from time spent executing tools.
        with deps.sessao.no("deliberar.ciclo", tipo="chain") as observacao:
            ciclo = executar_com_autocorrecao(
                deps.provedor,
                mensagens,
                registro=deps.registro,
                max_autocorrecao=deps.parametros.max_autocorrecao,
                temperatura=deps.parametros.temperatura,
                sessao=deps.sessao,
            )
            observacao.atualizar(output=_resumo_do_ciclo(ciclo))

        atualizacao: Atualizacao = {"passo": passo, "mensagens": gravar(list(ciclo.mensagens))}
        if ciclo.abortado:
            return atualizacao | {
                "encerramento": "falha_de_tool",
                "motivo": ciclo.motivo,
                "resposta": SEM_BASE_NORMATIVA,
            }

        atualizacao["trechos"] = _acumular_trechos(estado, ciclo.resultados)
        proposta = _proposta_de(ciclo.resultados)
        if proposta is not None:
            atualizacao["proposta"] = proposta

        resposta = ciclo.resposta
        if resposta is not None and not resposta.pediu_tool:
            atualizacao["resposta"] = resposta.conteudo
            atualizacao["mensagens"] = gravar(
                [*ciclo.mensagens, Mensagem.assistente(resposta.conteudo)]
            )
        return atualizacao

    return deliberar


def _resumo_do_ciclo(ciclo) -> dict[str, Any]:
    """Summarize the tools called in this turn and any failures.

    The summary includes only names and counts. Retrieved excerpts appear in
    individual tool observations and generation inputs, where they show what
    the model had available. Repeating them here would inflate the payload.

    `SessaoContadora` in `evals/rodar.py` reads these keys to measure tool errors.
    """
    return {
        "tools_chamadas": [r.tool for r in ciclo.resultados],
        "erros_de_tool": [
            {"tool": r.tool, "tipo": r.erro.tipo} for r in ciclo.resultados if r.erro is not None
        ],
        "tentativas_de_autocorrecao": ciclo.tentativas,
        "abortado": ciclo.abortado,
    }


def _acumular_trechos(estado: EstadoDoAgente, resultados) -> list[dict[str, Any]]:
    """Accumulate unique excerpts for this run.

    The validator checks all excerpts retrieved during this run so the answer
    can cite an excerpt retrieved in an earlier turn.
    """
    trechos = list(estado.get("trechos", []))
    vistos = {t["id"] for t in trechos}
    for resultado in resultados:
        if not isinstance(resultado.saida, SaidaBuscarNormativo):
            continue
        for trecho in resultado.saida.trechos:
            if trecho.id not in vistos:
                vistos.add(trecho.id)
                trechos.append(trecho.model_dump(mode="json"))
    return trechos


def _proposta_de(resultados) -> dict[str, Any] | None:
    """Return the latest write proposal from this turn, when present."""
    for resultado in reversed(list(resultados)):
        if isinstance(resultado.saida, PropostaDeRegistro):
            return resultado.saida.model_dump(mode="json")
    return None


def rumo_apos_deliberar(estado: EstadoDoAgente) -> str:
    if estado.get("encerramento"):
        return "fim"
    if estado.get("proposta"):
        return "aprovar"
    if estado.get("resposta"):
        return "verificar"
    return "deliberar"


# --- Output validation ------------------------------------------------------


def criar_verificar(deps: Dependencias) -> No:
    """Reject unsupported citations and require a rewrite."""

    def verificar(estado: EstadoDoAgente) -> Atualizacao:
        trechos = [TrechoCitado(**t) for t in estado.get("trechos", [])]
        veredito = validar_resposta(estado.get("resposta", ""), trechos)
        if veredito.aprovada:
            return {"encerramento": "respondida", "citacoes": list(veredito.citadas)}

        tentativa = estado.get("tentativa_resposta", 0) + 1
        logger.warning(
            "resposta reprovada no guardrail de saída",
            extra={"motivo": veredito.motivo, "tentativa": tentativa},
        )
        if tentativa >= deps.parametros.max_tentativas_resposta:
            # Insufficient support is a valid answer and ends the search.
            return {
                "tentativa_resposta": tentativa,
                "resposta": SEM_BASE_NORMATIVA,
                "encerramento": "sem_base_normativa",
                "motivo": veredito.motivo,
            }

        mensagens = [*transcricao(estado), Mensagem.usuario(veredito.instrucao_de_correcao)]
        return {
            "tentativa_resposta": tentativa,
            "resposta": "",
            "motivo": veredito.motivo,
            "mensagens": gravar(mensagens),
        }

    return verificar


def rumo_apos_verificar(estado: EstadoDoAgente) -> str:
    return "fim" if estado.get("encerramento") else "deliberar"


# --- HITL --------------------------------------------------------------------


def aprovar(estado: EstadoDoAgente) -> Atualizacao:
    """Pause for human input by calling `interrupt()`.

    On resume, LangGraph reruns this node from the start and `interrupt()` returns
    the supplied value. Keep side effects after the call because any earlier
    operations will run twice.
    """
    decisao = interrupt(
        {
            "tipo": "aprovacao_de_escrita",
            "thread_id": estado.get("thread_id", ""),
            "pergunta": estado.get("pergunta", ""),
            "proposta": estado.get("proposta"),
        }
    )
    return {"aprovacao": _decisao(decisao)}


def _decisao(bruta: Any) -> dict[str, Any]:
    """Normalize human input. `True` and `{'aprovado': True}` are equivalent."""
    if isinstance(bruta, bool):
        return {"aprovado": bruta, "revisor": "", "observacao": ""}
    if isinstance(bruta, Mapping):
        return {
            "aprovado": bool(bruta.get("aprovado", False)),
            "revisor": str(bruta.get("revisor", "")),
            "observacao": str(bruta.get("observacao", "")),
        }
    # Approval requires a recognized value. Other inputs count as rejection.
    return {"aprovado": False, "revisor": "", "observacao": f"decisão ilegível: {bruta!r}"}


def rumo_apos_aprovar(estado: EstadoDoAgente) -> str:
    aprovacao = estado.get("aprovacao") or {}
    return "escrever" if aprovacao.get("aprovado") else "recusar"


def criar_escrever(deps: Dependencias) -> No:
    """Perform the system's only external write."""

    def escrever(estado: EstadoDoAgente) -> Atualizacao:
        proposta = PropostaDeRegistro(**(estado.get("proposta") or {}))
        if deps.escrever is None:
            registro = {
                "registrado": False,
                "erro": "escrita_nao_configurada",
                "idempotency_key": proposta.idempotency_key,
            }
            nota = "A escrita no CRM não está configurada neste ambiente; nada foi gravado."
        else:
            try:
                saida = deps.escrever(proposta)
            except ErroDeCrm as erro:
                # Record failed writes in state and the transcript so the model can tell
                # the user that no write occurred.
                logger.error("escrita no crm falhou", extra={"erro": str(erro)})
                registro = {
                    "registrado": False,
                    "erro": str(erro),
                    "idempotency_key": proposta.idempotency_key,
                }
                nota = f"A escrita no CRM falhou: {erro}. Nada foi gravado."
            else:
                registro = saida.model_dump(mode="json")
                nota = (
                    f"O humano aprovou e o registro {saida.id_registro} "
                    "foi gravado no CRM. Informe isso ao usuário."
                )
        mensagens = [*transcricao(estado), Mensagem.usuario(nota)]
        return {"registro": registro, "proposta": None, "mensagens": gravar(mensagens)}

    return escrever


def recusar(estado: EstadoDoAgente) -> Atualizacao:
    """Discard the rejected proposal and continue the conversation."""
    nota = (
        "O humano recusou o registro no CRM; nada foi gravado. "
        "Responda ao usuário sem registrar a consulta."
    )
    return {
        "registro": {"registrado": False, "erro": "recusado_pelo_humano"},
        "proposta": None,
        "mensagens": gravar([*transcricao(estado), Mensagem.usuario(nota)]),
    }
