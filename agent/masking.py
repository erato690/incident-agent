"""Máscara local de segredos e dados pessoais (sem LLM)."""

import re

_PATTERNS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"\bBearer\s+[\w.\-~+/]+=*", re.I), "Bearer [SEGREDO]"),
    (re.compile(r"eyJ[\w-]+\.[\w-]+\.[\w-]+"), "[SEGREDO]"),
    (re.compile(r"\bsk-[\w-]{16,}"), "[SEGREDO]"),
    (re.compile(r"\bghp_[A-Za-z0-9]{20,}"), "[SEGREDO]"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[SEGREDO]"),
    # O valor para em espaço, aspas, parênteses, vírgula, ponto e vírgula ou ponto final
    # (ponto seguido de separador ou fim); pontos internos (ex.: "k-1.2.3") fazem parte do valor.
    (
        re.compile(
            r"\b(senha|password|pwd|secret|token|api[_-]?key)(\s*[=:]\s*)([\"']?)(?!\[SEGREDO\])"
            r"[^\s\"'(),;]+?(?=\.?(?:[\s\"'(),;]|$))",
            re.I,
        ),
        r"\1\2\3[SEGREDO]",
    ),
    (re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"), "[EMAIL]"),
    (re.compile(r"\b\d{3}\.?\d{3}\.?\d{3}-?\d{2}\b"), "[CPF]"),
]
_CARD = re.compile(r"\b(?:\d[ -]?){12,18}\d\b")


def _luhn(digits: str) -> bool:
    total = 0
    for position, digit in enumerate(reversed(digits)):
        value = int(digit) * (2 if position % 2 else 1)
        total += value - 9 if value > 9 else value
    return total % 10 == 0


def _replace_card(snippet: re.Match) -> str:
    number = snippet.group()
    return "[CARTAO]" if _luhn(re.sub(r"\D", "", number)) else number


def mask(text: str) -> str:
    """Troca segredos e PII por marcadores; idempotente."""
    for pattern, swap in _PATTERNS:
        text = pattern.sub(swap, text)
    return _CARD.sub(_replace_card, text)
