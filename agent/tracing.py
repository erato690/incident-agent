"""Rastreamento do LangSmith: desligado por padrão, ligado só no bloco que pede.

O projeto inteiro (app, baterias, conversa longa, avaliação local) roda com
`LANGSMITH_TRACING=false`. A seção 5 do notebook liga o rastreamento só onde precisa, com
`langsmith.tracing_context(enabled=True)`: o envio do dataset e do experimento e uma execução do
agente integrado por cenário. Falha do LangSmith (429, cota, autenticação, rede) vira aviso,
nunca exceção: a célula mostra o aviso e o notebook segue.
"""

import logging
import os
from collections.abc import Callable, Iterable
from typing import Any

from langsmith import tracing_context

from agent.settings import get_settings

LANGSMITH_LOGGERS = ("langsmith", "langchain_core.tracers")


def disable_tracing_by_default() -> None:
    """Sem `LANGSMITH_TRACING` no ambiente, vale `tracing.enabled` (padrão: desligado).

    O projeto do LangSmith segue `tracing.project` quando `LANGSMITH_PROJECT` não existe.
    """
    settings = get_settings().tracing
    os.environ.setdefault("LANGSMITH_TRACING", "true" if settings.enabled else "false")
    if settings.project:
        os.environ.setdefault("LANGSMITH_PROJECT", settings.project)


class _Collector(logging.Handler):
    """Guarda os avisos que o envio em segundo plano registra no log (ex.: 429 no ingest)."""

    def __init__(self):
        super().__init__(level=logging.WARNING)
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.messages.append(record.getMessage())


def _wait_for_send() -> None:
    """Espera os traces pendentes saírem (o envio roda em outra thread)."""
    from langchain_core.tracers.langchain import wait_for_all_tracers

    wait_for_all_tracers()


def _short(text: str, limit: int = 200) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _warning(reason: str) -> str:
    return f"LangSmith indisponível, a célula seguiu sem o envio: {_short(reason)}"


def with_tracing(function: Callable[[], Any], wait: bool = True) -> tuple[Any, str | None]:
    """Roda `funcao()` com o rastreamento ligado só neste bloco; devolve (resultado, aviso).

    Qualquer exceção vira aviso (resultado None). Avisos do envio em segundo plano também.
    """
    collector = _Collector()
    loggers = [logging.getLogger(name) for name in LANGSMITH_LOGGERS]
    propagation = [logger.propagate for logger in loggers]
    for logger in loggers:
        logger.addHandler(collector)
        logger.propagate = False
    result, warning = None, None
    try:
        with tracing_context(enabled=True):
            result = function()
        if wait:
            _wait_for_send()
    except Exception as error:  # noqa: BLE001 - o notebook não pode cair por causa do LangSmith
        warning = _warning(f"{type(error).__name__}: {error}")
    finally:
        for logger, propagates in zip(loggers, propagation, strict=True):
            logger.removeHandler(collector)
            logger.propagate = propagates
    if warning is None and collector.messages:
        warning = _warning(collector.messages[0])
    return result, warning


def present_scenarios(
    run: Callable[[str], Any], scenarios: Iterable[str], wait: bool = True
) -> tuple[list[dict], str | None]:
    """Uma execução rastreada por cenário, numa única apresentação.

    Falha de um cenário fica na linha dele (`erro`) e não interrompe os outros; o aviso é só
    do LangSmith.
    """

    def all_items() -> list[dict]:
        lines = []
        for scenario in scenarios:
            try:
                lines.append({"scenario": scenario, "result": run(scenario), "error": None})
            except Exception as error:  # noqa: BLE001 - o próximo cenário roda mesmo assim
                failure = f"{type(error).__name__}: {error}"
                lines.append({"scenario": scenario, "result": None, "error": failure})
        return lines

    lines, warning = with_tracing(all_items, wait=wait)
    return lines or [], warning
