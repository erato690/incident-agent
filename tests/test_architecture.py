"""Arquitetura: quem pode importar quem dentro de `agent/multiagent/` (um só lugar).

- `domain/`: regras puras; só stdlib, pydantic, contratos, outros módulos do domínio e a lista
  explícita `DOMAIN_ALLOWED` (helpers do projeto que o domínio já usa).
- `contracts.py`: só stdlib, pydantic e `agent.schemas`.
- `adapters/<framework>/`: podem importar domínio e contratos, nunca outro framework.
- `infra/`: acesso a dados; não importa adaptadores.
"""

import ast
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PACKAGE = ROOT / "agent" / "multiagent"
STDLIB = set(sys.stdlib_module_names)
THIRD_PARTY_OK = ("pydantic",)
DOMAIN_ALLOWED = ("agent.multiagent.contracts", "agent.auditor", "agent.shop")
CONTRACTS_ALLOWED = ("agent.schemas",)

Check = Callable[[str], bool]


@dataclass(frozen=True)
class Import:
    module: str
    line: int


def _module_name(file: Path) -> str:
    parts = list(file.relative_to(ROOT).with_suffix("").parts)
    return ".".join(parts[:-1] if parts[-1] == "__init__" else parts)


def _package_of(file: Path) -> str:
    name = _module_name(file)
    return name if file.name == "__init__.py" else name.rpartition(".")[0]


def _resolve_relative(file: Path, level: int, module: str | None) -> str:
    base = _package_of(file).split(".")
    base = base[: len(base) - (level - 1)]
    return ".".join([*base, *([module] if module else [])])


def imports_of(file: Path) -> list[Import]:
    """Todo import do arquivo, com import relativo resolvido para o nome absoluto."""
    found: list[Import] = []
    for node in ast.walk(ast.parse(file.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found.extend(Import(alias.name, node.lineno) for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            module = (
                _resolve_relative(file, node.level, node.module)
                if node.level
                else (node.module or "")
            )
            found.append(Import(module, node.lineno))
            if node.level and not node.module:
                found.extend(Import(f"{module}.{a.name}", node.lineno) for a in node.names)
    return found


def _under(module: str, prefix: str) -> bool:
    return module == prefix or module.startswith(prefix + ".")


def _is_stdlib_or_ok(module: str) -> bool:
    top = module.split(".")[0]
    return top in STDLIB or top in THIRD_PARTY_OK


def _domain_violation(module: str) -> bool:
    if _is_stdlib_or_ok(module) or _under(module, "agent.multiagent.domain"):
        return False
    return not any(_under(module, allowed) for allowed in DOMAIN_ALLOWED)


def _contracts_violation(module: str) -> bool:
    if _is_stdlib_or_ok(module):
        return False
    return not any(_under(module, allowed) for allowed in CONTRACTS_ALLOWED)


def _infra_violation(module: str) -> bool:
    return _under(module, "agent.multiagent.adapters")


def _adapter_violation(file: Path) -> Check:
    own = ".".join(_module_name(file).split(".")[:4])  # agent.multiagent.adapters.<framework>

    def check(module: str) -> bool:
        return _under(module, "agent.multiagent.adapters") and not _under(module, own)

    return check


def _rules() -> list[tuple[Path, str, Check]]:
    rules: list[tuple[Path, str, Check]] = []
    for file in sorted((PACKAGE / "domain").rglob("*.py")):
        rules.append((file, "domain", _domain_violation))
    rules.append((PACKAGE / "contracts.py", "contracts", _contracts_violation))
    for file in sorted((PACKAGE / "infra").rglob("*.py")):
        rules.append((file, "infra", _infra_violation))
    for file in sorted((PACKAGE / "adapters").rglob("*.py")):
        if file.parent.name != "adapters":
            rules.append((file, "adapter", _adapter_violation(file)))
    return rules


def _violations(file: Path, is_violation: Check) -> list[str]:
    rel = file.relative_to(ROOT)
    return [
        f"{rel}:{i.line} importa {i.module}" for i in imports_of(file) if is_violation(i.module)
    ]


@pytest.mark.parametrize(
    ("file", "layer", "is_violation"),
    _rules(),
    ids=lambda v: str(v.relative_to(PACKAGE)) if isinstance(v, Path) else "",
)
def test_layer_imports(file: Path, layer: str, is_violation: Check) -> None:
    violations = _violations(file, is_violation)
    assert not violations, f"camada {layer} com import proibido:\n" + "\n".join(violations)


def test_every_python_file_is_covered() -> None:
    covered = {file for file, _, _ in _rules()}
    loose = {
        f
        for f in PACKAGE.rglob("*.py")
        if f not in covered and f.parent not in (PACKAGE, PACKAGE / "adapters")
    }
    assert not loose, f"arquivos fora de qualquer camada: {sorted(map(str, loose))}"


def test_relative_imports_are_resolved() -> None:
    file = PACKAGE / "domain" / "stopping.py"
    assert _resolve_relative(file, 2, "adapters") == "agent.multiagent.adapters"
    assert _resolve_relative(file, 1, None) == "agent.multiagent.domain"
