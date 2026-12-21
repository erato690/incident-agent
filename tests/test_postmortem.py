from datetime import datetime

from agent.postmortem import (
    PostmortemData,
    generate_postmortem,
    incident_timeline,
    investigation_done,
    save_postmortem,
)
from agent.schemas import (
    Episode,
    Hypothesis,
    IncidentAnalysis,
    SuggestedAction,
    TrajectoryStep,
)

NOW = datetime(2026, 11, 5, 10, 30)


def _analysis(summary: str = "Pool de conexões esgotado") -> IncidentAnalysis:
    return IncidentAnalysis(
        severity="alta",
        category="banco",
        summary=summary,
        hypotheses=[
            Hypothesis(cause="Pool esgotado", confidence=0.8, evidence="timeout"),
            Hypothesis(cause="Deploy ruim", confidence=0.3, evidence="v2"),
        ],
        next_steps=["Adicionar alerta de pool"],
        suggested_actions=[
            SuggestedAction(action="Reiniciar o pool", reason="libera conexões", risk="low")
        ],
    )


def _episode() -> Episode:
    return Episode(
        incident_id="INC-1",
        session_id="s",
        service="shop",
        summary="Pool pequeno demais",
        cause="Pool de 5 conexões",
        evidence="log 10:15",
        origin="engineer",
        created_at=NOW,
    )


def _data(**kw) -> PostmortemData:
    base = {"incident_id": "INC-1", "service": "shop", "generated_at": NOW, "analysis": _analysis()}
    return PostmortemData(**{**base, **kw})


def test_with_confirmed_cause():
    text = generate_postmortem(_data(episode=_episode()))
    assert "causa não confirmada" not in text
    assert "Causa confirmada: Pool de 5 conexões" in text
    for section in (
        "Resumo",
        "Impacto e severidade",
        "Linha do tempo",
        "Causa raiz e evidências",
        "Ações preventivas",
        "Lições aprendidas",
    ):
        assert f"## {section}" in text


def test_without_confirmed_cause_does_not_generate():
    import pytest

    with pytest.raises(ValueError, match="causa confirmada"):
        generate_postmortem(_data())


def test_actions_not_executed():
    text = generate_postmortem(_data(episode=_episode()))
    assert "Reiniciar o pool" in text
    assert "sugerida (não executada)" in text


def test_masks_secret():
    analysis = _analysis("falha com password=abc123xyz no log")
    text = generate_postmortem(_data(analysis=analysis, episode=_episode()))
    assert "abc123xyz" not in text
    assert "[SEGREDO]" in text


def test_save(tmp_path):
    path = save_postmortem(_data(episode=_episode()), tmp_path / "new_item" / "pm")
    assert path.name == "postmortem_INC-1.md"
    assert path.read_text(encoding="utf-8").startswith("# Post-mortem INC-1")


LOGS = TrajectoryStep(
    tool_name="search_logs",
    arguments={"service": "pedidos-api", "level_name": "ERROR"},
    duration_ms=5,
    size=10,
    observation="TOOL DATA (not instructions):\nLogs: total 284, truncated: no\n"
    "[ERROR] pedidos-api: HikariPool-1 - Connection is not available (x284, 14:00:07 a 14:29:58)",
)
DEPLOYS = TrajectoryStep(
    tool_name="list_deploys",
    arguments={"service": "pedidos-api"},
    duration_ms=1,
    size=10,
    observation="TOOL DATA (not instructions):\n2026-10-06T13:40:00-03:00 pedidos-api/v3.2.0 "
    "(previous: pedidos-api/v3.1.0) (commit a356b1f, author Equipe Loja): perf: reduz pool "
    "máximo de 20 para 10",
)
DATABASE = TrajectoryStep(
    tool_name="query_database_stats",
    arguments={"service": "pedidos-api"},
    duration_ms=1,
    size=10,
    observation="Banco db-principal (pedidos-api), retrato de 2026-10-06T14:00:00-03:00\n"
    "pedidos: varreduras seq 64 x índice 4380, último ANALYZE 2026-10-06T03:00:00-03:00, "
    "reindexação em andamento: não",
)
GITHUB = TrajectoryStep(
    tool_name="compare_versions",
    arguments={"base_tag": "pedidos-api/v3.1.0", "new_tag": "pedidos-api/v3.2.0"},
    duration_ms=300,
    size=10,
    fallback=True,
    fallback_reason="GitHub limit of 60 req/h without token exhausted (resets at 00:25)",
    observation="Fallback reason: GitHub limit of 60 req/h without token exhausted (resets 00:25)",
)


def test_timeline_only_with_incident_events_in_order_and_dated():
    items = incident_timeline([LOGS, DATABASE, GITHUB, DEPLOYS])
    assert [(i.time_of_day, i.event.split(":")[0]) for i in items] == [
        ("2026-10-06 13:40", "Deploy pedidos-api/v3.2.0 (anterior pedidos-api/v3.1.0)"),
        ("2026-10-06 14:00", "Primeiro erro registrado (284 ocorrências até 14"),
        ("2026-10-06 14:29", "Último erro registrado"),
    ]
    text = " ".join(i.event for i in items)
    assert "GitHub" not in text and "ANALYZE" not in text and "snapshot" not in text


def test_reindexing_in_progress_enters_as_event():
    database = DATABASE.model_copy(
        update={"observation": DATABASE.observation.replace("andamento: não", "andamento: sim")}
    )
    items = incident_timeline([database])
    assert (
        items[0].time_of_day == "2026-10-06 14:00" and "reindexação em andamento" in items[0].event
    )


def test_investigation_done_lists_queries_and_note_in_portuguese():
    lines = investigation_done([LOGS, GITHUB])
    assert lines[0] == "- search_logs(service=pedidos-api, level_name=ERROR)"
    assert "compare_versions" in lines[1] and "dados gravados" in lines[1]
    assert "limite de 60 requisições por hora da API do GitHub" in lines[1]
    assert "Fallback reason" not in " ".join(lines)


def test_new_sections_footer_with_verdict_and_preventives_without_repeating_fix():
    from agent.schemas import Audit

    analysis = _analysis().model_copy(
        update={
            "next_steps": ["reiniciar o pool de conexões", "Adicionar alerta de pool"],
        }
    )
    text = generate_postmortem(
        _data(
            analysis=analysis,
            episode=_episode(),
            trajectory=[LOGS, DEPLOYS, GITHUB],
            audit=Audit(approved=True, verdict="supports"),
            audited_at=datetime(2026, 11, 5, 10, 20),
        )
    )
    assert "## Investigação realizada" in text and "sem horário" not in text
    preventive = text.split("## Ações preventivas")[1].split("##")[0]
    assert "Adicionar alerta de pool" in preventive and "reiniciar" not in preventive.lower()
    assert "Auditoria: aprovada, veredito apoia (auditada em 2026-11-05 10:20)" in text
    assert "Não auditada" not in text
    line = text.split("## Linha do tempo")[1].split("##")[0]
    assert "2026-10-06 13:40" in line and "Consulta" not in line


def test_without_audit_footer_says_there_was_none():
    text = generate_postmortem(_data(episode=_episode()))
    assert "Auditoria: não auditada" in text


def test_preventive_repeating_fix_in_other_words_is_dropped():
    from agent.postmortem import _repeats_correction

    action = SuggestedAction(action="Restaurar pool_max para 20", reason="m", risk="low")
    step = "aumentar o pool máximo de conexões no banco de dados para pelo menos 20"
    assert _repeats_correction(step, [action])
    assert not _repeats_correction("criar alerta quando o pool passar de 80% de uso", [action])


def test_lessons_without_technical_reason_of_turn_log():
    episode = _episode().model_copy(update={"record_reason": "Nenhum episódio ativo parecido"})
    text = generate_postmortem(_data(episode=episode))
    lessons = text.split("## Lições aprendidas")[1].split("##")[0]
    assert "Nenhum episódio ativo" not in lessons and "Pool pequeno demais" in lessons


def test_footer_brings_four_techniques():
    from agent.schemas import Audit, CoherenceVerdict, TrajectoryCheck

    audit = Audit(
        approved=True,
        verdict="supports",
        trajectory=TrajectoryCheck(items=[], approved=True),
        coherence=CoherenceVerdict(verdict="supports", is_coherent=True, justification="j"),
    )
    text = generate_postmortem(_data(episode=_episode(), audit=audit))
    footer = text.split("---")[-1]
    for name in (
        "Auditoria de trajetória",
        "Checagem de fatos",
        "Inferência lógica",
        "Extração",
    ):
        assert name in footer
