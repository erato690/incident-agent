"""Troca cada <svg data-fonte="diagrams/x.excalidraw" ...> de uma página pelo SVG do .excalidraw.

Uso, na raiz do repositório:
    python scripts/diagrams/embed_svgs.py docs/desenho-etapa2/index.html
Mantém os atributos role, aria-label e data-fonte da tag original.
"""

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from excal2svg import convert  # noqa: E402

BLOCO = re.compile(r'<svg ([^>]*?)data-fonte="([^"]+)"([^>]*)>.*?</svg>', re.DOTALL)


def _attr(name: str, text: str) -> str:
    m = re.search(rf'{name}="([^"]*)"', text)
    return f'{name}="{m.group(1)}" ' if m else ""


def embed(page: Path) -> int:
    html = page.read_text(encoding="utf-8")
    replacements = 0

    def replace(m: re.Match) -> str:
        nonlocal replacements
        replacements += 1
        attrs = m.group(1) + m.group(3)
        extras = _attr("role", attrs) + _attr("aria-label", attrs) + f'data-fonte="{m.group(2)}" '
        return convert(m.group(2), extras)

    page.write_text(BLOCO.sub(replace, html), encoding="utf-8")
    return replacements


if __name__ == "__main__":
    print(embed(Path(sys.argv[1])), "diagramas embutidos")
