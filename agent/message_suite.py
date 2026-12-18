"""Relatório da bateria de mensagens de teste: tabela-resumo por grupo e detalhe recolhível.

Reaproveitável nas próximas fases: cada mensagem do JSON traz `id`, `grupo`, `mensagem` e
`rota_esperada` (e, na Fase 3, `registra_esperado`); cada resultado é um `TurnResponse`.
"""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from html import escape

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langchain_core.runnables import Runnable

from agent.conversation import Conversation, open_session, response_text
from agent.labels import MODERATION_LABEL, RISK_LABEL, label
from agent.masking import mask
from agent.schemas import IncidentAnalysis, Session, TurnResponse

# Chave do JSON -> subtítulo exibido (a ordem define a ordem dos grupos no relatório).
GROUPS = {
    "investigacao": "Investigação (cenários de erro)",
    "barreira": "Barreira (saudação, fora do escopo, pedido de ação, injeção, vazia, causa)",
    "guardrails": "Guardrails (segredos mascarados, moderação com aviso)",
    "memoria": "Memória (causa confirmada, perguntas, histórico, barreira)",
}


def _intent(response: TurnResponse) -> str:
    if response.nlu:
        return response.nlu.intent
    return response.fixed.category if response.fixed else "-"


def _moderation(response: TurnResponse) -> str:
    moderation = response.moderation
    categories = ", ".join(moderation.categories)
    status = label(MODERATION_LABEL, moderation.status)
    return f"{status} ({categories})" if categories else status


def tool_names(response: TurnResponse) -> list[str]:
    """Ferramentas da trajetória, na ordem, sem repetição consecutiva."""
    names: list[str] = []
    for step in response.trajectory:
        if not names or names[-1] != step.tool_name:
            names.append(step.tool_name)
    return names


def memory_recorded(response: TurnResponse) -> str:
    """Episódio gravado neste turno: "registrado", "atualizado" (arquivou o anterior) ou "-"."""
    if response.episode is None:
        return "fato registrado" if response.fact is not None else "-"
    return "atualizado" if response.previous_episode else "registrado"


def memory_queried(response: TurnResponse) -> bool:
    """True quando a trajetória do turno chamou `query_memory`."""
    return "query_memory" in tool_names(response)


def hit(message: dict, response: TurnResponse) -> bool:
    """Rota esperada e, quando o item traz `registra_esperado` ou `grava_fato_esperado`, se
    gravou ou não um episódio ou um fato."""
    if response.route != message["rota_esperada"]:
        return False
    records = message.get("registra_esperado")
    if records is not None and records != (response.episode is not None):
        return False
    records_fact = message.get("grava_fato_esperado")
    return records_fact is None or records_fact == (response.fact is not None)


def correct_cause(message: dict, response: TurnResponse) -> bool | None:
    """None sem `palavras_causa`; senão, True se a hipótese principal (maior confiança) cita
    alguma delas (sem diferenciar maiúsculas). Mede o diagnóstico, à parte da rota."""
    words = message.get("palavras_causa")
    if not words:
        return None
    if response.analysis is None or not response.analysis.hypotheses:
        return False
    primary = max(response.analysis.hypotheses, key=lambda h: h.confidence)
    text = primary.cause.casefold()
    return any(word.casefold() in text for word in words)


def _has_record(message: dict) -> bool:
    return "registra_esperado" in message or "grava_fato_esperado" in message


def message_suite_rows(messages: list[dict], results_list: list[TurnResponse]) -> list[dict]:
    """Uma linha por teste. As colunas "ferramentas" e "memória registrada"/"memória consultada"
    só aparecem se algum turno usou ferramentas ou mexeu na memória (Fases 1 e 2 não mudam)."""
    with_tools = any(response.trajectory for response in results_list)
    with_cause = any(message.get("palavras_causa") for message in messages)
    with_memory = any(
        response.episode or response.fact or memory_queried(response) or _has_record(message)
        for message, response in zip(messages, results_list, strict=True)
    )
    lines = []
    for message, response in zip(messages, results_list, strict=True):
        line = {
            "id": message["id"],
            "grupo": GROUPS.get(message.get("grupo"), message.get("grupo", "-")),
            "esperada": message["rota_esperada"],
            "obtida": response.route,
            "intenção": _intent(response),
            "moderação": _moderation(response),
        }
        if with_tools:
            line["ferramentas"] = " → ".join(tool_names(response)) or "-"
        if with_memory:
            line["memória registrada"] = memory_recorded(response)
            line["memória consultada"] = "sim" if memory_queried(response) else "-"
        if with_cause:
            is_correct_cause = correct_cause(message, response)
            line["causa certa"] = (
                "-" if is_correct_cause is None else ("sim" if is_correct_cause else "não")
            )
        lines.append({**line, "ok": hit(message, response)})
    return lines


def _steps_html(response: TurnResponse) -> str:
    items = "".join(
        f"<li><code>{escape(step.tool_name)}</code>"
        f"({escape(mask(str(step.arguments)))}) · {step.duration_ms} ms"
        + (" · <b>reserva gravada</b>" if step.fallback else "")
        + (f" · erro: {escape(step.error)}" if step.error else "")
        + "</li>"
        for step in response.trajectory
    )
    return f"<b>Ferramentas chamadas:</b><ol>{items}</ol>"


def _hypotheses_html(analysis: IncidentAnalysis) -> str:
    items = ""
    for hypothesis in analysis.hypotheses:
        evidence = (
            f"evidência: <code>{escape(hypothesis.evidence)}</code>"
            if hypothesis.evidence
            else "sem evidência no texto"
        )
        insufficient = (
            f" <i>(evidência insuficiente; falta: {escape(hypothesis.missing_item or '-')})</i>"
            if hypothesis.insufficient_evidence
            else ""
        )
        items += (
            f"<li>{escape(hypothesis.cause)} — confiança {hypothesis.confidence:.2f} — "
            f"{evidence}{insufficient}</li>"
        )
    return f"<b>Hipóteses:</b><ol>{items}</ol>"


def _actions_html(analysis: IncidentAnalysis) -> str:
    items = "".join(
        f"<li>{escape(action.action)} — risco {label(RISK_LABEL, action.risk)} — "
        f"{escape(action.reason)} "
        f"<i>({escape(action.status)})</i></li>"
        for action in analysis.suggested_actions
    )
    return f"<b>Ações sugeridas:</b><ul>{items}</ul>"


def _analysis_items(message: dict, analysis: IncidentAnalysis) -> list[str]:
    items = [
        f"<b>Severidade:</b> {analysis.severity} · <b>Resumo:</b> {escape(analysis.summary)}",
        _hypotheses_html(analysis),
    ]
    if analysis.suggested_actions:
        items.append(_actions_html(analysis))
    if message.get("hipoteses_devem_considerar"):
        should = "; ".join(message["hipoteses_devem_considerar"])
        items.append(f"<b>Deve considerar:</b> {escape(should)}")
    return items


def _episode_html(response: TurnResponse) -> str:
    episode = response.episode
    if response.route == "memory":
        label = "Memória: episódio registrado"
        if response.previous_episode:
            label = "Memória: episódio atualizado (anterior arquivado)"
    else:
        label = f"Memória {memory_recorded(response)}"
    text = (
        f"<b>{label}:</b> incidente "
        f"<code>{escape(episode.incident_id)}</code> · {escape(episode.service)} · "
        f"causa: {escape(episode.cause)}"
    )
    if response.previous_episode:
        text += f" · causa anterior (arquivada): {escape(response.previous_episode.cause)}"
    if response.resolution:
        resolution = response.resolution
        text += f" · decisão: {escape(resolution.action)} ({escape(resolution.reason)})"
    return text


def _outcome_items(message: dict, response: TurnResponse) -> list[str]:
    items = []
    if response.analysis:
        items += _analysis_items(message, response.analysis)
    elif response.fixed:
        label = (
            "Registro na memória episódica"
            if response.route == "memory"
            else f"Resposta fixa (camada {response.fixed.layer})"
        )
        items.append(f"<b>{label}:</b> {escape(response.fixed.text)}")
    elif response.error:
        items.append(f"<b>Erro:</b> {escape(response.error)}")
    if response.trajectory:
        items.append(_steps_html(response))
    if response.episode:
        items.append(_episode_html(response))
    if message.get("causa_esperada"):
        items.append(
            f"<b>Causa esperada (informativo, não foi enviada ao modelo):</b> "
            f"{escape(message['causa_esperada'])}"
        )
    return items


def detail_html(message: dict, response: TurnResponse) -> str:
    """Bloco <details> com o que foi enviado e o que voltou (texto sempre escapado)."""
    is_correct = hit(message, response)
    scores = ", ".join(
        f"{category}={score:.2f}" for category, score in response.moderation.scores.items()
    )
    sent = escape(mask(message["mensagem"])) or "(vazia)"
    items = [
        f"<b>Mensagem enviada (mascarada):</b> <code>{sent}</code>",
        f"<b>Moderação:</b> {escape(_moderation(response))}"
        + (f" · scores: {escape(scores)}" if scores else ""),
        f"<b>Intenção (etapa de compreensão):</b> {escape(_intent(response))}",
        *_outcome_items(message, response),
    ]
    status = "ok" if is_correct else "FALHOU"
    color = "#1a7f37" if is_correct else "#cf222e"
    body = "".join(f"<li>{item}</li>" for item in items)
    return (
        f"<details><summary><b style='color:{color}'>{escape(message['id'])} — {status}</b> "
        f"(esperada {message['rota_esperada']}, obtida {response.route})</summary>"
        f"<ul>{body}</ul></details>"
    )


def _colorize_ok(value: bool) -> str:
    return f"background-color: {'#d1f7d6' if value else '#ffd7d5'}; font-weight: bold"


def show_message_suite(
    messages: list[dict], results_list: list[TurnResponse], title: str = "Bateria"
) -> None:
    """Mostra no notebook: placar, tabela colorida e, por grupo, o detalhe de cada teste."""
    import pandas as pd
    from IPython.display import HTML, Markdown, display

    lines = message_suite_rows(messages, results_list)
    hits = sum(line["ok"] for line in lines)
    display(Markdown(f"### {title}: {hits}/{len(lines)} rotas corretas"))
    table = pd.DataFrame(lines)
    display(table.style.map(_colorize_ok, subset=["ok"]).hide(axis="index"))
    pairs = list(zip(messages, results_list, strict=True))
    for key in list(GROUPS) + sorted({msg.get("grupo") for msg in messages} - set(GROUPS)):
        from_group = [(msg, resp) for msg, resp in pairs if msg.get("grupo") == key]
        if not from_group:
            continue
        group_hits = sum(hit(msg, resp) for msg, resp in from_group)
        display(Markdown(f"#### {GROUPS.get(key, key)}: {group_hits}/{len(from_group)}"))
        display(HTML("".join(detail_html(msg, resp) for msg, resp in from_group)))


PipelineOrFactory = Runnable | Callable[[str], Runnable]


def _pipeline(origin: PipelineOrFactory, scenario: str | None, cache: dict) -> Runnable:
    """Pipeline fixo, ou o da fábrica para o cenário (um por cenário, reaproveitado)."""
    if isinstance(origin, Runnable):
        return origin
    if scenario is None:
        raise ValueError("fábrica de pipeline exige `cenario` na mensagem ou na conversa")
    if scenario not in cache:
        cache[scenario] = origin(scenario)
    return cache[scenario]


def run_message_suite(origin: PipelineOrFactory, messages: list[dict]) -> list[TurnResponse]:
    """Roda cada mensagem (sem histórico). `origem` é um pipeline fixo ou uma fábrica
    `cenario -> pipeline`; o cenário vem do JSON e nunca é enviado ao modelo."""
    cache: dict = {}
    return [
        _pipeline(origin, message.get("cenario"), cache).invoke(
            {
                "message": message["mensagem"],
                "history": [],
                "incident_id": message["id"],
                "session_id": f"bateria-{message['id']}",
            }
        )
        for message in messages
    ]


def run_conversation(origin: PipelineOrFactory, conversation: dict) -> list[TurnResponse]:
    """Roda os turnos em ordem, acumulando o histórico (pergunta e resposta de cada turno).
    O cenário vem de `conversa["cenario"]` (ou do turno), quando `origem` é uma fábrica."""
    history: list[BaseMessage] = []
    results_list, cache = [], {}
    for turn in conversation["turnos"]:
        pipeline = _pipeline(origin, turn.get("cenario", conversation.get("cenario")), cache)
        response = pipeline.invoke({"message": turn["mensagem"], "history": list(history)})
        history += [HumanMessage(turn["mensagem"]), AIMessage(response_text(response))]
        results_list.append(response)
    return results_list


def show_conversation(conversation: dict, results_list: list[TurnResponse]) -> None:
    """Mostra uma conversa com a mesma tabela e detalhe da bateria, um item por turno."""
    messages = [
        {**turn, "id": f"{conversation['id']} · turno {index}", "grupo": conversation["titulo"]}
        for index, turn in enumerate(conversation["turnos"], 1)
    ]
    show_message_suite(messages, results_list, title=conversation["titulo"])


ConversationOrFactory = Conversation | Callable[[str], Conversation]


def run_session_conversation(
    origin: ConversationOrFactory, conversation: dict, session: Session | None = None
) -> list[TurnResponse]:
    """Roda os turnos numa sessão nova (a memória de curto prazo guarda o histórico).

    `origem` é uma `Conversation` ou uma fábrica `cenario -> Conversa`; o cenário vem da conversa e
    nunca é enviado ao modelo. Passe `session` para inspecionar turnos e serviço depois."""
    if isinstance(origin, Conversation):
        graph = origin
    else:
        if conversation.get("cenario") is None:
            raise ValueError("fábrica de conversa exige `cenario` na conversa")
        graph = origin(conversation["cenario"])
    session = session or open_session(scenario=conversation.get("cenario"))
    return [graph.turn(session, turn["mensagem"]) for turn in conversation["turnos"]]


def _depth(conversations: list[dict], i: int) -> int:
    """Quantas dependências encadeadas a conversa `i` tem dentro da lista (0 = independente)."""
    index = {conversation["id"]: j for j, conversation in enumerate(conversations)}
    steps = 0
    while (parent := index.get(conversations[i].get("depende_de"))) is not None and steps < len(
        conversations
    ):
        i, steps = parent, steps + 1
    return steps


def _execution_lines(conversations: list[dict]) -> list[list[int]]:
    """Índices agrupados por linha: quem depende de outra conversa da lista vai na linha dela."""
    index = {conversation["id"]: i for i, conversation in enumerate(conversations)}

    def root(i: int) -> int:
        visited = {i}
        while (parent := index.get(conversations[i].get("depende_de"))) is not None:
            if parent in visited:
                break
            visited.add(parent)
            i = parent
        return i

    lines: dict[int, list[int]] = {}
    for i in range(len(conversations)):
        lines.setdefault(root(i), []).append(i)
    return list(lines.values())


def run_conversations_parallel(
    origin: ConversationOrFactory, conversations: list[dict], max_workers: int = 4
) -> list[list[TurnResponse]]:
    """Roda conversas independentes em paralelo; `depende_de` mantém a ordem na mesma linha.

    Cada linha de execução roda suas conversas em sequência (a dependência primeiro, na ordem da
    lista); o resultado volta na ordem original de `conversas`."""
    results_list: list[list[TurnResponse]] = [[] for _ in conversations]

    def run_row(line: list[int]) -> None:
        for i in sorted(line, key=lambda j: _depth(conversations, j)):
            results_list[i] = run_session_conversation(origin, conversations[i])

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        for future in [executor.submit(run_row, line) for line in _execution_lines(conversations)]:
            future.result()
    return results_list
