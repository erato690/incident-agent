"""Testes do construtor da base SQLite de incidentes (determinística, sem rede)."""

import sqlite3
from pathlib import Path

from agent.shop import KNOWN_TAGS
from scripts.build_sqlite import build


def _query(path: Path, sql: str) -> list[tuple]:
    with sqlite3.connect(path) as connection:
        return connection.execute(sql).fetchall()


def test_creates_three_tables(tmp_path):
    path = build(tmp_path / "i.db")
    tables = {t for (t,) in _query(path, "SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"servicos", "deploys", "incidentes"} <= tables


def test_four_services_with_database_and_dependency(tmp_path):
    path = build(tmp_path / "i.db")
    names = [n for (n,) in _query(path, "SELECT nome FROM servicos ORDER BY nome")]
    assert names == ["auth-api", "estoque-worker", "pagamentos-api", "pedidos-api"]
    dependency = _query(
        path, "SELECT dependencia_externa FROM servicos WHERE nome='pagamentos-api'"
    )
    assert dependency == [("PagaFácil",)]
    databases = _query(path, "SELECT nome FROM servicos WHERE banco='db-principal' ORDER BY nome")
    assert databases == [("estoque-worker",), ("pedidos-api",)]


def test_one_deploy_per_known_tag(tmp_path):
    path = build(tmp_path / "i.db")
    tags = {f"{s}/v{v}" for s, v in _query(path, "SELECT servico, versao FROM deploys")}
    assert tags == set(KNOWN_TAGS)


def test_eight_scenarios_as_october_incidents(tmp_path):
    path = build(tmp_path / "i.db")
    lines = _query(
        path, "SELECT cenario, inicio FROM incidentes WHERE cenario IS NOT NULL ORDER BY cenario"
    )
    assert len(lines) == 8
    assert all(start.startswith("2026-10") for _, start in lines)


def test_fictitious_history_jan_to_sep_with_pool_in_orders_api(tmp_path):
    path = build(tmp_path / "i.db")
    histories = _query(
        path, "SELECT inicio FROM incidentes WHERE cenario IS NULL AND inicio < '2026-10'"
    )
    assert len(histories) >= 14
    pool = _query(
        path,
        "SELECT COUNT(*) FROM incidentes WHERE servico='pedidos-api' AND categoria='pool_conexoes'",
    )
    assert pool[0][0] >= 2


def test_deterministic_and_rebuild_replaces(tmp_path):
    first_item = build(tmp_path / "a.db")
    query = "SELECT * FROM incidentes ORDER BY id"
    expected = _query(first_item, query)
    build(first_item)  # reconstrói sobre o arquivo existente
    assert _query(first_item, query) == expected
    assert _query(build(tmp_path / "b.db"), query) == expected
