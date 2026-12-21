"""Avalia o sistema multiagente no dataset da Etapa 2. O padrão é o falso, sem modelo e sem rede.

Uso:
    .venv/bin/python scripts/evaluate_multiagent.py --limit 3          # falso: sem modelo, sem rede
    .venv/bin/python scripts/evaluate_multiagent.py --real             # local, modelo real
    ENVIAR_LANGSMITH=1 .venv/bin/python scripts/evaluate_multiagent.py --real --send
    .venv/bin/python scripts/evaluate_multiagent.py --template         # só a planilha vazia

Padrão (falso): roda o grafo roteirizado de `tests/evaluation_fakes.py` e um juiz falso. Mostra o
formato e prova que os avaliadores distinguem casos certos de errados; não mede o modelo. Os
arquivos levam o sufixo `-fake` e a tabela mostra `modo: falso`.

`--real`: roda o grafo com o modelo configurado (`llm.provider`), que também é o juiz (a nota de
fidelidade herda o viés de autoavaliação). Grava `saida/avaliacao/<AAAAMMDD-HHMMSS>.json` (resumo
por granularidade e a nota do juiz por exemplo) e a planilha de amostra humana em
`docs/avaliacao/`, sem a nota do juiz. O rastreamento fica desligado.

`--send`: exige `--real`, `ENVIAR_LANGSMITH=1` e `LANGSMITH_API_KEY`, mostra a estimativa de traces
e pede confirmação (ou `--yes`). Sobe o dataset se faltar, atualiza os exemplos que mudaram e roda
um experimento, com um trace por exemplo.

`--template`: grava `docs/avaliacao/amostra_humana.csv`, o modelo vazio (reprodutível).
"""

import argparse
import os
import sys
import tempfile
import uuid
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agent.evaluation_multiagent import (  # noqa: E402
    GRANULARITIES,
    MULTIAGENT_DATASET,
    build_report,
    estimate_traces,
    evaluate_multiagent_locally,
    human_sample_rows,
    multiagent_evaluators,
    multiagent_examples,
    multiagent_target,
    save_report,
    select_examples,
    send_multiagent_to_langsmith,
    write_human_sample,
)
from agent.settings import get_settings  # noqa: E402
from agent.tracing import disable_tracing_by_default, with_tracing  # noqa: E402

REPORT_DIR = ROOT / "saida" / "avaliacao"
SAMPLE_DIR = ROOT / "docs" / "avaliacao"
TEMPLATE_NAME = "amostra_humana.csv"


def build_fake_parts(folder: Path) -> tuple[Callable[[str], object], object]:
    """Fábrica de grafos e LLM do juiz, todos falsos."""
    from tests.evaluation_fakes import FakeJudge, build_fake_graph

    return lambda scenario: build_fake_graph(scenario, folder), FakeJudge()


def build_real_parts(folder: Path, llm: Any = None) -> tuple[Callable[[str], object], object]:
    """Fábrica de grafos e LLM do juiz com o modelo real (a chave vem do `.env`).

    Com `llm` (o do notebook), o modelo é reaproveitado; sem ele, `choose_llm` roda uma vez, e o
    mesmo modelo serve ao grafo e ao juiz.
    """
    from agent.config import choose_llm
    from agent.memory import LongTermMemory, default_embeddings
    from agent.multiagent.adapters.langgraph.graph import build_graph

    llm = llm if llm is not None else choose_llm()
    memory = LongTermMemory(default_embeddings())

    def factory(scenario: str) -> object:
        return build_graph(
            llm=llm,
            scenario=scenario,
            use_checkpointer=True,
            checkpoint_path=folder / f"{uuid.uuid4().hex}.sqlite",
            postmortem_folder=folder,
            memory=memory,
        )

    return factory, llm


def print_table(lines: list[dict], summary: dict[str, dict[str, float | None]], mode: str) -> None:
    print(f"modo: {mode}")
    for line in lines:
        scores = {k: round(v, 2) for k, v in line["scores"].items() if v is not None}
        print(f"{line['id']:34} {line['error'] or ''} {scores}")
    print("\nMédias por granularidade:")
    for granularity in GRANULARITIES:
        values = {k: None if v is None else round(v, 2) for k, v in summary[granularity].items()}
        print(f"  {granularity:11} {values}")


def _real_parts_or_none(folder: Path, llm: Any) -> tuple[Callable[[str], object], object] | None:
    try:
        return build_real_parts(folder, llm)
    except (RuntimeError, ValueError) as error:
        print(f"Modelo real indisponível: {error}")
        return None


def run_local(
    args: argparse.Namespace, examples: list[dict], llm: Any = None, stamp: str | None = None
) -> int:
    os.environ["LANGSMITH_TRACING"] = "false"
    folder = Path(tempfile.mkdtemp(prefix="avaliacao_"))
    mode = "real" if args.real else "falso"
    parts = _real_parts_or_none(folder, llm) if args.real else build_fake_parts(folder)
    if parts is None:
        return 2
    factory, judge_llm = parts
    evaluators = multiagent_evaluators(None if args.no_judge else judge_llm)
    lines = evaluate_multiagent_locally(multiagent_target(factory), examples, evaluators)
    report = build_report(lines, evaluators, {"mode": mode, "judge": not args.no_judge})
    print_table(lines, report["summary"], mode)
    stamp = f"{stamp or datetime.now().strftime('%Y%m%d-%H%M%S')}{'' if args.real else '-fake'}"
    path = save_report(report, args.output, stamp)
    sample_dir = args.sample_dir or (SAMPLE_DIR if args.real else args.output)
    sample = write_human_sample(
        Path(sample_dir) / f"amostra_humana-{stamp}.csv", human_sample_rows(examples, lines)
    )
    print(f"\nRelatório: {path}\nAmostra humana: {sample}")
    return 0


def confirm_send(count: int, dataset: str, prefix: str, assume_yes: bool) -> bool:
    print(
        f"Envio ao LangSmith: dataset {dataset!r}, experimento {prefix!r}.\n"
        f"Estimativa: {count} traces (1 por exemplo; os avaliadores rodam sem tracing). "
        "O plano gratuito tem cerca de 5 mil traces por mês."
    )
    if assume_yes:
        return True
    if not sys.stdin.isatty():
        print("Sem terminal para confirmar: rode com --yes depois de conferir a estimativa.")
        return False
    return input("Enviar? [s/N] ").strip().lower() in {"s", "sim", "y", "yes"}


def run_send(args: argparse.Namespace, examples: list[dict], llm: Any = None) -> int:
    if not args.real:
        print("O envio exige --real: o modo falso nunca envia ao LangSmith.")
        return 2
    if os.environ.get("ENVIAR_LANGSMITH") != "1" or not os.environ.get("LANGSMITH_API_KEY"):
        print("O envio exige ENVIAR_LANGSMITH=1 e LANGSMITH_API_KEY. Nada foi enviado.")
        return 2
    project = os.environ.get("LANGSMITH_PROJECT") or get_settings().tracing.project
    prefix = args.prefix or f"{project or 'incident-agent'}-etapa2"
    if not confirm_send(estimate_traces(examples), MULTIAGENT_DATASET, prefix, args.yes):
        print("Cancelado, nada foi enviado.")
        return 1
    parts = _real_parts_or_none(Path(tempfile.mkdtemp(prefix="avaliacao_")), llm)
    if parts is None:
        return 2
    factory, judge_llm = parts
    evaluators = multiagent_evaluators(None if args.no_judge else judge_llm)
    result, warning = with_tracing(
        lambda: send_multiagent_to_langsmith(
            multiagent_target(factory),
            evaluators,
            examples,
            prefix=prefix,
            max_concurrency=args.max_concurrency,
        )
    )
    print(warning or f"Experimento enviado: {getattr(result, 'experiment_name', result)}")
    return 0


def write_template(path: Path | None = None) -> Path:
    """Planilha de amostra humana vazia: uma linha por investigação, sem resposta do modelo."""
    target = path or SAMPLE_DIR / TEMPLATE_NAME
    return write_human_sample(target, human_sample_rows(multiagent_examples()))


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--real", action="store_true", help="usa o modelo real (padrão: falso)")
    parser.add_argument("--send", action="store_true", help="envia ao LangSmith (exige --real)")
    parser.add_argument("--template", action="store_true", help="só grava a planilha vazia")
    parser.add_argument("--limit", type=int, help="usa só os N primeiros exemplos")
    parser.add_argument("--scenarios", help="cenários separados por vírgula")
    parser.add_argument("--no-judge", action="store_true", help="sem o LLM-as-judge")
    parser.add_argument("--prefix", help="prefixo do experimento no LangSmith")
    parser.add_argument("--max-concurrency", type=int, default=2)
    parser.add_argument("--yes", action="store_true", help="confirma o envio sem perguntar")
    parser.add_argument("--output", type=Path, default=REPORT_DIR, help="pasta dos relatórios")
    parser.add_argument("--sample-dir", type=Path, help="pasta da amostra humana")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None, llm: Any = None) -> int:
    """`llm` opcional: o notebook passa o seu, e o `choose_llm` não roda de novo."""
    args = parse_args(argv)
    if args.template:
        print(f"Modelo: {write_template(args.sample_dir and args.sample_dir / TEMPLATE_NAME)}")
        return 0
    scenarios = [s.strip() for s in args.scenarios.split(",")] if args.scenarios else None
    examples = select_examples(multiagent_examples(), scenarios, args.limit)
    if not examples:
        print("Nenhum exemplo para os filtros dados.")
        return 2
    disable_tracing_by_default()
    return run_send(args, examples, llm) if args.send else run_local(args, examples, llm)


if __name__ == "__main__":
    sys.exit(main())
