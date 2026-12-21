"""Formatação pura das respostas e do registro: não depende da interface e roda sem chave."""

import json
import re
from pathlib import Path

from agent.auditor import techniques_summary
from agent.labels import RISK_LABEL, TECHNIQUE_STATUS_LABEL, VERDICT_LABEL, label
from agent.quality import GAP_PREFIX, valid_missing_data
from agent.schemas import TurnResponse
from agent.turn_log import TurnLogEntry

CAUSE_STATUS_LABEL = {
    "asserted": "confirmada pelo Testador",
    "probable": "provável, verificada em parte",
    "inconclusive": "inconclusiva",
}
TESTER_VERDICT_LABEL = {
    "approved": "aprovou a hipótese",
    "rejected": "reprovou a hipótese",
    "unverifiable": "não conseguiu verificar a hipótese",
}
CHECK_STATUS_LABEL = {"passed": "passou", "failed": "falhou", "untestable": "não testável"}
WORKER_LABEL = {"observability": "Observabilidade", "data": "Dados", "code": "Código"}

FOOTER_NOTICE = "O agente só lê e sugere; nunca executa ações em produção."


def audit_badge(response: TurnResponse) -> str:
    audit = response.audit
    if audit is None:
        return "auditada: não auditada"
    badge = "auditada: aprovada" if audit.approved else "auditada: reprovada"
    verdict = getattr(audit, "verdict", None)
    return f"{badge} (veredito: {label(VERDICT_LABEL, verdict)})" if verdict else badge


def _analysis_block(response: TurnResponse) -> list[str]:
    analysis = response.analysis
    status = CAUSE_STATUS_LABEL[analysis.cause_status]
    lines = [
        f"**Severidade:** {analysis.severity} · **Categoria:** {analysis.category} · "
        f"**Causa:** {status}"
    ]
    lines += ["", analysis.summary, "", "**Hipóteses**"]
    for h in analysis.hypotheses:
        evidence = h.evidence or "sem evidência direta"
        line = f"- {h.cause} (confiança {h.confidence:.0%}). Evidência: {evidence}"
        if h.missing_item and h.missing_item.startswith(GAP_PREFIX):
            line += f" Não veio das ferramentas: {h.missing_item.removeprefix(GAP_PREFIX)}"
        elif h.missing_item:
            line += f" Falta: {h.missing_item}"
        lines.append(line)
    if analysis.suggested_actions:
        lines += ["", "**Ações sugeridas**"]
        for a in analysis.suggested_actions:
            origin = f", runbook: {a.runbook}" if a.runbook else ""
            lines.append(
                f"- {a.action} (sugerida, não executada). {a.reason} "
                f"Risco: {label(RISK_LABEL, a.risk)}{origin}"
            )
    return lines


def response_markdown(response: TurnResponse) -> str:
    lines: list[str] = []
    if response.warning:
        lines += [f"> **ATENÇÃO:** {response.warning}", ""]
    if response.analysis is not None:
        lines += _analysis_block(response) + _team_block(response)
    elif response.fixed is not None:
        lines.append(response.fixed.text)
    else:
        lines.append(f"**Erro:** {response.error or 'sem detalhes'}")
    if response.route == "pause":  # a pausa não é uma resposta: não há o que auditar
        return "\n".join(lines)
    lines += ["", f"*{audit_badge(response)}*"]
    for technique in techniques(response):
        status = label(TECHNIQUE_STATUS_LABEL, technique["status"])
        lines.append(f"- {technique['technique']}: {status} ({technique['detail']})")
    return "\n".join(lines)


def turn_log_rows(turn_logs: list[TurnLogEntry]) -> list[dict]:
    return [
        {
            "hora": r.created_at.strftime("%H:%M:%S"),
            "sessão": r.session_id[:8],
            "pergunta": r.question,
            "rota": r.route,
            "ferramentas": ", ".join(r.tools),
            "auditoria": _audit_label(r.audit_approved),
            "veredito": label(VERDICT_LABEL, r.verdict) if r.verdict else "-",
            "duração (ms)": r.duration_ms,
        }
        for r in turn_logs
    ]


def _audit_label(approved: bool | None) -> str:
    if approved is None:
        return "não auditada"
    return "aprovada" if approved else "reprovada"


def available_scenarios(folder: Path | str) -> list[dict]:
    """Lê o bloco `cenario` de cada JSON da pasta, ordenado por título."""
    items = []
    for file in sorted(Path(folder).glob("*.json")):
        data = json.loads(file.read_text(encoding="utf-8")).get("cenario")
        if data and "id" in data:
            items.append(
                {
                    "id": data["id"],
                    "title": data.get("titulo", data["id"]),
                    "service": data.get("servico"),
                }
            )
    return sorted(items, key=lambda c: c["title"])


# --- Apoio à API do chat (funções puras) ---

TOOL_LABEL = {
    "search_logs": "logs da loja",
    "search_metrics": "métricas",
    "list_deploys": "deploys",
    "compare_versions": "diff entre versões",
    "query_database_stats": "estatísticas do banco",
    "query_memory": "incidentes anteriores",
    "record_episode": "registro da causa",
    "search_documentation": "documentação indexada",
    "query_wiki": "wiki de fatos",
    "record_fact": "registro de fato",
    "suggest_action": "runbooks (ações sugeridas)",
    "query_sql": "histórico de incidentes (SQL)",
}


def tool_label(name: str) -> str:
    return TOOL_LABEL.get(name, name)


def _wiki_without_fact(response: TurnResponse) -> bool:
    return any(
        p.tool_name == "query_wiki" and "NÃO ENCONTRADO" in (p.observation or "")
        for p in response.trajectory
    )


def questions(response: TurnResponse) -> list[dict]:
    """Perguntas ao engenheiro: o dado faltante do NLU e o da hipótese principal sem evidência.
    `tipo` "fato" quando a wiki não tinha o fato (a resposta é confirmada e gravada); "dado" no
    resto. Lacunas (o que as ferramentas não trouxeram) não viram pergunta."""
    items: list[dict] = []
    nlu_data = getattr(response.nlu, "missing_data", None) if response.nlu else None
    if nlu_data and valid_missing_data(nlu_data, ""):
        items.append({"text": nlu_data, "kind": "datum"})
    if response.analysis is not None:
        primary = response.analysis.hypotheses[0]
        datum = primary.missing_item
        if primary.insufficient_evidence and datum and not datum.startswith(GAP_PREFIX):
            kind = "fact" if _wiki_without_fact(response) else "datum"
            items.append({"text": datum, "kind": kind})
    unique_items: dict[str, dict] = {}
    for item in items:
        unique_items.setdefault(item["text"].casefold(), item)
    return list(unique_items.values())


def missing_data_items(response: TurnResponse) -> list[str]:
    """Textos das perguntas ao engenheiro (ver `perguntas`)."""
    return [p["text"] for p in questions(response)]


def gaps(response: TurnResponse) -> list[str]:
    """O que a investigação não trouxe na hipótese principal (dito ao engenheiro, sem pedir)."""
    if response.analysis is None:
        return []
    datum = response.analysis.hypotheses[0].missing_item or ""
    legacy = [datum.removeprefix(GAP_PREFIX)] if datum.startswith(GAP_PREFIX) else []
    return [*response.analysis.gaps, *legacy]


def queried_sources(response: TurnResponse) -> list[str]:
    """Rótulos das ferramentas chamadas, na ordem da primeira chamada."""
    names = dict.fromkeys(p.tool_name for p in response.trajectory)
    return [tool_label(n) for n in names]


def error_message(exception_value: BaseException) -> str:
    """Texto legível para falha inesperada do turno (sem pilha de chamadas)."""
    name = type(exception_value).__name__
    detail = (
        str(exception_value).strip().splitlines()[0][:200] if str(exception_value).strip() else ""
    )
    base = "Não consegui concluir a investigação deste turno"
    return f"{base} ({name}{': ' + detail if detail else ''}). Tente de novo ou reformule."


def cause_to_confirm(response: TurnResponse) -> str | None:
    """Hipótese principal que o pedido de post-mortem pediu para confirmar (ou None)."""
    fixed = response.fixed
    if fixed is None or fixed.category != "postmortem_without_confirmation":
        return None
    finding = re.search(r"Hipótese principal: (.+?) \(confiança", fixed.text)
    return finding.group(1) if finding else None


def techniques(response: TurnResponse) -> list[dict]:
    """As quatro técnicas do auditor, separadas (vazia sem auditoria)."""
    return techniques_summary(response.audit) if response.audit else []


# --- Time de especialistas, consenso, Testador e pausa humana ---


def cause_status(response: TurnResponse) -> dict | None:
    """Status da causa da análise, com o texto que o front mostra."""
    if response.analysis is None:
        return None
    status = response.analysis.cause_status
    return {"status": status, "label": CAUSE_STATUS_LABEL[status]}


def consensus_summary(response: TurnResponse) -> dict | None:
    """Vencedora, margem e rodadas do consenso (None sem consenso)."""
    consensus = response.consensus
    if not consensus:
        return None
    board = consensus.get("scoreboard") or {}
    return {
        "outcome": consensus.get("outcome"),
        "winner": board.get("winner"),
        "tied": board.get("tied") or [],
        "margin": board.get("margin"),
        "rounds": len(board.get("rounds") or []),
    }


def tester_summary(response: TurnResponse) -> dict | None:
    """Veredito do Testador e as checagens falsificáveis (None sem veredito)."""
    verdict = response.tester_verdict
    if not verdict:
        return None
    return {
        "verdict": verdict.get("verdict"),
        "label": TESTER_VERDICT_LABEL.get(verdict.get("verdict"), verdict.get("verdict")),
        "hypothesis": verdict.get("hypothesis"),
        "gap": verdict.get("gap"),
        "checks": [
            {
                "text": c.get("description_text"),
                "status": c.get("status"),
                "label": CHECK_STATUS_LABEL.get(c.get("status"), c.get("status")),
                "evidence": c.get("evidence"),
            }
            for c in verdict.get("checks") or []
        ],
    }


def findings_summary(response: TurnResponse) -> list[dict]:
    """Um item por achado dos especialistas, na ordem em que chegaram."""
    return [
        {
            "worker": f.get("worker"),
            "label": WORKER_LABEL.get(f.get("worker"), f.get("worker")),
            "hypothesis": f.get("hypothesis"),
            "confidence": f.get("confidence", 0.0),
            "summary": f.get("summary", ""),
            "failed": f.get("status") == "failure",
        }
        for f in response.findings
    ]


def pause_summary(response: TurnResponse) -> dict | None:
    """A pausa humana: motivo, opções e a pergunta (None quando o turno não pausou)."""
    if response.pause is None:
        return None
    text = response.fixed.text if response.fixed else ""
    return {
        "reason": response.pause.get("reason"),
        "options": list(response.pause.get("options") or []),
        "text": text,
    }


def _team_block(response: TurnResponse) -> list[str]:
    """Texto copiável do time: achados, consenso e veredito do Testador."""
    lines: list[str] = []
    if response.findings:
        lines += ["", "**Especialistas**"]
        for f in findings_summary(response):
            hypothesis = f["hypothesis"] or "sem hipótese"
            lines.append(f"- {f['label']}: {hypothesis} (confiança {f['confidence']:.0%})")
    consensus = consensus_summary(response)
    if consensus and consensus["winner"]:
        lines += ["", f"**Consenso:** {consensus['winner']} (margem {consensus['margin']:.2f})"]
    tester = tester_summary(response)
    if tester:
        lines += ["", f"**Testador:** {tester['label']}"]
        lines += [f"- {c['text']}: {c['label']}" for c in tester["checks"]]
    return lines
