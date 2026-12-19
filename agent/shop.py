"""Fonte de dados da loja (logs, métricas, deploys e estatísticas do banco) e resumos.

Segue o contrato 1.1.0 do `incident-shop` (`docs/contrato-api.md`; a rota
`/estatisticas_banco` é o acréscimo da 1.1.0, em `specs/004-*/contracts/`). Duas fontes, mesma
interface:

- `ShopSource.live(url, cenario)`: `GET /logs`, `/metricas`, `/deploys` e
  `/estatisticas_banco` com `cenario`, `servico`, `nivel`, `metrica` e `limite` na query.
- `ShopSource.recorded(cenario)`: lê `dados_dummy/cenarios/<id>.json`, gravado por
  `scripts/record_scenarios.py` no formato
  `{"cenario": <item de GET /cenarios>, "logs": <corpo de GET /logs>,
    "metricas": <corpo de GET /metricas>, "deploys": <corpo de GET /deploys>,
    "estatisticas_banco": <corpo de GET /estatisticas_banco sem `servico`, todas as tabelas>}`
  e filtra localmente por serviço, nível e métrica.

O cenário é configuração da fonte: o modelo nunca o vê nem o informa.
"""

import json
import re
from collections import defaultdict
from pathlib import Path

import httpx

from agent.settings import get_settings

DEFAULT_ROOT = Path(__file__).resolve().parent.parent / "dados_dummy" / "cenarios"
METRICS = (
    "requisicoes",
    "erros_5xx",
    "latencia_p95",
    "cpu",
    "memoria",
    "reinicios",
    "conexoes_db",
    "fila_mensagens",
)
# Tags do incident-shop (`git tag` do repositório, em ordem de lançamento por serviço). O
# JSON gravado só tem os deploys da janela do cenário; daqui sai a versão anterior.
KNOWN_TAGS = (
    "pedidos-api/v3.1.0",
    "pedidos-api/v3.2.0",
    "pedidos-api/v3.2.1",
    "pagamentos-api/v2.13.4",
    "pagamentos-api/v2.14.0",
    "estoque-worker/v1.5.2",
    "estoque-worker/v1.6.0",
    "auth-api/v1.7.9",
    "auth-api/v1.8.0",
)


class ShopError(RuntimeError):  # noqa: N818 - nome de domínio em português
    """Falha ao consultar a loja, com mensagem legível para o modelo."""


class ShopSource:
    """Logs, métricas e deploys de um cenário, filtrados por serviço, nível e métrica."""

    def __init__(
        self,
        data: dict | None = None,
        *,
        url: str | None = None,
        scenario: str | None = None,
        client: httpx.Client | None = None,
    ):
        self._data = data
        self._client = client
        self._url = url.rstrip("/") if url else None
        self.scenario: str = scenario or (data["cenario"]["id"] if data else "")

    @classmethod
    def recorded(cls, scenario: str, root: Path | str = DEFAULT_ROOT) -> "ShopSource":
        """Lê `<raiz>/<cenario>.json` (formato descrito no topo do módulo)."""
        path = Path(root) / f"{scenario}.json"
        if not path.exists():
            raise FileNotFoundError(f"Cenário gravado inexistente: {path}")
        return cls(json.loads(path.read_text(encoding="utf-8")), scenario=scenario)

    @classmethod
    def live(cls, url: str, scenario: str, client: httpx.Client | None = None) -> "ShopSource":
        """Consulta a API da loja; `cliente` permite injetar transporte (testes)."""
        return cls(
            url=url,
            scenario=scenario,
            client=client or httpx.Client(timeout=get_settings().shop.timeout_s),
        )

    def _get(self, route: str, *, with_scenario: bool = True, **params) -> dict:
        params = {key: value for key, value in params.items() if value is not None}
        if with_scenario:
            params = {"cenario": self.scenario, **params}
        try:
            response = self._client.get(f"{self._url}{route}", params=params)
        except httpx.HTTPError as error:
            raise ShopError(f"Store unavailable at {route}: {error}") from error
        if response.status_code in (404, 422):
            raise ShopError(
                f"Store rejected the query {route} ({response.status_code}): "
                f"{response.json().get('detail')}"
            )
        response.raise_for_status()
        return response.json()

    def logs(self, service: str | None, level_name: str | None = None) -> dict:
        """Corpo de `/logs`: `{"total", "truncado", "logs": [...]}`; sem serviço, todos."""
        level_name = level_name.upper() if level_name else None
        if self._url:
            body = self._get(
                "/logs", servico=service, nivel=level_name, limite=get_settings().shop.logs_limit
            )
            return {field: body[field] for field in ("total", "truncado", "logs")}
        items = [
            turn_log
            for turn_log in self._data["logs"]["logs"]
            if service in (None, turn_log["servico"]) and level_name in (None, turn_log["nivel"])
        ]
        return {"total": len(items), "truncado": False, "logs": items}

    def metrics(self, service: str | None, metric: str | None = None) -> list[dict]:
        """Séries de `/metricas` (com `unidade` e `resumo`); sem serviço, todos."""
        if self._url:
            return self._get("/metricas", servico=service, metrica=metric)["series"]
        if metric is not None and metric not in METRICS:
            raise ShopError(f"Unknown metric: {metric}. Use one of {', '.join(METRICS)}.")
        return [
            series_item
            for series_item in self._data["metricas"]["series"]
            if service in (None, series_item["servico"])
            and metric in (None, series_item["metrica"])
        ]

    def deploys(self, service: str | None = None) -> list[dict]:
        """Deploys de `/deploys`, em ordem crescente de horário."""
        if self._url:
            return self._get("/deploys", servico=service)["deploys"]
        return [
            deploy
            for deploy in self._data["deploys"]["deploys"]
            if service is None or deploy["servico"] == service
        ]

    def database_stats(self, service: str) -> dict:
        """Corpo de `/estatisticas_banco`; serviço sem banco devolve `tabelas: []`.

        Gravada: a chave `estatisticas_banco` traz todas as tabelas (corpo sem `servico`);
        aqui ficam só as tabelas cujo `servicos` contém o serviço.
        """
        if self._url:
            return self._get("/estatisticas_banco", servico=service)
        body = self._data.get("estatisticas_banco") or {}
        query = {"cenario": self.scenario, "momento": None, **body.get("consulta", {})}
        return {
            "consulta": {**query, "servico": service},
            "banco": body.get("banco"),
            "tabelas": [t for t in body.get("tabelas", []) if service in t["servicos"]],
        }

    def service_tags(self) -> list[str]:
        """Todas as tags já lançadas, da mais antiga à mais nova (sem janela de cenário).

        Ao vivo: `GET /deploys` sem janela. Gravada: `KNOWN_TAGS`. Se a consulta falhar,
        devolve lista vazia e o resumo apenas omite a versão anterior.
        """
        if not self._url:
            return list(KNOWN_TAGS)
        try:
            body = self._get("/deploys", with_scenario=False)["deploys"]
        except (ShopError, httpx.HTTPError):
            return []
        return [deploy["tag"] for deploy in sorted(body, key=lambda item: item["horario"])]


def scenario_service(scenario: str | None, root: Path | str = DEFAULT_ROOT) -> str | None:
    """Serviço afetado do cenário (bloco `cenario` do JSON gravado); None se não houver.

    É o serviço que o engenheiro escolheu ao abrir a sessão (a tela mostra o serviço no cartão do
    cenário); o id do cenário continua fora do alcance do modelo."""
    path = Path(root) / f"{scenario}.json"
    if not scenario or not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8")).get("cenario", {}).get("servico")


def default_source(scenario: str, root: Path | str = DEFAULT_ROOT) -> ShopSource:
    """Ao vivo se `shop.url` (ou `LOJA_URL`) estiver definida; senão, a gravada do cenário."""
    url = get_settings().shop.url
    return ShopSource.live(url, scenario) if url else ShopSource.recorded(scenario, root)


def _time(time_of_day: str) -> str:
    """Parte HH:MM:SS de um horário ISO."""
    return time_of_day.split("T")[-1][:8]


def _line(message: str, limit: int = 300) -> str:
    """Mensagem em uma linha (primeiras linhas do stack), cortada em `limite`."""
    text = " | ".join(line.strip() for line in message.splitlines()[:3] if line.strip())
    return text if len(text) <= limit else text[:limit] + "..."


_LEVEL_WEIGHT = {"ERROR": 0, "WARN": 1, "INFO": 2}


def _key(message: str) -> str:
    """Mensagem sem números: agrupa linhas que só diferem em valores (ex.: heap 85% e 86%)."""
    return re.sub(r"\d+(?:[.,]\d+)?", "#", _line(message))


def summarize_logs(result: dict, max_groups: int | None = None) -> str:
    """Agrupa por (serviço, nível, mensagem sem números) com contagem e primeiro/último horário.

    Mostra o exemplo mais recente de cada grupo. Quando há grupos demais, os de ERROR e WARN
    vêm antes dos de INFO, para nenhum erro ficar escondido entre os omitidos.
    """
    if max_groups is None:
        max_groups = get_settings().shop.max_groups
    logs = result["logs"]
    if not logs:
        return "No logs found."
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for turn_log in sorted(logs, key=lambda item: item["horario"]):
        key = (turn_log["servico"], turn_log["nivel"], _key(turn_log["mensagem"]))
        groups[key].append(turn_log)
    order = sorted(
        groups.items(),
        key=lambda group: (_LEVEL_WEIGHT.get(group[0][1], 3), group[1][0]["horario"]),
    )
    chosen_items = sorted(order[:max_groups], key=lambda group: group[1][0]["horario"])
    header = f"Logs: total {result['total']}, truncated: {'yes' if result['truncado'] else 'no'}"
    lines = [header] + [
        f"[{level_name}] {service}: {_line(items[-1]['mensagem'])} "
        f"(x{len(items)}, {_time(items[0]['horario'])} a {_time(items[-1]['horario'])})"
        for (service, level_name, _), items in chosen_items
    ]
    if len(groups) > max_groups:
        lines.append(f"... {len(groups) - max_groups} groups omitted (INFO level first)")
    return "\n".join(lines)


def summarize_metrics(series: list[dict]) -> str:
    """Por série: mínimo, máximo, média e último valor, com a unidade."""
    if not series:
        return "No metrics found."
    lines = []
    for series_item in series:
        summary = series_item["resumo"]
        lines.append(
            f"{series_item['servico']} {series_item['metrica']} ({series_item['unidade']}): "
            f"min {summary['min']}, "
            f"max {summary['max']}, avg {summary['media']}, last {summary['ultimo']}"
        )
    return "\n".join(lines)


def _previous(tag: str, tags: list[str]) -> str | None:
    """Tag anterior do mesmo serviço em `tags` (ordem de lançamento), se existir."""
    service = tag.split("/")[0]
    from_service = [other for other in tags if other.split("/")[0] == service]
    position = from_service.index(tag) if tag in from_service else 0
    return from_service[position - 1] if position > 0 else None


def summarize_deploys(deploys: list[dict], tags: list[str] | None = None) -> str:
    """Lista curta de deploys, do mais recente para o mais antigo.

    Com `tags` (histórico completo, de `ShopSource.service_tags`), cada linha informa a
    tag anterior do mesmo serviço, ex.: "pedidos-api/v3.2.1 (anterior: pedidos-api/v3.2.0)".
    """
    if not deploys:
        return "No deploys found."
    lines = []
    for deploy in sorted(deploys, key=lambda item: item["horario"], reverse=True):
        previous = _previous(deploy["tag"], tags or [])
        suffix = f" (previous: {previous})" if previous else ""
        lines.append(
            f"{deploy['horario']} {deploy['tag']}{suffix} (commit {deploy['commit']}, "
            f"author {deploy['autor']}): {deploy['mensagem']}"
        )
    return "\n".join(lines)


def _table_row(table: dict) -> list[str]:
    """Uma tabela em uma linha; manutenção em andamento vem destacada em outra."""
    lines = [
        f"{table['tabela']}: varreduras seq {table['varreduras_sequenciais']} x índice "
        f"{table['varreduras_por_indice']}, último ANALYZE {table['ultimo_analyze']}, "
        f"inchaço de índices {table['inchaco_indice_pct']}%, reindexação em andamento: "
        f"{'sim' if table['reindexacao_em_andamento'] else 'não'}"
    ]
    operation = table["operacao_em_andamento"]
    if operation or table["reindexacao_em_andamento"]:
        lines.append(
            f"MANUTENÇÃO EM ANDAMENTO: {operation or 'REINDEX'} na tabela {table['tabela']}"
        )
    return lines


def summarize_stats(result: dict) -> str:
    """Texto compacto por tabela das estatísticas do banco do serviço."""
    service = result["consulta"]["servico"]
    if not result["tabelas"]:
        return f"Sem estatísticas de banco para {service} (o serviço não usa o db-principal)."
    header = f"Banco {result['banco']} ({service}), retrato de {result['consulta']['momento']}"
    lines = [line for table in result["tabelas"] for line in _table_row(table)]
    return "\n".join([header, *lines])
