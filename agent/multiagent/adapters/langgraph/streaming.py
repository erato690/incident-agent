"""Eventos do streaming de um turno: converte `updates` e `messages` do LangGraph em eventos.

Cada evento é um `dict` com `event` (o nome) e `data` (o conteúdo), pronto para virar uma
mensagem SSE, com os textos mascarados. Os nomes e o momento de cada um estão em
`contracts/interface-e-cli.md`.
O modo `updates` entrega o resultado de um nó quando ele termina; por isso o `stage` de um nó
sai no fim dele, antes dos eventos que ele gerou (delegação, achado).
"""

from __future__ import annotations

from typing import Any

from agent.masking import mask

StreamEvent = dict[str, Any]

STAGE_TEXT = {
    "mask": "Mascarando dados sensíveis",
    "check_empty": "Checando a mensagem",
    "screen_injection": "Checando tentativa de injeção",
    "moderate": "Checando a moderação",
    "manage_history": "Preparando o histórico da conversa",
    "input_guardrail": "Checando o pedido (guardrail de entrada)",
    "router": "Escolhendo o caminho da pergunta",
    "begin_investigation": "Abrindo a investigação",
    "enrich": "Reunindo o contexto do serviço",
    "dispatch": "Supervisor escolhendo o especialista",
    "execute": "Especialista investigando",
    "query_memory": "Consultando incidentes anteriores",
    "complete_votes": "Colhendo o voto dos especialistas",
    "evaluate": "Calculando o consenso",
    "debate": "Debate entre os especialistas",
    "plan_checks": "Testador planejando as checagens",
    "execute_checks": "Testador executando as checagens",
    "tester_a2a": "Testador verificando a hipótese",
    "escalation_pause": "Investigação escalada ao engenheiro",
    "synthesize": "Redigindo a análise",
    "review": "Auditando a análise",
    "respond": "Preparando a resposta",
    "output_guardrail": "Checando a resposta (guardrail de saída)",
    "fixed_response": "Montando a resposta fixa",
    "record_draft": "Montando o registro para a memória",
    "record_pause": "Aguardando a confirmação do registro",
    "fidelity_auditor": "Auditando a fidelidade do registro",
    "recorder": "Gravando na memória",
    "writer": "Escrevendo o post-mortem",
}
# Nomes de etapa do contrato: os nós do consenso saem todos como `consensus`.
STAGE_NAME = {"evaluate": "consensus", "debate": "consensus", "complete_votes": "consensus"}
# O nó que contém o subgrafo termina depois dos nós internos e repete o estado deles.
CONTAINER_NODES = {"investigate"}
SYNTHESIS_NODE = "synthesize"
INTERRUPT_KEY = "__interrupt__"
PROGRESS_TEXT = "Escrevendo a análise"
# Subgrafos cujos nós viram etapa: o topo, a investigação e o Testador. Os nós internos dos
# especialistas (`agent`, `tools`, `execute`...) ficam de fora.
STAGE_SCOPES = {(), ("investigate",), ("investigate", "tester_a2a")}
# Campos do achado que saem para o cliente; o resto (fatos, trajetória) fica no servidor.
FINDING_FIELDS = ("worker", "status", "hypothesis", "confidence", "summary", "error")


def mask_data(value: Any) -> Any:
    """Máscara de segredos e PII em todos os textos de um valor aninhado (dict, lista, texto)."""
    if isinstance(value, str):
        return mask(value)
    if isinstance(value, dict):
        return {key: mask_data(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [mask_data(item) for item in value]
    return value


def _stage(node: str) -> StreamEvent:
    data = {"stage": STAGE_NAME.get(node, node), "node": node, "text": STAGE_TEXT.get(node, node)}
    return {"event": "stage", "data": data}


def _delegations(update: dict[str, Any]) -> list[StreamEvent]:
    """Uma delegação por `tool_call` do Supervisor (`call_<especialista>`), objetivo mascarado."""
    messages = update.get("supervisor_messages") or []
    calls = [call for message in messages for call in getattr(message, "tool_calls", None) or []]
    return [
        {
            "event": "delegation",
            "data": {
                "worker": call["name"].removeprefix("call_"),
                "tool": call["name"],
                "goal": mask_data((call.get("args") or {}).get("goal")),
            },
        }
        for call in calls
    ]


def _findings(update: dict[str, Any]) -> list[StreamEvent]:
    """Um achado por item, só com os campos de `FINDING_FIELDS` e os textos mascarados."""
    return [
        {"event": "finding", "data": mask_data({k: item[k] for k in FINDING_FIELDS if k in item})}
        for item in update.get("findings") or []
        if isinstance(item, dict)  # o `RESET` da zeragem é texto
    ]


def update_events(update: dict[str, Any]) -> list[StreamEvent]:
    """Eventos de um chunk do modo `updates` (`{nó: atualização}`)."""
    events: list[StreamEvent] = []
    for node, content in update.items():
        if node == INTERRUPT_KEY or node in CONTAINER_NODES:
            continue
        events.append(_stage(node))
        if isinstance(content, dict):
            events += _delegations(content) + _findings(content)
    return events


def in_scope(namespace: tuple[str, ...]) -> bool:
    """O chunk vem do topo, da investigação ou do Testador (o namespace é `nó:id` por nível)."""
    return tuple(part.split(":")[0] for part in namespace) in STAGE_SCOPES


class ChunkConverter:
    """Converte os chunks de `stream(stream_mode=["updates", "messages"], subgraphs=True)`.

    Do modo `messages` sai só um sinal de andamento (`progress`), uma vez por turno: o texto do
    Sintetizador não deixa o servidor antes do guardrail de saída (FR-012a).
    """

    def __init__(self) -> None:
        self._progress_sent = False

    def __call__(self, namespace: tuple[str, ...], mode: str, chunk: Any) -> list[StreamEvent]:
        if not in_scope(namespace):
            return []
        if mode == "updates":
            return update_events(chunk)
        if mode == "messages":
            return self._progress(chunk[1])
        return []

    def _progress(self, metadata: dict[str, Any]) -> list[StreamEvent]:
        if self._progress_sent or metadata.get("langgraph_node") != SYNTHESIS_NODE:
            return []
        self._progress_sent = True
        data = {"stage": SYNTHESIS_NODE, "text": PROGRESS_TEXT}
        return [{"event": "progress", "data": data}]
