"""Record the encoder signature for the dense index. A fastembed pooling change between
versions 0.5 and 0.8 illustrates why the model name alone cannot identify a compatible
vector space.
"""

from __future__ import annotations

import json
import logging
from importlib.metadata import version
from pathlib import Path

logger = logging.getLogger(__name__)

NOME_DO_ARQUIVO = "assinatura_densa.json"


class IndiceDesatualizado(RuntimeError):
    """The query encoder differs from the one used during indexing."""


def assinatura_atual(modelo: str) -> dict[str, str]:
    """Return the current encoder model and library version."""
    return {"modelo": modelo, "fastembed": version("fastembed")}


def gravar_assinatura(caminho: Path, *, modelo: str) -> None:
    """Write the signature beside the newly built index."""
    caminho.parent.mkdir(parents=True, exist_ok=True)
    caminho.write_text(
        json.dumps(assinatura_atual(modelo), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def conferir_assinatura(caminho: Path, *, modelo: str) -> None:
    """Reject an incompatible encoder. Warn when an older index lacks a signature because its
    compatibility is unknown.
    """
    if not caminho.exists():
        logger.warning(
            "indice denso sem assinatura — nao da para conferir o encoder",
            extra={"caminho": str(caminho)},
        )
        return

    gravada = json.loads(caminho.read_text(encoding="utf-8"))
    atual = assinatura_atual(modelo)
    divergencias = [chave for chave, valor in atual.items() if gravada.get(chave) != valor]
    if divergencias:
        raise IndiceDesatualizado(
            "indice denso gerado com "
            + ", ".join(f"{c}={gravada.get(c)!r}" for c in divergencias)
            + "; agora seria "
            + ", ".join(f"{c}={atual[c]!r}" for c in divergencias)
            + " — reindexe antes de consultar"
        )
