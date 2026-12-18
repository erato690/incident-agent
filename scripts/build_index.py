"""Constrói o índice FAISS de dados/documentos/ (usa a chave da OpenAI para os embeddings).

Uso: python scripts/build_index.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dotenv import load_dotenv  # noqa: E402

from agent.memory import default_embeddings  # noqa: E402
from agent.retrieval import (  # noqa: E402
    DOCUMENTS_DIR,
    INDEX_DIR,
    build_index,
    load_documents,
    split,
)


def main() -> None:
    load_dotenv()
    build_index(default_embeddings(), INDEX_DIR, DOCUMENTS_DIR)
    chunks = len(split(load_documents(DOCUMENTS_DIR)))
    print(f"Índice gravado em {INDEX_DIR} ({chunks} pedaços).")


if __name__ == "__main__":
    main()
