"""Retrieve citable articles through the hybrid search pipeline. Apply topic and
effective-status filters to the retrieved passages.
"""

from __future__ import annotations

import logging
import re
import sqlite3
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from copiloto.recuperacao.retriever import ParametrosRecuperacao, Trecho
from copiloto.tools.schemas import (
    PADRAO_TIPOS_NORMA,
    EntradaBuscarNormativo,
    SaidaBuscarNormativo,
    TrechoCitado,
)

logger = logging.getLogger(__name__)

# An explicit reference can identify a regulation without an article.
# Answer verification requires the article number,
# whereas retrieval is responsible for locating the article.
# Both parsers share the regulation-type vocabulary
# so search and validation agree.
_NORMA_CITADA = re.compile(
    rf"(?P<tipo>{PADRAO_TIPOS_NORMA})"
    r"\s*(?:n[º°o]\.?\s*)?"
    # Accept numbers with or without thousands separators.
    # Try the separated form first to avoid matching only the leading digits.
    r"(?P<numero>\d{1,3}(?:\.\d{3})+|\d{1,6})"
    r"(?:\s*(?:,\s*de\s*|/)\s*(?P<ano>\d{4}))?",
    re.IGNORECASE,
)


@runtime_checkable
class FonteDeTrechos(Protocol):
    """Minimal retriever interface used by the search tool."""

    @property
    def parametros(self) -> ParametrosRecuperacao: ...

    def buscar(
        self,
        pergunta: str,
        *,
        k_final: int | None = ...,
        escopo: str | None = ...,
    ) -> list[Trecho]: ...


NOME = "buscar_normativo"

DESCRICAO = (
    "Busca trechos de normas do Banco Central por significado e devolve o artigo "
    "inteiro, com a norma, o número do artigo e o status de vigência. "
    "Use para perguntas sobre o CONTEÚDO das normas ('o que a norma exige sobre X'). "
    "Se a pergunta disser em qual norma procurar, passe o número dela em `numero`: "
    "buscar dentro de uma norma é bem mais preciso que buscar no corpus inteiro. "
    "NÃO faz: não interpreta a norma, não emite parecer jurídico, não afirma "
    "conformidade, não lista normas por metadado (para 'quais normas sobre nuvem estão "
    "vigentes' use consultar_catalogo) e não escreve em lugar nenhum."
)


def buscar_normativo(
    entrada: EntradaBuscarNormativo,
    *,
    recuperador: FonteDeTrechos,
    catalogo: sqlite3.Connection | None = None,
    fator_sobrebusca: int = 1,
) -> SaidaBuscarNormativo:
    """Run hybrid retrieval and return up to k citable articles."""
    k = entrada.k if entrada.k is not None else recuperador.parametros.k_final
    filtra = entrada.tema is not None or entrada.apenas_vigentes
    limite = k * fator_sobrebusca if filtra else k

    escopo = escopo_para(entrada, catalogo)
    if escopo is NORMA_INEXISTENTE:
        # Return zero results if the named regulation is absent.
        # The agent handles this as an empty search.
        # Falling back to the entire corpus could cite a different
        # regulation in response to a specific request.
        return SaidaBuscarNormativo(trechos=(), total=0, ha_revogada=False)

    trechos = recuperador.buscar(entrada.pergunta, k_final=limite, escopo=escopo)

    if entrada.tema is not None:
        do_tema = _normas_do_tema(catalogo, entrada.tema)
        trechos = [t for t in trechos if t.id_norma in do_tema]
    if entrada.apenas_vigentes:
        trechos = [t for t in trechos if not t.revogada]

    entregues = trechos[:k]
    logger.info(
        "buscar_normativo",
        extra={"tema": entrada.tema, "pedidos": k, "entregues": len(entregues)},
    )
    return SaidaBuscarNormativo(
        trechos=tuple(_citar(t) for t in entregues),
        total=len(entregues),
        ha_revogada=any(t.revogada for t in entregues),
    )


# Sentinel for an explicitly named but missing regulation.
# None instead means that the request named no regulation,
# so the search may cover the whole corpus.
NORMA_INEXISTENTE = "\x00norma-inexistente"


@dataclass(frozen=True, slots=True)
class ReferenciaDeNorma:
    """A normalized regulation reference for catalog lookup."""

    tipo: str
    numero: str
    ano: str


def _sem_acento(texto: str) -> str:
    decomposto = unicodedata.normalize("NFKD", texto)
    return "".join(c for c in decomposto if not unicodedata.combining(c))


def _normalizar_tipo(tipo: str) -> str:
    return re.sub(r"\s+", " ", _sem_acento(tipo).strip().lower())


def normas_citadas(texto: str) -> tuple[ReferenciaDeNorma, ...]:
    """Extract references in order of appearance, with or without a year."""
    return tuple(
        ReferenciaDeNorma(
            tipo=_normalizar_tipo(achado["tipo"]),
            numero=achado["numero"].replace(".", ""),
            ano=achado["ano"] or "",
        )
        for achado in _NORMA_CITADA.finditer(texto)
    )


def resolver_norma(
    catalogo: sqlite3.Connection | None, referencia: ReferenciaDeNorma
) -> str | None:
    """Return a catalog ID only when exactly one regulation matches."""
    if catalogo is None:
        return None
    linhas = catalogo.execute(
        "SELECT id_norma, tipo, ano FROM normas WHERE replace(numero, '.', '') = ?",
        (referencia.numero,),
    ).fetchall()
    candidatas = [
        linha
        for linha in linhas
        if _casa_tipo(referencia.tipo, _normalizar_tipo(str(linha[1])))
        and (not referencia.ano or str(linha[2]) == referencia.ano)
    ]
    if len(candidatas) != 1:
        if len(candidatas) > 1:
            logger.info(
                "referencia de norma ambigua, busca segue ampla",
                extra={"numero": referencia.numero, "candidatas": len(candidatas)},
            )
        return None
    return str(candidatas[0][0])


def _casa_tipo(pedido: str, catalogado: str) -> bool:
    """Use containment to match the normalized regulation type and issuing body."""
    return pedido in catalogado or catalogado in pedido


def escopo_para(entrada: EntradaBuscarNormativo, catalogo: sqlite3.Connection | None) -> str | None:
    """Resolve the explicit regulation filter or infer it from the question."""
    if entrada.numero is not None and catalogo is None:
        logger.warning(
            "numero de norma pedido sem catalogo aberto: busca segue ampla",
            extra={"numero": entrada.numero},
        )
        return None

    if entrada.numero is not None:
        referencia = ReferenciaDeNorma(
            tipo=_normalizar_tipo(entrada.tipo or ""),
            numero=entrada.numero.replace(".", ""),
            ano="",
        )
        achado = resolver_norma(catalogo, referencia)
        if achado is None:
            logger.info(
                "norma pedida nao existe no corpus",
                extra={"numero": entrada.numero, "tipo": entrada.tipo},
            )
            return NORMA_INEXISTENTE
        return achado

    for referencia in normas_citadas(entrada.pergunta):
        achado = resolver_norma(catalogo, referencia)
        if achado is not None:
            logger.info("escopo deduzido da pergunta", extra={"id_norma": achado})
            return achado
    return None


def _normas_do_tema(catalogo: sqlite3.Connection | None, tema: str) -> frozenset[str]:
    """Look up regulations belonging to a topic in SQL."""
    if catalogo is None:
        logger.warning("filtro de tema pedido sem catálogo aberto", extra={"tema": tema})
        return frozenset()
    linhas: Iterable[sqlite3.Row] = catalogo.execute(
        "SELECT id_norma FROM normas WHERE tema = ?", (tema,)
    ).fetchall()
    return frozenset(linha[0] for linha in linhas)


def _citar(trecho: Trecho) -> TrechoCitado:
    """Translate a retrieval passage into the tool response contract."""
    return TrechoCitado(
        id=trecho.id,
        id_norma=trecho.id_norma,
        norma=trecho.norma,
        artigo=trecho.artigo,
        citacao=trecho.citacao,
        texto=trecho.texto,
        score=trecho.score,
        revogada=trecho.revogada,
        capitulo=trecho.capitulo,
        secao=trecho.secao,
    )
