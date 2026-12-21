"""Constrói o índice FAISS de dados/documentos/ (usa a chave da OpenAI para os embeddings).

Uso: python scripts/build_index.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dotenv import load_dotenv  # noqa: E402

from agent.memory import default_embeddings  # noqa: E402
from agent.retrieval import build_index, load_documents, split  # noqa: E402
from agent.settings import get_settings  # noqa: E402


def main() -> None:
    load_dotenv()
    paths = get_settings().paths
    build_index(default_embeddings(), paths.index_dir, paths.documents_dir)
    chunks = len(split(load_documents(paths.documents_dir)))
    print(f"Índice gravado em {paths.index_dir} ({chunks} pedaços).")


if __name__ == "__main__":
    main()
