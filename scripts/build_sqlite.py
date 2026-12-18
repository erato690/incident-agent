"""Gera `dados/incidentes.db`, a base SQLite de serviços, deploys e incidentes (determinística)."""

import json
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DESTINATION = ROOT / "dados" / "incidentes.db"
SCENARIOS = ROOT / "dados_dummy" / "cenarios"

SQL_SCHEMA = """
CREATE TABLE servicos (
    nome TEXT PRIMARY KEY, time TEXT NOT NULL, linguagem TEXT NOT NULL,
    banco TEXT, dependencia_externa TEXT
);
CREATE TABLE deploys (
    id INTEGER PRIMARY KEY, servico TEXT NOT NULL REFERENCES servicos(nome),
    versao TEXT NOT NULL, horario TEXT NOT NULL, autor TEXT NOT NULL, mudanca TEXT NOT NULL
);
CREATE TABLE incidentes (
    id INTEGER PRIMARY KEY, servico TEXT NOT NULL REFERENCES servicos(nome),
    inicio TEXT NOT NULL, fim TEXT NOT NULL, severidade TEXT NOT NULL,
    categoria TEXT NOT NULL, causa TEXT NOT NULL, cenario TEXT
);
"""

SERVICES = [
    ("pedidos-api", "Loja", "Java", "db-principal", None),
    ("pagamentos-api", "Pagamentos", "Java", None, "PagaFácil"),
    ("estoque-worker", "Loja", "Python", "db-principal", None),
    ("auth-api", "Plataforma", "Go", None, None),
]

# (servico, versao, horario, autor, mudanca); os deploys dos cenários vêm dos JSON gravados.
PREVIOUS_DEPLOYS = [
    ("pedidos-api", "3.1.0", "2026-09-22T10:00:00-03:00", "Equipe Loja", "feat: filtro de pedidos"),
    (
        "pagamentos-api",
        "2.13.4",
        "2026-10-02T11:30:00-03:00",
        "ana.souza",
        "fix: arredonda centavos",
    ),
    ("estoque-worker", "1.5.2", "2026-09-30T15:00:00-03:00", "carlos.lima", "fix: log da reserva"),
    ("auth-api", "1.7.9", "2026-10-20T09:15:00-03:00", "beatriz.alves", "chore: atualiza deps"),
]

SCENARIO_CAUSES = {
    "pool_esgotado": ("pool_conexoes", "alta", "pool de conexões esgotado após a v3.2.0"),
    "banco_lento_com_deploy": (
        "banco_lento",
        "alta",
        "reindexação travou a tabela de estoque no db-principal",
    ),
    "deploy_com_bug": ("deploy_com_bug", "critica", "NullPointerException introduzido na v2.14.0"),
    "env_var_faltando": (
        "configuracao",
        "media",
        "variável ESTOQUE_QUEUE_URL ausente na v1.6.0",
    ),
    "certificado_expirado": ("certificado", "critica", "certificado TLS do idp expirou"),
    "vazamento_memoria": (
        "vazamento_memoria",
        "alta",
        "cache sem limite na v1.8.0 causou OOMKilled",
    ),
    "gateway_fora": ("dependencia_externa", "critica", "PagaFácil indisponível (503)"),
    "rate_limit": ("rate_limit", "media", "limite de 100 req/min do PagaFácil excedido (429)"),
}

# (servico, inicio, fim, severidade, categoria, causa)
HISTORY = [
    (
        "pedidos-api",
        "2026-01-14T10:05",
        "2026-01-14T11:00",
        "alta",
        "pool_conexoes",
        "pool de conexões esgotado em pico de pedidos",
    ),
    (
        "pagamentos-api",
        "2026-01-27T19:40",
        "2026-01-27T20:30",
        "media",
        "rate_limit",
        "limite de requisições do PagaFácil excedido na Black Friday antecipada",
    ),
    (
        "estoque-worker",
        "2026-02-09T03:10",
        "2026-02-09T04:20",
        "media",
        "banco_lento",
        "consulta sem índice na tabela de reservas",
    ),
    (
        "auth-api",
        "2026-02-18T08:00",
        "2026-02-18T08:40",
        "alta",
        "deploy_com_bug",
        "deploy v1.6.2 quebrou a validação de refresh token",
    ),
    (
        "pedidos-api",
        "2026-03-05T14:20",
        "2026-03-05T15:10",
        "alta",
        "pool_conexoes",
        "vazamento de conexões em fluxo de cancelamento",
    ),
    (
        "pagamentos-api",
        "2026-03-19T22:00",
        "2026-03-19T23:15",
        "critica",
        "dependencia_externa",
        "PagaFácil fora do ar por manutenção não anunciada",
    ),
    (
        "estoque-worker",
        "2026-04-02T11:30",
        "2026-04-02T12:10",
        "baixa",
        "configuracao",
        "timeout da fila configurado com valor errado",
    ),
    (
        "auth-api",
        "2026-04-15T16:45",
        "2026-04-15T17:30",
        "media",
        "vazamento_memoria",
        "cache de sessões crescendo sem expiração",
    ),
    (
        "pedidos-api",
        "2026-05-07T09:10",
        "2026-05-07T09:50",
        "media",
        "deploy_com_bug",
        "deploy v3.0.3 com erro de serialização de pedidos",
    ),
    (
        "pagamentos-api",
        "2026-05-21T13:00",
        "2026-05-21T13:45",
        "media",
        "certificado",
        "certificado do cliente do PagaFácil expirou",
    ),
    (
        "estoque-worker",
        "2026-06-10T01:00",
        "2026-06-10T03:00",
        "alta",
        "banco_lento",
        "VACUUM manual bloqueou a tabela de estoque",
    ),
    (
        "auth-api",
        "2026-06-24T18:20",
        "2026-06-24T19:00",
        "alta",
        "dependencia_externa",
        "provedor de e-mail do código de verificação indisponível",
    ),
    (
        "pedidos-api",
        "2026-07-08T12:00",
        "2026-07-08T12:45",
        "media",
        "banco_lento",
        "relatório pesado concorrendo com o checkout no db-principal",
    ),
    (
        "pagamentos-api",
        "2026-08-03T15:30",
        "2026-08-03T16:10",
        "alta",
        "deploy_com_bug",
        "deploy v2.12.0 duplicou cobranças em retentativa",
    ),
    (
        "estoque-worker",
        "2026-08-26T07:45",
        "2026-08-26T08:30",
        "media",
        "vazamento_memoria",
        "lote de reservas mantido em memória causou OOMKilled",
    ),
    (
        "pedidos-api",
        "2026-09-11T17:10",
        "2026-09-11T18:00",
        "alta",
        "pool_conexoes",
        "pool de conexões esgotado por consultas lentas",
    ),
]


def _scenario_deploys() -> list[tuple]:
    deploys = []
    for file in sorted(SCENARIOS.glob("*.json")):
        for item in json.loads(file.read_text(encoding="utf-8"))["deploys"]["deploys"]:
            deploys.append(
                (
                    item["servico"],
                    item["versao"],
                    item["horario"],
                    item["autor"],
                    item["mensagem"],
                )
            )
    return deploys


def _scenario_incidents() -> list[tuple]:
    incidents = []
    for file in sorted(SCENARIOS.glob("*.json")):
        scenario = json.loads(file.read_text(encoding="utf-8"))["cenario"]
        categoria, severity, cause = SCENARIO_CAUSES[scenario["id"]]
        incidents.append(
            (
                scenario["servico"],
                scenario["sintoma_inicio"],
                scenario["janela"]["fim"],
                severity,
                categoria,
                cause,
                scenario["id"],
            )
        )
    return incidents


def build(destination: Path | str = DEFAULT_DESTINATION) -> Path:
    """Recria o arquivo SQLite em `destino` e devolve o caminho."""
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.unlink(missing_ok=True)
    history = [(*line, None) for line in HISTORY]
    deploys = sorted(PREVIOUS_DEPLOYS + _scenario_deploys(), key=lambda d: d[2])
    incidents = sorted(history + _scenario_incidents(), key=lambda i: i[1])
    with sqlite3.connect(destination) as connection:
        connection.executescript(SQL_SCHEMA)
        connection.executemany("INSERT INTO servicos VALUES (?,?,?,?,?)", SERVICES)
        connection.executemany(
            "INSERT INTO deploys (servico, versao, horario, autor, mudanca) VALUES (?,?,?,?,?)",
            deploys,
        )
        connection.executemany(
            "INSERT INTO incidentes (servico, inicio, fim, severidade, categoria, causa, cenario)"
            " VALUES (?,?,?,?,?,?,?)",
            incidents,
        )
    return destination


if __name__ == "__main__":
    print(f"Base gerada em {build()}")
