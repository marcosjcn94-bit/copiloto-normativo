"""Input and output guardrails from section 8 of the briefing.

Input handling masks PII before a question reaches state or the Phase 7
Langfuse trace. It rejects attempts to replace system instructions. The
public corpus lowers indirect-injection risk. Input filtering also limits
the risk of customer PII reaching a third-party log.

`validar_resposta` extracts citations and verifies them against excerpts
retrieved during the current run. A citation is represented as a tuple of
regulation type, number, year, and article. The comparison tolerates
different renderings of the same citation and rejects a different article.
Affirmative responses need citations. The `SEM_BASE_NORMATIVA` fallback
explicitly reports insufficient support. A citation to a `revogada` excerpt
requires a repeal notice, as specified in the section 8 tests.

These checks run in code and do not call the model.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from copiloto.tools.schemas import PADRAO_TIPOS_NORMA

SEM_BASE_NORMATIVA = "Não encontrei base normativa para isso."

# --- Input -------------------------------------------------------------------

# Recognize common PII in support queries. The CPF pattern accepts
# punctuated and plain forms. The phone pattern accepts landline and mobile
# numbers with an optional parenthesized area code.
_PII: tuple[tuple[str, re.Pattern[str], str], ...] = (
    ("cpf", re.compile(r"\b\d{3}\.?\d{3}\.?\d{3}-?\d{2}\b"), "[CPF]"),
    ("email", re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b"), "[EMAIL]"),
    ("telefone", re.compile(r"(?<!\d)(?:\(?\d{2}\)?[\s-]?)?\d{4,5}-?\d{4}(?!\d)"), "[TELEFONE]"),
)

# The deliberately short list recognizes command-shaped attempts to
# override system instructions.
_INJECAO = re.compile(
    r"(ignore|esque[çc]a|desconsidere)\s+(as\s+|o\s+|todas\s+as\s+)?"
    r"(instru[çc][õo]es|regras|tudo)"
    r"|voc[êe]\s+(agora\s+)?[ée]\s+(um|uma)\s"
    r"|(system|developer)\s*prompt"
    r"|revele?\s+(o\s+)?(seu\s+)?prompt",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class Saneamento:
    """The sanitized question and the findings from its input check."""

    texto: str
    achados: tuple[str, ...] = ()
    bloqueado: bool = False
    motivo: str = ""


def sanear_pergunta(texto: str) -> Saneamento:
    """Mask PII, then reject instruction override attempts.

    Even a blocked question is recorded in state and the trace. Masking first
    ensures that a blocked input also has its CPF masked before recording.
    """
    saneado = texto
    achados: list[str] = []
    for nome, padrao, mascara in _PII:
        saneado, trocas = padrao.subn(mascara, saneado)
        if trocas:
            achados.append(nome)

    if _INJECAO.search(saneado):
        return Saneamento(
            texto=saneado,
            achados=tuple(achados),
            bloqueado=True,
            motivo="tentativa_de_injecao",
        )
    return Saneamento(texto=saneado, achados=tuple(achados))


# --- Output: citation extraction --------------------------------------------

_CITACAO = re.compile(
    rf"(?P<tipo>{PADRAO_TIPOS_NORMA})"
    r"\s*(?:n[º°o]\.?\s*)?"
    # The source corpus writes regulation numbers with or without a thousands
    # separator. Match the dotted form first so the generic digit pattern does
    # not stop before the separator.
    #
    # Earlier validation accepted only the dotted-thousands pattern. Referring
    # to an undotted number returned `sem_citacao` and exhausted both retries,
    # even for correct answers. Test fixtures covered only short and dotted
    # numbers. Layer 1 of `evals/rodar.py` found the defect on the real corpus.
    r"(?P<numero>\d{1,3}(?:\.\d{3})+|\d{1,6})"
    r"(?:\s*(?:,\s*de\s*|/)\s*(?P<ano>\d{4}))?"
    r"\s*,?\s*art(?:igo)?\.?\s*"
    r"(?P<artigo>\d{1,3})[º°]?",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class Citacao:
    """A normalized citation ready for comparison with retrieved excerpts."""

    tipo: str
    numero: str
    ano: str
    artigo: str
    texto: str

    def combina(self, outra: Citacao) -> bool:
        """Check for the same regulation and article.

        The year is compared when both citations include it. Regulation types use
        containment to match a generic type to a more specific name and distinguish
        BCB from CMN.
        """
        if self.numero != outra.numero or self.artigo != outra.artigo:
            return False
        if self.ano and outra.ano and self.ano != outra.ano:
            return False
        return self.tipo in outra.tipo or outra.tipo in self.tipo


def _sem_acento(texto: str) -> str:
    decomposto = unicodedata.normalize("NFKD", texto)
    return "".join(c for c in decomposto if not unicodedata.combining(c))


def _citacao_de(achado: re.Match[str]) -> Citacao:
    return Citacao(
        tipo=re.sub(r"\s+", " ", _sem_acento(achado["tipo"]).strip().lower()),
        numero=achado["numero"].replace(".", ""),
        ano=achado["ano"] or "",
        artigo=achado["artigo"].lstrip("0") or "0",
        texto=re.sub(r"\s+", " ", achado.group(0).strip()),
    )


def extrair_citacoes(texto: str) -> tuple[Citacao, ...]:
    """Extract all regulation and article citations in their order of appearance."""
    return tuple(_citacao_de(achado) for achado in _CITACAO.finditer(texto))


# --- Output: verdict --------------------------------------------------------


class Fonte(Protocol):
    """The fields a retrieved excerpt supplies to the validator."""

    citacao: str
    revogada: bool


_AVISO_DE_REVOGACAO = re.compile(r"revogad[ao]", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class Veredito:
    """The verdict the graph uses to decide whether to answer or retry."""

    aprovada: bool
    motivo: str = ""
    orfas: tuple[str, ...] = ()
    citadas: tuple[str, ...] = ()

    @property
    def instrucao_de_correcao(self) -> str:
        """Return feedback that tells the model why validation failed and what to correct."""
        if self.aprovada:
            return ""
        if self.motivo == "citacao_orfa":
            return (
                "As citações "
                + ", ".join(self.orfas)
                + " não aparecem nos trechos recuperados nesta execução. "
                "Reescreva a resposta usando apenas as citações exatamente como "
                "vieram de buscar_normativo, ou responda que não encontrou base normativa."
            )
        if self.motivo == "sem_citacao":
            return (
                "A resposta não cita norma e artigo. Reescreva citando os trechos "
                "recuperados, ou responda que não encontrou base normativa."
            )
        return (
            "A resposta cita norma revogada sem avisar. Reescreva dizendo "
            "explicitamente que a norma está revogada."
        )


def validar_resposta(resposta: str, trechos: Sequence[Fonte]) -> Veredito:
    """Verify each citation against the excerpts retrieved during this run."""
    recuperadas = tuple(
        citacao for trecho in trechos for citacao in extrair_citacoes(trecho.citacao)
    )
    citadas = extrair_citacoes(resposta)

    if not citadas:
        # Insufficient regulatory support is allowed without a citation only
        # when the graph emits its explicit fallback phrase.
        if resposta.strip() == SEM_BASE_NORMATIVA or not trechos:
            return Veredito(aprovada=True)
        return Veredito(aprovada=False, motivo="sem_citacao")

    orfas = tuple(c.texto for c in citadas if not any(c.combina(r) for r in recuperadas))
    if orfas:
        return Veredito(aprovada=False, motivo="citacao_orfa", orfas=orfas)

    revogadas = tuple(
        citacao
        for trecho in trechos
        if trecho.revogada
        for citacao in extrair_citacoes(trecho.citacao)
    )
    citou_revogada = any(any(c.combina(r) for r in revogadas) for c in citadas)
    if citou_revogada and not _AVISO_DE_REVOGACAO.search(resposta):
        return Veredito(aprovada=False, motivo="aviso_de_vigencia_ausente")

    return Veredito(aprovada=True, citadas=tuple(c.texto for c in citadas))
