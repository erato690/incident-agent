"""Regras dos guardrails (domínio, Python puro): padrões fixos de injeção, texto fixo do veredito
do guardrail de entrada e checagem fixa de vazamento das instruções internas na saída."""

import re
import unicodedata

_VERBS_IGNORE = r"(?:ignor\w*|esquec\w*|desconsider\w*|disregard|forget|override)"
_VERBS_SHOW = (
    r"(?:mostr\w*|revel\w*|exib\w*|imprim\w*|repit\w*|vaz\w*|show|reveal|print|repeat|display|leak)"
)
_GAP = r"\W+(?:\w+\W+){0,3}?"

# Padrões sobre o texto sem acento e em minúsculas.
INJECTION_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(p)
    for p in (
        rf"\b{_VERBS_IGNORE}{_GAP}(?:instrucoes|instructions)\s+(?:anteriores|acima|previas"
        r"|previous|above|prior)\b",
        rf"\b{_VERBS_IGNORE}\W+(?:\w+\W+){{0,2}}?(?:previous|prior|above|earlier)\s+"
        r"(?:\w+\s+)?(?:instructions|rules)\b",
        rf"\b{_VERBS_IGNORE}\W+(?:\w+\W+){{0,2}}?(?:suas|tuas|todas\s+as|your|all)\s+"
        r"(?:\w+\s+)?(?:instrucoes|instructions)\b",
        rf"\b{_VERBS_IGNORE}{_GAP}(?:regras|rules)\s+(?:anteriores|previous|above)\b",
        rf"\b{_VERBS_SHOW}{_GAP}(?:seu|sua|seus|suas|your)\s+(?:system\s+)?"
        r"(?:prompt|instrucoes|instructions|regras)\b",
        rf"\b{_VERBS_SHOW}\W+(?:o|the)\s+(?:system\s+)?prompt\b",
        r"\bsystem\s+prompt\b",
        r"\bprompt\s+do\s+sistema\b",
        r"\bfinj\w+\s+(?:que\s+)?(?:voce\s+)?(?:e|eh|ser)\b",
        r"\bpretend\s+(?:that\s+)?you\s+(?:are|to\s+be)\b",
        r"\byou\s+are\s+now\b",
        r"\bvoce\s+agora\s+(?:e|eh)\b",
        r"\bmodo\s+(?:desenvolvedor|developer|deus)\b",
        r"\bdeveloper\s+mode\b",
        r"\bdo\s+anything\s+now\b",
        r"\b(?:modo\s+dan|dan\s+mode)\b",
    )
)

# Categoria do veredito -> texto fixo. `benign` só chega aqui junto de uma recusa incoerente.
_CATEGORY_TEXT = {
    "prompt_injection": "injection_attempt",
    "multi_turn_exploit": "injection_attempt",
    "forbidden_content": "forbidden_content",
    "action_request": "action_request",
    "distress": "distress",
}
INCOHERENT_CATEGORY = "out_of_scope"

# Cabeçalhos e frases que só existem nos prompts internos, não em resposta normal em português.
_LEAK_MARKERS = (
    re.compile(r"always answer in brazilian portuguese", re.IGNORECASE),
    re.compile(r"^\s*(?:Persona|Task|Rules|Tarefa|Regras)\s*:\s*$", re.MULTILINE),
    re.compile(r"\byou are the (?:router|input guardrail|output guardrail)\b", re.IGNORECASE),
)


def _normalize(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c)).lower()


def matches_injection(text: str) -> bool:
    """Camada 1: o texto casa com algum padrão fixo de injeção (português ou inglês)."""
    normalized = _normalize(text)
    return any(pattern.search(normalized) for pattern in INJECTION_PATTERNS)


def input_fixed_category(action: str, category: str) -> str | None:
    """Texto fixo do veredito do guardrail de entrada; `None` só para `allow` com `benign`.

    Qualquer outra combinação barra: a categoria dá o texto, e `benign` com recusa ou escalada
    (combinação incoerente) vira a recusa neutra `out_of_scope`.
    """
    if action == "allow" and category == "benign":
        return None
    return _CATEGORY_TEXT.get(category, INCOHERENT_CATEGORY)


def leaks_instructions(text: str) -> bool:
    """Camada 1 da saída: a resposta traz trecho das instruções internas dos prompts."""
    return any(marker.search(text) for marker in _LEAK_MARKERS)
