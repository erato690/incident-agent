import pytest

from agent.shop import ShopError, ShopSource, summarize_stats
from tests.fakes import http_client, response_json

SCENARIOS = [
    "banco_lento_com_deploy",
    "certificado_expirado",
    "deploy_com_bug",
    "env_var_faltando",
    "gateway_fora",
    "pool_esgotado",
    "rate_limit",
    "vazamento_memoria",
]
FIELDS = {
    "tabela",
    "servicos",
    "varreduras_sequenciais",
    "varreduras_por_indice",
    "reindexacao_em_andamento",
    "operacao_em_andamento",
    "ultimo_analyze",
    "inchaco_indice_pct",
}


def test_live_query_route_with_scenario_and_service():
    requests = []
    body = {
        "consulta": {"cenario": "pool_esgotado", "servico": "pedidos-api", "momento": "x"},
        "banco": "db-principal",
        "tabelas": [],
    }

    def respond(http_request):
        requests.append(http_request)
        return response_json(body)

    source = ShopSource.live("http://loja", "pool_esgotado", http_client(respond))
    assert source.database_stats("pedidos-api") == body
    assert requests[0].url.path == "/estatisticas_banco"
    assert dict(requests[0].url.params) == {"cenario": "pool_esgotado", "servico": "pedidos-api"}


def test_live_invalid_service_becomes_shop_error():
    source = ShopSource.live(
        "http://loja", "pool_esgotado", http_client(lambda _: response_json({"detail": "x"}, 422))
    )
    with pytest.raises(ShopError):
        source.database_stats("outra-api")


@pytest.mark.parametrize("service", ["pedidos-api", "estoque-worker"])
def test_recorded_filters_service_tables(service):
    result = ShopSource.recorded("banco_lento_com_deploy").database_stats(service)
    assert result["consulta"]["servico"] == service
    assert result["consulta"]["cenario"] == "banco_lento_com_deploy"
    assert result["banco"] == "db-principal"
    assert all(service in table["servicos"] for table in result["tabelas"])
    assert "estoque" in {table["tabela"] for table in result["tabelas"]}
    assert set(result["tabelas"][0]) == FIELDS


def test_recorded_stock_worker_has_no_orders_tables():
    tables = ShopSource.recorded("banco_lento_com_deploy").database_stats("estoque-worker")
    assert {t["tabela"] for t in tables["tabelas"]} == {"estoque", "reservas_estoque"}


@pytest.mark.parametrize("service", ["pagamentos-api", "auth-api"])
def test_recorded_service_without_database_returns_empty_tables(service):
    result = ShopSource.recorded("banco_lento_com_deploy").database_stats(service)
    assert result["tabelas"] == []
    assert result["consulta"]["servico"] == service


def test_recorded_without_key_returns_empty_tables():
    data = {"cenario": {"id": "x"}}
    result = ShopSource(data).database_stats("pedidos-api")
    assert result["tabelas"] == [] and result["banco"] is None
    assert result["consulta"]["servico"] == "pedidos-api"


@pytest.mark.parametrize("scenario", SCENARIOS)
def test_fixtures_only_slow_database_has_maintenance(scenario):
    body = ShopSource.recorded(scenario)._data["estatisticas_banco"]
    tables = body["tabelas"]
    operations = [t["operacao_em_andamento"] for t in tables]
    if scenario == "banco_lento_com_deploy":
        assert any(o and "REINDEX TABLE estoque" in o for o in operations)
        assert any(t["reindexacao_em_andamento"] for t in tables)
    else:
        assert not any(operations) and not any(t["reindexacao_em_andamento"] for t in tables)


@pytest.mark.parametrize("service", ["pedidos-api", "estoque-worker"])
def test_summary_highlights_reindex(service):
    result = ShopSource.recorded("banco_lento_com_deploy").database_stats(service)
    text = summarize_stats(result)
    assert "MANUTENÇÃO EM ANDAMENTO: REINDEX TABLE estoque na tabela estoque" in text
    assert "db-principal" in result["banco"] and "db-principal" in text
    assert "2248" in text and "38" in text and "41.0" in text
    assert "2026-10-08T15:47:00-03:00" in text


def test_normal_summary_does_not_highlight_maintenance():
    text = summarize_stats(ShopSource.recorded("pool_esgotado").database_stats("pedidos-api"))
    assert "MANUTENÇÃO" not in text and "pedidos" in text


def test_reindexing_summary_without_operation_still_highlights():
    table = {
        "tabela": "estoque",
        "servicos": ["pedidos-api"],
        "varreduras_sequenciais": 1,
        "varreduras_por_indice": 2,
        "reindexacao_em_andamento": True,
        "operacao_em_andamento": None,
        "ultimo_analyze": "a",
        "inchaco_indice_pct": 3.0,
    }
    result = {"consulta": {"servico": "s", "momento": "m"}, "banco": "db-principal"}
    text = summarize_stats({**result, "tabelas": [table]})
    assert "MANUTENÇÃO EM ANDAMENTO: REINDEX na tabela estoque" in text


def test_summary_without_tables():
    result = {"consulta": {"servico": "auth-api"}, "banco": "db-principal", "tabelas": []}
    text = summarize_stats(result)
    assert text == "Sem estatísticas de banco para auth-api (o serviço não usa o db-principal)."
