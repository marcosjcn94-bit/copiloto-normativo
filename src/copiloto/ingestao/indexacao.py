"""Build SQL, dense Chroma, and sparse BM25 indexes from the collected source.

Use SQL for metadata and the retrieval indexes for passages. A question such
as "Quais normas sobre nuvem estão vigentes?" needs the complete, exact
results of a SQL query (§7 of the briefing).

Reindexing reuses collected inputs. The catalog upserts by `id_norma`, and
deterministic chunk IDs make the write replace existing records.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from copiloto.assinatura import NOME_DO_ARQUIVO, gravar_assinatura
from copiloto.ingestao.chunking import ChunkFilho, ChunkPai, Norma, montar_chunks
from copiloto.ingestao.coleta import NormaDoCorpus, caminho_do_bruto
from copiloto.ingestao.extracao import acentuacao_intacta, extrair_blocos

logger = logging.getLogger(__name__)

# Indexing and retrieval share the collection and embedding model configured
# in `config/parametros.toml`. Keeping both settings there prevents duplicate
# module-level values from drifting apart.

ESQUEMA = """
CREATE TABLE IF NOT EXISTS normas (
    id_norma        TEXT PRIMARY KEY,
    tipo            TEXT NOT NULL,
    numero          TEXT NOT NULL,
    ano             INTEGER NOT NULL,
    data            TEXT NOT NULL,
    tema            TEXT NOT NULL,
    status_vigencia TEXT NOT NULL CHECK (status_vigencia IN ('vigente', 'revogada')),
    url             TEXT NOT NULL,
    titulo          TEXT NOT NULL DEFAULT '',
    ementa          TEXT NOT NULL DEFAULT '',
    artigos         INTEGER NOT NULL DEFAULT 0,
    atualizado_em   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_normas_tema ON normas (tema);
CREATE INDEX IF NOT EXISTS idx_normas_status ON normas (status_vigencia);

-- O chunk pai (artigo inteiro) mora aqui: na Fase 3 o retriever acha o filho no
-- indice e busca o artigo por id, que e o "vetorizar o paragrafo, entregar o
-- artigo" do briefing sem duplicar o texto dentro do indice vetorial.
CREATE TABLE IF NOT EXISTS artigos (
    id            TEXT PRIMARY KEY,
    id_norma      TEXT NOT NULL REFERENCES normas (id_norma),
    numero_artigo INTEGER NOT NULL,
    artigo        TEXT NOT NULL,
    capitulo      TEXT NOT NULL DEFAULT '',
    secao         TEXT NOT NULL DEFAULT '',
    texto         TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_artigos_norma ON artigos (id_norma, numero_artigo);
"""


class Embedder(Protocol):
    """Minimum interface required of an embedding model during indexing."""

    def embed(self, textos: Iterable[str]) -> Iterable[Any]: ...


@dataclass
class RelatorioDeIndexacao:
    normas: int = 0
    artigos: int = 0
    chunks: int = 0
    sem_texto: list[str] = field(default_factory=list)
    acentuacao_quebrada: list[str] = field(default_factory=list)


def abrir_catalogo(caminho: Path) -> sqlite3.Connection:
    """Open the SQL catalog, creating it if required."""
    caminho.parent.mkdir(parents=True, exist_ok=True)
    conexao = sqlite3.connect(caminho)
    conexao.row_factory = sqlite3.Row
    conexao.executescript(ESQUEMA)
    return conexao


def registrar_norma(
    conexao: sqlite3.Connection,
    norma: NormaDoCorpus,
    *,
    status_vigencia: str,
    titulo: str = "",
    ementa: str = "",
    artigos: int = 0,
) -> None:
    """Upsert by `id_norma` so reruns update existing records."""
    conexao.execute(
        """
        INSERT INTO normas (id_norma, tipo, numero, ano, data, tema, status_vigencia,
                            url, titulo, ementa, artigos, atualizado_em)
        VALUES (:id_norma, :tipo, :numero, :ano, :data, :tema, :status_vigencia,
                :url, :titulo, :ementa, :artigos, :atualizado_em)
        ON CONFLICT (id_norma) DO UPDATE SET
            tipo = excluded.tipo,
            numero = excluded.numero,
            ano = excluded.ano,
            data = excluded.data,
            tema = excluded.tema,
            status_vigencia = excluded.status_vigencia,
            url = excluded.url,
            titulo = excluded.titulo,
            ementa = excluded.ementa,
            -- uma reexecução que não conseguiu extrair artigo nenhum não pode
            -- zerar a contagem que a execução anterior obteve
            artigos = MAX(excluded.artigos, normas.artigos),
            atualizado_em = excluded.atualizado_em
        """,
        {
            "id_norma": norma.id_norma,
            "tipo": norma.tipo,
            "numero": norma.numero,
            "ano": norma.ano,
            "data": norma.data.isoformat(),
            "tema": norma.tema,
            "status_vigencia": status_vigencia,
            "url": norma.url,
            "titulo": titulo,
            "ementa": ementa,
            "artigos": artigos,
            "atualizado_em": datetime.now(UTC).isoformat(timespec="seconds"),
        },
    )


def tokenizar(texto: str) -> list[str]:
    """Lowercase BM25 tokens, remove accents, and keep numbers intact.

    Regulation numbers such as `4.658` need to survive tokenization for lexical
    matching.
    """
    sem_acento = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()
    limpo = sem_acento.lower().replace(".", "").replace("º", "")
    return [token for token in "".join(c if c.isalnum() else " " for c in limpo).split() if token]


def indexar(
    normas: Sequence[NormaDoCorpus],
    *,
    bruto: Path,
    conexao: sqlite3.Connection,
    colecao: Any | None = None,
    embedder: Embedder | None = None,
    caminho_bm25: Path | None = None,
    modelo_embedding: str | None = None,
    caminho_assinatura: Path | None = None,
) -> RelatorioDeIndexacao:
    """Build catalog, dense, and sparse data from the collected documents.

    Optional collection and embedder arguments let SQL and BM25 tests run
    without loading an ONNX model. The machine budget in the briefing (§3.1)
    allows one model at a time.
    """
    relatorio = RelatorioDeIndexacao()
    todos_filhos: list[ChunkFilho] = []

    for norma in normas:
        arquivo = caminho_do_bruto(bruto, norma)
        if not arquivo.exists():
            relatorio.sem_texto.append(norma.id_norma)
            continue
        registro = json.loads(arquivo.read_text(encoding="utf-8"))
        texto = registro.get("Texto") or ""
        if not acentuacao_intacta(texto):
            relatorio.acentuacao_quebrada.append(norma.id_norma)

        # Use status from the upstream record. The corpus TOML reflects an earlier
        # curation decision, while `Revogado` carries the status from the source.
        status = "revogada" if registro.get("Revogado") else "vigente"
        identificacao = Norma(
            tipo=norma.tipo, numero=norma.numero, ano=norma.ano, revogada=status == "revogada"
        )
        pais, filhos = montar_chunks(extrair_blocos(texto), identificacao)
        registrar_norma(
            conexao,
            norma,
            status_vigencia=status,
            titulo=str(registro.get("Titulo") or ""),
            ementa=str(registro.get("Assunto") or "").strip(),
            artigos=len(pais),
        )
        if not pais:
            relatorio.sem_texto.append(norma.id_norma)
        _registrar_artigos(conexao, pais)
        todos_filhos.extend(filhos)
        relatorio.normas += 1
        relatorio.artigos += len(pais)

    conexao.commit()
    relatorio.chunks = len(todos_filhos)

    if caminho_bm25 is not None:
        _gravar_bm25(todos_filhos, caminho_bm25)
    if colecao is not None and embedder is not None:
        _indexar_denso(todos_filhos, colecao=colecao, embedder=embedder)
        # Write the signature after persisting vectors so it identifies the producer
        # of an actual dense index.
        if caminho_assinatura is not None and modelo_embedding is not None:
            gravar_assinatura(caminho_assinatura, modelo=modelo_embedding)

    logger.info(
        "indexacao concluida",
        extra={
            "normas": relatorio.normas,
            "artigos": relatorio.artigos,
            "chunks": relatorio.chunks,
            "sem_texto": len(relatorio.sem_texto),
        },
    )
    return relatorio


def _registrar_artigos(conexao: sqlite3.Connection, pais: Sequence[ChunkPai]) -> None:
    """Store the full article with INSERT OR REPLACE and its deterministic ID."""
    conexao.executemany(
        """
        INSERT OR REPLACE INTO artigos (id, id_norma, numero_artigo, artigo, capitulo, secao, texto)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (p.id, p.id_norma, p.numero_artigo, p.artigo, p.capitulo or "", p.secao or "", p.texto)
            for p in pais
        ],
    )


def _gravar_bm25(filhos: Sequence[ChunkFilho], caminho: Path) -> None:
    """Write tokenized documents and IDs to JSON.

    The reader reconstructs the BM25 index from this portable representation.
    Using the JSON corpus also avoids the code execution behavior of pickle.
    """
    caminho.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "ids": [filho.id for filho in filhos],
        "tokens": [tokenizar(filho.texto_indexavel) for filho in filhos],
    }
    caminho.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _indexar_denso(filhos: Sequence[ChunkFilho], *, colecao: Any, embedder: Embedder) -> None:
    """Upsert into Chroma by deterministic ID so reindexing replaces the record."""
    if not filhos:
        return
    vetores = [vetor.tolist() for vetor in embedder.embed(f.texto_indexavel for f in filhos)]
    colecao.upsert(
        ids=[f.id for f in filhos],
        embeddings=vetores,
        documents=[f.texto_indexavel for f in filhos],
        metadatas=[metadata_do_chunk(f) for f in filhos],
    )


def metadata_do_chunk(filho: ChunkFilho) -> dict[str, Any]:
    """Metadata carried from retrieval to the final citation."""
    return {
        "id_pai": filho.id_pai,
        "id_norma": filho.id_norma,
        "norma": filho.norma,
        "artigo": filho.artigo,
        "numero_artigo": filho.numero_artigo,
        "rotulo": filho.rotulo,
        "capitulo": filho.capitulo or "",
        "secao": filho.secao or "",
        "revogada": filho.revogada,
    }


def executar_pipeline(
    raiz: Path, *, forcar: bool = False, com_denso: bool = True
) -> RelatorioDeIndexacao:
    """Collect the declared corpus and rebuild the catalog and both indexes.

    This entry point is invoked with `python -m copiloto.ingestao.indexacao`.
    Repeated runs reuse downloaded inputs and replace indexed records by ID.
    """
    from copiloto.ingestao.coleta import buscar_no_bcb, carregar_corpus, coletar

    # Import here to avoid a cycle. `recuperacao.esparso` imports `tokenizar`
    # from this module.
    from copiloto.recuperacao.retriever import carregar_parametros

    parametros = carregar_parametros(raiz / "config" / "parametros.toml")
    corpus = carregar_corpus(raiz / "config" / "corpus.toml")
    bruto = raiz / "data" / "bruto"
    coleta = coletar(corpus, bruto, buscar=buscar_no_bcb(), forcar=forcar)
    if coleta.falhas:
        logger.error("coleta incompleta", extra={"falhas": coleta.falhas})
    if coleta.divergencias_de_vigencia:
        logger.warning(
            "vigencia declarada difere da coletada",
            extra={"divergencias": coleta.divergencias_de_vigencia},
        )

    colecao = embedder = None
    if com_denso:
        import chromadb
        from fastembed import TextEmbedding

        cliente = chromadb.PersistentClient(path=str(raiz / "indices" / "chroma"))
        colecao = cliente.get_or_create_collection(
            name=parametros.colecao, metadata={"hnsw:space": "cosine"}
        )
        embedder = TextEmbedding(model_name=parametros.modelo_embedding)

    conexao = abrir_catalogo(raiz / "data" / "catalogo.sqlite")
    try:
        return indexar(
            corpus.normas,
            bruto=bruto,
            conexao=conexao,
            colecao=colecao,
            embedder=embedder,
            caminho_bm25=raiz / "indices" / "bm25.json",
            modelo_embedding=parametros.modelo_embedding,
            caminho_assinatura=raiz / "indices" / NOME_DO_ARQUIVO,
        )
    finally:
        conexao.close()


if __name__ == "__main__":  # pragma: no cover
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    executar_pipeline(Path(__file__).resolve().parents[3])
