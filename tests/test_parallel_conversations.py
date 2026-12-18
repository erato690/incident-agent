"""run_conversations_parallel: ordem original e dependência (sem chave, com fakes)."""

import threading
import time

from agent.message_suite import run_conversations_parallel


class FakeGraph:
    """Grava a ordem de início/fim dos turnos; o `turn` devolve a própria mensagem."""

    def __init__(self, events, pause=0.0):
        self.events, self.pause = events, pause

    def turn(self, session, message):
        self.events.append(("inicio", message, threading.get_ident()))
        time.sleep(self.pause)
        self.events.append(("fim", message, threading.get_ident()))
        return message


def _factory(events, pause=0.0):
    graph = FakeGraph(events, pause)
    return lambda scenario: graph


def _conversation(id_, depends_on=None):
    conversation = {
        "id": id_,
        "cenario": "c",
        "turnos": [{"mensagem": f"{id_}1"}, {"mensagem": f"{id_}2"}],
    }
    return {**conversation, "depende_de": depends_on} if depends_on else conversation


def test_results_in_original_order_even_with_different_times():
    events: list = []
    conversations = [_conversation("a"), _conversation("b"), _conversation("c")]
    results_list = run_conversations_parallel(_factory(events, 0.01), conversations)
    assert results_list == [["a1", "a2"], ["b1", "b2"], ["c1", "c2"]]


def test_independent_run_at_same_time():
    events: list = []
    run_conversations_parallel(_factory(events, 0.05), [_conversation("a"), _conversation("b")])
    starts = [i for i, e in enumerate(events) if e[0] == "inicio"]
    ends = [i for i, e in enumerate(events) if e[0] == "fim"]
    assert starts[1] < ends[0]


def test_dependent_runs_after_dependency_on_same_line():
    events: list = []
    conversations = [_conversation("b", depends_on="a"), _conversation("a"), _conversation("c")]
    results_list = run_conversations_parallel(_factory(events, 0.01), conversations)
    assert results_list == [["b1", "b2"], ["a1", "a2"], ["c1", "c2"]]
    order = [e[1] for e in events if e[0] == "fim" and e[1][0] in "ab"]
    assert order.index("a2") < order.index("b1")
    lines = {e[1][0]: e[2] for e in events}
    assert lines["a"] == lines["b"]


def test_dependency_outside_list_is_ignored():
    results_list = run_conversations_parallel(_factory([]), [_conversation("b", depends_on="zzz")])
    assert results_list == [["b1", "b2"]]
