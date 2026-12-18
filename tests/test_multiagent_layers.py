"""Camadas: domínio e contratos não dependem de framework (langgraph, google.adk)."""

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent / "agent" / "multiagent"
FILES = sorted((ROOT / "domain").rglob("*.py")) + [ROOT / "contracts.py"]
FORBIDDEN = ("langgraph", "google.adk")


def _imported_modules(file: Path) -> list[str]:
    tree = ast.parse(file.read_text(encoding="utf-8"))
    modules: list[str] = []
    for no in ast.walk(tree):
        if isinstance(no, ast.Import):
            modules.extend(alias.name for alias in no.names)
        elif isinstance(no, ast.ImportFrom) and no.module and no.level == 0:
            modules.append(no.module)
    return modules


@pytest.mark.parametrize("file", FILES, ids=lambda a: str(a.relative_to(ROOT)))
def test_without_framework(file: Path) -> None:
    for module in _imported_modules(file):
        assert not module.startswith(FORBIDDEN), f"{file} importa {module}"
