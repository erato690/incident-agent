"""comparar_versoes: API do GitHub (transporte falso), reserva gravada e resumo."""

import json
from pathlib import Path

import httpx
import pytest

from agent.github import (
    FALLBACK_MARK,
    ComparisonError,
    VersionComparison,
    compare_versions,
    fallback_name,
    summarize_comparison,
)
from tests.fakes import http_client, response_json

BASE, NEW = "pagamentos-api/v2.13.4", "pagamentos-api/v2.14.0"
API = {
    "total_commits": 1,
    "commits": [
        {
            "commit": {
                "message": "feat: cupom\n\ncorpo longo",
                "author": {"name": "ana", "email": "ana@x.com", "date": "2026-10-14T17:20:00Z"},
            }
        }
    ],
    "files": [
        {
            "filename": "src/Pagamento.java",
            "status": "modified",
            "additions": 1,
            "deletions": 1,
            "patch": "@@ -1 +1 @@\n-desconto(c)\n+desconto(c.getValor())" + "x" * 3000,
        }
    ],
}


def _fallback(tmp_path: Path) -> Path:
    (tmp_path / fallback_name(BASE, NEW)).write_text(json.dumps(API), encoding="utf-8")
    return tmp_path


def test_fallback_name_replaces_slash():
    assert fallback_name(BASE, NEW) == "pagamentos-api__v2.13.4...pagamentos-api__v2.14.0.json"


def test_url_uses_literal_slash_and_summarizes(tmp_path):
    seen_requests = []

    def resp(http_request: httpx.Request):
        seen_requests.append(http_request)
        return response_json(API)

    comparison = compare_versions(BASE, NEW, http_client(resp), fallback_root=tmp_path)
    assert str(seen_requests[0].url) == (
        "https://api.github.com/repos/erato690/incident-shop/compare/"
        "pagamentos-api/v2.13.4...pagamentos-api/v2.14.0"
    )
    assert isinstance(comparison, VersionComparison) and comparison.fallback is False
    assert comparison.commits[0].message == "feat: cupom" and comparison.commits[0].author == "ana"
    assert "email" not in comparison.commits[0].model_dump()
    assert (
        comparison.files[0].name == "src/Pagamento.java" and len(comparison.files[0].snippet) <= 800
    )


def test_optional_token_in_header(tmp_path, monkeypatch):
    seen_requests = []
    client = http_client(
        lambda http_request: (seen_requests.append(http_request), response_json(API))[1]
    )
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    compare_versions(BASE, NEW, client, fallback_root=tmp_path)
    monkeypatch.setenv("GITHUB_TOKEN", "t0k")
    compare_versions(BASE, NEW, client, fallback_root=tmp_path)
    assert "authorization" not in seen_requests[0].headers
    assert seen_requests[1].headers["authorization"] == "Bearer t0k"


@pytest.mark.parametrize(
    "failure",
    [
        lambda http_request: httpx.Response(403),
        lambda http_request: httpx.Response(429),
        lambda http_request: (_ for _ in ()).throw(httpx.ConnectError("sem rede")),
    ],
)
def test_errors_use_fallback(tmp_path, failure):
    comparison = compare_versions(
        BASE, NEW, http_client(failure), fallback_root=_fallback(tmp_path)
    )
    assert comparison.fallback is True and len(comparison.commits) == 1
    assert FALLBACK_MARK in summarize_comparison(comparison)


def test_rate_limit_reason_appears_in_summary(tmp_path):
    headers = {
        "x-ratelimit-limit": "60",
        "x-ratelimit-remaining": "0",
        "x-ratelimit-reset": "1793573929",
    }
    client = http_client(lambda http_request: httpx.Response(403, headers=headers))
    comparison = compare_versions(BASE, NEW, client, fallback_root=_fallback(tmp_path))
    reason = comparison.fallback_reason
    assert "GitHub limit of 60 req/h without token exhausted" in reason
    assert "x-ratelimit-remaining=0, resets at " in reason
    assert f"Fallback reason: {reason}" in summarize_comparison(comparison)


def test_no_network_reason_and_other_statuses(tmp_path):
    def no_network(http_request):
        raise httpx.ConnectError("sem rede")

    comparison = compare_versions(
        BASE, NEW, http_client(no_network), fallback_root=_fallback(tmp_path)
    )
    assert comparison.fallback_reason.startswith("no network: ConnectError")
    comparison = compare_versions(
        BASE,
        NEW,
        http_client(lambda http_request: httpx.Response(500)),
        fallback_root=_fallback(tmp_path),
    )
    assert comparison.fallback_reason == "GitHub responded 500"


def test_error_without_fallback_becomes_readable_error(tmp_path):
    with pytest.raises(ComparisonError, match="recorded fallback"):
        compare_versions(
            BASE, NEW, http_client(lambda http_request: httpx.Response(429)), fallback_root=tmp_path
        )


def test_404_becomes_readable_error_without_fallback(tmp_path):
    with pytest.raises(ComparisonError, match="not found"):
        compare_versions(
            BASE,
            NEW,
            http_client(lambda http_request: httpx.Response(404)),
            fallback_root=_fallback(tmp_path),
        )


def test_summary_brings_commits_files_and_snippet(tmp_path):
    comparison = compare_versions(
        BASE, NEW, http_client(lambda http_request: response_json(API)), fallback_root=tmp_path
    )
    text = summarize_comparison(comparison)
    assert (
        "feat: cupom" in text and "src/Pagamento.java" in text and "+desconto(c.getValor())" in text
    )
    assert FALLBACK_MARK not in text


def test_repo_and_timeout_come_from_settings(tmp_path, monkeypatch):
    from agent.settings import reset_settings_cache

    seen_requests = []
    client = http_client(
        lambda http_request: (seen_requests.append(http_request), response_json(API))[1]
    )
    monkeypatch.setenv("GITHUB__REPO", "org/outro-repo")
    reset_settings_cache()
    compare_versions(BASE, NEW, client, fallback_root=tmp_path)
    assert "/repos/org/outro-repo/compare/" in str(seen_requests[0].url)
