"""Testador por A2A: Agent Card, estados da tarefa, falha fechada e o nó `tester_a2a`."""

import asyncio
import contextvars
from typing import Any

import httpx
import pytest

from agent.multiagent import contracts
from agent.multiagent.adapters.a2a import client as a2a_client
from agent.multiagent.adapters.a2a import server as a2a_server
from agent.multiagent.adapters.a2a.client import MEMORY_URL, UNAVAILABLE_GAP, A2ATesterClient
from agent.multiagent.adapters.a2a.server import build_app
from agent.multiagent.adapters.langgraph.tester import (
    LangGraphTester,
    build_local_tester,
    build_tester_a2a,
)
from agent.multiagent.adapters.langgraph.tester.client import run_sync
from agent.multiagent.contracts import FalsifiableCheck
from agent.settings import get_settings, reset_settings_cache
from agent.shop import ShopSource
from tests.investigation_fakes import FakePlanner
from tests.tester_fakes import EVIDENCE, ForbiddenPlanner, adk_model

TESTER_ENV = (
    "TESTER_A2A_URL",
    "TESTER_IMPLEMENTATION",
    "TESTER__URL",
    "TESTER__IMPLEMENTATION",
    "TESTER__PUBLIC_URL",
    "TESTER__HOST",
    "TESTER__PORT",
)
SCENARIO = "banco_lento_com_deploy"
DB_CHECK = FalsifiableCheck(
    description_text="database anomaly", kind="anomalous_database", service="pedidos-api"
)
DEPLOY_CHECK = FalsifiableCheck(
    description_text="deploy before symptom", kind="deploy_before_symptom", service="pedidos-api"
)


@pytest.fixture(autouse=True)
def _clean_tester_settings(monkeypatch: pytest.MonkeyPatch):
    """Cada teste parte da configuração do `config.yml`, sem variável do Testador no ambiente."""
    for name in TESTER_ENV:
        monkeypatch.delenv(name, raising=False)
    reset_settings_cache()
    yield
    reset_settings_cache()


def _app(llm: Any = None):
    llm = llm or FakePlanner({"banco_lento": [DB_CHECK], "deploy_com_bug": [DEPLOY_CHECK]})
    return build_app("langgraph", llm=llm, source_factory=ShopSource.recorded, base_url=MEMORY_URL)


def _request(
    findings: list | None = None, hypothesis: str = "banco_lento"
) -> contracts.TesterRequest:
    return contracts.TesterRequest(
        hypothesis=hypothesis,  # type: ignore[arg-type]
        service="pedidos-api",
        findings=EVIDENCE if findings is None else findings,
        scenario=SCENARIO,
    )


async def _get_card(app) -> dict:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url=MEMORY_URL) as http:
        response = await http.get("/.well-known/agent-card.json")
    assert response.status_code == 200
    return response.json()


def test_agent_card_has_the_verify_hypothesis_skill() -> None:
    card = asyncio.run(_get_card(_app()))
    assert card["name"] == "incident-tester"
    assert [skill["id"] for skill in card["skills"]] == ["verify_hypothesis"]
    assert card["supportedInterfaces"][0]["protocolVersion"] == "1.0"
    assert card["defaultInputModes"] == ["application/json"]


def test_client_resolves_the_same_card() -> None:
    app = _app()
    assert asyncio.run(A2ATesterClient(app=app).agent_card())["name"] == "incident-tester"


def test_hypothesis_with_evidence_goes_through_the_task_states() -> None:
    outcome = asyncio.run(A2ATesterClient(app=_app()).run(_request()))
    assert outcome.states == ["submitted", "working", "completed"]
    assert outcome.result.verdict == "approved"
    assert outcome.result.hypothesis == "banco_lento"
    assert outcome.result.checks[0].status == "passed"


def test_rejected_hypothesis_still_completes_the_task() -> None:
    outcome = asyncio.run(A2ATesterClient(app=_app()).run(_request(hypothesis="deploy_com_bug")))
    assert outcome.states[-1] == "completed"
    assert outcome.result.verdict == "rejected"
    assert outcome.result.gap


@pytest.mark.parametrize("findings", [[], [{"worker": "data", "confidence": 0.5}]])
def test_without_evidence_the_task_stays_input_required(findings: list) -> None:
    llm = FakePlanner({"banco_lento": [DB_CHECK]})
    outcome = asyncio.run(A2ATesterClient(app=_app(llm)).run(_request(findings)))
    assert outcome.states == ["submitted", "input-required"]
    assert outcome.result.verdict == "unverifiable"
    assert outcome.result.gap


def test_failing_implementation_ends_the_task_as_failed() -> None:
    llm = FakePlanner({})  # nenhuma hipótese: o modelo falso levanta StopIteration
    outcome = asyncio.run(A2ATesterClient(app=_app(llm)).run(_request()))
    assert outcome.states[-1] == "failed"
    assert outcome.result.verdict == "unverifiable"
    assert outcome.result.gap and outcome.result.gap.startswith(UNAVAILABLE_GAP)


def _offline_client(monkeypatch: pytest.MonkeyPatch) -> A2ATesterClient:
    """Cliente HTTP cujo servidor recusa a conexão, sem abrir socket."""

    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    client = A2ATesterClient(url="http://tester.invalid:8001")
    monkeypatch.setattr(
        A2ATesterClient,
        "_http_client",
        lambda self: httpx.AsyncClient(transport=httpx.MockTransport(refuse)),
    )
    return client


def test_server_down_gives_unverifiable_with_the_gap(monkeypatch: pytest.MonkeyPatch) -> None:
    result = asyncio.run(_offline_client(monkeypatch).verify(_request()))
    assert result.verdict == "unverifiable"
    assert result.hypothesis == "banco_lento"
    assert result.gap and result.gap.startswith("Testador indisponível")


def test_client_needs_exactly_one_transport() -> None:
    with pytest.raises(ValueError, match="app"):
        A2ATesterClient()
    with pytest.raises(ValueError, match="app"):
        A2ATesterClient(app=_app(), url="http://x")


def _state(tied: list[str], **extra: Any) -> dict[str, Any]:
    board = {"winner": None, "tied": tied}
    return {
        "consensus": {"scoreboard": board},
        "service": "pedidos-api",
        "findings": EVIDENCE,
        **extra,
    }


def test_node_sends_one_message_per_tied_hypothesis_and_prefers_approved(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    llm = FakePlanner({"banco_lento": [DB_CHECK], "deploy_com_bug": [DEPLOY_CHECK]})
    asked: list[str] = []
    verify = LangGraphTester.verify

    async def counting(self, request):
        asked.append(request.hypothesis)
        return await verify(self, request)

    monkeypatch.setattr(LangGraphTester, "verify", counting)
    node = build_tester_a2a(llm, ShopSource.recorded(SCENARIO))
    update = node(_state(["deploy_com_bug", "banco_lento"]))
    assert sorted(asked) == ["banco_lento", "deploy_com_bug"]
    assert update["tester_verdict"]["hypothesis"] == "banco_lento"
    assert update["tester_verdict"]["verdict"] == "approved"
    assert update["rejected_hypotheses"] == ["deploy_com_bug"]
    assert update["tester_rejections"] == 0


def test_node_gives_the_same_update_as_the_local_tester() -> None:
    llm = FakePlanner({"banco_lento": [DB_CHECK], "deploy_com_bug": [DEPLOY_CHECK]})
    source = ShopSource.recorded(SCENARIO)
    for tied in (["banco_lento"], ["deploy_com_bug"], ["deploy_com_bug", "banco_lento"]):
        state = _state(tied, tester_rejections=1)
        assert build_tester_a2a(llm, source)(state) == build_local_tester(llm, source)(state)


def test_node_without_hypothesis_does_not_call_the_server() -> None:
    node = build_tester_a2a(FakePlanner({}), ShopSource.recorded(SCENARIO))
    update = node({"consensus": {"scoreboard": {"winner": None, "tied": []}}})
    assert update["tester_verdict"]["verdict"] == "unverifiable"


def test_node_with_the_server_down_is_marked_unverifiable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        a2a_client.A2ATesterClient,
        "_http_client",
        lambda self: httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda request: (_ for _ in ()).throw(httpx.ConnectError("down", request=request))
            )
        ),
    )
    node = build_tester_a2a(FakePlanner({}), ShopSource.recorded(SCENARIO), url="http://x:1")
    update = node(_state(["banco_lento"]))
    assert update["tester_verdict"]["verdict"] == "unverifiable"
    assert update["tester_verdict"]["gap"].startswith(UNAVAILABLE_GAP)
    assert update["tester_rejections"] == 0


def _spy_client_url(monkeypatch: pytest.MonkeyPatch) -> list[str | None]:
    seen: list[str | None] = []
    real_init = A2ATesterClient.__init__

    def spy(self, *, app=None, url=None):
        seen.append(url)
        real_init(self, app=app, url=url)

    monkeypatch.setattr(A2ATesterClient, "__init__", spy)
    return seen


@pytest.mark.parametrize("name", ["TESTER__URL", "TESTER_A2A_URL"])
def test_node_reads_the_server_url_from_the_settings(
    monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    seen = _spy_client_url(monkeypatch)
    monkeypatch.setenv(name, "http://localhost:8001")
    build_tester_a2a(FakePlanner({}), ShopSource.recorded(SCENARIO))
    assert seen == ["http://localhost:8001"]


def test_node_without_url_uses_the_in_memory_transport(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _spy_client_url(monkeypatch)
    build_tester_a2a(FakePlanner({}), ShopSource.recorded(SCENARIO))
    assert seen == [None]


def test_tester_settings_defaults_match_the_config_file() -> None:
    tester = get_settings().tester
    assert (tester.implementation, tester.url) == ("langgraph", None)
    assert tester.announced_url == f"http://{tester.host}:{tester.port}"


def test_public_url_is_what_the_server_announces(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TESTER__PUBLIC_URL", "http://tester.example:9000")
    assert get_settings().tester.announced_url == "http://tester.example:9000"


def test_implementation_comes_from_the_settings_when_not_given(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TESTER__IMPLEMENTATION", "adk")
    built: list[str] = []
    real = a2a_server._make_tester

    def spy(implementation, llm, source, diff_source):
        built.append(implementation)
        return real(implementation, llm, source, diff_source)

    monkeypatch.setattr(a2a_server, "_make_tester", spy)
    node = build_tester_a2a(
        FakePlanner({}), ShopSource.recorded(SCENARIO), adk_model=adk_model("pedidos-api")
    )
    update = node(_state(["banco_lento"]))
    assert built == ["adk"]
    assert update["tester_verdict"]["verdict"] == "approved"


def test_unknown_implementation_in_the_settings_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TESTER__IMPLEMENTATION", "crewai")
    with pytest.raises(ValueError, match="crewai"):
        get_settings()


def test_unknown_implementation_fails_when_the_app_is_built() -> None:
    with pytest.raises(ValueError, match="crewai"):
        build_app("crewai", llm=None)  # type: ignore[arg-type]


@pytest.mark.parametrize("scenario", ["../../langgraph", "A/B", "", "a b", "x.json"])
def test_scenario_must_be_a_plain_name(scenario: str) -> None:
    with pytest.raises(ValueError, match="scenario"):
        contracts.TesterRequest(hypothesis="banco_lento", scenario=scenario)


def test_unknown_scenario_file_ends_the_task_as_failed() -> None:
    app = build_app("langgraph", llm=FakePlanner({}), base_url=MEMORY_URL)
    request = contracts.TesterRequest(
        hypothesis="banco_lento", findings=EVIDENCE, scenario="nao_existe"
    )
    outcome = asyncio.run(A2ATesterClient(app=app).run(request))
    assert outcome.states[-1] == "failed"
    assert outcome.result.gap and "nao_existe" in outcome.result.gap


def test_tester_cache_is_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(a2a_server, "MAX_CACHED_TESTERS", 2)
    built: list[str | None] = []

    def factory(scenario: str | None) -> ShopSource:
        built.append(scenario)
        return ShopSource.recorded(scenario or SCENARIO)

    app = build_app("langgraph", llm=_planner_all(), source_factory=factory, base_url=MEMORY_URL)
    client = A2ATesterClient(app=app)
    for scenario in ("pool_esgotado", "rate_limit", "gateway_fora", "pool_esgotado"):
        asyncio.run(client.verify(_scenario_request(scenario)))
    assert built == ["pool_esgotado", "rate_limit", "gateway_fora", "pool_esgotado"]


def _planner_all() -> FakePlanner:
    check = FalsifiableCheck(description_text="log", kind="log_contains", target="x", service="s")
    return FakePlanner({"banco_lento": [check]})


def _scenario_request(scenario: str) -> contracts.TesterRequest:
    return contracts.TesterRequest(hypothesis="banco_lento", findings=EVIDENCE, scenario=scenario)


def test_invalid_artifact_gives_unverifiable_without_raising(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def bad_send(self, client, request, states, notes):
        states.append("completed")
        return "{not json"

    monkeypatch.setattr(A2ATesterClient, "_send", bad_send)
    result = asyncio.run(A2ATesterClient(app=_app()).verify(_request()))
    assert result.verdict == "unverifiable"
    assert result.gap and result.gap.startswith(UNAVAILABLE_GAP)


def test_failed_task_gap_carries_the_server_message() -> None:
    result = asyncio.run(A2ATesterClient(app=_app(FakePlanner({}))).verify(_request()))
    assert result.gap and "Testador falhou" in result.gap


@pytest.mark.parametrize("findings", [[], [{"worker": "data", "confidence": 0.5}]])
def test_direct_path_gives_the_same_result_as_the_a2a_path_without_evidence(
    findings: list,
) -> None:
    source = ShopSource.recorded(SCENARIO)
    request = _request(findings)
    direct = asyncio.run(LangGraphTester(ForbiddenPlanner(), source).verify(request))
    via_a2a = asyncio.run(A2ATesterClient(app=_app(ForbiddenPlanner())).verify(request))
    assert direct == via_a2a
    assert direct.verdict == "unverifiable"


def test_local_tester_node_gives_the_same_update_as_the_a2a_node_without_evidence() -> None:
    source = ShopSource.recorded(SCENARIO)
    state = {**_state(["banco_lento"]), "findings": []}
    local = build_local_tester(ForbiddenPlanner(), source)(state)
    remote = build_tester_a2a(ForbiddenPlanner(), source)(state)
    assert local == remote
    assert local["tester_verdict"]["verdict"] == "unverifiable"


def test_run_sync_works_inside_a_running_loop() -> None:
    async def inner() -> int:
        return 7

    async def outer() -> int:
        return run_sync(inner())

    assert asyncio.run(outer()) == 7
    assert run_sync(inner()) == 7


def test_run_sync_keeps_the_context_variables_in_the_helper_thread() -> None:
    marker: contextvars.ContextVar[str] = contextvars.ContextVar("marker", default="lost")

    async def read() -> str:
        return marker.get()

    async def outer() -> str:
        marker.set("kept")
        return run_sync(read())

    assert asyncio.run(outer()) == "kept"


def test_node_inside_a_parent_graph_with_sqlite_checkpointer_still_verifies(tmp_path) -> None:
    # Erro achado no trace da avaliação real (T064): o grafo do Testador, rodado com `ainvoke`
    # pelo servidor A2A, herdava o SqliteSaver do grafo pai, que não tem métodos assíncronos;
    # todas as hipóteses viravam `unverifiable` com "Testador indisponível".
    import sqlite3
    from typing import Any as AnyType
    from typing import TypedDict

    from langgraph.checkpoint.sqlite import SqliteSaver
    from langgraph.graph import END, START, StateGraph

    class ParentState(TypedDict, total=False):
        consensus: AnyType
        findings: AnyType
        service: AnyType
        window: AnyType
        rejected_hypotheses: AnyType
        tester_verdict: AnyType
        tester_rejections: AnyType

    llm = FakePlanner({"banco_lento": [DB_CHECK]})
    parent = StateGraph(ParentState)
    parent.add_node("tester_a2a", build_tester_a2a(llm, ShopSource.recorded(SCENARIO)))
    parent.add_edge(START, "tester_a2a")
    parent.add_edge("tester_a2a", END)
    saver = SqliteSaver(sqlite3.connect(tmp_path / "c.sqlite", check_same_thread=False))
    graph = parent.compile(checkpointer=saver)
    final = graph.invoke(_state(["banco_lento"]), {"configurable": {"thread_id": "t"}})
    assert "indisponível" not in (final["tester_verdict"].get("gap") or "")
    assert final["tester_verdict"]["verdict"] == "approved"
