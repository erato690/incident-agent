"""Grava `dados_dummy/cenarios/<id>.json` a partir da API do incident-shop (contrato 1.0.0).

Uso: python scripts/record_scenarios.py [--url http://localhost:8765]
    [--output dados_dummy/cenarios]

Cada arquivo tem {"cenario", "logs", "metricas", "deploys"}: o item de GET /cenarios e os
corpos de GET /logs (limite=5000), /metricas e /deploys do cenário. A API é determinística,
então gravar duas vezes gera arquivos idênticos.
"""

import argparse
import json
import os
from pathlib import Path

import httpx

DEFAULT_OUTPUT = Path(__file__).resolve().parent.parent / "dados_dummy" / "cenarios"
DEFAULT_URL = "http://localhost:8765"


def record(url: str, output_dir: Path, client: httpx.Client | None = None) -> list[Path]:
    """Grava um arquivo por cenário e devolve os caminhos."""
    client = client or httpx.Client(timeout=30.0)
    url = url.rstrip("/")

    def get(route: str, **params) -> dict:
        response = client.get(f"{url}{route}", params=params)
        response.raise_for_status()
        return response.json()

    output_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    for scenario in get("/cenarios")["cenarios"]:
        data = {
            "cenario": scenario,
            "logs": get("/logs", cenario=scenario["id"], limite=5000),
            "metricas": get("/metricas", cenario=scenario["id"]),
            "deploys": get("/deploys", cenario=scenario["id"]),
        }
        path = output_dir / f"{scenario['id']}.json"
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        paths.append(path)
    return paths


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--url", default=os.environ.get("LOJA_URL", DEFAULT_URL))
    parser.add_argument("--output", dest="output_dir", type=Path, default=DEFAULT_OUTPUT)
    arguments = parser.parse_args()
    for path in record(arguments.url, arguments.output_dir):
        print(f"{path} ({path.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
