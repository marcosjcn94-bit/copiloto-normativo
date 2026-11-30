"""Fuse dense and sparse candidates, rerank them, and return complete articles.

This layer alone reads `config/parametros.toml`. Other modules receive limits
directly, making isolated tests independent of configuration files.
The SQL catalog retrieves the full parent article via `id_pai`. Small
indexed children support precise retrieval, and complete parents provide
coherent and verifiable citation context (§4.2.6 of the briefing).
"""

from __future__ import annotations

import logging
import sqlite3
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from copiloto.assinatura import NOME_DO_ARQUIVO, conferir_assinatura
from copiloto.recuperacao.adapters.base import AdaptadorVetorial, Ocorrencia
from copiloto.recuperacao.denso import BuscaDensa
from copiloto.recuperacao.esparso import BuscaEsparsa
from copiloto.recuperacao.fusao import rrf
from copiloto.recuperacao.rerank import Reordenador

logger = logging.getLogger(__name__)

Modo = Literal["denso", "hibrido", "hibrido_rerank"]
MODOS: tuple[Modo, ...] = ("denso", "hibrido", "hibrido_rerank")


@dataclass(frozen=True, slots=True)
class ParametrosRecuperacao:
    """Typed `[recuperacao]` section.

    Validate unknown or mistyped keys at configuration load.
    """

    k_denso: int
    k_esparso: int
    k_rrf: int
    k_final: int
    score_minimo: float
    max_chars_trecho: int
    colecao: str
    modelo_embedding: str
    modelo_rerank: str


@dataclass(frozen=True, slots=True)
class Trecho:
    """Citable article and regulatory status supplied to the model."""

    id: str
    id_norma: str
    norma: str
    artigo: str
    numero_artigo: int
    texto: str
    score: float
    revogada: bool
    capitulo: str = ""
    secao: str = ""

    @property
    def citacao(self) -> str:
        """Format `Resolução BCB nº 85, de 2021, art. 7º` and flag repealed rules."""
        base = f"{self.norma}, {self.artigo.lower()}"
        return f"{base} (REVOGADA)" if self.revogada else base


def carregar_parametros(caminho: Path) -> ParametrosRecuperacao:
    """Load `config/parametros.toml` and reject missing or extra keys."""
    secao = tomllib.loads(caminho.read_text(encoding="utf-8"))["recuperacao"]
    return ParametrosRecuperacao(**secao)


class Recuperador:
    """Full retrieval pipeline through a single method."""

    def __init__(
        self,
        *,
        densa: BuscaDensa,
        esparsa: BuscaEsparsa,
        reordenador: Reordenador,
        parametros: ParametrosRecuperacao,
        catalogo: sqlite3.Connection | None = None,
    ) -> None:
        self._densa = densa
        self._esparsa = esparsa
        self._reordenador = reordenador
        self._parametros = parametros
        self._catalogo = catalogo

    @classmethod
    def abrir(
        cls,
        raiz: Path,
        *,
        adaptador: AdaptadorVetorial | None = None,
        catalogo: sqlite3.Connection | None = None,
    ) -> Recuperador:
        """Assemble the pipeline from the indexed artifacts.

        Inject the vector adapter to switch between Chroma and Azure AI Search.
        HTTP workers can share a catalog connection configured by the application.
        A default SQLite connection opened on the main thread with
        `check_same_thread=True` would fail when a worker queried it.
        """
        parametros = carregar_parametros(raiz / "config" / "parametros.toml")
        # Validate the encoder signature before loading models.
        # An incompatible index can silently return wrong neighbors. See `assinatura.py`.
        conferir_assinatura(raiz / "indices" / NOME_DO_ARQUIVO, modelo=parametros.modelo_embedding)
        if adaptador is None:
            from copiloto.recuperacao.adapters.chroma import AdaptadorChroma

            adaptador = AdaptadorChroma.abrir(
                raiz / "indices" / "chroma", colecao=parametros.colecao
            )
        if catalogo is None:
            catalogo = sqlite3.connect(raiz / "data" / "catalogo.sqlite")
        catalogo.row_factory = sqlite3.Row
        return cls(
            densa=BuscaDensa(adaptador, modelo=parametros.modelo_embedding),
            esparsa=BuscaEsparsa.carregar(raiz / "indices" / "bm25.json"),
            reordenador=Reordenador(
                modelo=parametros.modelo_rerank,
                cache=str(raiz / "indices" / "flashrank"),
            ),
            parametros=parametros,
            catalogo=catalogo,
        )

    @property
    def parametros(self) -> ParametrosRecuperacao:
        return self._parametros

    @property
    def catalogo(self) -> sqlite3.Connection | None:
        """Expose the catalog connection for caller-side scope resolution.

        The retrieval tool and ablation both need this connection to resolve
        regulation metadata without depending on the private attribute.
        """
        return self._catalogo

    def buscar(
        self,
        pergunta: str,
        *,
        modo: Modo = "hibrido_rerank",
        filtro: Mapping[str, Any] | None = None,
        k_final: int | None = None,
        escopo: str | None = None,
    ) -> list[Trecho]:
        """Run the pipeline and return up to `k_final` articles.

        The ablation selects `modo` on this method so each measured configuration
        shares the implementation. An `escopo` value limits both dense and BM25
        search to the same `id_norma`, as in «segundo a Circular nº 3.979, quem é
        o responsável…». Scoping can reduce the search from 344 articles to the
        50 articles in the specified regulation. Apply it with vector `where`
        and BM25 `ids_permitidos` before fusion.
        """
        if modo not in MODOS:
            raise ValueError(f"modo desconhecido: {modo!r}")
        p = self._parametros
        limite = k_final if k_final is not None else p.k_final
        filtro_denso = {**dict(filtro or {}), "id_norma": escopo} if escopo else filtro

        densas = self._densa.buscar(pergunta, k=p.k_denso, filtro=filtro_denso)
        conhecidas = {o.id: o for o in densas}

        if modo == "denso":
            candidatas = densas
        else:
            permitidos = self._esparsa.ids_da_norma(escopo) if escopo else None
            esparsas = self._esparsa.buscar(pergunta, k=p.k_esparso, ids_permitidos=permitidos)
            fundidos = rrf([[o.id for o in densas], [id_ for id_, _ in esparsas]], k_rrf=p.k_rrf)
            candidatas = self._hidratar(fundidos, conhecidas)

        if modo == "hibrido_rerank":
            candidatas = self._reordenador.reordenar(pergunta, candidatas)
            candidatas = [o for o in candidatas if o.score >= p.score_minimo]

        return self._entregar_artigos(candidatas, limite=limite)

    def _hidratar(
        self, fundidos: Sequence[tuple[str, float]], conhecidas: Mapping[str, Ocorrencia]
    ) -> list[Ocorrencia]:
        """Hydrate all BM25-only IDs in one adapter call."""
        faltantes = [id_ for id_, _ in fundidos if id_ not in conhecidas]
        buscadas = self._densa.obter(faltantes) if faltantes else {}
        saida: list[Ocorrencia] = []
        for id_, score in fundidos:
            achada = conhecidas.get(id_) or buscadas.get(id_)
            if achada is None:
                # A BM25 ID missing from the vector store suggests the indexes were
                # created by different indexing runs. Continue retrieval and rerun
                # `indexacao.py` to reconcile them.
                logger.warning("id do esparso ausente no vetorial", extra={"id": id_})
                continue
            saida.append(
                Ocorrencia(id=achada.id, texto=achada.texto, metadata=achada.metadata, score=score)
            )
        return saida

    def _entregar_artigos(self, candidatas: Sequence[Ocorrencia], *, limite: int) -> list[Trecho]:
        """Collapse child chunks into unique parent articles in arrival order.

        This avoids repeated paragraphs from one article consuming the context.
        The `k_final` limit therefore counts distinct articles.
        """
        melhores: dict[str, Ocorrencia] = {}
        for ocorrencia in candidatas:
            id_pai = ocorrencia.id_pai
            if not id_pai:
                # A missing parent indicates an older chunking format.
                # Skip the chunk because it cannot support an article citation.
                logger.warning("chunk sem id_pai na metadata", extra={"id": ocorrencia.id})
                continue
            if id_pai not in melhores and len(melhores) >= limite:
                break
            if id_pai not in melhores:
                melhores[id_pai] = ocorrencia

        # Candidates are ranked from best to worst. Each article's first
        # child is its best-ranked hit, so dictionary insertion order
        # preserves the final ranking.
        textos = self._textos_dos_artigos(list(melhores))
        return [
            _para_trecho(
                id_pai, ocorrencia, textos.get(id_pai), max_chars=self._parametros.max_chars_trecho
            )
            for id_pai, ocorrencia in melhores.items()
        ]

    def _textos_dos_artigos(self, ids: Sequence[str]) -> dict[str, sqlite3.Row]:
        """Fetch the whole article when its parent is available in the catalog."""
        if self._catalogo is None or not ids:
            return {}
        # Interpolate only the number of SQL placeholders.
        # Bind IDs separately as query parameters.
        marcadores = ",".join("?" * len(ids))
        linhas = self._catalogo.execute(
            "SELECT id, texto, artigo, numero_artigo, capitulo, secao FROM artigos "
            f"WHERE id IN ({marcadores})",
            list(ids),
        ).fetchall()
        return {linha["id"]: linha for linha in linhas}


AVISO_DE_CORTE = "\n[…artigo truncado aqui: {omitidos} caracteres omitidos]"


def encurtar_artigo(texto: str, *, max_chars: int) -> str:
    """Truncate an article that exceeds its context budget and flag the truncation.

    The 344 articles had 401 median characters and a maximum of 16,437.
    Five median articles consume about 575 tokens, and the longest consumes
    about 4,700. The Phase 7 overflow came from a single long article.
    A per-article budget limits the effect on recall across the 32 benchmark
    questions because approximately 4% of articles exceed it.

    Mark truncated content explicitly so the model can distinguish an unseen
    provision from an omitted tail. Prefer the last usable paragraph boundary
    to avoid cutting a regulatory obligation in the middle. Fall back to the
    hard limit if no usable boundary exists.
    """
    if max_chars <= 0 or len(texto) <= max_chars:
        return texto
    cabeca = texto[:max_chars]
    quebra = cabeca.rfind("\n")
    # Use the paragraph break only if it preserves at least three quarters
    # of the budget. A long single caput may have no break near the limit.
    if quebra >= max_chars * 3 // 4:
        cabeca = cabeca[:quebra]
    return cabeca.rstrip() + AVISO_DE_CORTE.format(omitidos=len(texto) - len(cabeca))


def _para_trecho(
    id_pai: str, ocorrencia: Ocorrencia, artigo: sqlite3.Row | None, *, max_chars: int
) -> Trecho:
    """Combine child metadata with the parent text when the catalog has it."""
    meta = ocorrencia.metadata
    return Trecho(
        id=id_pai,
        id_norma=str(meta.get("id_norma", "")),
        norma=str(meta.get("norma", "")),
        artigo=str(artigo["artigo"] if artigo is not None else meta.get("artigo", "")),
        numero_artigo=int(
            artigo["numero_artigo"] if artigo is not None else meta.get("numero_artigo", 0)
        ),
        texto=encurtar_artigo(
            str(artigo["texto"]) if artigo is not None else ocorrencia.texto,
            max_chars=max_chars,
        ),
        score=ocorrencia.score,
        revogada=bool(meta.get("revogada", False)),
        capitulo=str(artigo["capitulo"] if artigo is not None else meta.get("capitulo", "")),
        secao=str(artigo["secao"] if artigo is not None else meta.get("secao", "")),
    )
