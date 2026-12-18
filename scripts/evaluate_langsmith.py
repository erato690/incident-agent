"""Avalia o agente integrado nos cenários: local por padrão; `--enviar` publica no LangSmith.

Uso: .venv/bin/python scripts/evaluate_langsmith.py [--enviar] [--prefix fase5]

O rastreamento fica desligado (LANGSMITH_TRACING=false) na avaliação local. Com `--enviar`, só o
envio (dataset + experimento) roda com o rastreamento ligado; falha do LangSmith (429, cota,
rede) vira aviso e o script termina sem erro.
"""

import argparse
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dotenv import load_dotenv  # noqa: E402

from agent.evaluation import (  # noqa: E402
    dataset_examples,
    evaluate_locally,
    metrics_summary,
    send_to_langsmith,
    turn_output,
)
from agent.tracing import disable_tracing_by_default, with_tracing  # noqa: E402


def build_target() -> Callable[[dict], dict]:
    """Um agente integrado novo por exemplo (memória própria), uma sessão no cenário."""
    from agent.config import choose_llm
    from agent.integrated_agent import build_integrated_agent

    llm = choose_llm("openai")
    base = build_integrated_agent(llm)
    folder = Path(tempfile.mkdtemp(prefix="postmortem_"))

    def target(inputs: dict) -> dict:
        agent = build_integrated_agent(
            llm, embeddings=base.embeddings, index=base.index, postmortem_folder=folder
        )
        session = agent.open_session(inputs["scenario"])
        return turn_output(agent.turn(session, inputs["message"]))

    return target


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--enviar", dest="send", action="store_true", help="envia ao LangSmith (ação externa)"
    )
    parser.add_argument("--prefix", dest="prefix", default="fase5")
    args = parser.parse_args(argv)
    load_dotenv()
    disable_tracing_by_default()
    target = build_target()
    if args.send:
        experiment, warning = with_tracing(lambda: send_to_langsmith(target, prefix=args.prefix))
        print(
            warning or f"Experimento enviado: {getattr(experiment, 'experiment_name', experiment)}"
        )
        return
    lines = evaluate_locally(target, dataset_examples())
    for line in lines:
        print(line["inputs"]["scenario"], line["scores"], line["error"] or "")
    print("Médias:", metrics_summary(lines))


if __name__ == "__main__":
    main()
