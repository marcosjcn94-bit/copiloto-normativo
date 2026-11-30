"""Embed the query and retrieve its nearest neighbors through the adapter.

Semantic matches can link "requisitos para contratação de nuvem" with rules on
"serviços de processamento e armazenamento de dados" despite vocabulary
differences. See `esparso.py` for exact-term matching.

Load and reuse the ONNX model at the first query to respect the 8 GB machine
budget in the briefing (§3.1).
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from typing import Any

from copiloto.recuperacao.adapters.base import AdaptadorVetorial, Ocorrencia

logger = logging.getLogger(__name__)


class BuscaDensa:
    """Embed the question and query the storage adapter."""

    def __init__(self, adaptador: AdaptadorVetorial, *, modelo: str) -> None:
        self._adaptador = adaptador
        self._modelo = modelo
        self._embedder: Any | None = None

    def _carregar(self) -> Any:
        """Load the model lazily and reuse it across calls."""
        if self._embedder is None:
            from fastembed import TextEmbedding

            logger.info("carregando modelo de embedding", extra={"modelo": self._modelo})
            self._embedder = TextEmbedding(model_name=self._modelo)
        return self._embedder

    def vetorizar(self, texto: str) -> list[float]:
        """Return one vector per input text. FastEmbed yields NumPy arrays."""
        (vetor,) = self._carregar().embed([texto])
        return [float(x) for x in vetor]

    def buscar(
        self,
        pergunta: str,
        *,
        k: int,
        filtro: Mapping[str, Any] | None = None,
    ) -> list[Ocorrencia]:
        return self._adaptador.buscar(self.vetorizar(pergunta), k=k, filtro=filtro)

    def obter(self, ids: Sequence[str]) -> dict[str, Ocorrencia]:
        """Delegate hydration of BM25 IDs to the adapter that stores the text."""
        return self._adaptador.obter(ids)
