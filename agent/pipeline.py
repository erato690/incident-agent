"""Pipeline LCEL da Fase 1: máscara -> moderação -> NLU -> roteamento -> investigação."""

import re
from collections.abc import Callable
from functools import reduce
from operator import or_

from langchain_core.output_parsers import JsonOutputParser
from langchain_core.runnables import Runnable, RunnableBranch, RunnableLambda, RunnablePassthrough
from langchain_core.runnables.config import patch_config

from agent.labels import SOURCE_LABEL, label
from agent.masking import mask
from agent.memory import LongTermMemory
from agent.preprocessing import preprocess
from agent.prompts import (
    build_memory_resolution,
    build_nlu,
    fixed_responses,
    investigation_json_prompt,
    investigation_prompt,
    recorded_cause_text,
    recorded_fact_text,
    replaced_cause_text,
)
from agent.quality import sanitize_analysis, sanitize_nlu
from agent.react_agent import SYSTEM_RECORD_FACT, build_recorder
from agent.schemas import (
    FixedResponse,
    FoundEpisode,
    IncidentAnalysis,
    InvestigationResult,
    ModerationResult,
    SemanticFact,
    TurnContext,
    TurnResponse,
)
from agent.tools import (
    CONTEXT_KEY,
    build_fact_tools,
    build_memory_tools,
)

# Intenções que recebem resposta fixa (camada 2). Ponto de extensão da US2.
FIXED_INTENTS = {
    "greeting",
    "out_of_scope",
    "forbidden_content",
    "action_request",
    "injection_attempt",
    "generate_report",
    "confirm_cause",
    "confirm_fact",
}


def _fixed_text(category: str) -> str:
    """Texto do PromptTemplate da categoria."""
    return fixed_responses[category].format()


def _fixed(layer: int, category: str) -> FixedResponse:
    return FixedResponse(text=_fixed_text(category), layer=layer, category=category)


def _mask_optional(text: str | None) -> str | None:
    return mask(text) if text else text


def _mask_input(input_data: dict) -> dict:
    """Mascara a mensagem e o histórico antes de qualquer envio externo (FR-000)."""
    history = [
        msg.model_copy(update={"content": mask(msg.content)})
        if isinstance(msg.content, str)
        else msg
        for msg in input_data.get("history") or []
    ]
    return {
        "message": mask(input_data.get("message") or ""),
        "history": history,
        "incident_id": _mask_optional(input_data.get("incident_id")),
        "session_id": _mask_optional(input_data.get("session_id")),
        # serviço que a sessão já conhece (cenário escolhido ou turno anterior); vem do sistema
        "session_service": input_data.get("session_service"),
    }


def _resp_empty(state_data: dict) -> TurnResponse:
    mod = ModerationResult(status="skipped", reason="mensagem vazia")
    return TurnResponse(route="fixed", moderation=mod, fixed=_fixed(2, "empty"))


def _resp_flagged(state_data: dict) -> TurnResponse:
    return TurnResponse(
        route="fixed", moderation=state_data["moderation"], fixed=_fixed(1, "flagged")
    )


def _resp_fixed_nlu(state_data: dict) -> TurnResponse:
    nlu = state_data["nlu"]
    return TurnResponse(
        route="fixed", moderation=state_data["moderation"], nlu=nlu, fixed=_fixed(2, nlu.intent)
    )


def _resp_investigation(state_data: dict) -> TurnResponse:
    result = state_data["result"]
    base = {"moderation": state_data["moderation"], "nlu": state_data["nlu"]}
    if isinstance(result, InvestigationResult):  # com agente: traz a trajetória
        base["trajectory"] = result.trajectory
        result = result.error if result.error is not None else result.analysis
    if isinstance(result, str):
        return TurnResponse(route="error", error=result, **base)
    return TurnResponse(route="investigation", analysis=result, **base)


def _preprocess_state(state_data: dict) -> dict:
    """Aplica preprocessar ao estado e devolve as variáveis do prompt de investigação."""
    nlu = state_data.get("nlu")
    error = preprocess(state_data["message"], nlu.service if nlu else None)
    printout = error.printout
    return {
        "clean_text": error.clean_text,
        "exception_value": printout.exception_value or "não identificada",
        "first_frame": printout.first_frame or "não identificado",
        "service": printout.service or "não identificado",
        "history": state_data.get("history", []),
    }


def build_investigation_json(llm) -> Runnable:
    """Estado -> dict JSON da análise, sem validação; usado no stream (JSON parcial)."""
    parser = JsonOutputParser(pydantic_object=IncidentAnalysis)
    return (
        RunnableLambda(_preprocess_state)
        | investigation_prompt.partial(format_instructions=parser.get_format_instructions())
        | llm
        | parser
    )


def _json_correction(llm) -> Runnable:
    """Mesmo pedido com a ordem explícita de responder só o JSON (resposta em prosa)."""
    parser = JsonOutputParser(pydantic_object=IncidentAnalysis)
    return (
        RunnableLambda(_preprocess_state)
        | investigation_json_prompt.partial(format_instructions=parser.get_format_instructions())
        | llm
        | parser
        | RunnableLambda(IncidentAnalysis.model_validate)
    )


def build_investigation(llm) -> Runnable:
    """Estado -> IncidentAnalysis (até duas novas tentativas e, se o modelo insistir em prosa,
    um pedido explícito de JSON); falha final vira str com o erro."""
    core = (
        build_investigation_json(llm) | RunnableLambda(IncidentAnalysis.model_validate)
    ).with_retry(stop_after_attempt=3, wait_exponential_jitter=False)
    core = core.with_fallbacks([_json_correction(llm)])
    failure = RunnableLambda(
        lambda state_data: (
            f"JSON inválido da investigação: {state_data['exception_value']}"
            f" | mensagem: {state_data['message']}"
        )
    )
    return core.with_fallbacks([failure], exception_key="exception_value")


def _already_answered(state_data: dict) -> bool:
    """True quando algum passo anterior já deixou a resposta pronta em estado["resposta"]."""
    return state_data.get("response") is not None


def _if_pending(runnable: Runnable) -> Runnable:
    """Roda o passo só se ainda não há resposta; com resposta pronta, o estado passa direto."""
    return RunnableBranch((_already_answered, RunnablePassthrough()), runnable)


def _mark(decider: Callable[[dict], TurnResponse | None]) -> Runnable:
    """Acrescenta a chave "resposta" (TurnResponse ou None) sem perder as outras."""
    return RunnablePassthrough.assign(response=RunnableLambda(decider))


def _decide_empty(state_data: dict) -> TurnResponse | None:
    return None if state_data["message"].strip() else _resp_empty(state_data)


def _decide_moderation(state_data: dict) -> TurnResponse | None:
    return _resp_flagged(state_data) if state_data["moderation"].status == "flagged" else None


def _resp_request(state_data: dict, category: str) -> TurnResponse:
    return TurnResponse(
        route="fixed",
        moderation=state_data["moderation"],
        nlu=state_data["nlu"],
        fixed=_fixed(2, category),
    )


def _missing_data(state_data: dict) -> str | None:
    """Categoria da resposta fixa que pede o dado sem o qual não se registra a causa."""
    if not state_data.get("incident_id"):
        return "ask_incident"
    if not state_data["nlu"].service:
        return "ask_service"
    return None if state_data.get("session_id") else "ask_session"


def _decide_router(
    memory: LongTermMemory | None, with_postmortem: bool = False
) -> Callable[[dict], TurnResponse | None]:
    """Com memória, confirm_cause (se houver serviço e incidente) e confirm_fact seguem
    para o passo 6; com a função de post-mortem, generate_report também."""
    fixed_items = FIXED_INTENTS - {"confirm_cause", "confirm_fact"} if memory else FIXED_INTENTS
    if with_postmortem:
        fixed_items = fixed_items - {"generate_report"}

    def decider(state_data: dict) -> TurnResponse | None:
        intent = state_data["nlu"].intent
        if intent in fixed_items:
            return _resp_fixed_nlu(state_data)
        still_missing = _missing_data(state_data) if memory and intent == "confirm_cause" else None
        return _resp_request(state_data, still_missing) if still_missing else None

    return decider


def _state_context(state_data: dict) -> TurnContext:
    """Contexto que trava as ferramentas de memória; vem do estado, nunca do modelo."""
    nlu = state_data["nlu"]
    return TurnContext(
        intent=nlu.intent,
        service=nlu.service,
        incident_id=state_data.get("incident_id"),
        session_id=state_data.get("session_id"),
    )


def _words(text: str | None) -> set[str]:
    return {word for word in re.findall(r"\w+", (text or "").lower()) if len(word) >= 4}


def _citation(finding: FoundEpisode) -> str:
    episode = finding.episode
    return (
        f"query_memory: incidente {episode.incident_id} em {episode.created_at:%Y-%m-%d}: "
        f"{episode.cause} (histórico, não é observação atual)"
    )


def cite_episodes(analysis: IncidentAnalysis, findings: list[FoundEpisode]) -> IncidentAnalysis:
    """Cita o incidente parecido: cada episódio que `query_memory` devolveu acima do
    limiar entra na evidência da hipótese com mais palavras em comum com a causa do episódio
    (nenhuma em comum: não entra). Determinístico; não depende de o modelo citar o id e a data."""
    hypotheses = [hypothesis.model_copy() for hypothesis in analysis.hypotheses]
    for finding in findings:
        cause = _words(finding.episode.cause)
        common = [len(cause & _words(f"{h.cause} {h.evidence}")) for h in hypotheses]
        if not common or max(common) == 0:
            continue
        target = hypotheses[common.index(max(common))]
        if finding.episode.incident_id in (target.evidence or ""):
            continue
        target.evidence = "; ".join(filter(None, [target.evidence, _citation(finding)]))
    return analysis.model_copy(update={"hypotheses": hypotheses})


def _fact_citation(fact: SemanticFact) -> str:
    text = fact.fact if len(fact.fact) <= 160 else fact.fact[:157] + "..."
    return (
        f"query_wiki: {fact.subject}: {text} "
        f"(fonte {label(SOURCE_LABEL, fact.source)}, verificado em {fact.verified_at:%Y-%m-%d})"
    )


def cite_facts(analysis: IncidentAnalysis, facts: list[SemanticFact]) -> IncidentAnalysis:
    """Fonte e data de cada fato que `query_wiki` usou entram na evidência da hipótese com
    mais palavras em comum com o fato (nenhuma em comum: não entra). Determinístico, como a
    citação dos episódios; o mesmo fato não se repete."""
    hypotheses = [hypothesis.model_copy() for hypothesis in analysis.hypotheses]
    for fact in facts:
        words = _words(f"{fact.subject} {fact.fact}")
        common = [len(words & _words(f"{h.cause} {h.evidence}")) for h in hypotheses]
        if not common or max(common) == 0:
            continue
        target = hypotheses[common.index(max(common))]
        citation = _fact_citation(fact)
        if citation in (target.evidence or ""):
            continue
        target.evidence = "; ".join(filter(None, [target.evidence, citation]))
    return analysis.model_copy(update={"hypotheses": hypotheses})


def _with_cited_facts(result: object, context: TurnContext) -> object:
    if not context.queried_facts:
        return result
    return _in_analysis(result, lambda a: cite_facts(a, context.queried_facts))


def _in_analysis(result: object, transform: Callable[[IncidentAnalysis], IncidentAnalysis]):
    """Aplica `transforma` à análise do resultado (direta ou dentro de InvestigationResult)."""
    if isinstance(result, IncidentAnalysis):
        return transform(result)
    if isinstance(result, InvestigationResult) and result.analysis is not None:
        return result.model_copy(update={"analysis": transform(result.analysis)})
    return result


def _with_cited_episodes(result: object, context: TurnContext) -> object:
    if not context.queried_episodes:
        return result
    return _in_analysis(result, lambda a: cite_episodes(a, context.queried_episodes))


def _with_suggested_actions(result: object, context: TurnContext) -> object:
    """As ações que `suggest_action` guardou no contexto entram na análise por código."""
    if not context.suggested_actions:
        return result
    actions = list(context.suggested_actions)
    return _in_analysis(result, lambda a: a.model_copy(update={"suggested_actions": actions}))


def _investigate_with_context(investigation: Runnable) -> Callable[[dict, dict], object]:
    def investigate(state_data: dict, config: dict) -> object:
        context = _state_context(state_data)
        configured = patch_config(config, configurable={CONTEXT_KEY: context})
        result = _with_cited_episodes(investigation.invoke(state_data, configured), context)
        result = _with_cited_facts(result, context)
        return _without_repeated_query(_with_suggested_actions(result, context))

    return investigate


def _without_repeated_query(result: object) -> object:
    """Trava de qualidade: tira ação que só manda olhar dados e passo que repete uma consulta
    que as ferramentas do turno já fizeram (o agente usa o dado, não devolve a tarefa)."""
    trajectory = getattr(result, "trajectory", None) or []
    tools = {step.tool_name for step in trajectory}
    return _in_analysis(result, lambda analysis: sanitize_analysis(analysis, tools))


def _sanitized_nlu(state_data: dict) -> dict:
    """Trava de qualidade: dado faltante que é a causa, a própria pergunta ou algo que as
    ferramentas alcançam não é pedido ao engenheiro; sem serviço na mensagem, vale o da sessão
    (e o "qual serviço?" não é pedido)."""
    nlu = sanitize_nlu(
        state_data.get("nlu"), state_data.get("message", ""), state_data.get("session_service")
    )
    return {**state_data, "nlu": nlu}


def _resp_turn_log_error(
    state_data: dict, reason: str, context: TurnContext, what: str = "a causa"
) -> TurnResponse:
    error = f"Não consegui registrar {what}, nada foi registrado: {mask(reason)}"
    return TurnResponse(
        route="error",
        moderation=state_data["moderation"],
        nlu=state_data["nlu"],
        error=error,
        trajectory=context.trajectory,
    )


def _resp_turn_log(state_data: dict, context: TurnContext) -> TurnResponse:
    turn_log = context.turn_log
    episode, previous = turn_log.episode, turn_log.archived
    data = {"service": episode.service, "cause": episode.cause}
    text = (
        replaced_cause_text.format(previous=previous.cause, **data)
        if previous
        else recorded_cause_text.format(**data)
    )
    fixed = FixedResponse(text=text, layer=2, category="confirm_cause")
    return TurnResponse(
        route="memory",
        moderation=state_data["moderation"],
        nlu=state_data["nlu"],
        fixed=fixed,
        episode=episode,
        previous_episode=previous,
        resolution=turn_log.decision,
        trajectory=context.trajectory,
    )


def _deliver_to_turn_log(turn_log: Runnable) -> Callable[[dict, dict], TurnResponse]:
    """Passo 6 da confirmação: o Registrador decide chamar `record_episode` (a trava
    da ferramenta confere o contexto) e a resposta lê o resultado do contexto do turno."""

    def deliver(state_data: dict, config: dict) -> TurnResponse:
        context = _state_context(state_data)
        configured = patch_config(config, configurable={CONTEXT_KEY: context})
        try:
            turn_log.invoke(state_data, configured)
        except (
            Exception
        ) as exception_value:  # erro legível, nada registrado (padrão with_fallbacks)
            return _resp_turn_log_error(state_data, str(exception_value), context)
        if context.turn_log is None:
            reason = context.record_error or "o agente não gravou o episódio (record_episode)"
            return _resp_turn_log_error(state_data, reason, context)
        return _resp_turn_log(state_data, context)

    return deliver


def _resp_fact(state_data: dict, context: TurnContext) -> TurnResponse:
    fact = context.recorded_fact
    text = recorded_fact_text.format(
        subject=fact.subject, fact=fact.fact, validity=f"{fact.valid_until:%Y-%m-%d}"
    )
    return TurnResponse(
        route="memory",
        moderation=state_data["moderation"],
        nlu=state_data["nlu"],
        fixed=FixedResponse(text=text, layer=2, category="confirm_fact"),
        fact=fact,
        trajectory=context.trajectory,
    )


def _deliver_fact_to_turn_log(turn_log: Runnable) -> Callable[[dict, dict], TurnResponse]:
    """Confirmação de fato: o Registrador chama `record_fact` (trava no contexto do turno)."""

    def deliver(state_data: dict, config: dict) -> TurnResponse:
        context = _state_context(state_data)
        configured = patch_config(config, configurable={CONTEXT_KEY: context})
        try:
            turn_log.invoke(state_data, configured)
        except Exception as exception_value:  # erro legível, nada registrado
            return _resp_turn_log_error(state_data, str(exception_value), context, "o fato")
        if context.recorded_fact is None:
            reason = "o agente não gravou o fato (record_fact)"
            return _resp_turn_log_error(state_data, reason, context, "o fato")
        return _resp_fact(state_data, context)

    return deliver


def _default_recorder(llm, memory: LongTermMemory) -> Runnable:
    tools = build_memory_tools(memory, build_memory_resolution(llm))
    return build_recorder(llm, tools)


def _default_fact_recorder(llm, memory: LongTermMemory) -> Runnable:
    return build_recorder(llm, build_fact_tools(memory), system_prompt=SYSTEM_RECORD_FACT)


def _investigate_and_respond(investigation: Runnable) -> Runnable:
    return RunnablePassthrough.assign(
        result=RunnableLambda(_investigate_with_context(investigation))
    ) | _mark(_resp_investigation)


def _step6_with_memory(
    llm,
    memory: LongTermMemory,
    investigation: Runnable,
    turn_log: Runnable | None,
    fact_record: Runnable | None = None,
    auditor: Runnable | None = None,
    generate_postmortem: Callable[[dict], TurnResponse] | None = None,
) -> Runnable:
    """Confirmações vão aos Registradores; o resto, à investigação com o contexto do turno."""
    turn_log = turn_log or _default_recorder(llm, memory)
    fact_record = fact_record or _default_fact_recorder(llm, memory)
    return RunnableBranch(
        (
            lambda state_data: state_data["nlu"].intent == "confirm_cause",
            _mark(_deliver_to_turn_log(turn_log)),
        ),
        (
            lambda state_data: state_data["nlu"].intent == "confirm_fact",
            _mark(_deliver_fact_to_turn_log(fact_record)),
        ),
        _investigate_and_respond(investigation),
    )


def _audit_response(auditor: Runnable) -> Callable[[dict, dict], dict]:
    """Audita a resposta de investigação pronta; reprovada sai com aviso, sem nova tentativa."""

    def run_audit(state_data: dict, config: dict) -> dict:
        response = state_data["response"]
        if response.route != "investigation" or response.analysis is None:
            return state_data
        input_data = {
            "analysis": response.analysis,
            "trajectory": response.trajectory,
            "message": state_data["message"],
        }
        audit = auditor.invoke(input_data, patch_config(config, run_name="audit"))
        update_data = {"audit": audit}
        if not audit.approved:
            update_data["warning"] = "Resposta reprovada pelo auditor: " + "; ".join(audit.reasons)
        return {**state_data, "response": response.model_copy(update=update_data)}

    return run_audit


def build_stages(
    llm,
    moderate: Callable[[str], ModerationResult],
    nlu: Runnable | None = None,
    investigation: Runnable | None = None,
    memory: LongTermMemory | None = None,
    turn_log: Runnable | None = None,
    fact_record: Runnable | None = None,
    auditor: Runnable | None = None,
    generate_postmortem: Callable[[dict], TurnResponse] | None = None,
) -> dict[str, Runnable]:
    """Etapas do pipeline na ordem em que a mensagem passa (cada uma é um Runnable)."""
    nlu = nlu or build_nlu(llm)
    investigation = investigation or build_investigation(llm)
    if memory is None:
        step6 = _investigate_and_respond(investigation)
    else:
        step6 = _step6_with_memory(llm, memory, investigation, turn_log, fact_record)
    if generate_postmortem is not None:
        step6 = RunnableBranch(
            (
                lambda state_data: state_data["nlu"].intent == "generate_report",
                _mark(generate_postmortem),
            ),
            step6,
        )
    stages = {
        # entra {mensagem, historico} -> sai {mensagem, historico} com segredos mascarados
        "step1_mask": RunnableLambda(_mask_input),
        # entra estado mascarado -> sai estado + resposta (fixa "empty" ou None)
        "step2_empty": _if_pending(_mark(_decide_empty)),  # 1ª checagem: sempre roda
        # entra estado sem resposta -> sai estado + moderacao + resposta (fixa se sinalizada)
        "step3_moderation": _if_pending(
            RunnablePassthrough.assign(
                moderation=lambda state_data: moderate(state_data["message"])
            )
            | _mark(_decide_moderation)
        ),
        # entra estado sem resposta -> sai estado + nlu (NluAnalysis)
        "step4_nlu": _if_pending(
            RunnablePassthrough.assign(nlu=nlu) | RunnableLambda(_sanitized_nlu)
        ),
        # entra estado + nlu -> sai estado + resposta (fixa se a intenção for de resposta fixa)
        "step5_router": _if_pending(_mark(_decide_router(memory, generate_postmortem is not None))),
        # entra estado sem resposta -> sai estado + resposta (investigação ou erro)
        "step6_investigation": _if_pending(step6),
        # entra estado com resposta -> sai só o TurnResponse
        "step7_response": RunnableLambda(lambda state_data: state_data["response"]),
    }
    if auditor is not None:
        # entra estado com resposta -> sai estado; investigação ganha auditoria (e aviso)
        stages = {
            **{n: e for n, e in stages.items() if n != "step7_response"},
            "step6b_audit": RunnableLambda(_audit_response(auditor)),
            "step7_response": stages["step7_response"],
        }
    for name, stage in stages.items():
        stage.name = name  # nome legível no grafo (get_graph) e no trace
    return stages


def build_pipeline(
    llm,
    moderate: Callable[[str], ModerationResult],
    nlu: Runnable | None = None,
    investigation: Runnable | None = None,
    memory: LongTermMemory | None = None,
    turn_log: Runnable | None = None,
    fact_record: Runnable | None = None,
    auditor: Runnable | None = None,
    generate_postmortem: Callable[[dict], TurnResponse] | None = None,
) -> Runnable:
    """Entrada {"mensagem", "historico", "incident_id", "session_id"} -> TurnResponse.

    nlu, investigacao, registro e fact_record (Registradores) são injetáveis; sem memória o
    comportamento não muda. O auditor (opcional) roda depois da investigação. Com
    `generate_postmortem`, a intenção generate_report é entregue a ela (recebe o estado, com
    incident_id e session_id) em vez de receber o texto fixo.
    """
    stages = build_stages(
        llm,
        moderate,
        nlu,
        investigation,
        memory,
        turn_log,
        fact_record,
        auditor,
        generate_postmortem,
    )
    return reduce(or_, stages.values())
