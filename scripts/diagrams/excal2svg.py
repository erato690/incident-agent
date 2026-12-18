"""Converte um diagrama `.excalidraw` em SVG estático (para embutir em página).

Uso: python excal2svg.py diagrama.excalidraw saida.svg
O título solto (elemento e0) fica de fora; a página já tem o próprio título.
"""

import html
import json
import sys


def convert(path: str, attributes: str = "") -> str:
    """SVG do diagrama; `atributos` entra na tag <svg> (role, aria-label, data-fonte)."""
    with open(path, encoding="utf-8") as f:
        d = json.load(f)
    return "\n".join(_svg(d, attributes))


def _svg(d: dict, attributes: str) -> list[str]:
    els = [e for e in d["elements"] if not e.get("isDeleted") and e["id"] != "e0"]
    by_id = {e["id"]: e for e in els}
    xs, ys = [], []
    for e in els:
        xs += [e["x"], e["x"] + e["width"]]
        ys += [e["y"], e["y"] + e["height"]]
    x0, y0 = min(xs) - 10, min(ys) - 10
    width, height = max(xs) - x0 + 10, max(ys) - y0 + 10
    out = [
        f'<svg {attributes}viewBox="{x0:.0f} {y0:.0f} {width:.0f} {height:.0f}" '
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
            background = e["backgroundColor"] if e["backgroundColor"] != "transparent" else "none"
            out.append(
                f'<rect x="{e["x"]}" y="{e["y"]}" width="{e["width"]}" '
                f'height="{e["height"]}" rx="{r}" fill="{background}" '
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
        text_align = e["textAlign"]
        ax = e["x"] + (
            e["width"] / 2 if text_align == "center" else e["width"] if text_align == "right" else 0
        )
        anchor = {"center": "middle", "right": "end"}.get(text_align, "start")
        container_el = by_id.get(e.get("containerId"))
        if container_el is not None and container_el["type"] == "arrow":
            out.append(
                f'<rect x="{e["x"] - 3}" y="{e["y"] - 1}" width="{e["width"] + 6}" '
                f'height="{e["height"] + 2}" fill="#ffffff"/>'
            )
        tsp = "".join(
            f'<tspan x="{ax:.1f}" y="{e["y"] + lh * i + fs * 0.95:.1f}">{html.escape(line)}</tspan>'
            for i, line in enumerate(lines)
        )
        weight = ' font-weight="600"' if fs >= 16 and container_el is None else ""
        out.append(
            f'<text font-size="{fs}" fill="{e["strokeColor"]}" text-anchor="{anchor}"{weight}>'
            f"{tsp}</text>"
        )
    out.append("</svg>")
    return out


if __name__ == "__main__":
    svg = convert(sys.argv[1])
    with open(sys.argv[2], "w", encoding="utf-8") as f:
        f.write(svg)
    print("ok")
