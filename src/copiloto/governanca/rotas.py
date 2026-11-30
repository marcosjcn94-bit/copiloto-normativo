"""Expose four governance endpoints backed by files rather than the conversational service.
Each call reads current data. The consistency endpoint runs the referenced control tests
in subprocesses, so its response takes longer than the inventory and dashboard lookups.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from copiloto.governanca.coerencia import verificar
from copiloto.governanca.ficha import carregar_ficha
from copiloto.governanca.inventario import inventario
from copiloto.governanca.metricas import carregar_resultados, metricas_do_painel, roi_estimado

logger = logging.getLogger(__name__)


def criar_router_governanca() -> APIRouter:
    router = APIRouter(prefix="/governanca", tags=["governanca"])

    @router.get("/ficha")
    def ficha() -> dict:
        return carregar_ficha().model_dump(mode="json")

    @router.get("/inventario")
    def inventario_da_frota() -> dict:
        f = carregar_ficha()
        return inventario(modelos_da_ficha=tuple(f.modelos))

    @router.get("/metricas")
    def metricas() -> dict:
        resultados = carregar_resultados()
        return {
            "metricas": metricas_do_painel(resultados),
            "roi": roi_estimado(resultados),
        }

    @router.get("/coerencia")
    def coerencia() -> JSONResponse:
        f = carregar_ficha()
        divergencias = verificar(f)
        corpo = {"divergencias": [d.como_dicionario() for d in divergencias]}
        if divergencias:
            logger.warning("ficha divergente do código", extra={"total": len(divergencias)})
        return JSONResponse(status_code=200 if not divergencias else 409, content=corpo)

    return router
