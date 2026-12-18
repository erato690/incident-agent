"""Rename packages, modules, scripts and tests to English and rewrite internal imports.

One-off migration for decision R5. Run from the repository root:
    python scripts/rename/rename_modules.py
"""

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

MODULES = {
    "acoes": "actions",
    "agente_react": "react_agent",
    "avaliacao": "evaluation",
    "bateria": "message_suite",
    "conversa": "conversation",
    "ferramentas": "tools",
    "integrado": "integrated_agent",
    "loja": "shop",
    "mascara": "masking",
    "memoria": "memory",
    "moderacao": "moderation",
    "preprocessamento": "preprocessing",
    "qualidade": "quality",
    "rastreamento": "tracing",
    "recuperacao": "retrieval",
    "registro": "turn_log",
    "trajetoria": "trajectory",
}
MULTIAGENT = {
    "contratos": "contracts",
    "especialistas": "specialists",
    "grafo": "graph",
    "historico": "history",
    "topologia": "topology",
}
DOMAIN = {
    "consenso": "consensus",
    "testador": "tester",
    "parada": "stopping",
    "fidelidade": "fidelity",
    "revisao": "review",
}
APP = {"formatacao": "formatting"}
SCRIPTS = {
    "avaliar_langsmith": "evaluate_langsmith",
    "construir_indice": "build_index",
    "construir_sqlite": "build_sqlite",
    "gerar_diagramas": "generate_diagrams",
    "gravar_cenarios": "record_scenarios",
    "gravar_github": "record_github",
}
DIAGRAM_SCRIPTS = {"embutir_svgs": "embed_svgs"}
TESTS = {
    "test_acoes": "test_actions",
    "test_agente_react": "test_react_agent",
    "test_auditor_trajetoria": "test_auditor_trajectory",
    "test_auditor_veredito": "test_auditor_verdict",
    "test_avaliacao": "test_evaluation",
    "test_bateria_com_agente": "test_message_suite_with_agent",
    "test_bateria_com_memoria": "test_message_suite_with_memory",
    "test_bateria": "test_message_suite",
    "test_construir_sqlite": "test_build_sqlite",
    "test_conversa": "test_conversation",
    "test_conversas_paralelas": "test_parallel_conversations",
    "test_conversas": "test_conversations",
    "test_estatisticas_banco": "test_db_stats",
    "test_ferramenta_memoria": "test_memory_tool",
    "test_ferramentas": "test_tools",
    "test_integrado": "test_integrated_agent",
    "test_loja": "test_shop",
    "test_mascara": "test_masking",
    "test_memoria": "test_memory",
    "test_moderacao": "test_moderation",
    "test_multiagente_camadas": "test_multiagent_layers",
    "test_multiagente_fatia1": "test_multiagent_slice1",
    "test_pergunta_aberta": "test_open_question",
    "test_pipeline_com_agente": "test_pipeline_with_agent",
    "test_pipeline_com_memoria": "test_pipeline_with_memory",
    "test_pipeline_fase4": "test_pipeline_phase4",
    "test_pipeline_qualidade": "test_pipeline_quality",
    "test_preprocessamento": "test_preprocessing",
    "test_qualidade": "test_quality",
    "test_rastreamento": "test_tracing",
    "test_recuperacao": "test_retrieval",
    "test_registro": "test_turn_log",
    "test_roteamento": "test_routing",
    "test_trajetoria": "test_trajectory",
}


def git_mv(old: Path, new: Path) -> None:
    if old.exists():
        subprocess.run(["git", "mv", str(old), str(new)], cwd=ROOT, check=True)


def move_files() -> None:
    git_mv(ROOT / "agente", ROOT / "agent")
    git_mv(ROOT / "agent" / "multiagente", ROOT / "agent" / "multiagent")
    git_mv(ROOT / "agent" / "multiagent" / "dominio", ROOT / "agent" / "multiagent" / "domain")
    git_mv(ROOT / "scripts" / "diagramas", ROOT / "scripts" / "diagrams")
    groups = [
        (ROOT / "agent", MODULES),
        (ROOT / "agent" / "multiagent", MULTIAGENT),
        (ROOT / "agent" / "multiagent" / "domain", DOMAIN),
        (ROOT / "app", APP),
        (ROOT / "scripts", SCRIPTS),
        (ROOT / "scripts" / "diagrams", DIAGRAM_SCRIPTS),
        (ROOT / "tests", TESTS),
    ]
    for folder, mapping in groups:
        for old, new in mapping.items():
            git_mv(folder / f"{old}.py", folder / f"{new}.py")


def build_rules() -> list[tuple[re.Pattern[str], str]]:
    rules: list[tuple[re.Pattern[str], str]] = []
    for old, new in DOMAIN.items():
        rules.append(
            (
                re.compile(rf"\bagente\.multiagente\.dominio\.{old}\b"),
                f"agent.multiagent.domain.{new}",
            )
        )
    rules.append((re.compile(r"\bagente\.multiagente\.dominio\b"), "agent.multiagent.domain"))
    for old, new in MULTIAGENT.items():
        rules.append((re.compile(rf"\bagente\.multiagente\.{old}\b"), f"agent.multiagent.{new}"))
    rules.append((re.compile(r"\bagente\.multiagente\b"), "agent.multiagent"))
    for old, new in sorted(MODULES.items(), key=lambda kv: -len(kv[0])):
        rules.append((re.compile(rf"\bagente\.{old}\b"), f"agent.{new}"))
    for old, new in APP.items():
        rules.append((re.compile(rf"\bapp\.{old}\b"), f"app.{new}"))
    rules.append((re.compile(r"\bfrom agente\b"), "from agent"))
    rules.append((re.compile(r"\bimport agente\b"), "import agent"))
    rules.append(
        (
            re.compile(
                r"\bagente\.(auditor|config|github|pipeline|postmortem|prompts|schemas|sql)\b"
            ),
            r"agent.\1",
        )
    )
    # relative imports inside the multiagent package
    for old, new in {**MULTIAGENT, **DOMAIN}.items():
        rules.append((re.compile(rf"(from \.+){old}\b"), rf"\g<1>{new}"))
    return rules


def rewrite_sources() -> list[Path]:
    rules = build_rules()
    changed = []
    for folder in ("agent", "app", "scripts", "tests"):
        for path in (ROOT / folder).rglob("*.py"):
            text = path.read_text(encoding="utf-8")
            new = text
            for pattern, repl in rules:
                new = pattern.sub(repl, new)
            if new != text:
                path.write_text(new, encoding="utf-8")
                changed.append(path)
    return changed


if __name__ == "__main__":
    move_files()
    for path in rewrite_sources():
        print(path.relative_to(ROOT))
