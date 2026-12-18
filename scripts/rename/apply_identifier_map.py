"""Apply the Portuguese-to-English identifier map to project code (decision R5).

Renames NAME tokens found in the map. String literals are renamed only when the whole literal is a
mapped identifier and is not a data key (scenario JSON keys, GitHub fixtures, message batteries, DB
tables and columns); dotted module paths such as "agent.tools.buscar_logs" are renamed segment by
segment. Run from the repository root after merging the maps:

    python scripts/rename/apply_identifier_map.py scripts/rename/maps/merged.json
"""

import io
import json
import re
import sqlite3
import sys
import tokenize
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FOLDERS = ("agent", "app", "scripts", "tests")
DATA_JSON = ["dados_dummy/cenarios", "dados_dummy/github", "dados_dummy"]
DOTTED = re.compile(r"^(agent|app|scripts|tests)(\.\w+)+$")
STRING = re.compile(r'^(?P<prefix>[rRbBuU]?)(?P<quote>\'|")(?P<body>\w+)(?P=quote)$')


def collect_keys(value, keys: set[str]) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            keys.add(str(key))
            collect_keys(item, keys)
    elif isinstance(value, list):
        for item in value:
            collect_keys(item, keys)


def data_keys() -> set[str]:
    keys: set[str] = set()
    for folder in DATA_JSON:
        for path in (ROOT / folder).glob("*.json"):
            if path.name == "memoria_longo_prazo.json":
                continue
            collect_keys(json.loads(path.read_text(encoding="utf-8")), keys)
    with sqlite3.connect(ROOT / "dados" / "incidentes.db") as connection:
        for (table,) in connection.execute("SELECT name FROM sqlite_master WHERE type='table'"):
            keys.add(table)
            keys.update(row[1] for row in connection.execute(f"PRAGMA table_info({table})"))
    for path in ROOT.rglob("*"):
        if any(part.startswith(".") for part in path.relative_to(ROOT).parts):
            continue
        keys.add(path.name)
        keys.add(path.stem)
    return keys


def model_fields() -> set[str]:
    """Field names of classes defined in agent/ (pydantic models, TypedDicts, dataclasses)."""
    import ast

    fields: set[str] = set()
    for path in (ROOT / "agent").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ClassDef):
                for item in node.body:
                    if isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name):
                        fields.add(item.target.id)
    return fields


PLACEHOLDER = re.compile(r"\{(\w+)\}")


def rename_placeholders(text: str, mapping: dict[str, str]) -> str | None:
    if text[:1] in "fF" or "{" not in text:
        return None
    new = PLACEHOLDER.sub(lambda m: "{" + mapping.get(m[1], m[1]) + "}", text)
    return new if new != text else None


def rename_string(text: str, mapping: dict[str, str], protected: set[str]) -> str | None:
    match = STRING.match(text)
    if match:
        body = match["body"]
        if body in mapping and body not in protected:
            return f"{match['prefix']}{match['quote']}{mapping[body]}{match['quote']}"
        return None
    quote = text[-1] if text[-1:] in "\"'" else ""
    if quote and text[:1] == quote and DOTTED.match(text[1:-1]):
        parts = [mapping.get(part, part) for part in text[1:-1].split(".")]
        new = quote + ".".join(parts) + quote
        return new if new != text else None
    return rename_placeholders(text, mapping)


def rewrite(source: str, mapping: dict[str, str], protected: set[str]) -> str:
    edits = []
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        new = None
        if token.type == tokenize.NAME and token.string in mapping:
            new = mapping[token.string]
        elif token.type == tokenize.STRING:
            new = rename_string(token.string, mapping, protected)
        if new is not None:
            edits.append((token.start, token.end, new))
    lines = source.splitlines(keepends=True)
    for (row_start, col_start), (row_end, col_end), new in reversed(edits):
        first, last = lines[row_start - 1], lines[row_end - 1]
        merged = first[:col_start] + new + last[col_end:]
        lines[row_start - 1 : row_end] = [merged]
    return "".join(lines)


def main(map_path: str) -> None:
    mapping = json.loads(Path(map_path).read_text(encoding="utf-8"))
    protected = data_keys() - model_fields()
    changed = 0
    for folder in FOLDERS:
        for path in (ROOT / folder).rglob("*.py"):
            if "rename" in path.parts:
                continue
            source = path.read_text(encoding="utf-8")
            new = rewrite(source, mapping, protected)
            if new != source:
                path.write_text(new, encoding="utf-8")
                changed += 1
    print(f"{changed} files changed; {len(protected)} protected data keys")


if __name__ == "__main__":
    main(sys.argv[1])
