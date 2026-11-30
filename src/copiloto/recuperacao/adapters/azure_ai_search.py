"""Azure AI Search adapter for the shared vector-store protocol.

Validation covers the adapter contract and REST payload. A live Azure AI
Search deployment was outside this zero-cost project (§3 of the briefing).
The adapter can be swapped for Chroma without editing `retriever.py`.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from typing import Any

from copiloto.recuperacao.adapters.base import Ocorrencia

logger = logging.getLogger(__name__)

VERSAO_API = "2024-07-01"

# Azure fields mirror Chroma data: child ID, searchable text, vector,
# and citation metadata.
CAMPO_ID = "id"
CAMPO_TEXTO = "texto"
CAMPO_VETOR = "vetor"


class AdaptadorAzureAISearch:
    """Implement `AdaptadorVetorial` over the Azure AI Search REST API."""

    def __init__(self, cliente: Any, *, indice: str) -> None:
        """Accept a preconfigured `httpx.Client` with base URL and api-key header.

        Injection allows isolated tests without contacting Azure or hardcoding credentials.
        """
        self._cliente = cliente
        self._indice = indice

    def buscar(
        self,
        vetor: Sequence[float],
        *,
        k: int,
        filtro: Mapping[str, Any] | None = None,
    ) -> list[Ocorrencia]:
        corpo: dict[str, Any] = {
            "count": False,
            "select": f"{CAMPO_ID},{CAMPO_TEXTO}",
            "vectorQueries": [
                {"kind": "vector", "vector": list(vetor), "fields": CAMPO_VETOR, "k": k}
            ],
        }
        if filtro:
            corpo["filter"] = _odata(filtro)
        resposta = self._cliente.post(
            f"/indexes/{self._indice}/docs/search",
            params={"api-version": VERSAO_API},
            json=corpo,
        )
        resposta.raise_for_status()
        return [_para_ocorrencia(doc) for doc in resposta.json().get("value", [])]

    def obter(self, ids: Sequence[str]) -> dict[str, Ocorrencia]:
        pedidos = list(dict.fromkeys(ids))
        if not pedidos:
            return {}
        resposta = self._cliente.post(
            f"/indexes/{self._indice}/docs/search",
            params={"api-version": VERSAO_API},
            json={
                "search": "*",
                "top": len(pedidos),
                "filter": _odata({CAMPO_ID: pedidos}),
                "select": f"{CAMPO_ID},{CAMPO_TEXTO}",
            },
        )
        resposta.raise_for_status()
        achados = [_para_ocorrencia(doc) for doc in resposta.json().get("value", [])]
        return {ocorrencia.id: ocorrencia for ocorrencia in achados}


def _para_ocorrencia(documento: Mapping[str, Any]) -> Ocorrencia:
    """Use `@search.score` as the Azure score and the remaining fields as metadata."""
    metadata = {
        chave: valor
        for chave, valor in documento.items()
        if chave not in {CAMPO_ID, CAMPO_TEXTO, CAMPO_VETOR} and not chave.startswith("@")
    }
    return Ocorrencia(
        id=str(documento.get(CAMPO_ID, "")),
        texto=str(documento.get(CAMPO_TEXTO, "")),
        metadata=metadata,
        score=float(documento.get("@search.score", 0.0)),
    )


def _odata(filtro: Mapping[str, Any]) -> str:
    """Translate the supported equality and membership filters to OData.

    Double single quotes as required by OData to preserve apostrophes in values.
    """
    clausulas: list[str] = []
    for campo, valor in filtro.items():
        if isinstance(valor, (list, tuple, set)):
            alternativas = " or ".join(f"{campo} eq {_literal(v)}" for v in valor)
            clausulas.append(f"({alternativas})")
        else:
            clausulas.append(f"{campo} eq {_literal(valor)}")
    return " and ".join(clausulas)


def _literal(valor: Any) -> str:
    if isinstance(valor, bool):
        return "true" if valor else "false"
    if isinstance(valor, (int, float)):
        return str(valor)
    return "'" + str(valor).replace("'", "''") + "'"
