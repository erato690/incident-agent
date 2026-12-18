"""Troca cada <svg data-fonte="diagrams/x.excalidraw" ...> de uma página pelo SVG do .excalidraw.

Uso, na raiz do repositório:
    python scripts/diagramas/embutir_svgs.py docs/desenho-etapa2/index.html
Mantém os atributos role, aria-label e data-fonte da tag original.
"""

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from excal2svg import converter  # noqa: E402

BLOCO = re.compile(r'<svg ([^>]*?)data-fonte="([^"]+)"([^>]*)>.*?</svg>', re.DOTALL)


def _attr(nome: str, texto: str) -> str:
    m = re.search(rf'{nome}="([^"]*)"', texto)
    return f'{nome}="{m.group(1)}" ' if m else ""


def embutir(pagina: Path) -> int:
    html = pagina.read_text(encoding="utf-8")
    trocas = 0

    def trocar(m: re.Match) -> str:
        nonlocal trocas
        trocas += 1
        attrs = m.group(1) + m.group(3)
        extras = _attr("role", attrs) + _attr("aria-label", attrs) + f'data-fonte="{m.group(2)}" '
        return converter(m.group(2), extras)

    pagina.write_text(BLOCO.sub(trocar, html), encoding="utf-8")
    return trocas


if __name__ == "__main__":
    print(embutir(Path(sys.argv[1])), "diagramas embutidos")
