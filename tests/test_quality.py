"""Travas determinísticas de qualidade da resposta: dado faltante indevido e ação que só repete
uma consulta que as ferramentas já fizeram."""

from agent.quality import (
    query_action,
    repeats_query,
    sanitize_analysis,
    sanitize_nlu,
    valid_missing_data,
)
from agent.schemas import Hypothesis, IncidentAnalysis, NluAnalysis, SuggestedAction

QUESTION = "O pagamentos-api está com erros desde as 14h. Qual a causa provável?"
TOOLS = {"search_logs", "search_metrics", "list_deploys", "query_wiki", "suggest_action"}


def test_missing_data_that_is_the_cause_itself_is_discarded():
    assert not valid_missing_data("causa provável dos erros", QUESTION)
    assert not valid_missing_data("o motivo dos erros 500", QUESTION)
    assert not valid_missing_data("raiz do problema", QUESTION)


def test_missing_data_reachable_by_tools_is_discarded():
    assert not valid_missing_data("logs do pagamentos-api no período", QUESTION)
    assert not valid_missing_data("métricas de requisições", QUESTION)
    assert not valid_missing_data("deploys recentes", QUESTION)
    assert not valid_missing_data("análise do volume de requisições", QUESTION)
    assert not valid_missing_data("qual o estado atual do banco de dados", "e o banco?")


def test_missing_data_repeating_the_question_is_discarded():
    question = "Qual a categoria mais comum dos incidentes do pedidos-api?"
    assert not valid_missing_data("categoria mais comum dos incidentes", question)


def test_missing_data_only_engineer_knows_stays():
    assert valid_missing_data("nome do serviço afetado", "está tudo dando erro")
    assert valid_missing_data("horário em que o erro começou", "o checkout quebrou")
    assert valid_missing_data("limite contratado com o provedor de SMS", QUESTION)


def test_sanitize_nlu_removes_only_improper_data():
    nlu = NluAnalysis(
        intent="investigate_error",
        service="pagamentos-api",
        missing_data="causa provável dos erros",
    )
    cleaned = sanitize_nlu(nlu, QUESTION)
    assert cleaned.missing_data is None and cleaned.service == "pagamentos-api"
    # "qual serviço" sai: o Investigador descobre o serviço pela visão geral
    no_service = NluAnalysis(intent="investigate_error", missing_data="nome do serviço afetado")
    assert sanitize_nlu(no_service, "deu erro").missing_data is None
    good = NluAnalysis(intent="investigate_error", missing_data="horário em que o erro começou")
    assert sanitize_nlu(good, "deu erro").missing_data == "horário em que o erro começou"
    assert sanitize_nlu(None, QUESTION) is None


def test_query_action_recognizes_verify_and_query():
    assert query_action("Verifique os logs para identificar o volume de requisições")
    assert query_action("Consulte o limite documentado do plano contratado com o PagaFácil")
    assert query_action("Checar as métricas de CPU")
    assert query_action("Analisar os deploys recentes")
    assert not query_action("Respeitar o Retry-After de 30 s com backoff exponencial")
    assert not query_action("Limitar as chamadas ao PagaFácil a menos de 100 por minuto")
    assert not query_action("Reverter o deploy v3.2.1")


def test_repeats_query_only_when_tool_already_ran():
    assert repeats_query("Verifique os logs do pagamentos-api", TOOLS)
    assert repeats_query("Consulte o limite documentado do PagaFácil", TOOLS)
    assert not repeats_query("Conferir o diff da v3.2.1", TOOLS)  # compare_versions não rodou
    assert repeats_query("Conferir o diff da v3.2.1", TOOLS | {"compare_versions"})
    assert not repeats_query("Enfileirar os pagamentos no modo degradado", TOOLS)


def _analysis(steps, actions):
    return IncidentAnalysis(
        severity="alta",
        category="dependencia_externa",
        summary="429 do PagaFácil.",
        hypotheses=[
            Hypothesis(
                cause="limite de 100/min excedido",
                confidence=0.9,
                evidence="429 (x150), Retry-After: 30",
            ),
            Hypothesis(cause="falha no provedor", confidence=0.1, evidence="sem 503"),
        ],
        next_steps=steps,
        suggested_actions=actions,
    )


def test_sanitize_analysis_drops_steps_and_actions_repeating_query():
    actions = [
        SuggestedAction(
            action="Verifique os logs para identificar o volume", reason="m", risk="low"
        ),
        SuggestedAction(action="Respeitar o Retry-After de 30 s", reason="m", risk="low"),
    ]
    analysis = _analysis(
        [
            "Verifique os logs para identificar o volume de requisições.",
            "Ativar o modo degradado para enfileirar pagamentos.",
        ],
        actions,
    )
    sanitized = sanitize_analysis(analysis, TOOLS)
    assert sanitized.next_steps == ["Ativar o modo degradado para enfileirar pagamentos."]
    assert [a.action for a in sanitized.suggested_actions] == ["Respeitar o Retry-After de 30 s"]


def test_sanitize_analysis_without_useful_step_uses_suggested_actions():
    actions = [SuggestedAction(action="Respeitar o Retry-After de 30 s", reason="m", risk="low")]
    analysis = _analysis(["Verifique os logs.", "Consulte a wiki do PagaFácil."], actions)
    sanitized = sanitize_analysis(analysis, TOOLS)
    assert sanitized.next_steps == [
        "Avaliar e aprovar a ação sugerida: Respeitar o Retry-After de 30 s"
    ]


def test_sanitize_analysis_without_anything_useful_starts_from_main_cause():
    analysis = _analysis(["Verifique os logs."], [])
    steps = sanitize_analysis(analysis, TOOLS).next_steps
    assert steps == ["Corrigir a causa principal: limite de 100/min excedido"]


def test_generic_monitor_or_investigate_steps_of_what_was_already_read():
    steps = [
        "monitorar a carga de requisições e a taxa de erros para identificar padrões",
        "investigar a infraestrutura e dependências externas para possíveis falhas",
    ]
    assert all(repeats_query(p, TOOLS) for p in steps)
    assert not repeats_query("monitorar a conclusão do REINDEX da tabela estoque", TOOLS)


# --- qualidade das ações: desfazer a causa primeiro, sem condicional, com dado da evidência ---

from agent.quality import conditional_action, evidence_data, sort_and_filter_actions  # noqa: E402

POOL_EVIDENCE = (
    "compare_versions: config/db.yaml troca pool_max de 20 para 10 na v3.2.0; "
    "search_logs: 'timeout aguardando conexão livre do pool' (x284)"
)
POOL_CAUSE = "a v3.2.0 reduziu o pool_max de 20 para 10 e esgotou as conexões"


def _a(action, reason, risk="medium"):
    return SuggestedAction(action=action, reason=reason, risk=risk)


def test_evidence_data_picks_values_versions_and_keys():
    data = evidence_data(POOL_EVIDENCE)
    assert {"20", "10", "284", "v3.2.0", "pool_max"} <= data


def test_conditional_action():
    assert conditional_action(_a("Escalar horizontalmente", "se o pico de tráfego for legítimo"))
    assert conditional_action(_a("Aumentar réplicas, se necessário", "m"))
    assert conditional_action(_a("Caso persista, abrir chamado", "m"))
    assert not conditional_action(_a("Restaurar pool_max para 20", "o diff mudou de 20 para 10"))


def test_pool_actions_restore_previous_value_first_and_drop_weak_ones():
    actions = [
        _a("Aumentar o pool para 15", "sem exceder o limite anterior", "low"),
        _a("Reduzir o tempo máximo das consultas para 2000ms", "consultas lentas", "low"),
        _a("Escalar horizontalmente", "se o pico de tráfego for legítimo", "high"),
        _a("Fazer rollback da v3.2.0", "o diff da v3.2.0 cortou pool_max de 20 para 10", "medium"),
    ]
    finals = sort_and_filter_actions(actions, POOL_CAUSE, POOL_EVIDENCE)
    assert [a.action for a in finals] == ["Fazer rollback da v3.2.0"]


def test_without_undo_action_code_includes_restoring_previous_value():
    actions = [_a("Aumentar o pool para 15", "o pool_max caiu para 10", "low")]
    finals = sort_and_filter_actions(actions, POOL_CAUSE, POOL_EVIDENCE)
    assert finals[0].action == "Restaurar pool_max para 20 (valor anterior à v3.2.0)"
    assert "20 para 10" in finals[0].reason and finals[0].risk == "low"
    assert finals[0].status == "sugerida (não executada)"


def test_external_cause_sorts_by_risk_and_does_not_invent_rollback():
    evidence = "search_logs: 150 respostas 429 (X-RateLimit-Limit: 100/min, Retry-After: 30)"
    cause = "limite de 100/min do PagaFácil excedido"
    actions = [
        _a("Pedir ao provedor aumento de cota", "150 respostas 429 acima de 100/min", "high"),
        _a("Respeitar o Retry-After com backoff", "Retry-After: 30 nos logs", "low"),
        _a("Colocar as chamadas em fila", "volume acima de 100/min", "medium"),
    ]
    finals = sort_and_filter_actions(actions, cause, evidence)
    assert [a.risk for a in finals] == ["low", "medium", "high"]
    assert not any(
        "rollback" in a.action.lower() or "restaurar" in a.action.lower() for a in finals
    )


def test_high_risk_without_evidence_data_is_dropped():
    actions = [_a("Migrar o banco para outro cluster", "melhora a performance", "high")]
    assert sort_and_filter_actions(actions, "REINDEX em andamento", "REINDEX TABLE estoque") == []


def test_without_data_in_evidence_only_drops_conditionals():
    actions = [_a("Reiniciar o worker", "libera memória", "low"), _a("Escalar", "se necessário")]
    finals = sort_and_filter_actions(actions, "failure", "")
    assert [a.action for a in finals] == ["Reiniciar o worker"]


def test_near_identical_actions_keep_only_the_most_specific():
    actions = [
        _a("Fazer rollback para a versão anterior", "a v2.14.0 trouxe o erro", "low"),
        _a("Fazer rollback para a versão v2.13.0", "a v2.14.0 trouxe o erro", "low"),
        _a("Reagendar o REINDEX para a janela de manutenção", "REINDEX bloqueia", "low"),
        _a("Reagendar o REINDEX para a janela de manutenção, entre 02h e 04h", "REINDEX", "medium"),
    ]
    evidence = "list_deploys: v2.14.0; REINDEX TABLE estoque"
    finals = sort_and_filter_actions(actions, "a v2.14.0 quebrou o cupom", evidence)
    texts = [a.action for a in finals]
    assert "Fazer rollback para a versão v2.13.0" in texts
    assert "Fazer rollback para a versão anterior" not in texts
    assert sum("Reagendar o REINDEX" in t for t in texts) == 1


def test_without_any_action_with_data_lowest_risk_stays_without_conditional():
    actions = [
        _a("Renovar o certificado do provedor de JWKS", "o certificado expirou", "low"),
        _a("Trocar de provedor", "outro provedor é mais estável", "high"),
        _a("Escalar, se necessário", "m", "low"),
    ]
    finals = sort_and_filter_actions(
        actions, "certificado expirou", "x509: certificate has expired (x55)"
    )
    assert [a.action for a in finals] == ["Renovar o certificado do provedor de JWKS"]


# --- dado que falta da hipótese: nunca pedir ao engenheiro o que as ferramentas alcançam ---


def test_data_asking_for_logs_metrics_or_resource_usage_is_discarded():
    for datum in (
        "logs ou métricas que confirmem o uso do disco",
        "uso de disco do servidor",
        "confirmar o consumo de memória do container",
        "verificar a CPU no horário",
    ):
        assert not valid_missing_data(datum, "o disco encheu"), datum


def test_sanitize_analysis_turns_improper_hypothesis_data_into_gap():
    from agent.quality import GAP_PREFIX

    analysis = IncidentAnalysis(
        severity="alta",
        category="disco_cheio",
        summary="r",
        hypotheses=[
            Hypothesis(
                cause="disco cheio",
                confidence=0.4,
                insufficient_evidence=True,
                missing_item="logs ou métricas que confirmem o uso do disco",
            ),
            Hypothesis(
                cause="limite do provedor",
                confidence=0.2,
                insufficient_evidence=True,
                missing_item="limite contratado com o provedor de SMS",
            ),
        ],
        next_steps=["Liberar espaço em /tmp"],
    )
    sanitized = sanitize_analysis(analysis, {"search_logs", "search_metrics"})
    assert sanitized.hypotheses[0].missing_item.startswith(GAP_PREFIX)
    assert "uso do disco" in sanitized.hypotheses[0].missing_item
    assert sanitized.hypotheses[1].missing_item == "limite contratado com o provedor de SMS"


def test_action_inventing_other_value_for_diff_key_is_dropped():
    actions = [
        _a("Restaurar o pool_max para 20", "o diff cortou de 20 para 10", "low"),
        _a("Aumentar o pool de conexões para 15", "o pool_max caiu para 10", "medium"),
    ]
    finals = sort_and_filter_actions(actions, POOL_CAUSE, POOL_EVIDENCE)
    assert [a.action for a in finals] == ["Restaurar o pool_max para 20"]


def test_actions_with_same_verb_and_half_the_terms_are_repeated():
    actions = [
        _a("Renovar o certificado e recarregar o serviço", "certificado expirou (x55)", "medium"),
        _a("Renovar o certificado SSL do provedor de JWKS", "certificado expirou (x55)", "medium"),
    ]
    finals = sort_and_filter_actions(actions, "certificado expirou", "x509 expirado (x55)")
    assert len(finals) == 1
