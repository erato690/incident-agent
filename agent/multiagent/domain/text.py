"""Texto: normalização e busca de valores na fonte (puro, sem framework)."""

import re

_TIME_OF_DAY = re.compile(r"(?<![\d:])(\d{1,2})(?:h|:)(\d{2})(?![\d])")


def normalize(text: str) -> str:
    """Caixa, vírgula decimal e horário (9h10, 09h10, 9:10 -> 09:10) num formato só."""
    text = re.sub(r"(?<=\d),(?=\d)", ".", text.casefold())
    return _TIME_OF_DAY.sub(lambda m: f"{int(m.group(1)):02d}:{m.group(2)}", text)


def present(pattern: str, source: str) -> bool:
    """O valor aparece na fonte como token inteiro (sem letra, ponto ou decimal colado)."""
    return re.search(rf"(?<![\w.]){re.escape(pattern)}(?![\w]|\.\d)", source) is not None
