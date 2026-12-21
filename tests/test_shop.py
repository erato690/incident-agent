"""FonteLoja (gravada e ao vivo, contrato 1.0.0) e resumos de logs, métricas e deploys."""

import json
from pathlib import Path

import httpx
import pytest

from agent.settings import reset_settings_cache
from agent.shop import (
    ShopError,
    ShopSource,
    default_source,
    summarize_deploys,
    summarize_logs,
    summarize_metrics,
)

ROOT = Path(__file__).parent / "dados"
DATA = json.loads((ROOT / "cenario_teste.json").read_text(encoding="utf-8"))


@pytest.fixture
def source():
    return ShopSource.recorded("cenario_teste", root=ROOT)


def test_logs_filter_by_service_and_bring_total(source):
    result = source.logs("pagamentos-api")
    assert result["total"] == 5 and result["truncado"] is False
    assert {turn_log["servico"] for turn_log in result["logs"]} == {"pagamentos-api"}


def test_logs_filter_by_level_ignoring_case(source):
    assert source.logs("pagamentos-api", level_name="error")["total"] == 3


def test_filtered_metrics_and_deploys(source):
    assert len(source.metrics("pagamentos-api")) == 2
    assert [
        series_item["metrica"] for series_item in source.metrics("pagamentos-api", "erros_5xx")
    ] == ["erros_5xx"]
    assert [deploy["tag"] for deploy in source.deploys("pagamentos-api")] == [
        "pagamentos-api/v2.14.0"
    ]
    assert len(source.deploys()) == 2


def test_unknown_metric_in_recorded_is_readable_error(source):
    with pytest.raises(ShopError, match="Unknown metric"):
        source.metrics("pagamentos-api", "Erros5xx")


def test_missing_scenario_raises_readable_error():
    with pytest.raises(FileNotFoundError, match="inexistente"):
        ShopSource.recorded("inexistente", root=ROOT)


def _fake_shop(calls, error=None):
    def handle(http_request: httpx.Request) -> httpx.Response:
        calls.append(http_request)
        if error:
            return httpx.Response(error, json={"detail": "Cenário desconhecido: x"})
        route = http_request.url.path
        if route == "/logs":
            return httpx.Response(
                200, json={"total": 5, "truncado": False, "logs": DATA["logs"]["logs"][:2]}
            )
        if route == "/metricas":
            return httpx.Response(200, json={"series": DATA["metricas"]["series"][:1]})
        return httpx.Response(200, json={"deploys": DATA["deploys"]["deploys"]})

    return httpx.Client(transport=httpx.MockTransport(handle))


def test_live_logs_sends_scenario_service_level_and_limit():
    calls = []
    live_source = ShopSource.live("http://loja/", "pool_esgotado", client=_fake_shop(calls))
    result = live_source.logs("pedidos-api", "error")
    parameters = dict(calls[0].url.params)
    assert calls[0].url.path == "/logs" and calls[0].method == "GET"
    assert parameters == {
        "cenario": "pool_esgotado",
        "servico": "pedidos-api",
        "nivel": "ERROR",
        "limite": "500",
    }
    assert result["total"] == 5 and len(result["logs"]) == 2


def test_live_metrics_and_deploys_send_only_what_the_contract_asks():
    calls = []
    live_source = ShopSource.live("http://loja", "gateway_fora", client=_fake_shop(calls))
    assert live_source.metrics("pagamentos-api", "erros_5xx")[0]["metrica"] == "erros_5xx"
    assert len(live_source.deploys()) == 2
    assert dict(calls[0].url.params) == {
        "cenario": "gateway_fora",
        "servico": "pagamentos-api",
        "metrica": "erros_5xx",
    }
    assert dict(calls[1].url.params) == {"cenario": "gateway_fora"}


def test_live_scenario_comes_from_source_never_from_model():
    calls = []
    live_source = ShopSource.live("http://loja", "rate_limit", client=_fake_shop(calls))
    live_source.logs("auth-api")
    assert calls[0].url.params["cenario"] == "rate_limit"
    with pytest.raises(TypeError):
        live_source.logs("auth-api", scenario="pool_esgotado")


@pytest.mark.parametrize("status", [404, 422])
def test_live_404_and_422_become_readable_error(status):
    live_source = ShopSource.live("http://loja", "x", client=_fake_shop([], error=status))
    with pytest.raises(ShopError, match=f"{status}.*desconhecido"):
        live_source.deploys()


def test_live_network_failure_becomes_readable_error():
    def fail(http_request):
        raise httpx.ConnectTimeout("tempo esgotado")

    live_source = ShopSource.live(
        "http://loja", "x", client=httpx.Client(transport=httpx.MockTransport(fail))
    )
    with pytest.raises(ShopError, match="unavailable"):
        live_source.logs("auth-api")


def test_default_source_chosen_by_shop_url_variable(monkeypatch):
    monkeypatch.delenv("LOJA_URL", raising=False)
    reset_settings_cache()
    assert default_source("cenario_teste", root=ROOT)._url is None
    monkeypatch.setenv("LOJA_URL", "http://loja:9/")
    reset_settings_cache()
    live_source = default_source("cenario_teste", root=ROOT)
    assert live_source._url == "http://loja:9" and live_source.scenario == "cenario_teste"


def test_logs_summary_groups_counts_and_shows_total(source):
    text = summarize_logs(source.logs("pagamentos-api", level_name="ERROR"))
    assert "total 3" in text and "truncated: no" in text
    assert "x3" in text and "NullPointerException" in text
    assert "14:08:01" in text and "14:09:30" in text


def test_logs_summary_warns_when_truncated():
    result = {"total": 900, "truncado": True, "logs": DATA["logs"]["logs"][:1]}
    assert "total 900" in summarize_logs(result) and "truncated: yes" in summarize_logs(result)


def test_logs_summary_limits_groups(source):
    text = summarize_logs(source.logs("pagamentos-api"), max_groups=2)
    assert text.count("\n") + 1 <= 4  # cabeçalho + 2 grupos + linha de omitidos (omitted)
    assert "omitted" in text


def test_logs_summary_empty(source):
    assert "no logs" in summarize_logs(source.logs("auth-api")).lower()


def test_metrics_summary_uses_summary_and_unit(source):
    text = summarize_metrics(source.metrics("pagamentos-api", "erros_5xx"))
    assert "erros_5xx (erros/min)" in text
    assert "min 0.2" in text and "max 44.5" in text and "last 44.5" in text and "avg" in text
    assert "no metrics" in summarize_metrics([]).lower()


def test_deploys_summary(source):
    text = summarize_deploys(source.deploys("pagamentos-api"))
    for expected in ("2026-10-01T14:05:00", "pagamentos-api/v2.14.0", "a1b2c3d", "ana", "cupom"):
        assert expected in text
    assert "no deploys" in summarize_deploys([]).lower()


def test_deploys_summary_reports_previous_tag_of_same_service(source):
    tags = source.service_tags()
    text = summarize_deploys(source.deploys("pagamentos-api"), tags)
    assert "pagamentos-api/v2.14.0 (previous: pagamentos-api/v2.13.4)" in text
    first = {"horario": "h", "tag": "pedidos-api/v3.1.0", "commit": "c", "autor": "a"}
    assert "previous" not in summarize_deploys([{**first, "mensagem": "m"}], tags)


def test_live_tags_use_deploys_without_window_and_sort_by_time():
    calls = []
    body = {
        "deploys": [
            {"horario": "2026-10-08T15:45:00-03:00", "tag": "pedidos-api/v3.2.1"},
            {"horario": "2026-10-06T13:40:00-03:00", "tag": "pedidos-api/v3.2.0"},
        ]
    }

    def handle(http_request):
        calls.append(http_request)
        return httpx.Response(200, json=body)

    client = httpx.Client(transport=httpx.MockTransport(handle))
    live_source = ShopSource.live("http://loja", "pool_esgotado", client=client)
    assert live_source.service_tags() == ["pedidos-api/v3.2.0", "pedidos-api/v3.2.1"]
    assert dict(calls[0].url.params) == {}


def test_summarize_logs_groups_messages_differing_only_in_numbers():
    logs = [
        {
            "horario": f"2026-10-27T11:5{index}:00-03:00",
            "servico": "auth-api",
            "nivel": "WARN",
            "mensagem": f"GC overhead alto: heap usado {85 + index}%",
        }
        for index in range(6)
    ]
    text = summarize_logs({"total": 6, "truncado": False, "logs": logs})
    assert text.count("GC overhead alto") == 1 and "x6" in text
    assert "90%" in text  # mostra o exemplo mais recente


def test_summarize_logs_prioritizes_errors_when_omitting_groups():
    logs = [
        {
            "horario": f"2026-10-27T11:{index:02d}:00-03:00",
            "servico": "auth-api",
            "nivel": "INFO",
            "mensagem": f"rota /r{chr(97 + index)} ok",
        }
        for index in range(10)
    ]
    logs.append(
        {
            "horario": "2026-10-27T12:05:00-03:00",
            "servico": "auth-api",
            "nivel": "ERROR",
            "mensagem": "container auth-api OOMKilled",
        }
    )
    text = summarize_logs({"total": 11, "truncado": False, "logs": logs}, max_groups=3)
    assert "OOMKilled" in text and "groups omitted" in text


def test_shop_settings_override_changes_group_limit(monkeypatch):
    result = {
        "logs": [
            {
                "horario": f"2026-01-01T10:0{i}:00",
                "servico": "s",
                "nivel": "ERROR",
                "mensagem": f"erro{chr(97 + i)}",
            }
            for i in range(3)
        ],
        "total": 3,
        "truncado": False,
    }
    assert "omitted" not in summarize_logs(result)
    monkeypatch.setenv("SHOP__MAX_GROUPS", "1")
    reset_settings_cache()
    assert "2 groups omitted" in summarize_logs(result)
