"""Primary provider: Groq with an OpenAI-style API (briefing section 3.2).

The briefing originally selected GitHub Models as the free primary provider.
The project records that its playground, catalog, and inference APIs, including
`models.github.ai/inference`, had shut down on 2026-07-30. The switch affected
this adapter. The graph, tools, and tests use the `Protocol` in `provedor.py`.

During Phase 7 on 2026-09-10, `llama-3.3-70b-versatile` disappeared from the
Groq catalog and returned HTTP 404. The circuit breaker in `resiliencia.py`
initially presented this as `ErroDeProvedor: disjuntor aberto` after retries.
A model-not-found HTTP 404 is permanent. Phase 7's end-to-end provider
evaluation exposed the issue and recorded it as the next correction.

`azure_openai.py` reuses the OpenAI-compatible message translation. It uses
a different URL and authentication header.
"""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Mapping, Sequence
from typing import Any

import httpx

from copiloto.llm.provedor import (
    ChamadaDeTool,
    ErroDeProvedor,
    EspecificacaoDeTool,
    Mensagem,
    RespostaLLM,
    Uso,
)
from copiloto.resiliencia import (
    Disjuntor,
    DisjuntorAberto,
    PoliticaDeRetentativa,
    com_retentativa,
)

logger = logging.getLogger(__name__)

ENDPOINT_PADRAO = "https://api.groq.com/openai/v1"
# Groq began returning 404 `model_not_found` for
# `llama-3.3-70b-versatile` on 2026-09-10, interrupting responses.
# This was the second provider-related incident after the GitHub Models
# shutdown recorded on 2026-07-30. Both changes were confined to this file.
#
# The replacement came from live tool-call checks against the catalog.
# `openai/gpt-oss-20b` responded without calling the tool, and
# `groq/compound` rejected `tools` with HTTP 400. The agent requires tool
# calling, so candidate models were checked in execution.
MODELO_PADRAO = "openai/gpt-oss-120b"

# Preserve malformed `arguments` JSON under this key. The tool schema's
# `extra='forbid'` setting rejects it and returns feedback to the
# model's correction loop.
CHAVE_JSON_INVALIDO = "__argumentos_nao_json__"


class _ErroPermanente(RuntimeError):
    """Permanent 4xx errors exit the retry loop and preserve quota."""


class ProvedorGroq:
    """HTTP client for Groq chat completions.

    `resiliencia.py` handles networking errors. HTTP 5xx and 429 trigger backoff.
    Other 4xx responses are permanent and retrying would consume quota.
    """

    id_sistema = "groq"

    def __init__(
        self,
        *,
        chave: str,
        modelo: str = MODELO_PADRAO,
        endpoint: str = ENDPOINT_PADRAO,
        cliente: httpx.Client | None = None,
        politica: PoliticaDeRetentativa | None = None,
        disjuntor: Disjuntor | None = None,
        timeout: float = 60.0,
    ) -> None:
        if not chave:
            raise ValueError("GROQ_API_KEY ausente: o provedor não sobe sem credencial")
        self._chave = chave
        self._modelo = modelo
        self._endpoint = endpoint.rstrip("/")
        self._cliente = cliente
        self._politica = politica or PoliticaDeRetentativa()
        self._disjuntor = disjuntor or Disjuntor()
        self._timeout = timeout

    @classmethod
    def do_ambiente(cls, ambiente: Mapping[str, str] | None = None, **extras: Any) -> ProvedorGroq:
        """Build the provider from local settings. A missing key fails at startup."""
        amb = ambiente if ambiente is not None else os.environ
        return cls(
            chave=amb.get("GROQ_API_KEY", ""),
            modelo=amb.get("GROQ_MODEL", MODELO_PADRAO),
            endpoint=amb.get("GROQ_ENDPOINT", ENDPOINT_PADRAO),
            **extras,
        )

    @property
    def modelo(self) -> str:
        return self._modelo

    def gerar(
        self,
        mensagens: Sequence[Mensagem],
        *,
        tools: Sequence[EspecificacaoDeTool] = (),
        temperatura: float | None = None,
    ) -> RespostaLLM:
        corpo: dict[str, Any] = {
            "model": self._modelo,
            "messages": [mensagem_para_openai(m) for m in mensagens],
        }
        if tools:
            corpo["tools"] = [tool_para_openai(t) for t in tools]
            corpo["tool_choice"] = "auto"
        if temperatura is not None:
            corpo["temperature"] = temperatura
        return self._interpretar(self._postar(corpo))

    def _postar(self, corpo: dict[str, Any]) -> Mapping[str, Any]:
        url = f"{self._endpoint}/chat/completions"
        cabecalhos = {
            "Authorization": f"Bearer {self._chave}",
            "Content-Type": "application/json",
        }

        def uma_tentativa() -> Mapping[str, Any]:
            if self._cliente is None:
                with httpx.Client(timeout=self._timeout) as efemero:
                    resposta = efemero.post(url, json=corpo, headers=cabecalhos)
            else:
                resposta = self._cliente.post(url, json=corpo, headers=cabecalhos)
            if resposta.status_code == 429 or resposta.status_code >= 500:
                raise ErroDeProvedor(f"groq respondeu {resposta.status_code}")
            if resposta.status_code >= 400:
                raise _ErroPermanente(f"groq recusou o pedido: {resposta.status_code}")
            return resposta.json()

        try:
            return self._disjuntor.executar(
                lambda: com_retentativa(
                    uma_tentativa,
                    politica=self._politica,
                    excecoes=(ErroDeProvedor, httpx.HTTPError),
                    descricao="groq.chat.completions",
                )
            )
        except DisjuntorAberto as erro:
            raise ErroDeProvedor("groq indisponível: disjuntor aberto") from erro
        except _ErroPermanente as erro:
            raise ErroDeProvedor(str(erro)) from erro
        except httpx.HTTPError as erro:
            raise ErroDeProvedor(f"falha de rede ao chamar groq: {erro}") from erro

    def _interpretar(self, dados: Mapping[str, Any]) -> RespostaLLM:
        escolhas = dados.get("choices") or []
        if not escolhas:
            raise ErroDeProvedor("resposta da groq sem `choices`")
        escolha = escolhas[0]
        mensagem = escolha.get("message") or {}
        uso = dados.get("usage") or {}
        return RespostaLLM(
            conteudo=mensagem.get("content") or "",
            chamadas=tuple(_chamadas(mensagem.get("tool_calls") or [])),
            modelo=dados.get("model") or self._modelo,
            id_sistema=self.id_sistema,
            uso=Uso(
                tokens_entrada=int(uso.get("prompt_tokens") or 0),
                tokens_saida=int(uso.get("completion_tokens") or 0),
            ),
            motivo_parada=escolha.get("finish_reason") or "",
        )


def _chamadas(brutas: Sequence[Mapping[str, Any]]) -> list[ChamadaDeTool]:
    return [
        ChamadaDeTool(
            id=str(bruta.get("id") or ""),
            nome=str((bruta.get("function") or {}).get("name") or ""),
            argumentos=_argumentos((bruta.get("function") or {}).get("arguments")),
        )
        for bruta in brutas
    ]


def _argumentos(bruto: Any) -> dict[str, Any]:
    """Convert API `arguments` to a dictionary while preserving malformed JSON for validation."""
    if isinstance(bruto, dict):
        return bruto
    if not bruto:
        return {}
    try:
        interpretado = json.loads(bruto)
    except json.JSONDecodeError:
        logger.warning("modelo devolveu arguments fora do JSON")
        return {CHAVE_JSON_INVALIDO: str(bruto)}
    return interpretado if isinstance(interpretado, dict) else {CHAVE_JSON_INVALIDO: str(bruto)}


def mensagem_para_openai(mensagem: Mensagem) -> dict[str, Any]:
    """Convert a `Mensagem` to the OpenAI API messages format."""
    corpo: dict[str, Any] = {"role": mensagem.papel, "content": mensagem.conteudo}
    if mensagem.papel == "tool":
        corpo["tool_call_id"] = mensagem.id_chamada or ""
    if mensagem.chamadas:
        corpo["tool_calls"] = [
            {
                "id": chamada.id,
                "type": "function",
                "function": {
                    "name": chamada.nome,
                    "arguments": json.dumps(chamada.argumentos, ensure_ascii=False),
                },
            }
            for chamada in mensagem.chamadas
        ]
    return corpo


def tool_para_openai(tool: EspecificacaoDeTool) -> dict[str, Any]:
    """Convert a tool specification to the API's `tools` format."""
    return {
        "type": "function",
        "function": {
            "name": tool.nome,
            "description": tool.descricao,
            "parameters": tool.parametros,
        },
    }
