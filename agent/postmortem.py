"""Post-mortem em markdown: único atuador do agente, gerado por template em código."""

import re
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel, Field

from agent.labels import RISK_LABEL, VERDICT_LABEL, label
from agent.masking import mask
from agent.quality import _normalize
from agent.schemas import Audit, Episode, IncidentAnalysis, TrajectoryStep

_TIME_OF_DAY = re.compile(r"\b([01]\d|2[0-3]):[0-5]\d\b")
_NO_DATA = "Não informado."


class TimelineItem(BaseModel):
    time_of_day: str | None = None
    event: str
    source: str


class PostmortemData(BaseModel):
    incident_id: str
    service: str
    generated_at: datetime
    analysis: IncidentAnalysis | None = None
    episode: Episode | None = None
    timeline: list[TimelineItem] = Field(default_factory=list)
    trajectory: list[TrajectoryStep] = Field(default_factory=list)
    audit: Audit | None = None
    audited_at: datetime | None = None


_DATE_TIME = re.compile(r"(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2}):\d{2}")
_DEPLOY = re.compile(
    r"(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2}):\d{2}\S* (\S+/v[\d.]+) \(previous: (\S+)\)[^:]*: (.*)"
)
_LOG = re.compile(r"^\[(\w+)\] (.*?) \(x(\d+), (\d{2}:\d{2}):\d{2} a (\d{2}:\d{2}):\d{2}\)")
_SNAPSHOT = re.compile(r"retrato de (\d{4}-\d{2}-\d{2})T(\d{2}:\d{2})")
_REINDEX = re.compile(
    r"^(\w+):.*(reindexação em andamento: sim|operação em andamento: (?!nenhuma)[^,]+)"
)


def _incident_date(trajectory: list[TrajectoryStep]) -> str | None:
    """Data dos eventos (deploys e retratos têm data; os logs só trazem a hora)."""
    for step in trajectory:
        finding = _DATE_TIME.search(step.observation or "")
        if finding:
            return finding.group(1)
    return None


def incident_timeline(trajectory: list[TrajectoryStep]) -> list[TimelineItem]:
    """Só eventos do incidente, em ordem cronológica e com data: deploys, primeiro e último erro
    dos logs e operação em andamento no banco. Consultas, retratos e avisos técnicos ficam de fora
    (a investigação vai para a seção própria)."""
    data = _incident_date(trajectory)
    items: list[TimelineItem] = []
    for step in trajectory:
        observation = step.observation or ""
        if step.tool_name == "list_deploys":
            for day, hour, tag, previous, message in _DEPLOY.findall(observation):
                event = f"Deploy {tag} (anterior {previous}): {message.strip()[:160]}"
                items.append(
                    TimelineItem(time_of_day=f"{day} {hour}", event=event, source="deploys")
                )
        elif step.tool_name == "search_logs":
            for line in observation.splitlines():
                finding = _LOG.match(line.strip())
                if not finding:
                    continue
                _, message, times, start, end = finding.groups()
                prefix = f"{data} " if data else ""
                summary = message.split(" | ")[0][:140]
                items.append(
                    TimelineItem(
                        time_of_day=f"{prefix}{start}",
                        event=f"Primeiro erro registrado ({times} ocorrências até {end}): "
                        f"{summary}",
                        source="logs",
                    )
                )
                items.append(
                    TimelineItem(
                        time_of_day=f"{prefix}{end}",
                        event=f"Último erro registrado: {summary[:80]}",
                        source="logs",
                    )
                )
        elif step.tool_name == "query_database_stats":
            snapshot = _SNAPSHOT.search(observation)
            for line in observation.splitlines():
                finding = _REINDEX.match(line.strip())
                if finding and snapshot:
                    table = finding.group(1)
                    items.append(
                        TimelineItem(
                            time_of_day=f"{snapshot.group(1)} {snapshot.group(2)}",
                            event=f"Banco com reindexação em andamento na tabela {table}",
                            source="estatísticas do banco",
                        )
                    )
    unique_items = {(i.time_of_day, i.event): i for i in items}
    return sorted(unique_items.values(), key=lambda item: item.time_of_day or "")


def _fallback_note(step: TrajectoryStep) -> str:
    reason = step.fallback_reason or ""
    if "GitHub limit of 60" in reason:
        return (
            "usou dados gravados (limite de 60 requisições por hora da API do GitHub sem token "
            "esgotado)"
        )
    if re.search(r"[Ff]allback|network|timeout|limit", reason):
        return "usou dados gravados (a fonte ao vivo não respondeu)"
    return f"nota: {reason}" if reason else "usou dados gravados"


def investigation_done(trajectory: list[TrajectoryStep]) -> list[str]:
    """Consultas feitas pelo agente, em ordem, com nota em português quando usou dados gravados."""
    lines = []
    for step in trajectory:
        arguments = ", ".join(f"{k}={str(v)[:60]}" for k, v in step.arguments.items())
        line = f"- {step.tool_name}({arguments})"
        if step.fallback:
            line += f" - {_fallback_note(step)}"
        if step.error:
            line += " - a consulta falhou"
        lines.append(line)
    return lines


def _title(data: PostmortemData) -> str:
    return f"# Post-mortem {data.incident_id} - {data.service}"


def _impact_section(data: PostmortemData) -> list[str]:
    analysis = data.analysis
    if not analysis:
        return ["Severidade e categoria não avaliadas."]
    return [f"- Severidade: {analysis.severity}", f"- Categoria: {analysis.category}"]


def _timeline_section(data: PostmortemData) -> list[str]:
    items = data.timeline or incident_timeline(data.trajectory)
    if not items:
        return ["Sem eventos com horário nas observações."]
    return [f"- {i.time_of_day} - {i.event} (fonte: {i.source})" for i in items]


def _cause_section(data: PostmortemData) -> list[str]:
    lines = [f"Causa confirmada: {data.episode.cause}"]
    if data.episode.evidence:
        lines.append(f"Evidência: {data.episode.evidence}")
    elif data.analysis and data.analysis.hypotheses[0].evidence:
        lines.append(f"Evidência: {data.analysis.hypotheses[0].evidence}")
    return lines


def _actions_section(data: PostmortemData) -> list[str]:
    actions = data.analysis.suggested_actions if data.analysis else []
    if not actions:
        return ["Nenhuma ação sugerida."]
    return [
        f"- {a.action} - {a.reason} (risco {label(RISK_LABEL, a.risk)}"
        + (f"; runbook: {a.runbook}" if a.runbook else "")
        + f") - {a.status}"
        for a in actions
    ]


_EMPTY = {"a", "o", "as", "os", "de", "do", "da", "dos", "das", "e", "em", "no", "na", "para"}
_CORRECTION_VERBS = {"aumentar", "restaurar", "reverter", "ajustar", "voltar", "rollback", "fazer"}


def _terms(text: str) -> set[str]:
    """Termos com `pool_max` partido em `pool` e `max`; sem palavras vazias nem verbos."""
    words = re.findall(r"[a-z0-9.]+", _normalize(text).replace("_", " "))
    return {p for p in words if p not in _EMPTY | _CORRECTION_VERBS}


def _common(a: str, b: str) -> bool:
    """Mesmo termo, ou prefixo de 3+ letras (max e maximo)."""
    return a == b or (min(len(a), len(b)) >= 3 and (a.startswith(b) or b.startswith(a)))


def _repeats_correction(step: str, actions: list) -> bool:
    """O passo diz o mesmo que uma ação de correção (ex.: "aumentar o pool máximo para 20" e
    "Restaurar pool_max para 20"), ou é ele mesmo uma correção (rollback, restaurar)."""
    terms = _terms(step)
    for action in actions:
        other_items = _terms(action.action)
        common = [t for t in other_items if any(_common(t, u) for u in terms)]
        if other_items and len(common) / len(other_items) >= 0.6:
            return True
    return bool(re.match(r"(rollback|reverter|restaurar|desfazer|voltar)", _normalize(step)))


def _preventive_section(data: PostmortemData) -> list[str]:
    """Só o que evita recorrência: o passo que repete a correção sugerida sai."""
    steps = data.analysis.next_steps if data.analysis else []
    actions = data.analysis.suggested_actions if data.analysis else []
    distinct = [p for p in steps if not _repeats_correction(p, actions)]
    return [f"- {p}" for p in distinct] or ["Nenhuma ação preventiva distinta da correção."]


def _lessons_section(data: PostmortemData) -> list[str]:
    return [f"- {data.episode.summary}"]


def _investigation_section(data: PostmortemData) -> list[str]:
    return investigation_done(data.trajectory) or ["Nenhuma consulta registrada."]


def _footer(data: PostmortemData) -> str:
    audit = data.audit
    if audit is None:
        return "Auditoria: não auditada."
    situation = "aprovada" if audit.approved else "reprovada"
    verdict = f", veredito {label(VERDICT_LABEL, audit.verdict)}" if audit.verdict else ""
    when = f" (auditada em {data.audited_at:%Y-%m-%d %H:%M})" if data.audited_at else ""
    from agent.auditor import techniques_summary

    lines = [f"Auditoria: {situation}{verdict}{when}."]
    for technique in techniques_summary(audit):
        lines.append(f"- {technique['technique']}: {technique['status']} ({technique['detail']})")
    return "\n".join(lines)


def generate_postmortem(data: PostmortemData) -> str:
    """Monta o markdown do template da constituição, com segredos mascarados. Só com a causa
    confirmada pelo engenheiro (episódio registrado): sem ela, não há post-mortem."""
    if data.episode is None:
        raise ValueError("post-mortem só com causa confirmada pelo engenheiro")
    summary = data.analysis.summary if data.analysis else _NO_DATA
    sections = [
        ("Resumo", [summary, f"Gerado em: {data.generated_at:%Y-%m-%d %H:%M}"]),
        ("Impacto e severidade", _impact_section(data)),
        ("Linha do tempo", _timeline_section(data)),
        ("Causa raiz e evidências", _cause_section(data)),
        ("Correção sugerida (comando para o humano rodar)", _actions_section(data)),
        ("Ações preventivas", _preventive_section(data)),
        ("Lições aprendidas", _lessons_section(data)),
        ("Investigação realizada", _investigation_section(data)),
    ]
    blocks = [_title(data)]
    for name, lines in sections:
        blocks.append(f"## {name}\n\n" + "\n".join(lines))
    blocks.append(f"---\n\n{_footer(data)}")
    return mask("\n\n".join(blocks) + "\n")


def save_postmortem(data: PostmortemData, folder: Path | str) -> Path:
    destination = Path(folder)
    destination.mkdir(parents=True, exist_ok=True)
    path = destination / f"postmortem_{data.incident_id}.md"
    path.write_text(generate_postmortem(data), encoding="utf-8")
    return path
