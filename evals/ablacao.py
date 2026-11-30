"""Mede a tabela de ablação da Fase 3 e a grava em `evals/ablacao.md`.

O critério de pronto mais importante do projeto (§6 do briefing) é um número
medido, não uma alegação. Este script roda as quatro configurações — só
vetorial, híbrido com RRF, híbrido com re-ranking, e este último mais o escopo
por norma — sobre as mesmas perguntas do `golden.jsonl` e escreve a tabela com
`recall@5` e `MRR`.

As configurações são argumentos do mesmo `Recuperador`. Implementá-las em
paralelo daria caminhos de código que divergem com o tempo, e aí a comparação
mediria a divergência, não o pipeline. Pelo mesmo motivo, o escopo da quarta
linha é resolvido por `escopo_para`, a função que a tool usa em produção.

Só as perguntas `tipo == "rag"` entram na conta: as de `"nao_sei"` e `"sql"` não
têm artigo esperado, e medir recall contra conjunto vazio não significa nada.
Elas são avaliadas nas camadas 1 e 3 da Fase 7.

Uso:
    .venv/Scripts/python.exe evals/ablacao.py
    .venv/Scripts/python.exe evals/ablacao.py --k 10 --saida evals/ablacao_k10.md
"""

from __future__ import annotations

import argparse
import dataclasses
import logging
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from copiloto.recuperacao import MODOS, Modo, Recuperador
from copiloto.tools.buscar_normativo import NORMA_INEXISTENTE, escopo_para
from copiloto.tools.schemas import EntradaBuscarNormativo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from evals.metricas import (  # noqa: E402 — a raiz precisa entrar no path antes
    PerguntaDeGabarito,
    caminho_legivel,
    carregar_golden,
    mrr,
    posto_do_acerto,
    recall,
)

logger = logging.getLogger(__name__)

RAIZ = Path(__file__).resolve().parents[1]

ROTULOS: dict[Modo, str] = {
    "denso": "Vector only",
    "hibrido": "Hybrid (RRF)",
    "hibrido_rerank": "Hybrid + reranking",
}


@dataclass(frozen=True, slots=True)
class Configuracao:
    """Uma linha da tabela: um modo do pipeline, com ou sem escopo por norma.

    O escopo não é um quarto `modo` porque não substitui os outros três — ele se
    soma ao melhor deles. Modelar como flag mantém `Modo` sendo o que sempre foi
    (que combinação de buscas roda) e deixa explícito que a quarta linha é a
    terceira mais uma coisa.
    """

    modo: Modo
    escopo: bool = False

    @property
    def rotulo(self) -> str:
        return ROTULOS[self.modo] + (" + regulation scoping" if self.escopo else "")


CONFIGURACOES: tuple[Configuracao, ...] = (
    *(Configuracao(modo) for modo in MODOS),
    Configuracao("hibrido_rerank", escopo=True),
)


def escopo_da_pergunta(
    recuperador: Recuperador, pergunta: str, *, ativo: bool = True
) -> str | None:
    """A norma que a pergunta nomeia, resolvida contra o catálogo.

    Chama o mesmo `escopo_para` da tool: a linha escopada tem de medir o
    que a produção faz, não uma aproximação dele. Se a detecção mudar e a tabela
    continuar mostrando o ganho antigo, a tabela vira propaganda.

    Não é oráculo: o escopo sai do **texto da pergunta**, nunca do `esperado` do
    gabarito. Um escopo tirado da resposta certa mediria a resposta certa.
    """
    if not ativo:
        return None
    entrada = EntradaBuscarNormativo(pergunta=pergunta)
    achado = escopo_para(entrada, recuperador.catalogo)
    return None if achado is NORMA_INEXISTENTE else achado


@dataclass(frozen=True, slots=True)
class Metricas:
    configuracao: Configuracao
    perguntas: int
    recall: float
    mrr: float
    sem_acerto: tuple[str, ...]

    @property
    def rotulo(self) -> str:
        return self.configuracao.rotulo


def medir(
    recuperador: Recuperador,
    perguntas: Sequence[PerguntaDeGabarito],
    *,
    configuracao: Configuracao,
    k: int,
) -> Metricas:
    """Roda o pipeline em uma configuração e devolve `recall@k` e MRR.

    As contas vêm de `evals/metricas.py`, não daqui: `recall@5` na tabela de
    ablação e `recall@5` no relatório da Fase 7 têm de ser o mesmo número
    calculado do mesmo jeito, ou a comparação entre eles não significa nada.
    """
    postos = [
        posto_do_acerto(
            recuperador.buscar(
                pergunta.pergunta,
                modo=configuracao.modo,
                k_final=k,
                escopo=escopo_da_pergunta(
                    recuperador, pergunta.pergunta, ativo=configuracao.escopo
                ),
            ),
            pergunta.esperado,
        )
        for pergunta in perguntas
    ]
    return Metricas(
        configuracao=configuracao,
        perguntas=len(perguntas),
        recall=recall(postos),
        mrr=mrr(postos),
        sem_acerto=tuple(p.id for p, posto in zip(perguntas, postos, strict=True) if posto is None),
    )


def _git(*argumentos: str) -> str:
    return subprocess.run(
        ["git", *argumentos], cwd=RAIZ, capture_output=True, text=True, check=True
    ).stdout.strip()


def _commit() -> str:
    """Commit em que a medição rodou. Número sem procedência não vale nada.

    Árvore suja ganha o sufixo `+sujo`, e ele não é enfeite: medição feita sobre
    alterações não commitadas **não é identificada pelo commit**. Anotar só o
    hash convida a comparar duas execuções como se fossem do mesmo código quando
    uma delas rodou sobre outra coisa. Esta tabela existe justamente para
    comparar, então a ressalva vale mais aqui que em qualquer outro lugar.
    """
    try:
        commit = _git("rev-parse", "--short", "HEAD")
    except (subprocess.CalledProcessError, FileNotFoundError):
        return "desconhecido"
    try:
        sujo = bool(_git("status", "--porcelain", "--untracked-files=no"))
    except (subprocess.CalledProcessError, FileNotFoundError):
        return commit
    return f"{commit}+sujo" if sujo else commit


def montar_relatorio(resultados: Sequence[Metricas], *, recuperador: Recuperador, k: int) -> str:
    p = recuperador.parametros
    linhas = [
        "# Hybrid retrieval ablation",
        "",
        "Generated by `evals/ablacao.py` from the recorded run.",
        "Regenerate the table to update the measured values.",
        "",
        f"- Measured on: {date.today().isoformat()}",
        f"- Commit: `{_commit()}`",
        f"- Reference set: `evals/golden.jsonl`, {resultados[0].perguntas} questions of type `rag`",
        f"- Evaluated k: {k}",
        (
            f"- Parameters: k_denso={p.k_denso}, k_esparso={p.k_esparso}, k_rrf={p.k_rrf}, "
            f"score_minimo={p.score_minimo}"
        ),
        f"- Embedding: `{p.modelo_embedding}`",
        f"- Reranking: `{p.modelo_rerank}`",
        "",
        f"| Configuration | recall@{k} | MRR |",
        "|---|---|---|",
    ]
    linhas += [f"| {m.rotulo} | {m.recall:.3f} | {m.mrr:.3f} |" for m in resultados]
    linhas += ["", "## Questions without a hit by configuration", ""]
    for m in resultados:
        falhas = ", ".join(m.sem_acerto) if m.sem_acerto else "none"
        linhas.append(f"- **{m.rotulo}**: {falhas}")
    linhas += ["", *_leitura(resultados), "", *NOTA_DO_MODELO]
    return "\n".join(linhas)


def _leitura(resultados: Sequence[Metricas]) -> list[str]:
    """A conclusão, derivada dos números — não redigida ao lado deles.

    Escrever "o re-ranking melhorou" à mão criaria a chance de a frase
    sobreviver a uma medição que a desminta. Aqui ela é recalculada junto com a
    tabela, então mentir exigiria mudar o código.
    """
    por_config = {m.configuracao: m for m in resultados}
    denso = por_config[Configuracao("denso")]
    hibrido = por_config[Configuracao("hibrido")]
    rerank = por_config[Configuracao("hibrido_rerank")]
    escopado = por_config[Configuracao("hibrido_rerank", escopo=True)]

    def _frase(nome: str, antes: Metricas, depois: Metricas) -> str:
        delta = depois.recall - antes.recall
        # Delta zero não leva "em 0.000": a frase existe para ser lida, e
        # "não mudou o recall em 0.000" é ruído onde devia haver um fato.
        if delta:
            verbo = "increased" if delta > 0 else "decreased"
            movimento = (
                f"{verbo} recall@5 by {abs(delta):.3f} ({antes.recall:.3f} to {depois.recall:.3f})"
            )
        else:
            movimento = f"left recall@5 unchanged ({antes.recall:.3f})"
        return f"- {nome} {movimento}. Absolute MRR change was {abs(depois.mrr - antes.mrr):.3f}."

    resistentes = (
        set(denso.sem_acerto)
        & set(hibrido.sem_acerto)
        & set(rerank.sem_acerto)
        & set(escopado.sem_acerto)
    )
    resolvidas = set(rerank.sem_acerto) - set(escopado.sem_acerto)
    quebradas = set(escopado.sem_acerto) - set(rerank.sem_acerto)
    linhas = [
        "## Interpretation",
        "",
        _frase("Adding BM25 to vector search", denso, hibrido),
        _frase("Adding reranking to hybrid search", hibrido, rerank),
        _frase("Adding regulation scoping", rerank, escopado),
        "",
    ]
    if resolvidas:
        linhas.append(
            f"Scoping recovered {', '.join(sorted(resolvidas))}. Those questions name a "
            "regulation whose articles previously competed with the full corpus."
        )
    if quebradas:
        linhas.append(
            f"**Scoping lost {', '.join(sorted(quebradas))}**, which broad retrieval found. "
            "The inferred regulation was different from the one containing the answer."
        )
    linhas.append("")
    if resistentes:
        linhas.append(
            f"Every configuration missed {', '.join(sorted(resistentes))}. Recheck candidate "
            "retrieval and ordering for those questions."
        )
    else:
        linhas.append("At least one configuration retrieved each question's relevant article.")
    return linhas


# Contexto que a tabela sozinha não carrega. Mora aqui, e não no arquivo gerado,
# para que `ablacao.md` continue sendo saída de execução do começo ao fim.
NOTA_DO_MODELO = """## Reranker comparison and score compression

The first measurement yielded 0.406 recall@5 with multilingual `ms-marco-MultiBERT-L-12` and
0.781 with hybrid retrieval alone. For one question, the 50 candidates scored 0.993–0.999, a
range of 0.006. The correct article dropped from sixth to 43rd.

The English-trained `ms-marco-MiniLM-L-12-v2` expanded the score range to 0.49 on that example
and produced the results in the main table. Measure the score spread as a quick diagnostic
before rerunning the full ablation.

Across the first ten questions, the median range was 0.046 overall and **0.0015 within the top
six**, where close scores can change which passages `k_final` delivers. The selected model
still compresses scores near the top. Its performance is comparative evidence against the
earlier model.

An RRF tie-break was tested and rejected. The RRF comparator in that diagnostic had recall
0.812. Across epsilon values from 0.0005 to 0.05, recall@5 stayed at 0.844. At epsilon 0.005,
MRR fell from 0.694 to 0.626. The cross-encoder's compressed scores still provided useful
ordering.

## Effect of `score_minimo`

Sweeping the threshold from 0.0 to 0.7 left recall@5 and MRR unchanged for answerable
questions. The 0.5 default comes from section 13 of the briefing. The project's phase 7
evaluation assigns five no-answer questions to test rejection when nothing is relevant.

The threshold still affects delivered context. In g06, it reduced 19 articles to three. The
extra removed articles were outside the top five, so the metric stayed the same. See
`evals/varredura.md`.

## Candidate width

The sweep tested `k_denso` and `k_esparso` at 30, 60, 100, and 150 with regulation scoping
enabled. Recall@5 fluctuated around 0.844, the missed questions changed, and the runtime
increased materially. The measured ranking behavior limits the usefulness of broader candidate
lists. The detail and timings for each configuration are in `evals/varredura.md`.
""".splitlines()


KS_DA_VARREDURA = (30, 60, 100, 150)
LIMIARES_DA_VARREDURA = (0.0, 0.1, 0.3, 0.5)


def varrer(
    recuperador: Recuperador,
    perguntas: Sequence[PerguntaDeGabarito],
    *,
    k: int,
    saida: Path,
    anunciar: Callable[[str], None],
) -> None:
    """Varre largura de candidatos × `score_minimo` e grava linha a linha.

    Separado da tabela de ablação porque responde outra pergunta. A ablação diz
    *que pipeline* usar; a varredura diz *com que números* — e custa dez vezes
    mais, porque cada largura é um passe de cross-encoder sobre o gabarito
    inteiro. Rodar isso a cada `ablacao.py` tornaria a tabela cara demais para
    ser rodada, que é o jeito mais eficiente de fazer uma medição parar de
    existir.

    Duas economias que mudam o custo e não o resultado:

    * `score_minimo` é um filtro sobre a lista **já reordenada**, então um passe
      por largura serve para todos os limiares. Um passe por par `(k, limiar)`
      refaria o cross-encoder para obter exatamente os mesmos scores.
    * cada linha vai para o disco assim que sai. A primeira tentativa desta
      medição foi interrompida no meio e perdeu tudo, porque a saída estava
      represada num `grep`. Execução longa que só publica no fim é execução que
      não publica.
    """
    linhas = [
        "# Retrieval parameter sweep",
        "",
        "Generated by `evals/ablacao.py --varredura` from the recorded run.",
        "",
        f"- Measured on: {date.today().isoformat()}",
        f"- Commit: `{_commit()}`",
        f"- Configuration: hybrid + reranking + regulation scoping, evaluated at k={k}",
        f"- Reranking: `{recuperador.parametros.modelo_rerank}`",
        "",
        f"| Candidate width | score_minimo | recall@{k} | MRR | Seconds per question | "
        "Questions without a hit |",
        "|---|---|---|---|---|---|",
    ]
    saida.write_text("\n".join(linhas) + "\n", encoding="utf-8")

    base = recuperador.parametros
    for largura in KS_DA_VARREDURA:
        recuperador._parametros = dataclasses.replace(
            base, k_denso=largura, k_esparso=largura, score_minimo=0.0
        )
        inicio = time.time()
        # Uma recuperação larga por pergunta; os limiares são recortes dela.
        listas = [
            recuperador.buscar(
                p.pergunta,
                modo="hibrido_rerank",
                k_final=TETO_DA_VARREDURA,
                escopo=escopo_da_pergunta(recuperador, p.pergunta),
            )
            for p in perguntas
        ]
        por_pergunta = (time.time() - inicio) / max(len(perguntas), 1)
        for limiar in LIMIARES_DA_VARREDURA:
            postos = [
                posto_do_acerto([t for t in lista if t.score >= limiar][:k], p.esperado)
                for lista, p in zip(listas, perguntas, strict=True)
            ]
            falhas = ", ".join(
                p.id for p, posto in zip(perguntas, postos, strict=True) if posto is None
            )
            linha = (
                f"| {largura} | {limiar:.1f} | {recall(postos):.3f} | {mrr(postos):.3f} "
                f"| {por_pergunta:.1f} | {falhas or 'none'} |"
            )
            with saida.open("a", encoding="utf-8") as arquivo:
                arquivo.write(linha + "\n")
            anunciar(f"k={largura:<4} s>={limiar:.1f}  recall@{k}={recall(postos):.3f}")
    recuperador._parametros = base

    with saida.open("a", encoding="utf-8") as arquivo:
        arquivo.write("\n" + "\n".join(_leitura_da_varredura()) + "\n")


# Teto da lista recuperada durante a varredura. Alto de propósito: os limiares
# são aplicados sobre esta lista, e um teto baixo cortaria antes do filtro que
# se quer medir.
TETO_DA_VARREDURA = 200


def _leitura_da_varredura() -> list[str]:
    return """## Reading the sweep

Rows at the same width reuse one reranking pass. `score_minimo` filters the ordered list, so
each threshold reuses the search results.

Stable recall for a fixed width means the threshold removes candidates already outside the top
results. The threshold still changes how many articles the model sees. That context size is
not measured in this table.

As candidate width grows, the recall curve reflects how well the reranker orders the
additional candidates.
""".splitlines()


def main() -> None:
    analisador = argparse.ArgumentParser(description=__doc__)
    analisador.add_argument(
        "--k", type=int, default=5, help="number of retrieved passages to evaluate (default: 5)"
    )
    analisador.add_argument("--saida", type=Path, default=RAIZ / "evals" / "ablacao.md")
    analisador.add_argument(
        "--varredura",
        action="store_true",
        help="run a slower sweep of candidate width and score_minimo",
    )
    analisador.add_argument("--saida-varredura", type=Path, default=RAIZ / "evals" / "varredura.md")
    argumentos = analisador.parse_args()

    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s %(message)s")
    perguntas = carregar_golden(RAIZ / "evals" / "golden.jsonl", tipo="rag")
    recuperador = Recuperador.abrir(RAIZ)

    if argumentos.varredura:
        # `print` e não logging: isto é script de linha de comando, e a saída é
        # o produto. A proibição de `print` vale para o código de produção.
        varrer(
            recuperador,
            perguntas,
            k=argumentos.k,
            saida=argumentos.saida_varredura,
            anunciar=print,
        )
        print(f"varredura gravada em {caminho_legivel(argumentos.saida_varredura)}")
        return

    resultados = []
    for configuracao in CONFIGURACOES:
        metricas = medir(recuperador, perguntas, configuracao=configuracao, k=argumentos.k)
        resultados.append(metricas)
        # `print` e não logging: isto é script de linha de comando, e a saída é
        # o produto. A proibição de `print` vale para o código de produção.
        print(
            f"{metricas.rotulo:40} recall@{argumentos.k}={metricas.recall:.3f} "
            f"MRR={metricas.mrr:.3f}"
        )

    argumentos.saida.write_text(
        montar_relatorio(resultados, recuperador=recuperador, k=argumentos.k), encoding="utf-8"
    )
    print(f"tabela gravada em {caminho_legivel(argumentos.saida)}")


if __name__ == "__main__":
    main()
