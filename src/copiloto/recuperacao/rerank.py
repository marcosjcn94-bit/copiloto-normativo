"""Rerank candidates with a CPU-based FlashRank ONNX cross-encoder.

The cross-encoder scores each question and passage jointly. Apply it only
to fused candidates and assess its contribution through the ablation
specified in the briefing (§6).

On the recorded 50 candidates, `ms-marco-MultiBERT-L-12` scored them between
0.993 and 0.999, a spread of 0.006. The correct article fell from sixth
to 43rd. The English-trained `ms-marco-MiniLM-L-12-v2` produced a spread
of 0.49 on the same candidates. Measure score spread before rerunning an
ablation with a replacement model.

Load the ranker on its first call and reuse it after the dense-model step.
"""

from __future__ import annotations

import logging
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from copiloto.recuperacao.adapters.base import Ocorrencia

logger = logging.getLogger(__name__)


class Reordenador:
    """Reorder retrieved hits by relevance to the question."""

    def __init__(self, *, modelo: str, cache: str | None = None) -> None:
        self._modelo = modelo
        self._cache = cache
        self._ranker: Any | None = None

    def _carregar(self) -> Any:
        if self._ranker is None:
            from flashrank import Ranker

            logger.info("carregando modelo de rerank", extra={"modelo": self._modelo})
            # Set `cache_dir` explicitly. FlashRank defaults to `/tmp`,
            # which on Windows can resolve to a directory at the volume root
            # and cause repeated downloads. Keep ONNX weights beside the
            # indexes ignored by Git.
            self._ranker = Ranker(
                model_name=self._modelo,
                cache_dir=self._cache or str(Path(tempfile.gettempdir()) / "flashrank"),
            )
        return self._ranker

    def reordenar(self, pergunta: str, ocorrencias: Sequence[Ocorrencia]) -> list[Ocorrencia]:
        """Return the same hits in relevance order with cross-encoder scores.

        The new score replaces the original for comparison with `score_minimo`.
        The retriever owns the threshold and reads `parametros.toml`.
        """
        if not ocorrencias:
            return []
        from flashrank import RerankRequest

        passagens = [{"id": o.id, "text": o.texto} for o in ocorrencias]
        por_id = {o.id: o for o in ocorrencias}
        resultado = self._carregar().rerank(RerankRequest(query=pergunta, passages=passagens))
        return [
            Ocorrencia(
                id=por_id[item["id"]].id,
                texto=por_id[item["id"]].texto,
                metadata=por_id[item["id"]].metadata,
                score=float(item["score"]),
            )
            for item in resultado
            if item["id"] in por_id
        ]
