"""Prepare a CRM write for human review and send it only after approval."""

from __future__ import annotations

import logging
from typing import Any

import httpx

from copiloto.resiliencia import (
    Disjuntor,
    DisjuntorAberto,
    PoliticaDeRetentativa,
    chave_de_idempotencia,
    com_retentativa,
)
from copiloto.tools.schemas import (
    EntradaRegistrarCrm,
    PropostaDeRegistro,
    SaidaRegistrarCrm,
)

logger = logging.getLogger(__name__)

NOME = "registrar_crm"

DESCRICAO = (
    "Propõe o registro de uma consulta no CRM, com o resumo do que foi respondido e as "
    "normas citadas. A proposta NÃO é gravada pelo agente: ela é apresentada a um humano, "
    "que aprova ou recusa antes de qualquer escrita. "
    "NÃO faz: não grava sozinha, não altera nem apaga registro existente, não consulta o "
    "CRM e não deve receber parecer, recomendação ou afirmação de conformidade no resumo."
)


class ErroDeCrm(RuntimeError):
    """The CRM did not confirm the write."""


def propor_registro(
    entrada: EntradaRegistrarCrm, *, thread_id: str, passo: int
) -> PropostaDeRegistro:
    """Build the proposed record and idempotency key without network access."""
    chave = chave_de_idempotencia(
        thread_id,
        passo,
        entrada.model_dump_json(),
    )
    return PropostaDeRegistro(
        entrada=entrada,
        thread_id=thread_id,
        passo=passo,
        idempotency_key=chave,
    )


def enviar_registro(
    proposta: PropostaDeRegistro,
    *,
    cliente: httpx.Client,
    base_url: str,
    politica: PoliticaDeRetentativa | None = None,
    disjuntor: Disjuntor | None = None,
) -> SaidaRegistrarCrm:
    """Write the record after human approval has been recorded."""
    url = f"{base_url.rstrip('/')}/registros"
    corpo = _payload(proposta)
    cabecalhos = {"Idempotency-Key": proposta.idempotency_key}
    protecao = disjuntor or Disjuntor()

    def uma_tentativa() -> httpx.Response:
        resposta = cliente.post(url, json=corpo, headers=cabecalhos)
        if resposta.status_code >= 500:
            raise ErroDeCrm(f"crm respondeu {resposta.status_code}")
        return resposta

    try:
        resposta = protecao.executar(
            lambda: com_retentativa(
                uma_tentativa,
                politica=politica or PoliticaDeRetentativa(),
                excecoes=(ErroDeCrm, httpx.HTTPError),
                descricao="crm.registros",
            )
        )
    except DisjuntorAberto as erro:
        raise ErroDeCrm("crm indisponível: disjuntor aberto") from erro
    except httpx.HTTPError as erro:
        raise ErroDeCrm(f"falha de rede ao chamar o crm: {erro}") from erro

    # The CRM uses HTTP 409 to acknowledge a previously processed key.
    if resposta.status_code == 409:
        logger.info("registro duplicado reconhecido", extra={"chave": proposta.idempotency_key})
        return _para_saida(resposta, proposta, duplicado=True)
    if resposta.status_code >= 400:
        raise ErroDeCrm(f"crm recusou o registro: {resposta.status_code}")
    return _para_saida(resposta, proposta, duplicado=False)


def _payload(proposta: PropostaDeRegistro) -> dict[str, Any]:
    """Send the same idempotency key in the header and body of the CRM request."""
    entrada = proposta.entrada
    return {
        "id_cliente": entrada.id_cliente,
        "assunto": entrada.assunto,
        "resumo": entrada.resumo,
        "normas_citadas": list(entrada.normas_citadas),
        "canal": entrada.canal,
        "thread_id": proposta.thread_id,
        "passo": proposta.passo,
        "idempotency_key": proposta.idempotency_key,
    }


def _para_saida(
    resposta: httpx.Response, proposta: PropostaDeRegistro, *, duplicado: bool
) -> SaidaRegistrarCrm:
    try:
        dados = resposta.json()
    except ValueError:
        dados = {}
    return SaidaRegistrarCrm(
        registrado=True,
        id_registro=str(dados.get("id") or dados.get("id_registro") or ""),
        idempotency_key=proposta.idempotency_key,
        duplicado=duplicado or bool(dados.get("duplicado")),
    )
