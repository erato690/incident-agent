"""Comparação de versões pela API REST pública do GitHub, com reserva gravada.

Limitação: sem GITHUB_TOKEN, a API do GitHub aceita 60 chamadas por hora. Quando o limite
estoura (403), usa a resposta gravada e o log mostra o 403 e a hora de reset. Para chamada ao
vivo, defina GITHUB_TOKEN (token pessoal só com leitura pública basta).

Rota usada: GET /repos/erato690/incident-shop/compare/{base}...{new}. As tags têm barra
(`servico/vX.Y.Z`) e a API aceita a barra literal nesse caminho, então não se codifica.
Sem rede, com limite de requisições (403/429) ou erro do servidor, lê a gravação em
`dados_dummy/github/` (nome do arquivo com "/" trocado por "__") e marca `reserva=True`.
"""

import json
import logging
import os
from datetime import datetime
from pathlib import Path

import httpx
from pydantic import BaseModel

from agent.masking import mask
from agent.settings import get_settings

URL_TEMPLATE = "https://api.github.com/repos/{repo}/compare/{base}...{new}"
FALLBACK_ROOT = Path(__file__).resolve().parent.parent / "dados_dummy" / "github"
LOG = logging.getLogger(__name__)
REASON_PREFIX = "Fallback reason: "
FALLBACK_MARK = "[RECORDED FALLBACK: saved response, not queried now]"
MAX_COMMITS, MAX_FILES, MAX_SNIPPET = 10, 10, 800


class ComparisonError(Exception):  # noqa: N818 - nome de domínio em português
    """Falha legível ao comparar versões."""


class Commit(BaseModel):
    message: str
    author: str
    data: str


class File(BaseModel):
    name: str
    status: str
    additions: int
    removals: int
    snippet: str


class VersionComparison(BaseModel):
    base: str
    new: str
    commits: list[Commit]
    files: list[File]
    fallback: bool = False
    fallback_reason: str | None = None


def fallback_name(base: str, new: str) -> str:
    """Nome de arquivo seguro: a barra das tags vira "__"."""
    return f"{base}...{new}.json".replace("/", "__")


def _convert(
    base: str, new: str, raw: dict, fallback: bool, reason: str | None = None
) -> VersionComparison:
    commits = [
        Commit(
            message=item["commit"]["message"].splitlines()[0],
            author=item["commit"]["author"]["name"],
            data=item["commit"]["author"]["date"],
        )
        for item in raw.get("commits", [])[:MAX_COMMITS]
    ]
    files = [
        File(
            name=item["filename"],
            status=item["status"],
            additions=item["additions"],
            removals=item["deletions"],
            snippet=item.get("patch", "")[:MAX_SNIPPET],
        )
        for item in raw.get("files", [])[:MAX_FILES]
    ]
    return VersionComparison(
        base=base,
        new=new,
        commits=commits,
        files=files,
        fallback=fallback,
        fallback_reason=reason,
    )


def _headers() -> dict:
    token = os.getenv("GITHUB_TOKEN")
    headers = {"Accept": "application/vnd.github+json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def describe_failure(error: httpx.HTTPError) -> str:
    """Motivo legível da falha: limite de requisições, status HTTP ou falta de rede."""
    if not isinstance(error, httpx.HTTPStatusError):
        return f"no network: {type(error).__name__}: {error}"
    response = error.response
    headers = response.headers
    if response.status_code in (403, 429) and headers.get("x-ratelimit-remaining") == "0":
        limit = headers.get("x-ratelimit-limit", "?")
        no_token = " without token" if "Authorization" not in error.request.headers else ""
        reset = headers.get("x-ratelimit-reset")
        hour = f", resets at {datetime.fromtimestamp(int(reset)):%H:%M}" if reset else ""
        return f"GitHub limit of {limit} req/h{no_token} exhausted (x-ratelimit-remaining=0{hour})"
    return f"GitHub responded {response.status_code}"


def _read_fallback(base: str, new: str, root: Path, reason: str) -> VersionComparison:
    path = Path(root) / fallback_name(base, new)
    if not path.exists():
        raise ComparisonError(
            f"GitHub unavailable ({reason}) and no recorded fallback for {base} and {new}."
        )
    LOG.warning("comparar_versoes %s...%s: reserva gravada: %s", base, new, reason)
    raw = json.loads(path.read_text(encoding="utf-8"))
    return _convert(base, new, raw, True, reason)


def fetch_raw(base: str, new: str, client: httpx.Client) -> dict:
    """Resposta crua da API (usada também para gravar a reserva)."""
    settings = get_settings().github
    url = URL_TEMPLATE.format(repo=settings.repo, base=base, new=new)
    response = client.get(url, headers=_headers(), timeout=settings.timeout_s)
    if response.status_code == 404:
        raise ComparisonError(f"Version not found on GitHub: {base} or {new}.")
    response.raise_for_status()
    return response.json()


def compare_versions(
    base: str,
    new: str,
    client: httpx.Client | None = None,
    fallback_root: Path | str = FALLBACK_ROOT,
) -> VersionComparison:
    """Compara duas tags; usa a reserva gravada em falha de rede, limite ou erro do servidor."""
    client = client or httpx.Client()
    try:
        return _convert(base, new, fetch_raw(base, new, client), False)
    except httpx.HTTPError as error:
        return _read_fallback(base, new, Path(fallback_root), describe_failure(error))


def record_comparison(base: str, new: str, client: httpx.Client, root: Path | str) -> Path:
    """Grava só commits e arquivos da resposta, para uso como reserva."""
    raw = fetch_raw(base, new, client)
    excerpt = {
        "total_commits": raw.get("total_commits"),
        "commits": raw.get("commits", []),
        "files": raw.get("files", []),
    }
    path = Path(root) / fallback_name(base, new)
    path.write_text(json.dumps(excerpt, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def summarize_comparison(comparison: VersionComparison) -> str:
    """Texto curto para o modelo: commits, arquivos e trechos do diff."""
    lines = [f"Comparison {comparison.base} -> {comparison.new}"] + (
        [FALLBACK_MARK, f"{REASON_PREFIX}{comparison.fallback_reason}"]
        if comparison.fallback
        else []
    )
    lines += [
        f"commit: {commit.message} ({commit.author}, {commit.data})"
        for commit in comparison.commits
    ]
    for file in comparison.files:
        lines.append(f"file: {file.name} [{file.status}, +{file.additions}/-{file.removals}]")
        if file.snippet:
            lines.append(file.snippet)
    return mask("\n".join(lines))
