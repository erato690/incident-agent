"""Pré-processamento do erro: limpa ruído e extrai a impressão digital."""

import re

from agent.schemas import Fingerprint, PreprocessedError

LIMIT = 4000
SERVICES = ("pedidos-api", "pagamentos-api", "estoque-worker", "auth-api")
_LIB_JAVA = ("java.", "javax.", "jdk.", "sun.", "org.springframework")
_FRAME_JAVA = re.compile(r"^\s*at\s+(?:[\w.$]+/)?([\w.$<>]+)\(.*\)\s*$")
_FRAME_PY = re.compile(r'^\s*File "([^"]+)", line \d+')
_LIB_PY = ("site-packages", "node_modules")
_EXCEPTION = re.compile(r"\b(\w*(?:Exception|Error|Killed))\b")


def _frame_kind(line: str) -> str | None:
    """Devolve 'lib', 'app' ou None (linha que não é frame)."""
    if _FRAME_JAVA.match(line):
        class_name = line.split("at ", 1)[1].lstrip()
        class_name = class_name.split("/", 1)[-1]
        return "lib" if class_name.startswith(_LIB_JAVA) else "app"
    python_frame = _FRAME_PY.match(line)
    if python_frame:
        file = python_frame.group(1)
        return "lib" if any(prefix in file for prefix in _LIB_PY) else "app"
    return None


def _clear(text: str) -> tuple[list[str], str | None]:
    """Remove frames de biblioteca e repetidos; devolve linhas e o primeiro frame da aplicação."""
    output_value, first_item, seen_app, skip_code = [], None, False, False
    for line in text.splitlines():
        if skip_code and not _FRAME_PY.match(line) and line.startswith((" ", "\t")):
            skip_code = False
            continue
        skip_code = False
        kind = _frame_kind(line)
        if kind is None:
            seen_app = False
            output_value.append(line)
        elif kind == "lib":
            skip_code = bool(_FRAME_PY.match(line))
        elif not seen_app:
            seen_app = True
            first_item = first_item or line.strip().removeprefix("at ")
            output_value.append(line)
    return output_value, first_item


def preprocess(text: str, service: str | None = None) -> PreprocessedError:
    """Limpa o stack trace, limita a 4.000 caracteres e extrai a impressão digital."""
    lines, first_item = _clear(text)
    cleaned = "\n".join(lines)[:LIMIT]
    exception_value = _EXCEPTION.search(cleaned)
    finding = next((name for name in SERVICES if name in text), None)
    printout = Fingerprint(
        exception_value=exception_value.group(1) if exception_value else None,
        first_frame=first_item,
        service=service or finding,
    )
    return PreprocessedError(printout=printout, clean_text=cleaned)
