"""Strict Pydantic contracts for the three tools. Invalid arguments are rejected at the
boundary between model output and deterministic operations.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

# Closed domain vocabulary

Tema = Literal[
    "computacao_em_nuvem",
    "continuidade_e_incidentes",
    "risco_operacional",
    "seguranca_cibernetica",
    "seguranca_da_informacao",
]

TipoDeNorma = Literal[
    "Circular",
    "Instrução Normativa BCB",
    "Resolução",
    "Resolução BCB",
    "Resolução CMN",
]

StatusVigencia = Literal["vigente", "revogada"]

# Text patterns
# The Pydantic Rust regex engine has no lookahead or backreferences.
# Broad counted Unicode classes can exceed its compilation limit.
# Define lengths with min_length and max_length, and use patterns for structure.

# Require a single-line natural-language question with no control characters
# or reserved markup delimiters.
PADRAO_PERGUNTA = r"^[^\x00-\x1f<>{}\\|`]+$"

# Match the citation format emitted by the retriever,
# including the suffix for repealed regulations. Here the schema checks
# the format. The graph separately verifies the actual citation.
PADRAO_CITACAO = r"^[^\x00-\x1f]+, art\. \d{1,3}[º°]?( \(REVOGADA\))?$"

# Conversation identifier shared by the checkpointer and webhook.
PADRAO_THREAD = r"^[A-Za-z0-9_-]{8,64}$"

# CRM customer ID format.
PADRAO_CLIENTE = r"^[A-Z]{2,4}-\d{4,8}$"

# BCB regulation number, with optional thousands separators.
PADRAO_NUMERO_NORMA = r"^\d{1,3}(\.\d{3})*$|^\d{1,6}$"

# Keep the regulation-type vocabulary in one place.
# The citation guardrail uses it to recognize a regulation
# and its article. Retrieval uses the same vocabulary
# to recognize references that omit the article.
# A mismatch could let the retriever find a regulation
# whose citation the verifier cannot recognize,
# as an earlier evaluation demonstrated.
PADRAO_TIPOS_NORMA = (
    r"Resolu[çc][ãa]o(?:\s+(?:BCB|CMN))?|Circular|Instru[çc][ãa]o\s+Normativa(?:\s+BCB)?"
)

# The year range starts at 1988 and allows future effective dates
# without an annual configuration change.
ANO_MINIMO = 1988
ANO_MAXIMO = 2100


class Contrato(BaseModel):
    """Base de todo schema de tool: fechado, imutável e sem espaço à toa."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        str_strip_whitespace=True,
        validate_assignment=True,
    )


# --- buscar_normativo --------------------------------------------------------


class EntradaBuscarNormativo(Contrato):
    """Argumentos da busca semântica por trecho de norma."""

    pergunta: Annotated[
        str,
        Field(
            min_length=8,
            max_length=400,
            pattern=PADRAO_PERGUNTA,
            description=(
                "Pergunta em linguagem natural sobre o conteúdo das normas. "
                "Não aceita número de norma isolado — para isso use consultar_catalogo."
            ),
        ),
    ]
    tema: Tema | None = Field(
        default=None,
        description="Restringe a busca a um tema do corpus. Omita para buscar em todos.",
    )
    numero: Annotated[str, Field(pattern=PADRAO_NUMERO_NORMA)] | None = Field(
        default=None,
        description=(
            "Restringe a busca ao texto de UMA norma, pelo número como publicado "
            "(ex.: '4.893' ou '3979'). Informe sempre que a pergunta disser em qual "
            "norma procurar: buscar dentro de uma norma é muito mais preciso do que "
            "buscar no corpus inteiro. Omita quando a pergunta não nomear a norma."
        ),
    )
    tipo: TipoDeNorma | None = Field(
        default=None,
        description=(
            "Tipo da norma, para desempatar quando o mesmo número existe em tipos "
            "diferentes (Resolução CMN nº 85 e Resolução BCB nº 85). Só faz sentido "
            "junto de `numero`."
        ),
    )
    apenas_vigentes: bool = Field(
        default=True,
        description=(
            "Quando verdadeiro, exclui normas revogadas. Use falso apenas se a pergunta "
            "for explicitamente sobre norma revogada ou sobre histórico."
        ),
    )
    k: int | None = Field(
        default=None,
        ge=1,
        le=10,
        description=(
            "Quantos trechos retornar. Omita para usar o valor calibrado em "
            "config/parametros.toml; só informe se a pergunta exigir mais ou menos contexto."
        ),
    )


class TrechoCitado(Contrato):
    """Um artigo recuperado, pronto para ser citado — e conferido depois."""

    id: str
    id_norma: str
    norma: str
    artigo: str
    citacao: str
    texto: str
    score: float
    revogada: bool
    capitulo: str = ""
    secao: str = ""


class SaidaBuscarNormativo(Contrato):
    """Trechos recuperados nesta execução. Lista vazia é resposta legítima."""

    trechos: tuple[TrechoCitado, ...]
    total: int = Field(ge=0)
    ha_revogada: bool = Field(
        default=False,
        description="Verdadeiro se algum trecho vem de norma revogada — exige aviso na resposta.",
    )


# --- consultar_catalogo ------------------------------------------------------


class EntradaConsultarCatalogo(Contrato):
    """Filtros de metadado. Consulta SQL, não busca semântica."""

    tema: Tema | None = None
    tipo: TipoDeNorma | None = None
    numero: Annotated[str, Field(pattern=PADRAO_NUMERO_NORMA)] | None = Field(
        default=None,
        description="Número da norma, como publicado (ex.: '4.893' ou '85').",
    )
    status_vigencia: Literal["vigente", "revogada", "todas"] = Field(
        default="vigente",
        description="Filtro de vigência. O padrão exclui revogadas.",
    )
    ano_minimo: int | None = Field(default=None, ge=ANO_MINIMO, le=ANO_MAXIMO)
    ano_maximo: int | None = Field(default=None, ge=ANO_MINIMO, le=ANO_MAXIMO)
    limite: int | None = Field(
        default=None,
        ge=1,
        le=50,
        description="Teto de resultados. Omita para usar o padrão de config/parametros.toml.",
    )


class NormaCatalogada(Contrato):
    """Uma linha da tabela `normas`. Metadado exato, sem similaridade no meio."""

    id_norma: str
    tipo: str
    numero: str
    ano: int
    data: str
    tema: str
    status_vigencia: StatusVigencia
    url: str
    titulo: str = ""
    ementa: str = ""
    artigos: int = Field(default=0, ge=0)


class SaidaConsultarCatalogo(Contrato):
    """Resultado completo e exato do filtro — é o ponto da tool ser SQL."""

    normas: tuple[NormaCatalogada, ...]
    total: int = Field(ge=0)
    truncado: bool = Field(
        default=False,
        description="Verdadeiro se o limite cortou resultados: a lista não é completa.",
    )


# --- registrar_crm -----------------------------------------------------------


class EntradaRegistrarCrm(Contrato):
    """Argumentos da proposta de registro. Escrita: passa por aprovação humana."""

    id_cliente: Annotated[
        str,
        Field(
            pattern=PADRAO_CLIENTE,
            description="Identificador do cliente no CRM, no formato 'ABC-12345'.",
        ),
    ]
    assunto: Annotated[str, Field(min_length=5, max_length=120, pattern=PADRAO_PERGUNTA)]
    resumo: Annotated[
        str,
        Field(
            min_length=20,
            max_length=2000,
            description=(
                "Resumo factual do que foi consultado e respondido. Não inclua "
                "parecer, recomendação nem afirmação de conformidade."
            ),
        ),
    ]
    normas_citadas: Annotated[
        tuple[Annotated[str, Field(min_length=8, max_length=160, pattern=PADRAO_CITACAO)], ...],
        Field(
            min_length=1,
            max_length=20,
            description=(
                "Citações exatamente como saíram de buscar_normativo "
                "(ex.: 'Resolução BCB nº 85, de 2021, art. 7º')."
            ),
        ),
    ]
    canal: Literal["chat", "email", "telefone", "webhook"] = "chat"


class PropostaDeRegistro(Contrato):
    """O que vai ao humano para aprovação, com a chave de idempotência pronta.

    A chave é derivada de `thread_id + passo + argumentos` e não do relógio: o
    modelo pode reemitir a chamada depois de um timeout, e duas propostas iguais
    têm de colidir na mesma chave em vez de virar dois registros.
    """

    entrada: EntradaRegistrarCrm
    thread_id: Annotated[str, Field(pattern=PADRAO_THREAD)]
    passo: int = Field(ge=1, le=99)
    idempotency_key: Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]


class SaidaRegistrarCrm(Contrato):
    """Confirmação do CRM. `duplicado` é sucesso, não erro."""

    registrado: bool
    id_registro: str
    idempotency_key: Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]
    duplicado: bool = False
