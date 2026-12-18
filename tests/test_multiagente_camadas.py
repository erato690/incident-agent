"""Camadas: domínio e contratos não dependem de framework (langgraph, google.adk)."""

import ast
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parent.parent / "agente" / "multiagente"
ARQUIVOS = sorted((RAIZ / "dominio").rglob("*.py")) + [RAIZ / "contratos.py"]
PROIBIDOS = ("langgraph", "google.adk")


def _modulos_importados(arquivo: Path) -> list[str]:
    arvore = ast.parse(arquivo.read_text(encoding="utf-8"))
    modulos: list[str] = []
    for no in ast.walk(arvore):
        if isinstance(no, ast.Import):
            modulos.extend(alias.name for alias in no.names)
        elif isinstance(no, ast.ImportFrom) and no.module and no.level == 0:
            modulos.append(no.module)
    return modulos


@pytest.mark.parametrize("arquivo", ARQUIVOS, ids=lambda a: str(a.relative_to(RAIZ)))
def test_sem_framework(arquivo: Path) -> None:
    for modulo in _modulos_importados(arquivo):
        assert not modulo.startswith(PROIBIDOS), f"{arquivo} importa {modulo}"
