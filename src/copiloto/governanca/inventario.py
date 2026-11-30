"""Build the provider inventory from the repository. Report implemented systems separately
from planned providers declared by the governance record.
"""

from __future__ import annotations

import importlib
import inspect
import logging
from dataclasses import dataclass
from pathlib import Path

from copiloto.governanca.ficha import ModeloDeIA

logger = logging.getLogger(__name__)

RAIZ_PADRAO = Path(__file__).resolve().parents[3]

# Exclude the protocol module and the package initializer
# because neither implements a provider. Explicit exclusions
# also prevent a future helper with a generation method
# from being classified as an implementation.
_NAO_PROVEDORES = {"__init__", "provedor"}


@dataclass(frozen=True, slots=True)
class SistemaDeIA:
    """An implemented or planned system in the fleet."""

    id_sistema: str
    papel: str
    origem: str
    implementado: bool


def _cumpre_provedor(classe: type) -> bool:
    """Identify providers structurally by their system ID and callable generation method."""
    return isinstance(getattr(classe, "id_sistema", None), str) and callable(
        getattr(classe, "gerar", None)
    )


def _classes_de_provedor(raiz: Path) -> list[type]:
    """Find classes in the provider package that implement the protocol."""
    pasta_llm = raiz / "src" / "copiloto" / "llm"
    encontradas: list[type] = []
    for arquivo in sorted(pasta_llm.glob("*.py")):
        nome = arquivo.stem
        if nome in _NAO_PROVEDORES:
            continue
        modulo = importlib.import_module(f"copiloto.llm.{nome}")
        for _, classe in inspect.getmembers(modulo, inspect.isclass):
            if classe.__module__ != modulo.__name__:
                continue  # Ignore classes imported from other modules.
            if _cumpre_provedor(classe):
                encontradas.append(classe)
    return encontradas


def _id_sistema_da_classe(classe: type) -> str | None:
    """Read the system ID from the class without instantiating it or requiring credentials."""
    valor = getattr(classe, "id_sistema", None)
    return valor if isinstance(valor, str) and valor else None


def frota_real(raiz: Path = RAIZ_PADRAO) -> tuple[SistemaDeIA, ...]:
    """Discover implemented language-model providers and the evaluation judge."""
    sistemas: list[SistemaDeIA] = []
    for classe in _classes_de_provedor(raiz):
        id_sistema = _id_sistema_da_classe(classe)
        if id_sistema is None:
            logger.warning(
                "classe cumpre ProvedorLLM sem id_sistema fixo", extra={"classe": classe.__name__}
            )
            continue
        sistemas.append(
            SistemaDeIA(
                id_sistema=id_sistema,
                papel="primario",
                origem=f"{classe.__module__}.{classe.__name__}",
                implementado=True,
            )
        )

    from evals.rodar import ID_SISTEMA_JUIZ

    sistemas.append(
        SistemaDeIA(
            id_sistema=ID_SISTEMA_JUIZ,
            papel="juiz",
            origem="evals.rodar.Juiz",
            implementado=True,
        )
    )
    return tuple(sistemas)


def frota_prevista(modelos_da_ficha: tuple[ModeloDeIA, ...]) -> tuple[SistemaDeIA, ...]:
    """List declared models with no implementation."""
    return tuple(
        SistemaDeIA(
            id_sistema=m.id_sistema,
            papel=m.papel,
            origem="config/governanca.yaml",
            implementado=False,
        )
        for m in modelos_da_ficha
        if not m.implementado
    )


def inventario(raiz: Path = RAIZ_PADRAO, modelos_da_ficha: tuple[ModeloDeIA, ...] = ()) -> dict:
    """Return a JSON-ready inventory of implemented and planned systems."""
    real = frota_real(raiz)
    prevista = frota_prevista(modelos_da_ficha)
    return {
        "sistemas": [
            {
                "id_sistema": s.id_sistema,
                "papel": s.papel,
                "origem": s.origem,
                "implementado": s.implementado,
            }
            for s in (*real, *prevista)
        ],
        "total_implementados": len(real),
        "total_previstos": len(prevista),
    }
