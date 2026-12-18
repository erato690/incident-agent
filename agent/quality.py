"""Travas determinísticas de qualidade da resposta (depois do modelo, antes do auditor).

- Dado faltante só vale para o que SÓ o engenheiro sabe: nunca a causa, a própria pergunta ou
  algo que as ferramentas (logs, métricas, deploys, diff, wiki, documentação, histórico) alcançam.
- Ação sugerida é remediação: "verificar os logs" ou "consultar o limite documentado" não é ação.
- Próximo passo não devolve ao engenheiro uma consulta que o agente já fez.
"""

import re
import unicodedata

from agent.schemas import IncidentAnalysis, NluAnalysis


def _normalize(text: str) -> str:
    unaccented = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode()
    return " ".join(unaccented.casefold().split())


# Objeto da consulta -> ferramentas que já trazem esse dado.
OBJECTS = {
    r"\blogs?\b|\berros? nos logs\b|\bdependencias? externas?\b|\binfraestrutura\b": {
        "search_logs"
    },
    r"\bmetricas?\b|\b(volume|taxa|carga|pico) de requisic|\btaxa de erros?\b|\bcpu\b|"
    r"\blatencia\b|\bmemoria\b|\bdisco\b|\b(uso|consumo) (de|do|da)\b|\brecursos?\b": {
        "search_metrics"
    },
    r"\bdeploys?\b|\bimplantac": {"list_deploys"},
    r"\bdiff\b|\bversoes\b|\bmudancas? (da|na|entre) vers": {"compare_versions"},
    r"\bwiki\b|\blimite documentado\b|\bdocumentac|\brunbooks?\b": {
        "query_wiki",
        "search_documentation",
        "suggest_action",
    },
    r"\bestatisticas? do banco\b|\bestado (atual )?do banco\b|\bvarreduras?\b|\breindexac": {
        "query_database_stats"
    },
    r"\bhistorico de incidentes\b|\bincidentes anteriores\b": {
        "query_memory",
        "query_sql",
    },
}
QUERY_VERBS = (
    r"^(verifi|consult|chec|cheq|confer|confir|analis|investig|revis|examin|olh|busc|identific|"
    r"levant|avali|observ|acompanh|inspecion|monitor)\w*"
)
CAUSE = r"\b(causa|causas|motivo|razao|origem|raiz|por que|porque|diagnostico)\b"
STOPWORDS = {
    "a", "o", "as", "os", "de", "do", "da", "dos", "das", "e", "em", "no", "na", "nos", "nas",
    "um", "uma", "qual", "quais", "que", "com", "por", "para", "mais", "esta", "estao", "ser",
}  # fmt: skip


def _cited_objects(text: str) -> set[str]:
    """Ferramentas que trazem o dado citado no texto (vazio se nenhuma)."""
    target = _normalize(text)
    tools: set[str] = set()
    for pattern, names in OBJECTS.items():
        if re.search(pattern, target):
            tools |= names
    return tools


def _words(text: str) -> set[str]:
    return {p for p in re.findall(r"[a-z0-9-]+", _normalize(text)) if p not in STOPWORDS}


def valid_missing_data(datum: str | None, message: str) -> bool:
    """True só para dado que o engenheiro precisa trazer (fora do alcance das ferramentas)."""
    if not datum or not datum.strip():
        return False
    target = _normalize(datum)
    if re.search(CAUSE, target) or _cited_objects(datum):
        return False
    words, from_question = _words(datum), _words(message)
    return not (words and len(words & from_question) / len(words) >= 0.6)


_ASKS_SERVICE = r"\bservicos?\b|\bqual (api|sistema|aplicac\w*|componente)\b"


def sanitize_nlu(
    nlu: NluAnalysis | None, message: str, session_service: str | None = None
) -> NluAnalysis | None:
    """Descarta o `missing_data` indevido do NLU; o resto da análise fica igual.

    Sem serviço na mensagem, herda o que a conversa já nomeou. "Qual serviço?" sai sempre: o
    Investigador começa pela visão geral e só pergunta se as ferramentas não acharem nada."""
    if nlu is not None and not nlu.service and session_service:
        nlu = nlu.model_copy(update={"service": session_service})
    if (
        nlu is not None
        and nlu.missing_data
        and re.search(_ASKS_SERVICE, _normalize(nlu.missing_data))
    ):
        return nlu.model_copy(update={"missing_data": None})
    if nlu is None or nlu.missing_data is None or valid_missing_data(nlu.missing_data, message):
        return nlu
    return nlu.model_copy(update={"missing_data": None})


def query_action(text: str) -> bool:
    """True quando a "ação" só manda olhar dados (logs, métricas, deploys, wiki...)."""
    return bool(re.match(QUERY_VERBS, _normalize(text))) and bool(_cited_objects(text))


def repeats_query(text: str, called_tools: set[str]) -> bool:
    """True quando o passo manda consultar um dado que uma ferramenta chamada já trouxe."""
    if not re.match(QUERY_VERBS, _normalize(text)):
        return False
    return bool(_cited_objects(text) & set(called_tools))


GAP_PREFIX = "Lacuna: "
NO_OBSERVATION = (
    f"{GAP_PREFIX}nenhuma ferramenta foi consultada neste turno; sem observação, a hipótese "
    "não se sustenta"
)
CONFIDENCE_WITHOUT_OBSERVATION = 0.3


def no_observation(analysis: IncidentAnalysis) -> IncidentAnalysis:
    """Análise sem nenhuma ferramenta chamada: nenhuma hipótese tem evidência (nem a de que "não
    há erro"); a confiança fica no máximo em 0,3 e a evidência inventada sai."""
    hypotheses = [
        hypothesis.model_copy(
            update={
                "insufficient_evidence": True,
                "evidence": None,
                "confidence": min(hypothesis.confidence, CONFIDENCE_WITHOUT_OBSERVATION),
                "missing_item": NO_OBSERVATION,
            }
        )
        for hypothesis in analysis.hypotheses
    ]
    return analysis.model_copy(update={"hypotheses": hypotheses})


def _as_gap(hypothesis):
    """Dado que falta que as ferramentas alcançam (logs, métricas, uso de recurso...) não é
    pedido ao engenheiro: vira lacuna, dita como o que a investigação não trouxe."""
    datum = hypothesis.missing_item
    if not datum or datum.startswith(GAP_PREFIX) or valid_missing_data(datum, ""):
        return hypothesis
    text = f"{GAP_PREFIX}{datum} (as ferramentas consultadas não trouxeram esse dado)"
    return hypothesis.model_copy(update={"missing_item": text})


def sanitize_analysis(analysis: IncidentAnalysis, called_tools: set[str]) -> IncidentAnalysis:
    """Tira ações de consulta e próximos passos que repetem consultas já feitas; dado que falta
    ao alcance das ferramentas vira lacuna em vez de pergunta ao engenheiro."""
    # só a principal vira pergunta ao engenheiro; as secundárias dizem o que as confirmaria
    primary, *others = analysis.hypotheses
    analysis = analysis.model_copy(update={"hypotheses": [_as_gap(primary), *others]})
    primary = analysis.hypotheses[0]
    actions = sort_and_filter_actions(
        analysis.suggested_actions, primary.cause, primary.evidence or ""
    )
    steps = [p for p in analysis.next_steps if not repeats_query(p, called_tools)]
    if not steps:
        steps = [f"Avaliar e aprovar a ação sugerida: {a.action}" for a in actions[:2]]
    if not steps:
        steps = [f"Corrigir a causa principal: {analysis.hypotheses[0].cause}"]
    return analysis.model_copy(update={"suggested_actions": actions, "next_steps": steps})


# --- Qualidade das ações sugeridas ---
# Ordem: primeiro a que desfaz a causa (rollback do deploy culpado, restaurar o valor anterior),
# depois a de menor risco, depois contenção. Ação condicional ("se o pico for legítimo") ou sem
# nenhum dado da evidência da hipótese principal sai. Risco alto só com evidência direta.

_VERSION = r"\bv\d+(?:\.\d+)+\b"
_MAPPING = r"([a-z_][\w.-]*)\s+de\s+(\d+(?:[.,]\d+)?)\s*(?:[a-z]+\s+)?para\s+(\d+(?:[.,]\d+)?)"
_CONDITIONAL = (
    r"(^|[\s,;(])(se|caso)\s+(o|a|os|as|for|forem|houver|necessari\w*|persist\w*|ainda|"
    r"continuar|o problema|nao)\b"
)
_UNDO = r"\b(rollback|revert\w*|restaur\w*|desfaz\w*|voltar)\b"
_INTERNAL_CHANGE = r"\b(deploy|versao|v\d+(?:\.\d+)+|diff|configurac\w*|reduziu|alterou|trocou)\b"
_RISK_ORDER = {"low": 0, "medium": 1, "high": 2}


def evidence_data(text: str) -> set[str]:
    """Dados citáveis da evidência: versões, números (2+ dígitos), chaves de configuração,
    cabeçalhos e termos em maiúsculas (ex.: REINDEX)."""
    text = text or ""
    data = {v.casefold() for v in re.findall(_VERSION, text)}
    data |= set(re.findall(r"(?<![\d.])\d{2,}(?![\d])", text))
    data |= {t.casefold() for t in re.findall(r"\b[a-z]+(?:_[a-z0-9]+)+\b", text)}
    data |= {t.casefold() for t in re.findall(r"\b[A-Z][\w]*(?:-[A-Z][\w]*)+\b", text)}
    data |= {t.casefold() for t in re.findall(r"\b[A-Z]{3,}\b", text)}
    return data


def _cites_data(action, data: set[str]) -> bool:
    target = f"{action.action} {action.reason}".casefold()
    return any(re.search(rf"(?<![\w.]){re.escape(d)}(?![\w])", target) for d in data)


def conditional_action(action) -> bool:
    """True para ação hipotética ("se necessário", "caso persista", "se o pico for legítimo")."""
    return bool(re.search(_CONDITIONAL, _normalize(f"{action.action}. {action.reason}")))


def _undo_action(cause: str, evidence: str):
    """Ação determinística que desfaz a causa interna (valor anterior do diff ou rollback)."""
    from agent.schemas import SuggestedAction

    text = f"{cause} {evidence}"
    versions = re.findall(_VERSION, text)
    version = versions[0] if versions else None
    from_to = re.search(_MAPPING, text)
    if from_to:
        key, old, new_item = from_to.groups()
        suffix = f" (valor anterior à {version})" if version else ""
        location = f" na {version}" if version else ""
        return SuggestedAction(
            action=f"Restaurar {key} para {old}{suffix}",
            reason=(
                f"A evidência mostra {key} de {old} para {new_item}{location}; "
                "voltar ao valor anterior desfaz a causa."
            ),
            risk="low",
        )
    if version:
        return SuggestedAction(
            action=f"Fazer rollback da {version}",
            reason=(
                f"A {version} é a mudança apontada como causa na evidência; o rollback a desfaz."
            ),
            risk="medium",
        )
    return None


def _terms(action) -> set[str]:
    words = re.findall(r"[a-z0-9.]+", _normalize(action.action))
    return {p.removeprefix("v") for p in words if p not in STOPWORDS and len(p) > 1}


def _without_near_duplicates(actions: list, data: set[str]) -> list:
    """Duas ações quase iguais (uma contém a outra ou 60% dos termos em comum): fica a que cita
    mais dados da evidência (a mais específica)."""
    chosen: list = []
    for action in actions:
        terms = _terms(action)
        repeated = None
        for i, other in enumerate(chosen):
            common = terms & _terms(other)
            smallest = min(len(terms), len(_terms(other))) or 1
            same_verb = _first(action) == _first(other)
            if len(common) / smallest >= (0.5 if same_verb else 0.6):
                repeated = i
                break
        if repeated is None:
            chosen.append(action)
        elif _weight(action, data) > _weight(chosen[repeated], data):
            chosen[repeated] = action
    return chosen


def _first(action) -> str:
    words = _normalize(action.action).split()
    return words[0] if words else ""


def _invents_value(action, from_to) -> bool:
    """A ação põe na chave do diff um número que não é o valor anterior (ex.: pool 15 quando o
    diff mostra pool_max de 20 para 10): restaurar o anterior vem antes de inventar outro."""
    if not from_to:
        return False
    key, old, _ = from_to.groups()
    root = key.split("_")[0].casefold()
    text = _normalize(action.action)
    if root not in text:
        return False
    numbers = set(re.findall(r"(?<![\w.])\d+(?:[.,]\d+)?(?![\w.])", text))
    return bool(numbers) and old not in numbers


def _weight(action, data: set[str]) -> int:
    target = f"{action.action} {action.reason}".casefold()
    cited_items = sum(1 for d in data if re.search(rf"(?<![\w.]){re.escape(d)}(?![\w])", target))
    return cited_items * 10 + len(re.findall(_VERSION + r"|\d+", action.action))


def sort_and_filter_actions(actions: list, cause: str, evidence: str) -> list:
    """Filtra e ordena as ações pela evidência da hipótese principal (no máximo 3)."""
    data = evidence_data(f"{cause} {evidence}")
    from_to = re.search(_MAPPING, f"{cause} {evidence}")
    candidates = [
        a
        for a in actions
        if not (query_action(a.action) or conditional_action(a) or _invents_value(a, from_to))
    ]
    good = [a for a in candidates if data and _cites_data(a, data)]
    if not good:
        # nenhuma cita dado: fica a de menor risco que sobra (risco alto exige evidência direta)
        good = sorted(
            (a for a in candidates if a.risk != "high"), key=lambda a: _RISK_ORDER[a.risk]
        )[:1]
    good = _without_near_duplicates(good, data)
    internal = re.search(_INTERNAL_CHANGE, _normalize(cause))
    undo = [a for a in good if re.search(_UNDO, _normalize(a.action))]
    if internal and not undo:
        new = _undo_action(cause, evidence)
        if new is not None:
            good.insert(0, new)
    good.sort(
        key=lambda a: (0 if re.search(_UNDO, _normalize(a.action)) else 1, _RISK_ORDER[a.risk])
    )
    return good[:3]
