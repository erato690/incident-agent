"""Falsos da gravação protegida: Registrador, resolvedor e memória de longo prazo."""

from typing import Any

from langchain_core.embeddings import DeterministicFakeEmbedding
from langchain_core.runnables import RunnableLambda

from agent.memory import LongTermMemory
from agent.multiagent.contracts import RecordCauseDraft, RecordFactDraft
from agent.schemas import MemoryResolution
from tests.entry_fakes import FakeRouter, make_graph

CAUSE = RecordCauseDraft(
    service="pedidos-api",
    cause="pool de conexões esgotado",
    summary="500 no checkout por falta de conexões",
    evidence="Connection is not available",
)
FACT = RecordFactDraft(subject="gateway", fact="o limite do gateway é 100 req/s")
FACT_MESSAGE = "confirmado: o limite do gateway é 100 req/s"
CAUSE_MESSAGE = "confirmado: foi o pool de conexões da pedidos-api"


class FakeRecorderLLM:
    """LLM do Registrador: devolve o rascunho programado por schema e guarda os prompts."""

    def __init__(
        self,
        cause: RecordCauseDraft | None = CAUSE,
        fact: RecordFactDraft | None = FACT,
        fail: bool = False,
    ) -> None:
        self.drafts: dict[str, Any] = {"RecordCauseDraft": cause, "RecordFactDraft": fact}
        self.fail = fail
        self.prompts: list[str] = []
        self.kwargs: list[dict[str, Any]] = []

    def with_structured_output(self, schema: Any, **kwargs: Any) -> RunnableLambda:
        self.kwargs.append(kwargs)

        def respond(prompt: Any) -> Any:
            self.prompts.append(prompt.to_string())
            if self.fail:
                raise RuntimeError("modelo fora do ar")
            return self.drafts[schema.__name__]

        return RunnableLambda(respond)


def resolver(action: str = "insert_new") -> RunnableLambda:
    return RunnableLambda(lambda _: MemoryResolution(action=action, reason="novo"))  # type: ignore[arg-type]


def new_memory() -> LongTermMemory:
    return LongTermMemory(DeterministicFakeEmbedding(size=8))


def record_graph(route: str, memory: LongTermMemory | None, **options: Any):
    """Grafo do topo com o Router fixo numa rota de gravação e o Registrador falso."""
    options.setdefault("recorder_llm", FakeRecorderLLM())
    options.setdefault("resolver", resolver())
    return make_graph(router=FakeRouter(route), memory=memory, **options)
