"""Contract for vector storage.

The retrieval pipeline depends on this protocol and accepts a Chroma or
Azure adapter. Use `buscar` for similarity search and `obter` to hydrate
BM25 results by ID before reranking. BM25 itself keeps IDs and tokens.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable


@dataclass(frozen=True, slots=True)
class Ocorrencia:
    """A retrieved child chunk with its original score.

    Cosine similarity, BM25 weights, and cross-encoder scores use different
    scales. RRF therefore combines their ranks.
    """

    id: str
    texto: str
    metadata: Mapping[str, Any]
    score: float

    @property
    def id_pai(self) -> str:
        """Identifier of the parent article returned to the caller."""
        return str(self.metadata.get("id_pai", ""))


@runtime_checkable
class AdaptadorVetorial(Protocol):
    """Minimum vector-store interface required by retrieval."""

    def buscar(
        self,
        vetor: Sequence[float],
        *,
        k: int,
        filtro: Mapping[str, Any] | None = None,
    ) -> list[Ocorrencia]:
        """Return the `k` nearest neighbors of `vetor`, closest first."""
        ...

    def obter(self, ids: Sequence[str]) -> dict[str, Ocorrencia]:
        """Hydrate IDs into hits and omit any missing records."""
        ...
