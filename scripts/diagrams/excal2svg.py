"""Converte um diagrama `.excalidraw` em SVG estático (para embutir em página).

Uso: python excal2svg.py diagrama.excalidraw saida.svg
O título solto (elemento e0) fica de fora; a página já tem o próprio título.
"""

import html
import json
import sys


def converter(caminho: str, atributos: str = "") -> str:
    """SVG do diagrama; `atributos` entra na tag <svg> (role, aria-label, data-fonte)."""
    with open(caminho, encoding="utf-8") as f:
        d = json.load(f)
    return "\n".join(_svg(d, atributos))


def _svg(d: dict, atributos: str) -> list[str]:
    els = [e for e in d["elements"] if not e.get("isDeleted") and e["id"] != "e0"]
    byid = {e["id"]: e for e in els}
    xs, ys = [], []
    for e in els:
        xs += [e["x"], e["x"] + e["width"]]
        ys += [e["y"], e["y"] + e["height"]]
    x0, y0 = min(xs) - 10, min(ys) - 10
    largura, altura = max(xs) - x0 + 10, max(ys) - y0 + 10
    out = [
        f'<svg {atributos}viewBox="{x0:.0f} {y0:.0f} {largura:.0f} {altura:.0f}" '
        'xmlns="http://www.w3.org/2000/svg" font-family="Inter,Helvetica,Arial,sans-serif">',
        '<defs><marker id="ah" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" '
        'markerHeight="7" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10" fill="none" '
        'stroke="context-stroke" stroke-width="1.6"/></marker></defs>',
    ]

    def dash(e):
        return ' stroke-dasharray="8 6"' if e["strokeStyle"] == "dashed" else ""

    for e in els:
        t = e["type"]
        if t == "rectangle":
            r = 10 if e.get("roundness") else 0
            fundo = e["backgroundColor"] if e["backgroundColor"] != "transparent" else "none"
            out.append(
                f'<rect x="{e["x"]}" y="{e["y"]}" width="{e["width"]}" '
                f'height="{e["height"]}" rx="{r}" fill="{fundo}" '
                f'stroke="{e["strokeColor"]}" stroke-width="1.6"{dash(e)}/>'
            )
        elif t == "ellipse":
            out.append(
                f'<ellipse cx="{e["x"] + e["width"] / 2}" cy="{e["y"] + e["height"] / 2}" '
                f'rx="{e["width"] / 2}" ry="{e["height"] / 2}" fill="{e["backgroundColor"]}" '
                f'stroke="{e["strokeColor"]}" stroke-width="1.6"/>'
            )
        elif t == "arrow":
            pts = " ".join(f"{e['x'] + p[0]},{e['y'] + p[1]}" for p in e["points"])
            out.append(
                f'<polyline points="{pts}" fill="none" stroke="{e["strokeColor"]}" '
                f'stroke-width="1.6"{dash(e)} marker-end="url(#ah)"/>'
            )
    for e in els:
        if e["type"] != "text":
            continue
        lines = e["text"].split("\n")
        fs = e["fontSize"]
        lh = fs * e.get("lineHeight", 1.25)
        al = e["textAlign"]
        ax = e["x"] + (e["width"] / 2 if al == "center" else e["width"] if al == "right" else 0)
        anchor = {"center": "middle", "right": "end"}.get(al, "start")
        cont = byid.get(e.get("containerId"))
        if cont is not None and cont["type"] == "arrow":
            out.append(
                f'<rect x="{e["x"] - 3}" y="{e["y"] - 1}" width="{e["width"] + 6}" '
                f'height="{e["height"] + 2}" fill="#ffffff"/>'
            )
        tsp = "".join(
            f'<tspan x="{ax:.1f}" y="{e["y"] + lh * i + fs * 0.95:.1f}">'
            f"{html.escape(linha)}</tspan>"
            for i, linha in enumerate(lines)
        )
        weight = ' font-weight="600"' if fs >= 16 and cont is None else ""
        out.append(
            f'<text font-size="{fs}" fill="{e["strokeColor"]}" text-anchor="{anchor}"{weight}>'
            f"{tsp}</text>"
        )
    out.append("</svg>")
    return out


if __name__ == "__main__":
    svg = converter(sys.argv[1])
    with open(sys.argv[2], "w", encoding="utf-8") as f:
        f.write(svg)
    print("ok")
