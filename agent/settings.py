"""Configuração versionada em `config.yml`, lida com pydantic-settings.

Prioridade (da maior para a menor): argumentos do código > variáveis de ambiente > `.env` >
`config.yml` > padrões deste módulo. Variáveis aninhadas usam `GRUPO__CHAVE`
(ex.: `HISTORY__MAX_TOKENS=6000`). Os segredos (chaves de API, token do GitHub) ficam só no
`.env` e não são campos daqui: as bibliotecas os leem do ambiente.
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
    YamlConfigSettingsSource,
)

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = ROOT / "config.yml"
CONFIG_ENV_VAR = "INCIDENT_CONFIG"  # caminho alternativo do config.yml
ENV_FILE_ENV_VAR = "INCIDENT_ENV_FILE"  # caminho do .env; vazio = não ler .env


class _Group(BaseModel):
    model_config = ConfigDict(extra="ignore")


class LLMSettings(_Group):
    """Provedor, modelos e temperatura do LLM de chat, embeddings e moderação."""

    provider: str = "openai"
    temperature: float = Field(default=0.0, ge=0)
    models: dict[str, str] = {"openai": "gpt-4o-mini", "deepseek": "deepseek-v4-flash"}
    embeddings_model: str = "text-embedding-3-small"
    moderation_model: str = "omni-moderation-latest"

    @model_validator(mode="after")
    def _provider_has_model(self) -> LLMSettings:
        self.provider = self.provider.strip().lower()
        if self.provider not in self.models:
            raise ValueError(f"provider '{self.provider}' não está em llm.models")
        return self


class HistorySettings(_Group):
    """Corte do histórico da conversa."""

    max_tokens: int = Field(default=2000, gt=0)
    record_turns: int = Field(default=10, gt=0)


class InvestigationSettings(_Group):
    """Cenário e política de parada da investigação."""

    scenario: str = "pool_esgotado"
    neighborhood_steps: int = Field(default=2, gt=0)
    observation_chars: int = Field(default=2000, gt=0)
    error_chars: int = Field(default=200, gt=0)
    max_rounds: int = Field(default=8, gt=0)
    max_tester_rejections: int = Field(default=2, gt=0)
    max_hints: int = Field(default=1, ge=0)
    max_syntheses: int = Field(default=2, gt=0)


class SpecialistsSettings(_Group):
    """Limites de passos dos especialistas."""

    observability_max_iterations: int = Field(default=3, gt=0)
    observability_max_react_steps: int = Field(default=6, gt=0)
    data_planner_max_steps: int = Field(default=3, gt=0)
    data_subexecutor_max_steps: int = Field(default=4, gt=0)


class ConsensusSettings(_Group):
    """Consenso entre hipóteses."""

    tolerance: float = Field(default=0.15, ge=0, lt=1)
    max_debate_rounds: int = Field(default=5, gt=0)


class MemorySettings(_Group):
    """Memória de longo prazo."""

    fact_validity_days: int = Field(default=90, gt=0)
    search_limit: int = Field(default=50, gt=0)
    list_limit: int = Field(default=10_000, gt=0)
    candidates: int = Field(default=3, gt=0)
    decay_per_day: float = Field(default=0.05, ge=0)
    min_similarity: float = Field(default=0.55, ge=0, le=1)
    episodes_per_query: int = Field(default=3, gt=0)
    facts_per_query: int = Field(default=3, gt=0)


class RetrievalSettings(_Group):
    """Índice FAISS e busca nos documentos."""

    no_coverage_threshold: float = Field(default=1.15, gt=0)
    chunk_size: int = Field(default=800, gt=0)
    overlap: int = Field(default=100, ge=0)
    chunks_per_search: int = Field(default=3, gt=0)
    wiki_chunks_per_search: int = Field(default=3, gt=0)
    runbook_chunks_per_search: int = Field(default=2, gt=0)
    action_token_limit: int = Field(default=1200, gt=0)


class ModerationSettings(_Group):
    """Limiar de bloqueio por categoria (category_scores de 0 a 1)."""

    default_threshold: float = Field(default=0.5, ge=0, le=1)
    thresholds: dict[str, float] = {
        "violence": 0.85,
        "violence/graphic": 0.85,
        "harassment": 0.85,
        "harassment/threatening": 0.6,
        "hate": 0.6,
        "hate/threatening": 0.3,
        "illicit": 0.85,
        "illicit/violent": 0.6,
        "sexual": 0.6,
        "sexual/minors": 0.1,
        "self-harm": 0.3,
        "self-harm/intent": 0.3,
        "self-harm/instructions": 0.3,
    }


class ShopSettings(_Group):
    """Loja (incident-shop); sem URL, usa os cenários dummy."""

    url: str | None = None
    timeout_s: float = Field(default=5.0, gt=0)
    max_groups: int = Field(default=10, gt=0)
    logs_limit: int = Field(default=500, gt=0)

    @field_validator("url", mode="before")
    @classmethod
    def _empty_url_is_none(cls, value: Any) -> Any:
        return value or None


class GithubSettings(_Group):
    """Comparação de versões no GitHub."""

    repo: str = "erato690/incident-shop"
    timeout_s: float = Field(default=10.0, gt=0)


class TracingSettings(_Group):
    """Rastreamento no LangSmith (a chave fica em LANGSMITH_API_KEY)."""

    enabled: bool = False
    project: str | None = "incident-agent"


class TesterSettings(_Group):
    """Testador (agente A2A): qual implementação verifica e onde o servidor está.

    `url` é o endereço que o cliente (o nó do grafo) usa; None sobe o servidor em memória, sem
    porta. `public_url` é o endereço que o servidor anuncia no Agent Card (o a2a-sdk conecta
    nele); None usa `http://host:port`. `host` e `port` são os do `uvicorn` que serve a app.
    """

    implementation: Literal["langgraph", "adk"] = "langgraph"
    url: str | None = None
    public_url: str | None = None
    host: str = "127.0.0.1"
    port: int = Field(default=8001, gt=0, lt=65536)

    @property
    def announced_url(self) -> str:
        """Endereço que o Agent Card anuncia."""
        return self.public_url or f"http://{self.host}:{self.port}"


class ProductionSettings(_Group):
    """Modo produção: nomes das tabelas e funções do Supabase (a URL e as chaves ficam no .env:
    SUPABASE_URL, SUPABASE_SERVICE_KEY e SUPABASE_DB_URL)."""

    documents_table: str = "documents"
    documents_query: str = "match_documents"
    memory_table: str = "memory_documents"
    memory_query: str = "match_memory_documents"
    upload_chunk_size: int = Field(default=500, gt=0)


class PathsSettings(_Group):
    """Pastas e arquivos; caminho relativo vale a partir da raiz do repositório."""

    model_config = ConfigDict(extra="ignore", validate_default=True)

    checkpoint_file: Path = Path("saida/checkpoints.sqlite")
    postmortem_dir: Path = Path("saida/postmortem")
    database: Path = Path("dados/incidentes.db")
    memory_file: Path = Path("dados_dummy/memoria_longo_prazo.json")
    scenarios_dir: Path = Path("dados_dummy/cenarios")
    documents_dir: Path = Path("dados/documentos")
    index_dir: Path = Path("dados/indice_faiss")

    @field_validator("*")
    @classmethod
    def _absolute(cls, value: Path) -> Path:
        return value if value.is_absolute() else ROOT / value


# Nomes antigos de variável de ambiente -> (grupo, chave). Valem sobre o config.yml.
LEGACY_ENV: dict[str, tuple[str, str]] = {
    "LLM_PROVEDOR": ("llm", "provider"),
    "CENARIO": ("investigation", "scenario"),
    "LOJA_URL": ("shop", "url"),
    "LANGSMITH_TRACING": ("tracing", "enabled"),
    "LANGSMITH_PROJECT": ("tracing", "project"),
    "TESTER_A2A_URL": ("tester", "url"),
    "TESTER_IMPLEMENTATION": ("tester", "implementation"),
}


class Settings(BaseSettings):
    """Todas as configurações do agente, agrupadas."""

    model_config = SettingsConfigDict(
        env_nested_delimiter="__",
        extra="ignore",
        yaml_file=DEFAULT_CONFIG,
        env_file=".env",
        env_ignore_empty=True,
    )

    mode: Literal["dummy", "production"] = "dummy"  # dummy: SQLite e RAM; production: Supabase
    llm: LLMSettings = LLMSettings()
    history: HistorySettings = HistorySettings()
    investigation: InvestigationSettings = InvestigationSettings()
    specialists: SpecialistsSettings = SpecialistsSettings()
    consensus: ConsensusSettings = ConsensusSettings()
    memory: MemorySettings = MemorySettings()
    retrieval: RetrievalSettings = RetrievalSettings()
    moderation: ModerationSettings = ModerationSettings()
    shop: ShopSettings = ShopSettings()
    github: GithubSettings = GithubSettings()
    tracing: TracingSettings = TracingSettings()
    tester: TesterSettings = TesterSettings()
    production: ProductionSettings = ProductionSettings()
    paths: PathsSettings = PathsSettings()

    # Nomes antigos de variável de ambiente; só recebem o valor e o repassam ao grupo.
    legacy_llm_provedor: str | None = Field(
        default=None, validation_alias=AliasChoices("LLM_PROVEDOR"), exclude=True, repr=False
    )
    legacy_cenario: str | None = Field(
        default=None, validation_alias=AliasChoices("CENARIO"), exclude=True, repr=False
    )
    legacy_loja_url: str | None = Field(
        default=None, validation_alias=AliasChoices("LOJA_URL"), exclude=True, repr=False
    )
    legacy_langsmith_tracing: str | None = Field(
        default=None, validation_alias=AliasChoices("LANGSMITH_TRACING"), exclude=True, repr=False
    )
    legacy_langsmith_project: str | None = Field(
        default=None, validation_alias=AliasChoices("LANGSMITH_PROJECT"), exclude=True, repr=False
    )
    legacy_tester_a2a_url: str | None = Field(
        default=None, validation_alias=AliasChoices("TESTER_A2A_URL"), exclude=True, repr=False
    )
    legacy_tester_implementation: str | None = Field(
        default=None,
        validation_alias=AliasChoices("TESTER_IMPLEMENTATION"),
        exclude=True,
        repr=False,
    )

    @model_validator(mode="before")
    @classmethod
    def _apply_legacy_names(cls, data: Any) -> Any:
        """Copia os nomes antigos de variável para o grupo certo."""
        if not isinstance(data, dict):
            return data
        data = dict(data)
        for legacy, (group, key) in LEGACY_ENV.items():
            value = data.pop(legacy, None)
            if value not in (None, ""):
                data[group] = {**(data.get(group) or {}), key: value}
        return data

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        """Ordem: código > ambiente > .env > config.yml > padrões."""
        return (
            init_settings,
            env_settings,
            dotenv_settings,
            YamlConfigSettingsSource(settings_cls),
        )


def load_settings(
    yaml_file: str | Path | None = DEFAULT_CONFIG,
    env_file: str | Path | None = ".env",
    **overrides: Any,
) -> Settings:
    """Monta as configurações com fontes explícitas (testes e composição).

    `None` desliga a fonte: `yaml_file=None` ignora o config.yml e `env_file=None` ignora o .env.
    """

    class _Loaded(Settings):
        model_config = SettingsConfigDict(yaml_file=yaml_file)

    return _Loaded(_env_file=env_file, **overrides)  # type: ignore[call-arg]


def _config_path() -> Path:
    raw = os.environ.get(CONFIG_ENV_VAR)
    if not raw:
        return DEFAULT_CONFIG
    path = Path(raw)
    return path if path.is_absolute() else ROOT / path


def env_file_path() -> Path | None:
    raw = os.environ.get(ENV_FILE_ENV_VAR)
    if raw is None:
        return ROOT / ".env"
    return Path(raw) if raw else None  # vazio = não ler .env


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Configurações do processo, lidas uma vez (config em INCIDENT_CONFIG ou `config.yml`)."""
    return load_settings(_config_path(), env_file_path())


def reset_settings_cache() -> None:
    """Esquece as configurações lidas (testes e recarga)."""
    get_settings.cache_clear()
