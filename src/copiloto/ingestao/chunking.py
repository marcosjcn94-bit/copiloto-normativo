"""Convert extracted blocks into article-level parents and unit-level children.

The briefing (§4.2.6) calls for embedding a paragraph and returning the whole
article. Smaller search units improve retrieval precision. The whole article
gives the model coherent context and a stable citation.

Split at article boundaries and retain article, paragraph, and item metadata.
Phase 5 uses this metadata to reject references outside the retrieved material.
"""

from __future__ import annotations

import logging
import re
import unicodedata
from dataclasses import dataclass, field

from copiloto.ingestao.extracao import Bloco

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class Norma:
    """Regulation identity. The Phase 2 SQL catalog becomes its source."""

    tipo: str
    numero: str
    ano: int
    revogada: bool = False

    @property
    def rotulo(self) -> str:
        return f"{self.tipo} nº {self.numero}, de {self.ano}"

    @property
    def id_norma(self) -> str:
        base = f"{self.tipo}-{self.numero}-{self.ano}"
        sem_acento = unicodedata.normalize("NFKD", base).encode("ascii", "ignore").decode()
        return re.sub(r"[^a-z0-9]+", "-", sem_acento.lower()).strip("-")


# Keep the three-level ID format `{id_norma}::art-{n}::u{ordem}` here.
# `montar_chunks` builds it and `id_norma_do_chunk` parses it.
# Keeping these functions together helps maintain their compatibility
# so a format change cannot silently break regulation scoping.
SEPARADOR_DE_ID = "::"


def id_norma_do_chunk(id_chunk: str) -> str:
    """Read the regulation identifier from a chunk ID.

    The sparse index stores IDs and tokens. Parsing the ID keeps scoped BM25
    queries independent of a vector-store lookup. The chunking test generates
    real chunks and checks that this function returns their declared `id_norma`.
    """
    return id_chunk.split(SEPARADOR_DE_ID, 1)[0]


@dataclass(frozen=True, slots=True)
class ChunkPai:
    """Complete article supplied to the model as context."""

    id: str
    id_norma: str
    norma: str
    artigo: str
    numero_artigo: int
    texto: str
    capitulo: str | None = None
    secao: str | None = None
    revogada: bool = False


@dataclass(frozen=True, slots=True)
class ChunkFilho:
    """Individual regulatory unit stored in the vector index."""

    id: str
    id_pai: str
    id_norma: str
    norma: str
    artigo: str
    numero_artigo: int
    rotulo: str
    texto: str
    texto_indexavel: str
    capitulo: str | None = None
    secao: str | None = None
    revogada: bool = False


@dataclass
class _ArtigoEmMontagem:
    numero: int
    artigo: str
    capitulo: str | None
    secao: str | None
    caput: str
    linhas: list[str] = field(default_factory=list)
    unidades: list[tuple[str, str]] = field(default_factory=list)


def _metadata_do_indice(norma: Norma, rotulo: str, caput: str, texto: str) -> str:
    """Build embedding input from the label, caput, and individual unit.

    An item like "III - manter registro..." needs its governing caput for context.
    The label also puts the regulation number into the BM25 token stream.
    """
    partes = [f"{norma.rotulo} — {rotulo}"]
    if texto != caput:
        partes.append(caput)
    partes.append(texto)
    return "\n".join(partes)


def _abre_artigo_novo(atual: _ArtigoEmMontagem | None, numero: int | None) -> bool:
    """Return false for a cited article from another regulation.

    Amendments reproduce text such as "...passa a vigorar com a seguinte redação:
    'Art. 3º ...'". Within a regulation, article numbers increase strictly. An
    article number that repeats or decreases is treated as a citation so it
    cannot create a second source with the same citation label.
    """
    if atual is None or numero is None:
        return True
    return numero > atual.numero


def montar_chunks(blocos: list[Bloco], norma: Norma) -> tuple[list[ChunkPai], list[ChunkFilho]]:
    """Return parent and child chunks in document order.

    Discard struck-through text because it represents replaced wording.
    Opening blocks such as the summary and preamble update the current heading
    context before the first article and produce no article chunks.
    """
    pais: list[ChunkPai] = []
    filhos: list[ChunkFilho] = []
    capitulo: str | None = None
    secao: str | None = None
    atual: _ArtigoEmMontagem | None = None
    paragrafo_corrente: str | None = None
    inciso_corrente: str | None = None
    aguardando_titulo: str | None = None
    descartados = 0

    def fechar(artigo: _ArtigoEmMontagem | None) -> None:
        if artigo is None:
            return
        id_pai = f"{norma.id_norma}::art-{artigo.numero}"
        pais.append(
            ChunkPai(
                id=id_pai,
                id_norma=norma.id_norma,
                norma=norma.rotulo,
                artigo=artigo.artigo,
                numero_artigo=artigo.numero,
                texto="\n".join(artigo.linhas),
                capitulo=artigo.capitulo,
                secao=artigo.secao,
                revogada=norma.revogada,
            )
        )
        for ordem, (rotulo, texto) in enumerate(artigo.unidades):
            filhos.append(
                ChunkFilho(
                    id=f"{id_pai}::u{ordem}",
                    id_pai=id_pai,
                    id_norma=norma.id_norma,
                    norma=norma.rotulo,
                    artigo=artigo.artigo,
                    numero_artigo=artigo.numero,
                    rotulo=rotulo,
                    texto=texto,
                    texto_indexavel=_metadata_do_indice(norma, rotulo, artigo.caput, texto),
                    capitulo=artigo.capitulo,
                    secao=artigo.secao,
                    revogada=norma.revogada,
                )
            )

    for bloco in blocos:
        if bloco.riscado:
            descartados += 1
            continue
        if bloco.tipo == "capitulo":
            capitulo, secao, aguardando_titulo = bloco.texto, None, "capitulo"
            continue
        if bloco.tipo == "secao":
            secao, aguardando_titulo = bloco.texto, "secao"
            continue

        # BCB publishes "CAPÍTULO III" and its title on separate lines.
        # Join them so the title stays out of the prior article's units
        # and remains available in the chapter metadata.
        if aguardando_titulo and bloco.tipo == "outro":
            if aguardando_titulo == "capitulo" and capitulo:
                capitulo = f"{capitulo} — {bloco.texto}"
            elif secao:
                secao = f"{secao} — {bloco.texto}"
            aguardando_titulo = None
            continue
        aguardando_titulo = None

        if bloco.tipo == "artigo" and _abre_artigo_novo(atual, bloco.numero_artigo):
            fechar(atual)
            assert bloco.numero_artigo is not None
            atual = _ArtigoEmMontagem(
                numero=bloco.numero_artigo,
                artigo=bloco.rotulo,
                capitulo=capitulo,
                secao=secao,
                caput=bloco.texto,
            )
            paragrafo_corrente = None
            inciso_corrente = None
            atual.linhas.append(bloco.texto)
            atual.unidades.append((bloco.rotulo, bloco.texto))
            continue

        if atual is None:
            continue  # Summary, preamble, and recitals have no article citation.

        if bloco.tipo == "paragrafo":
            paragrafo_corrente, inciso_corrente = bloco.rotulo, None
            rotulo = f"{atual.artigo}, {bloco.rotulo}"
        elif bloco.tipo == "inciso":
            inciso_corrente = bloco.rotulo
            partes = [atual.artigo, paragrafo_corrente, bloco.rotulo]
            rotulo = ", ".join(p for p in partes if p)
        elif bloco.tipo == "alinea":
            partes = [atual.artigo, paragrafo_corrente, inciso_corrente, bloco.rotulo]
            rotulo = ", ".join(p for p in partes if p)
        else:
            partes = [atual.artigo, paragrafo_corrente, inciso_corrente]
            rotulo = ", ".join(p for p in partes if p)

        atual.linhas.append(bloco.texto)
        atual.unidades.append((rotulo, bloco.texto))

    fechar(atual)
    logger.info(
        "chunking concluido",
        extra={
            "norma": norma.id_norma,
            "pais": len(pais),
            "filhos": len(filhos),
            "blocos_riscados_descartados": descartados,
        },
    )
    return pais, filhos
