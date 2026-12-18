"""Report scopes where two different identifiers would get the same English name."""

import ast
import json
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)


def used_names(node: ast.AST) -> set[str]:
    names = set()
    for child in ast.walk(node):
        if isinstance(child, ast.Name):
            names.add(child.id)
        elif isinstance(child, ast.arg):
            names.add(child.arg)
        elif isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(child.name)
        elif isinstance(child, ast.Attribute):
            names.add("." + child.attr)
        elif isinstance(child, ast.keyword) and child.arg:
            names.add("=" + child.arg)
    return names


def check(mapping: dict[str, str]) -> list[str]:
    problems = []
    for folder in ("agent", "app", "scripts", "tests"):
        for path in (ROOT / folder).rglob("*.py"):
            if "rename" in path.parts:
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"))
            scopes = [tree] + [n for n in ast.walk(tree) if isinstance(n, SCOPES)]
            for scope in scopes:
                final = defaultdict(set)
                for name in used_names(scope):
                    prefix = name[0] if name[0] in ".=" else ""
                    bare = name.lstrip(".=")
                    final[prefix + mapping.get(bare, bare)].add(name)
                for new, olds in final.items():
                    if len(olds) > 1:
                        label = getattr(scope, "name", "<module>")
                        problems.append(
                            f"{path.relative_to(ROOT)}:{label}: {new} <- {sorted(olds)}"
                        )
    return sorted(set(problems))


if __name__ == "__main__":
    for line in check(json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))):
        print(line)
