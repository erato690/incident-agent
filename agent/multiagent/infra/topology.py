"""Grafo de topologia dos sistemas em memória (vocabulário Backstage, sem LLM).

Montado em código a cada início de processo a partir das fontes somente leitura do projeto:
- `dados/incidentes.db` (tabela `servicos` e histórico de `incidentes WHERE cenario IS NULL` —
  as linhas com `cenario IS NOT NULL` são o gabarito dos 8 cenários e nunca entram);
- `dados_dummy/cenarios/*.json` (`estatisticas_banco` para tabelas/serviços e regex nos logs
  para relações `consumesApi` e `dependsOn`);
- `dados/documentos/*.md` (`FailureMode` -> `documentedIn`).

Nunca escreve em `dados/incidentes.db`.
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections import Counter, defaultdict, deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from agent.settings import get_settings

PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_DB_PATH = PROJECT_ROOT / "dados" / "incidentes.db"
DEFAULT_SCENARIOS_PATH = PROJECT_ROOT / "dados_dummy" / "cenarios"
DEFAULT_DOCS_PATH = PROJECT_ROOT / "dados" / "documentos"

# Mapeamento determinístico FailureMode -> runbook (dados/documentos/)
FAILURE_MODE_DOCUMENTS: dict[str, str] = {
    "pool_conexoes": "pool_conexoes_esgotado.md",
    "banco_lento": "reindexacao_bloqueio_tabela.md",
    "deploy_com_bug": "deploy_com_bug_rollback.md",
    "dependencia_externa": "gateway_externo_indisponivel.md",
    "rate_limit": "limite_requisicoes_dependencia.md",
    "certificado": "certificado_tls_expirado.md",
    "configuracao": "variavel_ambiente_faltando.md",
    "vazamento_memoria": "vazamento_memoria_oomkilled.md",
}

# Regras regex sobre os logs dos cenários para descobrir relações entre serviços/recursos
_LOG_RULES: tuple[tuple[str, re.Pattern[str], str, str, str], ...] = (
    (
        "pedidos-api",
        re.compile(r"POST\s+/pagamentos", re.IGNORECASE),
        "consumesApi",
        "pagamentos-api",
        "Component",
    ),
    (
        "pedidos-api",
        re.compile(r"auth-api.*validar token", re.IGNORECASE),
        "consumesApi",
        "auth-api",
        "Component",
    ),
    (
        "pagamentos-api",
        re.compile(r"POST\s+(?:https?://[^\s]+)?/v2/cobrancas", re.IGNORECASE),
        "dependsOn",
        "PagaFácil",
        "Resource",
    ),
    (
        "auth-api",
        re.compile(r"idp\.loja\.internal", re.IGNORECASE),
        "dependsOn",
        "idp.loja.internal",
        "Resource",
    ),
    (
        "pedidos-api",
        re.compile(r"estoque-reservas", re.IGNORECASE),
        "dependsOn",
        "fila estoque-reservas",
        "Resource",
    ),
    (
        "estoque-worker",
        re.compile(r"estoque-reservas", re.IGNORECASE),
        "dependsOn",
        "fila estoque-reservas",
        "Resource",
    ),
)


@dataclass(frozen=True)
class TopologyEntity:
    """Nó do grafo de topologia seguindo o vocabulário do catálogo do Backstage."""

    id: str
    kind: str  # Group | Component | Resource | Table | FailureMode | Document
    name: str
    attributes: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class TopologyRelation:
    """Aresta dirigida entre duas entidades da topologia."""

    origin: str
    kind: str  # ownerOf | dependsOn | consumesApi | hasPart | documentedIn | usesTable
    destination: str
    source: str


class TopologyGraph:
    """Grafo leve em memória para o Enriquecimento (travessia BFS em até N passos)."""

    def __init__(self) -> None:
        self.entities: dict[str, TopologyEntity] = {}
        self.relations: list[TopologyRelation] = []
        self._relation_keys: set[tuple[str, str, str]] = set()
        self._adj_out: dict[str, list[TopologyRelation]] = defaultdict(list)
        self._adj_in: dict[str, list[TopologyRelation]] = defaultdict(list)

    def add_entity(self, id_: str, kind: str, name: str, **attributes: Any) -> TopologyEntity:
        current = self.entities.get(id_)
        if current is not None:
            combined = {**current.attributes, **attributes}
            entity = TopologyEntity(
                id=id_, kind=current.kind, name=current.name, attributes=combined
            )
        else:
            entity = TopologyEntity(id=id_, kind=kind, name=name, attributes=dict(attributes))
        self.entities[id_] = entity
        return entity

    def add_relation(self, origin: str, kind: str, destination: str, source: str) -> None:
        key = (origin, kind, destination)
        if key in self._relation_keys:
            return
        self._relation_keys.add(key)
        rel = TopologyRelation(origin=origin, kind=kind, destination=destination, source=source)
        self.relations.append(rel)
        self._adj_out[origin].append(rel)
        self._adj_in[destination].append(rel)

    def neighborhood(self, entity_id: str, max_steps: int = 2) -> dict[str, Any]:
        """Retorna entidades e relações alcançáveis em até `max_steps` (BFS não dirigida)."""
        if entity_id not in self.entities:
            return {"root": entity_id, "found": False, "entities": [], "relations": []}

        visited: dict[str, int] = {entity_id: 0}
        queue: deque[tuple[str, int]] = deque([(entity_id, 0)])
        seen_rels: list[TopologyRelation] = []
        seen_keys: set[tuple[str, str, str]] = set()

        while queue:
            current, dist = queue.popleft()
            if dist >= max_steps:
                continue
            for rel in (*self._adj_out.get(current, ()), *self._adj_in.get(current, ())):
                key = (rel.origin, rel.kind, rel.destination)
                if key not in seen_keys:
                    seen_keys.add(key)
                    seen_rels.append(rel)
                neighbor = rel.destination if rel.origin == current else rel.origin
                if neighbor not in visited:
                    visited[neighbor] = dist + 1
                    queue.append((neighbor, dist + 1))

        entities = [self.entities[eid] for eid in visited if eid in self.entities]
        return {
            "root": entity_id,
            "found": True,
            "entities": entities,
            "relations": seen_rels,
        }

    def summarize_neighborhood(self, service: str | None, max_steps: int = 2) -> str:
        """Resumo textual compacto da vizinhança para injeção no estado/Tarefa."""
        if not service:
            services = sorted(e.name for e in self.entities.values() if e.kind == "Component")
            return f"Serviços catalogados na topologia: {', '.join(services)}."

        neighborhood_info = self.neighborhood(service, max_steps=max_steps)
        if not neighborhood_info["found"]:
            return f"Serviço '{service}' não encontrado no catálogo de topologia."

        root = self.entities[service]
        lines = [f"Topologia de {root.name} ({root.kind}):"]
        if root.attributes:
            info = ", ".join(
                f"{k}={v}" for k, v in root.attributes.items() if v not in (None, "", {})
            )
            if info:
                lines.append(f"- Atributos: {info}")
        for rel in neighborhood_info["relations"]:
            lines.append(f"- {rel.origin} --{rel.kind}--> {rel.destination} (fonte: {rel.source})")
        return "\n".join(lines)


def build_topology_graph(
    db_file: Path | str | None = None,
    scenarios_file_path: Path | str | None = None,
    docs_dir: Path | str | None = None,
) -> TopologyGraph:
    """Constrói o grafo de topologia completo a partir dos dados locais somente leitura.

    Sem argumento, os caminhos vêm de `Settings.paths` (`database`, `scenarios_dir`,
    `documents_dir`).
    """
    paths = get_settings().paths
    graph = TopologyGraph()
    db_path = Path(db_file or paths.database)
    scenarios_path = Path(scenarios_file_path or paths.scenarios_dir)
    docs_path = Path(docs_dir or paths.documents_dir)

    if db_path.exists():
        _load_sqlite(graph, db_path)

    if scenarios_path.exists():
        _load_scenarios(graph, scenarios_path)

    _load_failure_modes(graph, docs_path)
    return graph


def _load_sqlite(graph: TopologyGraph, db_path: Path) -> None:
    """Carrega `servicos` e contagens históricas de `incidentes WHERE cenario IS NULL`."""
    with sqlite3.connect(f"file:{db_path}?mode=ro", uri=True) as con:
        con.row_factory = sqlite3.Row
        history_by_service: dict[str, Counter[str]] = defaultdict(Counter)
        for row in con.execute("SELECT servico, categoria FROM incidentes WHERE cenario IS NULL"):
            history_by_service[row["servico"]][row["categoria"]] += 1

        for row in con.execute(
            "SELECT nome, time, linguagem, banco, dependencia_externa FROM servicos"
        ):
            name = row["nome"]
            time = row["time"]
            database = row["banco"]
            ext_dependency = row["dependencia_externa"]
            hist = dict(sorted(history_by_service.get(name, Counter()).items()))

            graph.add_entity(time, "Group", time)
            graph.add_entity(
                name,
                "Component",
                name,
                time=time,
                language=row["linguagem"],
                incident_history=hist,
            )
            graph.add_relation(time, "ownerOf", name, source="servicos")

            if database:
                graph.add_entity(database, "Resource", database, resource_kind="database")
                graph.add_relation(name, "dependsOn", database, source="servicos")

            if ext_dependency:
                graph.add_entity(
                    ext_dependency, "Resource", ext_dependency, resource_kind="external_dependency"
                )
                graph.add_relation(name, "dependsOn", ext_dependency, source="servicos")


def _load_scenarios(graph: TopologyGraph, scenarios_path: Path) -> None:
    """Extrai tabelas (`estatisticas_banco`) e chamadas de rede (`logs`) via regex."""
    for file in sorted(scenarios_path.glob("*.json")):
        data = json.loads(file.read_text(encoding="utf-8"))

        # 1. Tabelas do banco e serviços que usam cada tabela
        stats = data.get("estatisticas_banco") or {}
        database = stats.get("banco")
        if database:
            graph.add_entity(database, "Resource", database, resource_kind="database")
            for tab in stats.get("tabelas") or []:
                tab_name = tab.get("tabela")
                if not tab_name:
                    continue
                graph.add_entity(tab_name, "Table", tab_name, database=database)
                graph.add_relation(database, "hasPart", tab_name, source="estatisticas_banco")
                for svc in tab.get("servicos") or []:
                    if svc in graph.entities:
                        graph.add_relation(svc, "usesTable", tab_name, source="estatisticas_banco")

        # 2. Relações descobertas nos logs dos cenários (regex, sem LLM)
        logs_block = data.get("logs") or {}
        log_list = logs_block.get("logs", []) if isinstance(logs_block, dict) else logs_block
        logs_by_service: dict[str, list[str]] = defaultdict(list)
        for item in log_list:
            svc = item.get("servico")
            msg = item.get("mensagem") or ""
            if svc and msg:
                logs_by_service[svc].append(msg)

        for origin, pattern, relation_kind, destination, dest_kind in _LOG_RULES:
            if any(pattern.search(msg) for msg in logs_by_service.get(origin, ())):
                if destination not in graph.entities:
                    graph.add_entity(destination, dest_kind, destination)
                graph.add_relation(origin, relation_kind, destination, source="logs")

    # estoque-worker também depende da fila estoque-reservas (config.py / diff env_var_faltando)
    if "fila estoque-reservas" in graph.entities and "estoque-worker" in graph.entities:
        graph.add_relation(
            "estoque-worker", "dependsOn", "fila estoque-reservas", source="config_diff"
        )


def _load_failure_modes(graph: TopologyGraph, docs_path: Path) -> None:
    """Mapeia cada FailureMode para o respectivo runbook existente em `dados/documentos/`."""
    for failure_mode, file in FAILURE_MODE_DOCUMENTS.items():
        if not docs_path.exists() or (docs_path / file).exists():
            graph.add_entity(failure_mode, "FailureMode", failure_mode)
            graph.add_entity(file, "Document", file)
            graph.add_relation(failure_mode, "documentedIn", file, source="documentos")
