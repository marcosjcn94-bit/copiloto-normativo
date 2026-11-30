"""Check the governance record against four sources of implementation evidence. Return each
difference so users can correct the record.
"""

from __future__ import annotations

import subprocess
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path

from copiloto.governanca.ficha import FichaDoSistema, carregar_ficha
from copiloto.governanca.inventario import frota_real

RAIZ_PADRAO = Path(__file__).resolve().parents[3]
TOML_PADRAO = RAIZ_PADRAO / "config" / "parametros.toml"

# Allow time for interpreter startup and an offline control test.
# The tests themselves use only local patterns.
# Report a timeout as a discrepancy to avoid hanging
# the governance endpoint.
TIMEOUT_TESTE = 30.0


@dataclass(frozen=True, slots=True)
class Divergencia:
    """A field whose declaration differs from its implementation."""

    verificacao: str
    campo: str
    declarado: object
    real: object

    def como_dicionario(self) -> dict[str, object]:
        return {
            "verificacao": self.verificacao,
            "campo": self.campo,
            "declarado": self.declarado,
            "real": self.real,
        }


def _toml(caminho: Path) -> dict:
    return tomllib.loads(caminho.read_text(encoding="utf-8"))


def verificar_limites_operacionais(
    ficha: FichaDoSistema, toml_caminho: Path = TOML_PADRAO
) -> list[Divergencia]:
    """Compare operational limits with the graph and model configuration."""
    dados = _toml(toml_caminho)
    reais = {
        "max_passos": dados["grafo"]["max_passos"],
        "max_autocorrecao": dados["grafo"]["max_autocorrecao"],
        "max_tentativas_resposta": dados["grafo"]["max_tentativas_resposta"],
        "temperatura": dados["llm"]["temperatura"],
        "max_tokens_ctx": dados["llm"]["max_tokens_ctx"],
    }
    declarados = ficha.limites_operacionais.model_dump()
    return [
        Divergencia("limites_operacionais", campo, declarados[campo], reais[campo])
        for campo in reais
        if declarados[campo] != reais[campo]
    ]


def verificar_thresholds_de_eval(
    ficha: FichaDoSistema, toml_caminho: Path = TOML_PADRAO
) -> list[Divergencia]:
    """Compare metric thresholds with the evaluation configuration."""
    reais = _toml(toml_caminho)["evals"]
    declarados = ficha.metricas.model_dump(exclude={"onde_medido"})
    return [
        Divergencia("thresholds_de_eval", campo, declarados[campo], reais[campo])
        for campo in reais
        if declarados[campo] != reais[campo]
    ]


def verificar_modelos_inventariados(
    ficha: FichaDoSistema, raiz: Path = RAIZ_PADRAO
) -> list[Divergencia]:
    """Check implemented providers in both directions. Every declared implementation must be
    found and every discovered provider must appear in the record.
    """
    declarados = {m.id_sistema for m in ficha.modelos if m.implementado}
    reais = {s.id_sistema for s in frota_real(raiz)}

    divergencias: list[Divergencia] = []
    for faltando in sorted(declarados - reais):
        divergencias.append(
            Divergencia(
                "modelos_inventariados", faltando, "implementado: true", "ausente na varredura"
            )
        )
    for sobrando in sorted(reais - declarados):
        divergencias.append(
            Divergencia(
                "modelos_inventariados",
                sobrando,
                "ausente ou implementado: false",
                "presente na varredura",
            )
        )
    return divergencias


def _teste_passa(nodeid: str, raiz: Path) -> tuple[bool, str]:
    """Run one isolated test and return its outcome and any reason for failure."""
    caminho = nodeid.split("::", 1)[0]
    if not (raiz / caminho).exists():
        return False, "arquivo de teste não encontrado"
    try:
        resultado = subprocess.run(
            [sys.executable, "-m", "pytest", nodeid, "-q"],
            cwd=raiz,
            capture_output=True,
            text=True,
            timeout=TIMEOUT_TESTE,
        )
    except subprocess.TimeoutExpired:
        return False, f"teste não terminou em {TIMEOUT_TESTE:.0f}s"
    if resultado.returncode != 0:
        return False, "teste reprovou ou não foi coletado"
    return True, ""


def verificar_controles_com_prova(
    ficha: FichaDoSistema, raiz: Path = RAIZ_PADRAO
) -> list[Divergencia]:
    """Verify that each referenced control test exists and passes."""
    divergencias: list[Divergencia] = []
    for controle in ficha.controles:
        passou, motivo = _teste_passa(controle.teste, raiz)
        if not passou:
            divergencias.append(
                Divergencia("controles_com_prova", controle.id, controle.teste, motivo)
            )
    return divergencias


def verificar(
    ficha: FichaDoSistema | None = None,
    *,
    raiz: Path = RAIZ_PADRAO,
    toml_caminho: Path = TOML_PADRAO,
) -> tuple[Divergencia, ...]:
    """Run the four checks. An empty discrepancy list indicates agreement."""
    f = ficha or carregar_ficha()
    divergencias: list[Divergencia] = [
        *verificar_limites_operacionais(f, toml_caminho),
        *verificar_thresholds_de_eval(f, toml_caminho),
        *verificar_modelos_inventariados(f, raiz),
        *verificar_controles_com_prova(f, raiz),
    ]
    return tuple(divergencias)
