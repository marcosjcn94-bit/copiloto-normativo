"""Collect the regulations listed in `config/corpus.toml`.

Existing files are reused so an interrupted collection can resume without
downloading them again. An injected callable owns network access, allowing
tests to run without contacting BCB.
"""

from __future__ import annotations

import json
import logging
import tomllib
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from copiloto.ingestao.chunking import Norma
from copiloto.resiliencia import Disjuntor, DisjuntorAberto, PoliticaDeRetentativa, com_retentativa

logger = logging.getLogger(__name__)

STATUS_VALIDOS = frozenset({"vigente", "revogada"})


@dataclass(frozen=True, slots=True)
class NormaDoCorpus:
    """Validated `[[norma]]` entry from `corpus.toml`."""

    tipo: str
    numero: str
    ano: int
    data: date
    tema: str
    status_vigencia: str
    url: str

    @property
    def norma(self) -> Norma:
        return Norma(
            tipo=self.tipo,
            numero=self.numero,
            ano=self.ano,
            revogada=self.status_vigencia == "revogada",
        )

    @property
    def id_norma(self) -> str:
        return self.norma.id_norma


@dataclass(frozen=True, slots=True)
class Corpus:
    endpoint_normativo: str
    endpoint_busca: str
    normas: list[NormaDoCorpus]


@dataclass
class RelatorioDeColeta:
    """Record the work performed so reruns can demonstrate idempotence."""

    baixadas: list[str] = field(default_factory=list)
    reaproveitadas: list[str] = field(default_factory=list)
    falhas: dict[str, str] = field(default_factory=dict)
    divergencias_de_vigencia: dict[str, str] = field(default_factory=dict)

    @property
    def total_em_disco(self) -> int:
        return len(self.baixadas) + len(self.reaproveitadas)


def carregar_corpus(caminho: Path) -> Corpus:
    """Validate the curated corpus independently of network access."""
    dados = tomllib.loads(caminho.read_text(encoding="utf-8"))
    fonte = dados["fonte"]
    normas: list[NormaDoCorpus] = []
    vistos: set[str] = set()
    for bruto in dados["norma"]:
        norma = NormaDoCorpus(**bruto)
        if norma.status_vigencia not in STATUS_VALIDOS:
            raise ValueError(
                f"status_vigencia inválido em {norma.id_norma}: {norma.status_vigencia}"
            )
        if norma.id_norma in vistos:
            raise ValueError(f"norma duplicada no corpus: {norma.id_norma}")
        vistos.add(norma.id_norma)
        normas.append(norma)
    return Corpus(
        endpoint_normativo=fonte["endpoint_normativo"],
        endpoint_busca=fonte["endpoint_busca"],
        normas=normas,
    )


def caminho_do_bruto(destino: Path, norma: NormaDoCorpus) -> Path:
    return destino / f"{norma.id_norma}.json"


def _escolher_versao(conteudo: list[dict[str, Any]], norma: NormaDoCorpus) -> dict[str, Any]:
    """Resolve multiple records with the same number using the configured year.

    Regulation numbers can recur across categories and time periods.
    """
    for registro in conteudo:
        if str(registro.get("Data", ""))[:4] == str(norma.ano):
            return registro
    return conteudo[0]


def coletar(
    corpus: Corpus,
    destino: Path,
    *,
    buscar: Callable[[str, dict[str, str]], list[dict[str, Any]]],
    forcar: bool = False,
    politica: PoliticaDeRetentativa | None = None,
    disjuntor: Disjuntor | None = None,
    dormir: Callable[[float], None] | None = None,
) -> RelatorioDeColeta:
    """Retrieve missing documents and return a collection report.

    Use `forcar=True` to refresh existing files when the source publishes
    a new version.
    """
    destino.mkdir(parents=True, exist_ok=True)
    protecao = disjuntor or Disjuntor()
    relatorio = RelatorioDeColeta()
    extras: dict[str, Any] = {"dormir": dormir} if dormir else {}

    for norma in corpus.normas:
        arquivo = caminho_do_bruto(destino, norma)
        if arquivo.exists() and not forcar:
            relatorio.reaproveitadas.append(norma.id_norma)
            continue
        try:
            conteudo = com_retentativa(
                lambda n=norma: protecao.executar(
                    lambda: buscar(corpus.endpoint_normativo, {"p1": n.tipo, "p2": n.numero})
                ),
                politica=politica,
                descricao=f"coleta {norma.id_norma}",
                **extras,
            )
        except DisjuntorAberto as erro:
            relatorio.falhas[norma.id_norma] = f"disjuntor aberto: {erro}"
            logger.error("coleta interrompida", extra={"norma": norma.id_norma})
            continue
        except Exception as erro:  # noqa: BLE001 - a single regulation failure leaves the remaining corpus available
            relatorio.falhas[norma.id_norma] = f"{type(erro).__name__}: {erro}"
            continue

        if not conteudo:
            relatorio.falhas[norma.id_norma] = "fonte devolveu conteúdo vazio"
            continue

        registro = _escolher_versao(conteudo, norma)
        coletado = "revogada" if registro.get("Revogado") else "vigente"
        if coletado != norma.status_vigencia:
            relatorio.divergencias_de_vigencia[norma.id_norma] = (
                f"declarado={norma.status_vigencia} coletado={coletado}"
            )
        arquivo.write_text(json.dumps(registro, ensure_ascii=False), encoding="utf-8")
        relatorio.baixadas.append(norma.id_norma)

    logger.info(
        "coleta concluida",
        extra={
            "baixadas": len(relatorio.baixadas),
            "reaproveitadas": len(relatorio.reaproveitadas),
            "falhas": len(relatorio.falhas),
            "divergencias": len(relatorio.divergencias_de_vigencia),
        },
    )
    return relatorio


def buscar_no_bcb(timeout: float = 60.0) -> Callable[[str, dict[str, str]], list[dict[str, Any]]]:
    """Production Busca de Normas client, isolated for testability."""
    import httpx

    def buscar(endpoint: str, parametros: dict[str, str]) -> list[dict[str, Any]]:
        resposta = httpx.get(endpoint, params=parametros, timeout=timeout)
        resposta.raise_for_status()
        return resposta.json().get("conteudo") or []

    return buscar
