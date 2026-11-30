"""Run lexical BM25 against the sparse index written during Phase 2.

Exact terms matter for citations such as "o que diz a Resolução nº 4.893".
Lexical search distinguishes identifiers such as `4.658` and `4.568`.
Return pairs of IDs and scores. The retriever obtains passage text from
the vector adapter before reranking.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Container
from pathlib import Path
from typing import Any

from copiloto.ingestao.chunking import id_norma_do_chunk
from copiloto.ingestao.indexacao import tokenizar

logger = logging.getLogger(__name__)


class BuscaEsparsa:
    """BM25 rebuilt from the tokenized corpus in `indices/bm25.json`."""

    def __init__(self, ids: list[str], tokens: list[list[str]]) -> None:
        if len(ids) != len(tokens):
            raise ValueError("indice esparso inconsistente: ids e tokens de tamanhos diferentes")
        self._ids = ids
        self._indice: Any | None = None
        self._tokens = tokens
        self._por_norma: dict[str, frozenset[str]] | None = None

    @classmethod
    def carregar(cls, caminho: Path) -> BuscaEsparsa:
        """Read the indexing output and rebuild BM25 from JSON.

        The portable token representation avoids version-bound serialized objects
        and pickle deserialization's code execution behavior.
        """
        payload = json.loads(caminho.read_text(encoding="utf-8"))
        return cls(list(payload["ids"]), [list(t) for t in payload["tokens"]])

    def _carregar(self) -> Any:
        if self._indice is None:
            from rank_bm25 import BM25Okapi

            # BM25Okapi divides by average document length.
            # Reject an empty corpus before it can divide by zero.
            if not self._tokens:
                raise ValueError("indice esparso vazio — rodar a indexacao da Fase 2 antes")
            self._indice = BM25Okapi(self._tokens)
        return self._indice

    def __len__(self) -> int:
        return len(self._ids)

    def ids_da_norma(self, id_norma: str) -> frozenset[str]:
        """Return index IDs in a regulation for `ids_permitidos`.

        The sparse index owns its ID list and builds each regulation's mapping once.
        """
        if self._por_norma is None:
            agrupado: dict[str, set[str]] = {}
            for id_ in self._ids:
                agrupado.setdefault(id_norma_do_chunk(id_), set()).add(id_)
            self._por_norma = {norma: frozenset(ids) for norma, ids in agrupado.items()}
        return self._por_norma.get(id_norma, frozenset())

    def buscar(
        self,
        pergunta: str,
        *,
        k: int,
        ids_permitidos: Container[str] | None = None,
    ) -> list[tuple[str, float]]:
        """Return the highest-scoring `k` pairs of ID and score.

        Use the indexing tokenizer to keep terms aligned. Restrict to
        `ids_permitidos` before selecting the top `k`, so other regulations cannot
        crowd out matches from the scoped regulation. `get_scores` already scores
        all indexed documents.
        """
        consulta = tokenizar(pergunta)
        if not consulta:
            return []
        scores = self._carregar().get_scores(consulta)
        pares = zip(self._ids, scores, strict=True)
        if ids_permitidos is not None:
            pares = ((id_, s) for id_, s in pares if id_ in ids_permitidos)
        ordenados = sorted(pares, key=lambda par: -par[1])
        # A zero score represents no shared term.
        # Exclude it so RRF cannot promote an irrelevant hit on rank alone.
        return [(id_, float(score)) for id_, score in ordenados[:k] if score > 0.0]
