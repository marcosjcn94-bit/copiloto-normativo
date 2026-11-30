"""Combine dense and sparse rankings using Reciprocal Rank Fusion.

Cosine and BM25 scores are on different scales, so use rank positions:

    score(d) = Σ 1 / (k_rrf + rank(d, list))

At `k_rrf=60`, first and second places contribute 1/61 and 1/62.
The small difference favors candidates that rank well across lists.
The function is stateless and can be tested without models or I/O.
"""

from __future__ import annotations

from collections.abc import Sequence


def rrf(rankings: Sequence[Sequence[str]], *, k_rrf: int) -> list[tuple[str, float]]:
    """Merge ranked ID lists, best first.

    Each list represents one source. Use the first occurrence of repeated IDs
    and break ties by ID for a deterministic ablation result.
    """
    if k_rrf <= 0:
        raise ValueError("k_rrf deve ser positivo")

    acumulado: dict[str, float] = {}
    for lista in rankings:
        for posto, id_ in enumerate(dict.fromkeys(lista), start=1):
            acumulado[id_] = acumulado.get(id_, 0.0) + 1.0 / (k_rrf + posto)
    return sorted(acumulado.items(), key=lambda par: (-par[1], par[0]))
