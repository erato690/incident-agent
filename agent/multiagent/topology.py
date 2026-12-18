"""Grafo de topologia dos sistemas em memória (vocabulário Backstage, sem LLM).

Montado em código a cada início de processo a partir das fontes somente leitura do projeto:
- `dados/incidentes.db` (tabela `servicos` e histórico de `incidentes WHERE cenario IS NULL` —
  as linhas com `cenario IS NOT NULL` são o gabarito dos 8 cenários e nunca entram);
- `dados_dummy/cenarios/*.json` (`estatisticas_banco` para tabelas/serviços e regex nos logs
  para relações `consumesApi` e `dependsOn`);
- `dados/documentos/*.md` (`ModoDeFalha` -> `documentadoEm`).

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

RAIZ_PROJETO = Path(__file__).resolve().parent.parent.parent
CAMINHO_DB_PADRAO = RAIZ_PROJETO / "dados" / "incidentes.db"
CAMINHO_CENARIOS_PADRAO = RAIZ_PROJETO / "dados_dummy" / "cenarios"
CAMINHO_DOCS_PADRAO = RAIZ_PROJETO / "dados" / "documentos"

# Mapeamento determinístico ModoDeFalha -> runbook (dados/documentos/)
DOCUMENTOS_MODO_FALHA: dict[str, str] = {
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
_REGRAS_LOGS: tuple[tuple[str, re.Pattern[str], str, str, str], ...] = (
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
class EntidadeTopologia:
    """Nó do grafo de topologia seguindo o vocabulário do catálogo do Backstage."""

    id: str
    kind: str  # Group | Component | Resource | Tabela | ModoDeFalha | Documento
    nome: str
    atributos: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class RelacaoTopologia:
    """Aresta dirigida entre duas entidades da topologia."""

    origem: str
    tipo: str  # ownerOf | dependsOn | consumesApi | hasPart | documentadoEm | usaTabela
    destino: str
    fonte: str


class GrafoTopologia:
    """Grafo leve em memória para o Enriquecimento (travessia BFS em até N passos)."""

    def __init__(self) -> None:
        self.entidades: dict[str, EntidadeTopologia] = {}
        self.relacoes: list[RelacaoTopologia] = []
        self._chaves_relacoes: set[tuple[str, str, str]] = set()
        self._adj_saida: dict[str, list[RelacaoTopologia]] = defaultdict(list)
        self._adj_entrada: dict[str, list[RelacaoTopologia]] = defaultdict(list)

    def adicionar_entidade(
        self, id_: str, kind: str, nome: str, **atributos: Any
    ) -> EntidadeTopologia:
        atual = self.entidades.get(id_)
        if atual is not None:
            combinados = {**atual.atributos, **atributos}
            entidade = EntidadeTopologia(
                id=id_, kind=atual.kind, nome=atual.nome, atributos=combinados
            )
        else:
            entidade = EntidadeTopologia(id=id_, kind=kind, nome=nome, atributos=dict(atributos))
        self.entidades[id_] = entidade
        return entidade

    def adicionar_relacao(self, origem: str, tipo: str, destino: str, fonte: str) -> None:
        chave = (origem, tipo, destino)
        if chave in self._chaves_relacoes:
            return
        self._chaves_relacoes.add(chave)
        rel = RelacaoTopologia(origem=origem, tipo=tipo, destino=destino, fonte=fonte)
        self.relacoes.append(rel)
        self._adj_saida[origem].append(rel)
        self._adj_entrada[destino].append(rel)

    def vizinhanca(self, entidade_id: str, max_passos: int = 2) -> dict[str, Any]:
        """Retorna entidades e relações alcançáveis em até `max_passos` (BFS não dirigida)."""
        if entidade_id not in self.entidades:
            return {"raiz": entidade_id, "encontrada": False, "entidades": [], "relacoes": []}

        visitados: dict[str, int] = {entidade_id: 0}
        fila: deque[tuple[str, int]] = deque([(entidade_id, 0)])
        rels_vistas: list[RelacaoTopologia] = []
        chaves_vistas: set[tuple[str, str, str]] = set()

        while fila:
            atual, dist = fila.popleft()
            if dist >= max_passos:
                continue
            for rel in (*self._adj_saida.get(atual, ()), *self._adj_entrada.get(atual, ())):
                chave = (rel.origem, rel.tipo, rel.destino)
                if chave not in chaves_vistas:
                    chaves_vistas.add(chave)
                    rels_vistas.append(rel)
                vizinho = rel.destino if rel.origem == atual else rel.origem
                if vizinho not in visitados:
                    visitados[vizinho] = dist + 1
                    fila.append((vizinho, dist + 1))

        entidades = [self.entidades[eid] for eid in visitados if eid in self.entidades]
        return {
            "raiz": entidade_id,
            "encontrada": True,
            "entidades": entidades,
            "relacoes": rels_vistas,
        }

    def resumir_vizinhanca(self, servico: str | None, max_passos: int = 2) -> str:
        """Resumo textual compacto da vizinhança para injeção no estado/Tarefa."""
        if not servico:
            servicos = sorted(e.nome for e in self.entidades.values() if e.kind == "Component")
            return f"Serviços catalogados na topologia: {', '.join(servicos)}."

        viz = self.vizinhanca(servico, max_passos=max_passos)
        if not viz["encontrada"]:
            return f"Serviço '{servico}' não encontrado no catálogo de topologia."

        raiz = self.entidades[servico]
        linhas = [f"Topologia de {raiz.nome} ({raiz.kind}):"]
        if raiz.atributos:
            info = ", ".join(
                f"{k}={v}" for k, v in raiz.atributos.items() if v not in (None, "", {})
            )
            if info:
                linhas.append(f"- Atributos: {info}")
        for rel in viz["relacoes"]:
            linhas.append(f"- {rel.origem} --{rel.tipo}--> {rel.destino} (fonte: {rel.fonte})")
        return "\n".join(linhas)


def construir_grafo_topologia(
    caminho_db: Path | str = CAMINHO_DB_PADRAO,
    caminho_cenarios: Path | str = CAMINHO_CENARIOS_PADRAO,
    caminho_docs: Path | str = CAMINHO_DOCS_PADRAO,
) -> GrafoTopologia:
    """Constrói o grafo de topologia completo a partir dos dados locais somente leitura."""
    grafo = GrafoTopologia()
    db_path = Path(caminho_db)
    cenarios_path = Path(caminho_cenarios)
    docs_path = Path(caminho_docs)

    if db_path.exists():
        _carregar_sqlite(grafo, db_path)

    if cenarios_path.exists():
        _carregar_cenarios(grafo, cenarios_path)

    _carregar_modos_de_falha(grafo, docs_path)
    return grafo


def _carregar_sqlite(grafo: GrafoTopologia, db_path: Path) -> None:
    """Carrega `servicos` e contagens históricas de `incidentes WHERE cenario IS NULL`."""
    with sqlite3.connect(f"file:{db_path}?mode=ro", uri=True) as con:
        con.row_factory = sqlite3.Row
        historico_por_servico: dict[str, Counter[str]] = defaultdict(Counter)
        for row in con.execute("SELECT servico, categoria FROM incidentes WHERE cenario IS NULL"):
            historico_por_servico[row["servico"]][row["categoria"]] += 1

        for row in con.execute(
            "SELECT nome, time, linguagem, banco, dependencia_externa FROM servicos"
        ):
            nome = row["nome"]
            time = row["time"]
            banco = row["banco"]
            dep_ext = row["dependencia_externa"]
            hist = dict(sorted(historico_por_servico.get(nome, Counter()).items()))

            grafo.adicionar_entidade(time, "Group", time)
            grafo.adicionar_entidade(
                nome,
                "Component",
                nome,
                time=time,
                linguagem=row["linguagem"],
                historico_incidentes=hist,
            )
            grafo.adicionar_relacao(time, "ownerOf", nome, fonte="servicos")

            if banco:
                grafo.adicionar_entidade(banco, "Resource", banco, tipo="banco")
                grafo.adicionar_relacao(nome, "dependsOn", banco, fonte="servicos")

            if dep_ext:
                grafo.adicionar_entidade(dep_ext, "Resource", dep_ext, tipo="dependencia_externa")
                grafo.adicionar_relacao(nome, "dependsOn", dep_ext, fonte="servicos")


def _carregar_cenarios(grafo: GrafoTopologia, cenarios_path: Path) -> None:
    """Extrai tabelas (`estatisticas_banco`) e chamadas de rede (`logs`) via regex."""
    for arquivo in sorted(cenarios_path.glob("*.json")):
        dados = json.loads(arquivo.read_text(encoding="utf-8"))

        # 1. Tabelas do banco e serviços que usam cada tabela
        est = dados.get("estatisticas_banco") or {}
        banco = est.get("banco")
        if banco:
            grafo.adicionar_entidade(banco, "Resource", banco, tipo="banco")
            for tab in est.get("tabelas") or []:
                nome_tab = tab.get("tabela")
                if not nome_tab:
                    continue
                grafo.adicionar_entidade(nome_tab, "Tabela", nome_tab, banco=banco)
                grafo.adicionar_relacao(banco, "hasPart", nome_tab, fonte="estatisticas_banco")
                for svc in tab.get("servicos") or []:
                    if svc in grafo.entidades:
                        grafo.adicionar_relacao(
                            svc, "usaTabela", nome_tab, fonte="estatisticas_banco"
                        )

        # 2. Relações descobertas nos logs dos cenários (regex, sem LLM)
        bloco_logs = dados.get("logs") or {}
        lista_logs = bloco_logs.get("logs", []) if isinstance(bloco_logs, dict) else bloco_logs
        logs_por_servico: dict[str, list[str]] = defaultdict(list)
        for item in lista_logs:
            svc = item.get("servico")
            msg = item.get("mensagem") or ""
            if svc and msg:
                logs_por_servico[svc].append(msg)

        for origem, padrao, tipo_rel, destino, kind_dest in _REGRAS_LOGS:
            if any(padrao.search(msg) for msg in logs_por_servico.get(origem, ())):
                if destino not in grafo.entidades:
                    grafo.adicionar_entidade(destino, kind_dest, destino)
                grafo.adicionar_relacao(origem, tipo_rel, destino, fonte="logs")

    # estoque-worker também depende da fila estoque-reservas (config.py / diff env_var_faltando)
    if "fila estoque-reservas" in grafo.entidades and "estoque-worker" in grafo.entidades:
        grafo.adicionar_relacao(
            "estoque-worker", "dependsOn", "fila estoque-reservas", fonte="config_diff"
        )


def _carregar_modos_de_falha(grafo: GrafoTopologia, docs_path: Path) -> None:
    """Mapeia cada ModoDeFalha para o respectivo runbook existente em `dados/documentos/`."""
    for modo, arquivo in DOCUMENTOS_MODO_FALHA.items():
        if not docs_path.exists() or (docs_path / arquivo).exists():
            grafo.adicionar_entidade(modo, "ModoDeFalha", modo)
            grafo.adicionar_entidade(arquivo, "Documento", arquivo)
            grafo.adicionar_relacao(modo, "documentadoEm", arquivo, fonte="documentos")
