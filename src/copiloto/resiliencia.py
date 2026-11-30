"""Retry, circuit-breaker and idempotency utilities shared by ingestion and tools. Backoff
adds jitter to avoid synchronized retries across clients.
"""

from __future__ import annotations

import hashlib
import logging
import random
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import TypeVar

logger = logging.getLogger(__name__)

T = TypeVar("T")


@dataclass(frozen=True, slots=True)
class PoliticaDeRetentativa:
    """Configure the retry count and waiting interval."""

    tentativas: int = 4
    espera_inicial: float = 1.0
    fator: float = 2.0
    espera_maxima: float = 30.0
    jitter: float = 0.5

    def __post_init__(self) -> None:
        if self.tentativas < 1:
            raise ValueError("tentativas precisa ser >= 1")
        if not 0.0 <= self.jitter <= 1.0:
            raise ValueError("jitter precisa estar entre 0 e 1")


class DisjuntorAberto(RuntimeError):
    """The circuit is open, so the request was never sent."""


class Disjuntor:
    """Stop requests after consecutive failures. After the timeout, allow one probe to
    determine whether the circuit can close.
    """

    def __init__(
        self,
        *,
        falhas_para_abrir: int = 5,
        janela_de_recuperacao: float = 60.0,
        agora: Callable[[], float] = time.monotonic,
    ) -> None:
        if falhas_para_abrir < 1:
            raise ValueError("falhas_para_abrir precisa ser >= 1")
        self._falhas_para_abrir = falhas_para_abrir
        self._janela = janela_de_recuperacao
        self._agora = agora
        self._falhas = 0
        self._aberto_desde: float | None = None

    @property
    def estado(self) -> str:
        if self._aberto_desde is None:
            return "fechado"
        if self._agora() - self._aberto_desde >= self._janela:
            return "meio_aberto"
        return "aberto"

    def registrar_sucesso(self) -> None:
        self._falhas = 0
        self._aberto_desde = None

    def registrar_falha(self) -> None:
        self._falhas += 1
        if self._falhas >= self._falhas_para_abrir:
            self._aberto_desde = self._agora()
            logger.warning("disjuntor aberto", extra={"falhas": self._falhas})

    def executar(self, operacao: Callable[[], T]) -> T:
        if self.estado == "aberto":
            raise DisjuntorAberto("fonte indisponível: disjuntor aberto")
        try:
            resultado = operacao()
        except Exception:
            self.registrar_falha()
            raise
        self.registrar_sucesso()
        return resultado


def esperas(
    politica: PoliticaDeRetentativa, aleatorio: Callable[[], float] = random.random
) -> Iterator[float]:
    """Generate capped exponential retry delays with jitter."""
    espera = politica.espera_inicial
    for _ in range(politica.tentativas - 1):
        limitada = min(espera, politica.espera_maxima)
        yield limitada * (1 - politica.jitter + politica.jitter * aleatorio() * 2)
        espera *= politica.fator


def com_retentativa(
    operacao: Callable[[], T],
    *,
    politica: PoliticaDeRetentativa | None = None,
    excecoes: tuple[type[BaseException], ...] = (Exception,),
    dormir: Callable[[float], None] = time.sleep,
    aleatorio: Callable[[], float] = random.random,
    descricao: str = "operacao",
) -> T:
    """Retry the configured exceptions and propagate the final failure so unavailability
    remains visible to callers.
    """
    politica = politica or PoliticaDeRetentativa()
    atrasos = list(esperas(politica, aleatorio))
    for tentativa in range(1, politica.tentativas + 1):
        try:
            return operacao()
        except DisjuntorAberto:
            raise
        except excecoes as erro:
            if tentativa == politica.tentativas:
                logger.error(
                    "operacao falhou em definitivo",
                    extra={"descricao": descricao, "tentativas": tentativa},
                )
                raise
            espera = atrasos[tentativa - 1]
            logger.warning(
                "retentando",
                extra={
                    "descricao": descricao,
                    "tentativa": tentativa,
                    "espera": round(espera, 3),
                    "erro": type(erro).__name__,
                },
            )
            dormir(espera)
    raise AssertionError("inalcançável")  # pragma: no cover


def chave_de_idempotencia(*partes: object) -> str:
    """Derive a repeatable key from the supplied values. Replaying an operation must produce
    the same key.
    """
    material = "".join(str(parte) for parte in partes)
    return hashlib.sha256(material.encode("utf-8")).hexdigest()[:32]
