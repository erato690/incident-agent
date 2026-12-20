"""Carrega documentos e memória no Supabase local e cria as tabelas (modo produção).

Uso (com `supabase start` rodando e SUPABASE_URL, SUPABASE_SERVICE_KEY, SUPABASE_DB_URL e
OPENAI_API_KEY no .env):

    python scripts/load_supabase.py --schema      # cria tabelas, funções e as do checkpointer
    python scripts/load_supabase.py               # recarrega o que tem dados (apaga antes)
    python scripts/load_supabase.py --only documents
    python scripts/load_supabase.py --replace     # apaga as tabelas mesmo com a origem vazia
"""

import argparse
import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dotenv import load_dotenv  # noqa: E402

from agent.memory import LongTermMemory  # noqa: E402
from agent.multiagent.adapters.langgraph.production import (  # noqa: E402
    ProductionBackends,
    ProductionError,
    SupabaseStore,
    build_postgres_saver,
    build_production,
    connect_postgres,
    read_credentials,
)
from agent.retrieval import load_documents, split  # noqa: E402
from agent.settings import get_settings  # noqa: E402

SCHEMA_FILE = Path(__file__).resolve().parent / "supabase" / "create_tables.sql"


def apply_schema(
    db_url: str, connect: Callable[[str], Any] | None = None, saver_cls: Any = None
) -> None:
    """Roda `create_tables.sql` no Postgres do Supabase e cria as tabelas do checkpointer."""
    connect = connect or connect_postgres
    with connect(db_url) as connection:
        # O arquivo tem vários comandos: sem preparar (a conexão prepara tudo, prepare_threshold=0).
        connection.execute(SCHEMA_FILE.read_text(encoding="utf-8"), prepare=False)
    build_postgres_saver(db_url, connect=connect, saver_cls=saver_cls)


def load_documents_to(store: SupabaseStore, folder: Path, replace: bool = False) -> int:
    """Troca a tabela de documentos pelos pedaços dos `.md` da pasta; devolve quantos. Sem
    pedaços (pasta vazia), a tabela só é apagada com `replace`."""
    chunks = split(load_documents(folder))
    if not chunks and not replace:
        return 0
    store.clear()
    if chunks:
        store.add_documents(chunks)
    return len(chunks)


def load_memory_to(backends: ProductionBackends, file: Path, replace: bool = False) -> int:
    """Troca a tabela da memória pelos episódios e fatos do JSON; devolve quantos. Arquivo
    ausente nunca apaga a tabela; arquivo sem itens só a apaga com `replace`."""
    if not file.exists():
        return 0
    data = json.loads(file.read_text(encoding="utf-8"))
    count = len(data.get("episodica", [])) + len(data.get("semantica", []))
    if not count and not replace:
        return 0
    backends.memory_store.clear()  # type: ignore[attr-defined]
    LongTermMemory.load(file, backends.embeddings, store=backends.memory_store)
    return count


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--schema", action="store_true", help="cria tabelas e funções antes")
    parser.add_argument("--only", choices=["documents", "memory"], help="carrega só um dos dois")
    parser.add_argument(
        "--replace", action="store_true", help="apaga a tabela mesmo quando a origem está vazia"
    )
    args = parser.parse_args(argv)
    load_dotenv()
    try:
        if args.schema:
            apply_schema(read_credentials().require_db_url())
            print("Tabelas e funções criadas.")
        backends = build_production(use_checkpointer=False)
        paths = get_settings().paths
        if args.only != "memory":
            count = load_documents_to(backends.documents, paths.documents_dir, args.replace)  # type: ignore[arg-type]
            print(f"Documentos: {count} pedaços em {backends.documents.table_name}.")  # type: ignore[attr-defined]
        if args.only != "documents":
            count = load_memory_to(backends, paths.memory_file, args.replace)
            print(f"Memória: {count} itens (origem {paths.memory_file}).")
    except ProductionError as error:
        print(f"Erro: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
