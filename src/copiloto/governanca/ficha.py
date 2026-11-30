"""Typed system record organized by the NIST AI RMF functions GOVERN, MAP, MEASURE and
MANAGE. Strict Pydantic models reject unknown fields.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

RAIZ_PADRAO = Path(__file__).resolve().parents[3]
CAMINHO_PADRAO = RAIZ_PADRAO / "config" / "governanca.yaml"


class _Base(BaseModel):
    """Strict base model for the system record."""

    model_config = ConfigDict(extra="forbid")


# GOVERN


class Identificacao(_Base):
    id: str
    nome: str
    versao: str
    dono: str
    contato: str
    data_registro: date


class Proposito(_Base):
    descricao: str
    dominio: str
    publico_alvo: str
    # Declare scope limits as structured fields so the governance endpoint
    # can publish them. They cover regulatory interpretation,
    # legal opinions and claims of compliance, alongside the technical
    # limits recorded in the same contract.
    casos_de_uso_vedados: list[str]


class ClassificacaoDeRisco(_Base):
    nivel: Literal["risco_minimo", "risco_limitado", "risco_alto", "risco_inaceitavel"]
    justificativa: str
    framework_referencia: str


class Autonomia(_Base):
    nivel: int = Field(ge=0, le=4)
    acoes_autonomas: list[str]
    acoes_que_exigem_aprovacao: list[str]


# MAP


class ModeloDeIA(_Base):
    """A fleet entry distinguishes implemented providers from planned integrations such as
    Azure OpenAI and Ollama.
    """

    id_sistema: str
    provedor: str
    modelo: str
    fornecedor: str
    hospedagem: Literal["cloud_terceiro", "local"]
    papel: Literal["primario", "fallback", "juiz"]
    implementado: bool


class DadosDoSistema(_Base):
    corpus: str
    pii: str
    base_legal: str
    retencao: str


# MEASURE


class LimitesOperacionais(_Base):
    """Mirror graph and model parameters for the consistency checks."""

    max_passos: int
    max_autocorrecao: int
    max_tentativas_resposta: int
    temperatura: float
    max_tokens_ctx: int


class Controle(_Base):
    id: str
    tipo: Literal["entrada", "saida"]
    deterministico: bool
    # Reference a pytest file or node ID. The consistency check
    # verifies that the referenced test exists and passes.
    teste: str


class Metricas(_Base):
    """Evaluation thresholds and the measurement source for each metric."""

    faithfulness_min: float
    relevancia_min: float
    erro_tool_max: float
    recall_5_min: float
    onde_medido: dict[str, str]


# MANAGE


class Incidentes(_Base):
    fallback: str


class CicloDeVida(_Base):
    status: Literal["ativo", "em_revisao", "descontinuado"]
    data_ultima_avaliacao: date
    gatilhos_reavaliacao: list[str]


class FichaDoSistema(_Base):
    identificacao: Identificacao
    proposito: Proposito
    classificacao_risco: ClassificacaoDeRisco
    autonomia: Autonomia
    modelos: list[ModeloDeIA]
    dados: DadosDoSistema
    limites_operacionais: LimitesOperacionais
    controles: list[Controle]
    metricas: Metricas
    incidentes: Incidentes
    ciclo_de_vida: CicloDeVida


def carregar_ficha(caminho: Path = CAMINHO_PADRAO) -> FichaDoSistema:
    """Load and validate the governance YAML. Surface missing or malformed records to the caller."""
    bruto = yaml.safe_load(caminho.read_text(encoding="utf-8"))
    return FichaDoSistema.model_validate(bruto)
