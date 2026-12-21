"""Arquitetura: quem pode importar quem dentro de `agent/multiagent/` (um só lugar).

As regras usam o PyTestArch (estilo ArchUnit): o grafo de imports vem do código-fonte, com as
bibliotecas externas incluídas (`exclude_external_libraries=False`), então `import langgraph`
dentro do domínio aparece como aresta e reprova o teste.

- `domain/`: regras puras; só stdlib, pydantic, contratos e outros módulos do domínio. A fonte de
  dados entra pela porta `LogSource` de `contracts.py`; nada da raiz de `agent/` (kernel
  compartilhado com a Etapa 1) é importado.
- `contracts.py`: só stdlib, pydantic e `agent.schemas`.
- `adapters/<framework>/`: podem importar domínio e contratos, nunca outro framework, salvo as
  arestas de `ALLOWED_ADAPTER_EDGES`, cada uma presa a um módulo: só `a2a/server.py` compõe as duas
  implementações do Testador e só `langgraph/tester/client.py` conversa pelo cliente A2A. O ADK não
  importa ninguém.
- `infra/`: acesso a dados; não importa adaptadores.

Fica em `ast` só a regra "todo arquivo pertence a uma camada": ela olha a árvore de arquivos, não
os imports, e o PyTestArch não expressa isso.
"""

import re
import sys
from pathlib import Path

import pytest
from pytestarch import EvaluableArchitecture, Rule, get_evaluable_architecture

ROOT = Path(__file__).resolve().parent.parent
PACKAGE = ROOT / "agent" / "multiagent"

# O PyTestArch nomeia os módulos com o nome do diretório raiz como prefixo.
TOP = f"{ROOT.name}.agent"
MULTI = f"{TOP}.multiagent"
DOMAIN = f"{MULTI}.domain"
CONTRACTS = f"{MULTI}.contracts"
INFRA = f"{MULTI}.infra"
ADAPTERS = f"{MULTI}.adapters"

STDLIB = sorted(sys.stdlib_module_names)
THIRD_PARTY_OK = ["pydantic"]
DOMAIN_ALLOWED = [CONTRACTS]
CONTRACTS_ALLOWED = [f"{TOP}.schemas"]

FORBIDDEN_FRAMEWORKS = ["langgraph", "google.adk", "a2a", "fastapi", "sqlite3"]
LANGCHAIN_REGEX = r"^langchain(_[^.]*)?(\..*)?$"


@pytest.fixture(scope="module")
def evaluable() -> EvaluableArchitecture:
    return get_evaluable_architecture(
        str(ROOT), str(ROOT / "agent"), exclude_external_libraries=False
    )


def _within(names: list[str]) -> str:
    """Regex que casa cada módulo da lista e seus submódulos (sub_modules exclui o próprio)."""
    return "^(" + "|".join(re.escape(n) for n in names) + r")(\..*)?$"


def _only_allowed(subject: str, allowed: list[str], evaluable: EvaluableArchitecture) -> None:
    # O PyTestArch ignora a regra quando o conjunto permitido contém o próprio sujeito; por isso
    # `allowed` nunca pode incluir `subject` (ver `_domain_siblings`).
    (
        Rule()
        .modules_that()
        .are_named(subject)
        .should_not()
        .import_modules_except_modules_that()
        .have_name_matching(_within([*STDLIB, *THIRD_PARTY_OK, *allowed]))
        .assert_applies(evaluable)
    )


def _modules_in(directory: Path) -> list[str]:
    files = sorted(directory.rglob("*.py"))
    return [".".join([ROOT.name, *f.relative_to(ROOT).with_suffix("").parts]) for f in files]


def _domain_siblings(subject: str) -> list[str]:
    return [m for m in _modules_in(PACKAGE / "domain") if m != subject]


def _never_import(subject: str, forbidden: list[str], evaluable: EvaluableArchitecture) -> None:
    (
        Rule()
        .modules_that()
        .have_name_matching(_within([subject]))
        .should_not()
        .import_modules_that()
        .have_name_matching(_within(forbidden))
        .assert_applies(evaluable)
    )


@pytest.mark.parametrize("module", _modules_in(PACKAGE / "domain"))
def test_domain_imports_only_allowed_modules(module: str, evaluable: EvaluableArchitecture) -> None:
    allowed = [*_domain_siblings(module), *DOMAIN_ALLOWED]
    _only_allowed(module, allowed, evaluable)


def test_domain_has_no_framework_or_outer_layer(evaluable: EvaluableArchitecture) -> None:
    _never_import(DOMAIN, [*FORBIDDEN_FRAMEWORKS, ADAPTERS, INFRA], evaluable)
    (
        Rule()
        .modules_that()
        .have_name_matching(_within([DOMAIN]))
        .should_not()
        .import_modules_that()
        .have_name_matching(LANGCHAIN_REGEX)
        .assert_applies(evaluable)
    )


def test_contracts_import_only_allowed_modules(evaluable: EvaluableArchitecture) -> None:
    _only_allowed(CONTRACTS, CONTRACTS_ALLOWED, evaluable)


def test_infra_does_not_import_adapters(evaluable: EvaluableArchitecture) -> None:
    _never_import(INFRA, [ADAPTERS], evaluable)


def _frameworks() -> list[str]:
    adapters = PACKAGE / "adapters"
    return sorted(p.name for p in adapters.iterdir() if p.is_dir() and p.name != "__pycache__")


# Único lugar onde um adaptador pode importar outro: quem fala com quem no Testador.
ALLOWED_ADAPTER_EDGES = {"a2a": {"langgraph", "adk"}, "langgraph": {"a2a"}}


def _adapter_modules_except(framework: str, *keep: str) -> list[str]:
    modules = _modules_in(PACKAGE / "adapters" / framework)
    return [m for m in modules if m.removeprefix(f"{ROOT.name}.") not in keep]


def test_only_the_a2a_server_imports_the_tester_implementations(
    evaluable: EvaluableArchitecture,
) -> None:
    others = [f"{ADAPTERS}.langgraph", f"{ADAPTERS}.adk"]
    server = "agent.multiagent.adapters.a2a.server"
    for module in _adapter_modules_except("a2a", server):
        _never_import(module, others, evaluable)


def test_only_the_tester_client_imports_the_a2a_adapter(evaluable: EvaluableArchitecture) -> None:
    client = "agent.multiagent.adapters.langgraph.tester.client"
    for module in _adapter_modules_except("langgraph", client):
        _never_import(module, [f"{ADAPTERS}.a2a"], evaluable)


@pytest.mark.parametrize("framework", _frameworks())
def test_adapter_does_not_import_another_framework(
    framework: str, evaluable: EvaluableArchitecture
) -> None:
    allowed = ALLOWED_ADAPTER_EDGES.get(framework, set())
    others = [f"{ADAPTERS}.{f}" for f in _frameworks() if f != framework and f not in allowed]
    if not others:
        pytest.skip("só há um framework em adapters/")
    _never_import(f"{ADAPTERS}.{framework}", others, evaluable)


def test_every_python_file_is_covered() -> None:
    # Regra em ast/filesystem: o PyTestArch não enxerga arquivos fora de uma camada.
    layers = (PACKAGE / "domain", PACKAGE / "infra", PACKAGE / "adapters")
    loose = {
        f
        for f in PACKAGE.rglob("*.py")
        if f.parent != PACKAGE and not any(f.is_relative_to(layer) for layer in layers)
    }
    assert not loose, f"arquivos fora de qualquer camada: {sorted(map(str, loose))}"
