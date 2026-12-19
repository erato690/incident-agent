"""Roda o grafo do topo com o LLM real nos cenários gravados e imprime um resumo por cenário.

Uso: python scripts/smoke_real_llm.py [cenario ...]
Precisa de OPENAI_API_KEY (ou do provedor de LLM_PROVEDOR). Com LANGSMITH_API_KEY no ambiente,
cada cenário vira um trace no projeto LANGSMITH_PROJECT.
"""

import asyncio
import json
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agent.config import choose_llm  # noqa: E402
from agent.multiagent.adapters.langgraph.execution import TurnRunner  # noqa: E402
from agent.multiagent.adapters.langgraph.graph import build_graph  # noqa: E402
from agent.tracing import with_tracing  # noqa: E402

DEFAULT_SCENARIOS = ("gateway_fora", "pool_esgotado", "banco_lento_com_deploy")
SCENARIOS_DIR = ROOT / "dados_dummy" / "cenarios"


def message_for(scenario: str) -> str:
    header = json.loads((SCENARIOS_DIR / f"{scenario}.json").read_text(encoding="utf-8"))["cenario"]
    start = header["sintoma_inicio"][11:16]
    return f"Investiga o {header['servico']}: {header['titulo'].lower()} desde {start}."


def run_scenario(llm, scenario: str, folder: Path) -> dict:
    graph = build_graph(llm=llm, scenario=scenario, checkpoint_path=folder / f"{scenario}.sqlite")
    text = message_for(scenario)
    started = time.perf_counter()
    response = asyncio.run(TurnRunner(graph).execute_turn(f"smoke-{scenario}", text))
    data = response.model_dump()
    analysis = data.get("analysis") or {}
    return {
        "message": text,
        "seconds": round(time.perf_counter() - started, 1),
        "route": data.get("route"),
        "specialists": [f.get("worker") for f in data.get("findings") or []],
        "consensus": data.get("consensus"),
        "tester": data.get("tester_verdict"),
        "cause_status": analysis.get("cause_status"),
        "category": analysis.get("category"),
        "summary": analysis.get("summary"),
        "fixed": (data.get("fixed") or {}).get("text"),
        "error": data.get("error"),
        "warning": data.get("warning"),
    }


def main() -> None:
    scenarios = sys.argv[1:] or DEFAULT_SCENARIOS
    llm = choose_llm()
    with tempfile.TemporaryDirectory() as folder:
        for scenario in scenarios:
            result, warning = with_tracing(lambda s=scenario: run_scenario(llm, s, Path(folder)))
            print(f"\n=== {scenario} ===")
            if warning:
                print("aviso:", warning)
            print(json.dumps(result, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
