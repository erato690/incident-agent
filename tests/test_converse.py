"""CLI `scripts/converse.py`: eventos impressos, pausa e resposta, com modelos falsos."""

import asyncio
from pathlib import Path

from agent.multiagent.adapters.langgraph.execution import TurnRunner
from scripts.converse import build_parser, converse
from tests.stream_fakes import gateway_graph, pool_graph


def _session(runner: TurnRunner, *lines: str) -> list[str]:
    typed, out = iter(lines), []

    def read(prompt: str) -> str:
        out.append(f"<{prompt}>")
        return next(typed, "sair")

    asyncio.run(converse(runner, "s1", read, out.append))
    return out


def test_prints_stages_delegations_findings_and_the_answer(tmp_path: Path) -> None:
    out = _session(TurnRunner(gateway_graph(tmp_path)), "erro na pagamentos-api")
    text = "\n".join(out)
    assert "  - Mascarando dados sensíveis" in text
    assert "delegação: Supervisor chamou Observabilidade" in text
    assert "achado: Observabilidade: dependencia_externa (confiança 90%)" in text
    assert "**Testador:** aprovou a hipótese" in text
    assert "  - Escrevendo a análise" in text  # só o andamento da escrita chega ao terminal
    assert "Redigindo causa apontada" not in text  # o texto do modelo não sai do servidor


def test_pause_shows_the_options_and_the_next_line_answers_it(tmp_path: Path) -> None:
    out = _session(TurnRunner(pool_graph(tmp_path)), "erro na pedidos-api", "encerrar")
    text = "\n".join(out)
    assert '"pista: <texto>"' in text and '"encerrar" fecha a análise' in text
    prompts = [line for line in out if line.startswith("<")]
    assert prompts[:3] == ["<> >", "<resposta> >", "<> >"]
    assert "Causa:** inconclusiva" in text


def test_parser_defaults_and_modes() -> None:
    args = build_parser().parse_args([])
    assert args.mode is None and args.session is None and args.scenario is None
    # sem --mode, o build_runner usa o mode do config.yml
    assert build_parser().parse_args(["--mode", "production"]).mode == "production"


def test_worker_labels_come_from_the_web_formatting() -> None:
    from app.formatting import WORKER_LABEL
    from scripts import converse

    assert not hasattr(converse, "WORKERS") and converse.WORKER_LABEL is WORKER_LABEL


def test_prints_the_masked_values_it_receives() -> None:
    from scripts.converse import render_event

    event = {"event": "delegation", "data": {"worker": "data", "goal": "ver [SEGREDO]"}}
    assert render_event(event) == "  delegação: Supervisor chamou Dados: ver [SEGREDO]"
    progress = {"event": "progress", "data": {"stage": "synthesize", "text": "Escrevendo"}}
    assert render_event(progress) == "  - Escrevendo"
