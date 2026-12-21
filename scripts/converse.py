"""Conversa com o agente multiagente pelo terminal, com os mesmos eventos da interface web.

Uso: python scripts/converse.py [--session ID] [--scenario NOME] [--mode dummy|production]

Lê uma mensagem por linha, imprime as etapas, delegações, achados e a resposta do turno. Quando o
turno para numa pausa humana, mostra a pergunta com as opções e a próxima linha digitada é a
resposta (as mesmas palavras da interface: aprovar, rejeitar, encerrar, confirmar, `pista: ...`,
`editar: ...`). `--session` repete uma sessão: o checkpoint guarda a conversa e a pausa aberta.
Linha vazia ou `sair` encerra. Precisa de OPENAI_API_KEY (ou do provedor configurado).
"""

import argparse
import asyncio
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agent.schemas import TurnResponse  # noqa: E402
from app.formatting import WORKER_LABEL, response_markdown  # noqa: E402

EXIT_WORDS = {"", "sair", "exit", "quit"}


def _finding_line(data: dict[str, Any]) -> str:
    worker = WORKER_LABEL.get(data.get("worker", ""), data.get("worker"))
    if data.get("status") == "failure":
        return f"  achado: {worker} falhou ({data.get('error')})"
    hypothesis = data.get("hypothesis") or "sem hipótese"
    return f"  achado: {worker}: {hypothesis} (confiança {data.get('confidence', 0):.0%})"


def render_event(event: dict[str, Any]) -> str | None:
    """Texto de um evento para o terminal (None quando ele não imprime nada)."""
    name, data = event["event"], event["data"]
    if name in ("stage", "progress"):
        return f"  - {data['text']}"
    if name == "delegation":
        goal = f": {data['goal']}" if data.get("goal") else ""
        worker = WORKER_LABEL.get(data["worker"], data["worker"])
        return f"  delegação: Supervisor chamou {worker}{goal}"
    if name == "finding":
        return _finding_line(data)
    if name == "pause":
        return "\n" + data["text"]
    return None


async def run_turn(
    runner: Any, session_id: str, text: str, write: Callable[[str], None]
) -> TurnResponse | None:
    """Um turno: imprime cada evento e devolve o `TurnResponse` final (ou None se não veio)."""
    final: TurnResponse | None = None
    async for event in runner.stream_turn(session_id, text):
        if event["event"] == "response":
            final = TurnResponse.model_validate(event["data"])
        elif (line := render_event(event)) is not None:
            write(line)
    return final


def format_final(response: TurnResponse | None) -> str:
    if response is None:
        return "Sem resposta."
    if response.route == "pause":
        return "(aguardando a sua resposta)"
    return "\n" + response_markdown(response)


async def converse(
    runner: Any, session_id: str, read: Callable[[str], str], write: Callable[[str], None]
) -> None:
    """Laço de leitura: cada linha é um turno; numa pausa, a linha seguinte é a resposta."""
    paused = False
    while True:
        try:
            text = read("resposta> " if paused else "> ").strip()
        except EOFError:
            return
        if text.lower() in EXIT_WORDS:
            return
        response = await run_turn(runner, session_id, text, write)
        write(format_final(response))
        paused = response is not None and response.route == "pause"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Conversa com o agente multiagente.")
    parser.add_argument("--session", default=None, help="id da sessão (padrão: um novo)")
    parser.add_argument(
        "--scenario", default=None, help="cenário gravado (padrão: o do config.yml)"
    )
    parser.add_argument(
        "--mode", choices=("dummy", "production"), default=None, help="padrão: mode do config.yml"
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    from agent.multiagent.adapters.langgraph.execution import build_runner

    try:
        runner = build_runner(args.scenario, args.mode)
    except (RuntimeError, NotImplementedError) as error:
        print(
            f"Não consegui montar o agente ({args.mode or 'config.yml'}): {error}", file=sys.stderr
        )
        return 2
    session_id = args.session or str(uuid4())
    print(f"Sessão {session_id}. Linha vazia ou 'sair' encerra.")
    asyncio.run(converse(runner, session_id, input, print))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
