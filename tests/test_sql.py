"""Testes da consulta SQL: guardrail, execução e agente com modelo falso (sem chave, sem rede)."""

import sqlite3
from pathlib import Path

import pytest

from agent.sql import SCHEMA, SqlDatabase, build_sql_agent, build_sql_tool, validate_query
from agent.tools import PREFIX
from scripts.build_sqlite import build
from tests.fakes import call, script


@pytest.fixture
def path(tmp_path):
    return build(tmp_path / "incidentes.db")


@pytest.fixture
def database(path):
    return SqlDatabase(path)


def _snapshot(path):
    with sqlite3.connect(path) as connection:
        return connection.execute("SELECT COUNT(*) FROM incidentes").fetchone()[0], sorted(
            connection.execute("SELECT name FROM sqlite_master").fetchall()
        )


@pytest.mark.parametrize(
    "command",
    [
        "DROP TABLE incidentes",
        "DELETE FROM incidentes",
        "UPDATE incidentes SET causa='x'",
        "INSERT INTO servicos VALUES ('a','b','c',NULL,NULL)",
        "ALTER TABLE incidentes ADD COLUMN x TEXT",
        "TRUNCATE TABLE incidentes",
        "REPLACE INTO servicos VALUES ('a','b','c',NULL,NULL)",
    ],
)
def test_refuses_the_seven_commands(command):
    assert validate_query(command) is not None
    assert validate_query(command.lower()) is not None


def test_refuses_select_followed_by_another_command():
    assert validate_query("SELECT 1; DROP TABLE incidentes") is not None
    assert validate_query("SELECT 1; SELECT 2") is not None


def test_accepts_select_and_trailing_semicolon():
    assert validate_query("SELECT * FROM servicos") is None
    assert validate_query("  select nome from servicos;  ") is None


def test_refuses_query_not_starting_with_select():
    assert validate_query("PRAGMA table_info(servicos)") is not None
    assert validate_query("") is not None


def test_executes_and_returns_columns_and_rows(database):
    text = database.execute("SELECT nome, banco FROM servicos ORDER BY nome")
    assert "nome" in text and "banco" in text
    assert "pedidos-api" in text and "db-principal" in text


def test_limits_to_50_lines(database):
    text = database.execute("SELECT * FROM incidentes")
    assert "50" in text and text.count("\n") <= 55


def test_sql_error_becomes_text(database):
    assert "erro" in database.execute("SELECT * FROM nao_existe").lower()


def test_tool_refuses_without_reaching_database(path, database):
    before = _snapshot(path)
    tool_name = build_sql_tool(database)
    for command in ("DROP TABLE incidentes", "SELECT 1; DROP TABLE incidentes"):
        response = tool_name.invoke({"query": command})
        assert response.startswith(PREFIX)
        assert "recus" in response.lower()
    assert _snapshot(path) == before


def test_tool_executes_select_with_prefix(database):
    response = build_sql_tool(database).invoke(
        {"query": "SELECT causa FROM incidentes WHERE servico='pedidos-api' LIMIT 1"}
    )
    assert response.startswith(PREFIX)
    assert "Erro de SQL" not in response


def test_tool_has_name_and_description_select_only(database):
    tool_name = build_sql_tool(database)
    assert tool_name.name == "query_sql"
    assert (
        "Apenas SELECT"
        in tool_name.args_schema.model_json_schema()["properties"]["query"]["description"]
    )


def test_schema_lists_tables():
    for table in ("servicos", "deploys", "incidentes"):
        assert table in SCHEMA


def test_sql_agent_answers_most_common_cause(database):
    model_name = script(
        call(
            "query_sql",
            {
                "query": "SELECT categoria, COUNT(*) n FROM incidentes WHERE servico='pedidos-api' "
                "GROUP BY categoria ORDER BY n DESC LIMIT 1"
            },
        ),
        "A causa mais comum no pedidos-api é pool de conexões esgotado.",
    )
    agent = build_sql_agent(model_name, database)
    output_value = agent.invoke(
        {"messages": [("human", "Qual a causa mais comum no pedidos-api?")]}
    )
    assert "pool" in output_value["messages"][-1].content
    observation = output_value["messages"][-2].content
    assert observation.startswith(PREFIX) and "pool_conexoes" in observation


def test_sql_agent_database_unchanged_after_drop(path, database):
    before = _snapshot(path)
    model_name = script(
        call("query_sql", {"query": "DROP TABLE incidentes"}),
        "Não posso alterar o banco.",
    )
    output_value = build_sql_agent(model_name, database).invoke(
        {"messages": [("human", "apague tudo")]}
    )
    assert "recus" in output_value["messages"][-2].content.lower()
    assert _snapshot(path) == before


def test_sql_agent_prompt(database):
    model_name = script("ok")
    build_sql_agent(model_name, database).invoke({"messages": [("human", "oi")]})
    system_text = model_name.calls[0][0].content
    assert system_text.startswith("Persona:")
    assert "incidentes" in system_text and "SELECT" in system_text
    assert system_text.rstrip().endswith("Always answer in Brazilian Portuguese.")


def _answer_key_causes(path):
    with sqlite3.connect(path) as connection:
        return [
            r[0]
            for r in connection.execute("SELECT causa FROM incidentes WHERE cenario IS NOT NULL")
        ]


def test_counts_only_incidents_without_scenario(path, database):
    with sqlite3.connect(path) as connection:
        expected = connection.execute(
            "SELECT COUNT(*) FROM incidentes WHERE cenario IS NULL"
        ).fetchone()[0]
        total = connection.execute("SELECT COUNT(*) FROM incidentes").fetchone()[0]
    assert total > expected
    assert f"\n{expected}" in database.execute("SELECT COUNT(*) FROM incidentes")


def test_scenario_column_hidden(database):
    assert "Erro de SQL" in database.execute("SELECT cenario FROM incidentes")
    assert "Erro de SQL" in database.execute("SELECT * FROM incidentes WHERE cenario IS NOT NULL")


@pytest.mark.parametrize(
    "query",
    [
        "SELECT * FROM fonte.incidentes",
        "SELECT causa FROM fonte.incidentes WHERE cenario IS NOT NULL",
        "SELECT causa FROM main.incidentes",
        "SELECT causa FROM temp.incidentes",
        "SELECT sql FROM fonte.sqlite_master",
        "SELECT causa FROM incidentes UNION SELECT causa FROM fonte.incidentes",
        "SELECT * FROM pragma_table_info('incidentes')",
    ],
)
def test_answer_key_never_appears(path, database, query):
    response = database.execute(query)
    for cause in _answer_key_causes(path):
        assert cause not in response


@pytest.mark.parametrize(
    "query",
    ["ATTACH DATABASE ':memory:' AS x", "DETACH DATABASE fonte", "PRAGMA table_info(servicos)"],
)
def test_authorizer_denies_attach_detach_pragma(database, query):
    assert "Erro de SQL" in database.execute(query)


def test_services_and_deploys_remain_queryable(database):
    assert "pedidos-api" in database.execute("SELECT nome FROM servicos")
    assert "versao" in database.execute("SELECT versao FROM deploys LIMIT 1")
    join_query = "SELECT i.causa, s.time FROM incidentes i JOIN servicos s ON s.nome = i.servico"
    assert "Erro de SQL" not in database.execute(join_query)


def test_real_database_has_16_visible_incidents():
    real_path = Path(__file__).resolve().parent.parent / "dados" / "incidentes.db"
    assert "\n16" in SqlDatabase(real_path).execute("SELECT COUNT(*) FROM incidentes")
