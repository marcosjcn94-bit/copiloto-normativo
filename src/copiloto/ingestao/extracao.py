"""Convert BCB regulation HTML into blocks with their legal structure intact.

The source often uses one paragraph per legal unit, including the caput,
paragraph, numbered item, or lettered subitem. Keep normalized labels so
citations can identify the article (§4.2.1 of the briefing).

Struck-through text represents replaced wording and stays out of the index.
The encoding check uses `acentuacao_intacta` to detect damaged text.
This module processes HTML independently of network and API details.
"""

from __future__ import annotations

import logging
import re
import unicodedata
from dataclasses import dataclass
from html import unescape
from html.parser import HTMLParser
from typing import Literal

logger = logging.getLogger(__name__)

TipoBloco = Literal["capitulo", "secao", "artigo", "paragrafo", "inciso", "alinea", "outro"]

# Tags that end a text unit in BCB HTML.
_TAGS_DE_BLOCO = frozenset(
    {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "table"}
)
# Tags for struck-through wording that was repealed or replaced.
_TAGS_RISCADAS = frozenset({"s", "strike", "del"})
# Older regulations from the 2000s are preformatted without paragraph tags.
# Within <pre>, "\n" separates provisions
# and needs to remain available to the parser.
_TAGS_PRE = frozenset({"pre"})

# Sequences that indicate UTF-8 was decoded as Latin-1.
_MOJIBAKE = ("Ã§", "Ã£", "Ã©", "Ã¡", "Ãµ", "Ãª", "Ã³", "Ã\xad", "Ã‡", "Ã‰")

_RE_ARTIGO = re.compile(r"^Art\.?\s*(\d+)\s*(?:[ºo°]|\.|\b)", re.IGNORECASE)
_RE_PARAGRAFO_UNICO = re.compile(r"^Par[áa]grafo\s+[úu]nico", re.IGNORECASE)
_RE_PARAGRAFO = re.compile(r"^§\s*(\d+)\s*(?:[ºo°]|\.|\b)")
_RE_INCISO = re.compile(r"^(X{0,3}(?:IX|IV|V?I{0,3}))\s*[-–—]\s")
_RE_ALINEA = re.compile(r"^([a-z])\)\s")
_RE_CAPITULO = re.compile(r"^CAP[ÍI]TULO\s+([IVXLC]+)", re.IGNORECASE)
_RE_SECAO = re.compile(r"^Se[çc][ãa]o\s+([IVXLC]+)", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class Bloco:
    """Classified regulatory unit.

    Normalize `rotulo` (`Art. 3º`, `§ 1º`, `III`, `a)`) so Phase 5 citations
    remain independent of the source editor's formatting.
    """

    tipo: TipoBloco
    rotulo: str
    texto: str
    riscado: bool = False
    numero_artigo: int | None = None


class _ColetorDeLinhas(HTMLParser):
    """Flatten HTML into lines while retaining whether the text was struck through."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.linhas: list[tuple[str, bool]] = []
        self._pedacos: list[str] = []
        self._riscado_no_bloco = False
        self._profundidade_riscada = 0
        self._profundidade_pre = 0
        self.preformatado = False

    def handle_starttag(self, tag: str, attrs: object) -> None:  # noqa: ARG002
        if tag in _TAGS_RISCADAS:
            self._profundidade_riscada += 1
        if tag in _TAGS_PRE:
            self._profundidade_pre += 1
            self.preformatado = True
        if tag in _TAGS_DE_BLOCO:
            self._fechar_linha()

    def handle_endtag(self, tag: str) -> None:
        if tag in _TAGS_RISCADAS and self._profundidade_riscada > 0:
            self._profundidade_riscada -= 1
        if tag in _TAGS_PRE and self._profundidade_pre > 0:
            self._profundidade_pre -= 1
        if tag in _TAGS_DE_BLOCO:
            self._fechar_linha()

    def handle_data(self, data: str) -> None:
        if not data.strip():
            self._pedacos.append(" ")
            return
        if self._profundidade_riscada:
            self._riscado_no_bloco = True
            return  # Keep replaced wording out of the current text.
        if self._profundidade_pre and "\n" in data:
            primeiro, *resto = data.split("\n")
            self._pedacos.append(primeiro)
            for pedaco in resto:
                self._fechar_linha()
                self._pedacos.append(pedaco)
            return
        self._pedacos.append(data)

    def _fechar_linha(self) -> None:
        # `texto` retains the unstruck part of the line.
        # Mark the line as struck only when the markup covers the entire line.
        # A partial replacement therefore preserves the rest of the provision.
        texto = normalizar_texto("".join(self._pedacos))
        if texto:
            self.linhas.append((texto, False))
        elif self._riscado_no_bloco:
            self.linhas.append(("", True))
        self._pedacos.clear()
        self._riscado_no_bloco = False

    def close(self) -> None:
        super().close()
        self._fechar_linha()


def normalizar_texto(bruto: str) -> str:
    """Decode entities, collapse spaces, and apply NFC normalization.

    BM25 treats a composed `ç` (`c` plus U+0327) and the precomposed character
    as distinct strings before normalization.
    """
    texto = unescape(bruto).replace("\xa0", " ").replace("​", "")
    texto = unicodedata.normalize("NFC", texto)
    return re.sub(r"\s+", " ", texto).strip()


def acentuacao_intacta(texto: str) -> bool:
    """Return false for replacement characters or Latin-1 mojibake.

    Phase 1 requires damaged accent encoding to stop the pipeline before indexing.
    """
    if "�" in texto:
        return False
    return not any(marca in texto for marca in _MOJIBAKE)


def classificar_linha(linha: str) -> tuple[TipoBloco, str, int | None]:
    """Return each line's type, normalized label, and article number."""
    if casou := _RE_ARTIGO.match(linha):
        numero = int(casou.group(1))
        return "artigo", f"Art. {numero}º", numero
    if _RE_PARAGRAFO_UNICO.match(linha):
        return "paragrafo", "Parágrafo único", None
    if casou := _RE_PARAGRAFO.match(linha):
        return "paragrafo", f"§ {int(casou.group(1))}º", None
    if casou := _RE_INCISO.match(linha):
        return "inciso", casou.group(1).upper(), None
    if casou := _RE_ALINEA.match(linha):
        return "alinea", f"{casou.group(1)})", None
    if casou := _RE_CAPITULO.match(linha):
        return "capitulo", f"Capítulo {casou.group(1).upper()}", None
    if casou := _RE_SECAO.match(linha):
        return "secao", f"Seção {casou.group(1).upper()}", None
    return "outro", "", None


def _rejuntar_linhas_quebradas(linhas: list[tuple[str, bool]]) -> list[tuple[str, bool]]:
    """Undo fixed-width line wrapping in preformatted text.

    A line in `<pre>` continues the preceding legal unit unless it starts a new
    unit. Rejoin continuations so a wrapped article stays together.
    """
    rejuntadas: list[tuple[str, bool]] = []
    for texto, riscado in linhas:
        continuacao = classificar_linha(texto)[0] == "outro"
        if continuacao and rejuntadas and not riscado and not rejuntadas[-1][1]:
            anterior, _ = rejuntadas[-1]
            rejuntadas[-1] = (f"{anterior} {texto}".strip(), False)
            continue
        rejuntadas.append((texto, riscado))
    return rejuntadas


def extrair_blocos(html_bruto: str) -> list[Bloco]:
    """Convert regulation HTML into classified blocks in document order."""
    coletor = _ColetorDeLinhas()
    coletor.feed(html_bruto)
    coletor.close()

    linhas = coletor.linhas
    if coletor.preformatado:
        linhas = _rejuntar_linhas_quebradas(linhas)

    blocos: list[Bloco] = []
    for linha, riscado in linhas:
        tipo, rotulo, numero = classificar_linha(linha)
        blocos.append(
            Bloco(tipo=tipo, rotulo=rotulo, texto=linha, riscado=riscado, numero_artigo=numero)
        )

    riscados = sum(1 for bloco in blocos if bloco.riscado)
    logger.info("extracao concluida", extra={"blocos": len(blocos), "blocos_riscados": riscados})
    return blocos
