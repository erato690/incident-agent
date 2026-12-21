"""Desenha o grafo da investigação e o grafo do topo em PNG (fundo branco).

Uso, na raiz do repositório:
    python scripts/diagrams/draw_graphs.py
Monta os dois grafos com os modelos falsos de `tests/` e chama `draw_mermaid_png`, que usa a API
pública do mermaid.ink (precisa de rede e envia só os nomes dos nós). Grava em `docs/img/`.
"""

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from langgraph.checkpoint.memory import MemorySaver  # noqa: E402

from agent.multiagent.adapters.langgraph.consensus import make_debate_node  # noqa: E402
from agent.multiagent.adapters.langgraph.graph import (  # noqa: E402
    build_graph,
    build_investigation_graph,
)
from agent.multiagent.adapters.langgraph.investigation import (  # noqa: E402
    build_complete_votes_node,
    build_dispatch_node,
    build_enrich_node,
    build_execute_node,
    build_query_memory_node,
)
from agent.multiagent.adapters.langgraph.synthesis import (  # noqa: E402
    build_review_node,
    build_synthesize_node,
)
from agent.multiagent.adapters.langgraph.tester import build_local_tester  # noqa: E402
from agent.multiagent.infra.topology import TopologyGraph  # noqa: E402
from agent.shop import ShopSource  # noqa: E402
from tests.entry_fakes import (  # noqa: E402
    FakeInputGuardrail,
    FakeOutputGuardrail,
    FakeRouter,
    ok_moderation,
    stub_investigation,
)
from tests.investigation_fakes import (  # noqa: E402
    FakeAuditor,
    FakeDebate,
    FakePlanner,
    FakeSpecialists,
    FakeSupervisor,
    FakeSynth,
)

OUT = ROOT / "docs" / "img"


def investigation_graph():
    tools = FakeSpecialists({}).tools()
    return build_investigation_graph(
        enrich=build_enrich_node(TopologyGraph()),
        dispatch=build_dispatch_node(FakeSupervisor(None), tools),
        execute=build_execute_node(tools),
        query_memory=build_query_memory_node(None),
        complete_votes=build_complete_votes_node(tools),
        debate=make_debate_node(FakeDebate({})),
        tester=build_local_tester(FakePlanner({}), ShopSource.recorded("gateway_fora")),
        synthesize=build_synthesize_node(FakeSynth()),
        review=build_review_node(auditor=FakeAuditor(True).runnable()),
        checkpointer=MemorySaver(),
    )


def top_graph():
    return build_graph(
        use_checkpointer=False,
        input_guardrail=FakeInputGuardrail(),
        router=FakeRouter(),
        output_guardrail=FakeOutputGuardrail(),
        moderate=ok_moderation,
        investigation=stub_investigation(),
        postmortem_folder=tempfile.mkdtemp(),
    )


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for name, graph in (
        ("grafo-investigacao.png", investigation_graph()),
        ("grafo-topo.png", top_graph()),
    ):
        png = graph.get_graph().draw_mermaid_png(
            background_color="white", max_retries=5, retry_delay=3.0
        )
        (OUT / name).write_bytes(png)
        print(f"{OUT / name}: {len(png)} bytes")


if __name__ == "__main__":
    main()
