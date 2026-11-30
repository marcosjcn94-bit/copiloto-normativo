"""Read dashboard metrics from the saved evaluation results. Preserve distinctions between
observations, estimates and metrics without instrumentation.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

RAIZ_PADRAO = Path(__file__).resolve().parents[3]
RESULTADOS_PADRAO = RAIZ_PADRAO / "evals" / "resultados.json"

# These four metrics require querying Langfuse.
# The dashboard cannot yet retrieve those measurements.
# Report the specific reason so the reader can distinguish
# missing instrumentation from an empty measurement.
_NAO_IMPLEMENTADAS = {
    "custo_por_consulta": "requer consulta de leitura ao Langfuse — não implementado nesta fase",
    "latencia_p95": "requer consulta de leitura ao Langfuse — não implementado nesta fase",
    "taxa_citacao_orfa": "requer consulta de leitura ao Langfuse — não implementado nesta fase",
    "razao_aprovado_rejeitado_hitl": (
        "requer consulta de leitura ao Langfuse — não implementado nesta fase"
    ),
}


def carregar_resultados(caminho: Path = RESULTADOS_PADRAO) -> dict[str, Any] | None:
    """Read the latest evaluation payload, or return None if it is missing."""
    try:
        return json.loads(caminho.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as erro:
        logger.warning("resultados.json ausente ou ilegível", extra={"erro": str(erro)})
        return None


def metricas_do_painel(resultados: dict[str, Any] | None) -> dict[str, Any]:
    """Build dashboard entries for measured and unavailable metrics from a loaded payload."""
    vereditos: dict[str, Any] = (resultados or {}).get("vereditos", {})
    medidas: dict[str, Any] = {
        "recall_5": vereditos.get("recall_5", "nao_medido"),
        "faithfulness_citacao": vereditos.get("faithfulness_citacao", "nao_medido"),
        "faithfulness_juiz": vereditos.get("faithfulness_juiz", "nao_medido"),
        "relevancia_juiz": vereditos.get("relevancia_juiz", "nao_medido"),
        "taxa_erro_tool": vereditos.get("taxa_erro_tool", "nao_medido"),
    }
    nao_implementadas = {
        nome: {"status": "nao_implementado", "motivo": motivo}
        for nome, motivo in _NAO_IMPLEMENTADAS.items()
    }
    return {
        "medido_em": (resultados or {}).get("medido_em", ""),
        "commit": (resultados or {}).get("commit", ""),
        "camadas_medidas": (resultados or {}).get("camadas", []),
        "metricas": {**medidas, **nao_implementadas},
    }


# Estimated return on investment

# Manual search time is an assumption.
# The project does not instrument that workflow.
# Label the estimate in the returned data
# so readers can distinguish the baseline
# from measurements collected by the service.
PREMISSA_MINUTOS_BUSCA_MANUAL = 8.0


def roi_estimado(resultados: dict[str, Any] | None) -> dict[str, Any]:
    """Estimate time saved per query and explicitly label the assumption."""
    return {
        "tipo": "premissa_declarada",
        "minutos_busca_manual_estimados": PREMISSA_MINUTOS_BUSCA_MANUAL,
        # Include provenance with the estimate.
        # Use the same revision as the other reported measurements
        # so reviewers can place the assumption in context.
        "referencia": {
            "commit": (resultados or {}).get("commit", ""),
            "medido_em": (resultados or {}).get("medido_em", ""),
        },
        "custo_por_consulta": {
            "status": "nao_implementado",
            "motivo": _NAO_IMPLEMENTADAS["custo_por_consulta"],
        },
        "nota": (
            "o tempo de busca manual é estimativa declarada, não medição; o custo real por "
            "consulta viria do Langfuse e não está implementado nesta fase — ver "
            "docs/GOVERNANCA_IA.md"
        ),
    }
