"""Edição dos diagramas `.excalidraw` da etapa 2 direto no JSON.

O arquivo `.excalidraw` é a fonte. Este módulo acha elementos pelo texto, troca textos, move caixas
com o texto preso nelas, apaga elementos e acrescenta caixas, textos e setas no mesmo estilo dos que
já existem.
"""

import json
import random

SOURCE = 2  # Helvetica no Excalidraw
TXT = "#1f2933"

# papel -> (traço, fundo); os mesmos tons usados nos diagramas
ROLES = {
    "llm": ("#159a6b", "#d5eee4"),
    "system_text": ("#2a78d6", "#d9e7f8"),
    "fixed": ("#e8701f", "#fbe5d4"),
    "externo": ("#5f6368", "#e8e9ea"),
    "grupo": ("#b0368a", "#f3dbea"),
}


class Diagram:
    def __init__(self, path: str):
        self.path = path
        with open(path, encoding="utf-8") as f:
            self.doc = json.load(f)
        self.els = self.doc["elements"]
        self._seq = 1 + max(int(e["id"][1:]) for e in self.els if e["id"][1:].isdigit())

    # --- busca -------------------------------------------------------------------------------
    def by_id(self, id_: str) -> dict:
        return next(e for e in self.els if e["id"] == id_)

    def text(self, snippet: str) -> dict:
        """O elemento de texto que contém o trecho (precisa ser único)."""
        findings = [
            e
            for e in self.els
            if e["type"] == "text" and snippet in e["text"] and not e.get("isDeleted")
        ]
        if len(findings) != 1:
            raise ValueError(f"{len(findings)} textos com {snippet!r}")
        return findings[0]

    def box(self, snippet: str) -> dict:
        """O contêiner do texto que contém o trecho."""
        return self.by_id(self.text(snippet)["containerId"])

    # --- edição ------------------------------------------------------------------------------
    def replace_text(self, snippet: str, new_item: str, font_size: int | None = None) -> None:
        t = self.text(snippet)
        t["text"] = t["originalText"] = new_item
        if font_size:
            t["fontSize"] = font_size
        self._measure(t)
        if t.get("containerId"):
            container_el = self.by_id(t["containerId"])
            if container_el["type"] == "arrow":
                self._label_in_middle(
                    t,
                    [
                        (container_el["x"] + px, container_el["y"] + py)
                        for px, py in container_el["points"]
                    ],
                )
            else:
                self._center(t, container_el)

    def place_label(self, arrow: dict, cx: float, cy: float) -> None:
        """Centro do rótulo da seta num ponto escolhido."""
        for b in arrow.get("boundElements") or []:
            if b["type"] == "text":
                t = self.by_id(b["id"])
                t["x"], t["y"] = cx - t["width"] / 2, cy - t["height"] / 2

    def move(
        self,
        el: dict,
        x: float | None = None,
        y: float | None = None,
        w: float | None = None,
        h: float | None = None,
    ) -> None:
        """Move e redimensiona uma caixa; o texto preso nela vai junto."""
        if x is not None:
            el["x"] = x
        if y is not None:
            el["y"] = y
        if w is not None:
            el["width"] = w
        if h is not None:
            el["height"] = h
        for b in el.get("boundElements") or []:
            if b["type"] == "text":
                self._center(self.by_id(b["id"]), el)

    def delete(self, el: dict) -> None:
        """Apaga o elemento e o texto preso nele, e solta as setas ligadas a ele."""
        ids = {el["id"]} | {b["id"] for b in el.get("boundElements") or [] if b["type"] == "text"}
        for e in self.els:
            for side in ("startBinding", "endBinding"):
                if (e.get(side) or {}).get("elementId") in ids:
                    e[side] = None
            if e.get("boundElements"):
                e["boundElements"] = [b for b in e["boundElements"] if b["id"] not in ids]
        self.els[:] = [e for e in self.els if e["id"] not in ids]

    def path_steps(self, arrow: dict, points: list[tuple[float, float]]) -> None:
        """Novo trajeto da seta, em coordenadas absolutas; o rótulo vai para o meio."""
        x0, y0 = points[0]
        arrow["x"], arrow["y"] = x0, y0
        arrow["points"] = [[px - x0, py - y0] for px, py in points]
        xs = [p[0] for p in arrow["points"]]
        ys = [p[1] for p in arrow["points"]]
        arrow["width"], arrow["height"] = max(xs) - min(xs), max(ys) - min(ys)
        for b in arrow.get("boundElements") or []:
            if b["type"] == "text":
                self._label_in_middle(self.by_id(b["id"]), points)

    # --- criação -----------------------------------------------------------------------------
    def new_box(self, x, y, w, h, label, role="system_text", font_size=16, dashed=False) -> dict:
        stroke, background = ROLES[role]
        box = self._base(
            "rectangle",
            x,
            y,
            w,
            h,
            strokeColor=stroke,
            backgroundColor=background,
            roundness={"type": 3},
            strokeStyle="dashed" if dashed else "solid",
        )
        if label:
            t = self._base_text(label, font_size, box["id"], "center", "middle")
            self._center(t, box)
            box["boundElements"] = [{"type": "text", "id": t["id"]}]
        return box

    def new_text(self, x, y, content, font_size=13, color="#5f6368") -> dict:
        t = self._base_text(content, font_size, None, "left", "top", color)
        t["x"], t["y"] = x, y
        return t

    def new_arrow(
        self, origin: dict | None, destination: dict | None, points, label="", dashed=False
    ) -> dict:
        x0, y0 = points[0]
        arrow = self._base(
            "arrow",
            x0,
            y0,
            0,
            0,
            strokeColor=TXT,
            backgroundColor="transparent",
            strokeStyle="dashed" if dashed else "solid",
        )
        arrow.update(
            points=[[0, 0]],
            lastCommittedPoint=None,
            startArrowhead=None,
            endArrowhead="arrow",
            elbowed=False,
            startBinding=None,
            endBinding=None,
        )
        for side, target in (("startBinding", origin), ("endBinding", destination)):
            if target is not None:
                arrow[side] = {"elementId": target["id"], "focus": 0, "gap": 4}
                target.setdefault("boundElements", []).append({"type": "arrow", "id": arrow["id"]})
        if label:
            t = self._base_text(label, 12, arrow["id"], "center", "middle")
            arrow["boundElements"] = [{"type": "text", "id": t["id"]}]
        self.path_steps(arrow, points)
        return arrow

    def save(self) -> None:
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(self.doc, f, ensure_ascii=False, indent=1)

    # --- internos ----------------------------------------------------------------------------
    def _new_id(self) -> str:
        self._seq += 1
        return f"e{self._seq}"

    def _base(self, kind, x, y, w, h, **kw) -> dict:
        el = {
            "id": self._new_id(),
            "type": kind,
            "x": x,
            "y": y,
            "width": w,
            "height": h,
            "angle": 0,
            "strokeColor": TXT,
            "backgroundColor": "transparent",
            "fillStyle": "solid",
            "strokeWidth": 2,
            "strokeStyle": "solid",
            "roughness": 0,
            "opacity": 100,
            "groupIds": [],
            "frameId": None,
            "roundness": None,
            "seed": random.randint(1, 2**31),
            "version": 1,
            "versionNonce": random.randint(1, 2**31),
            "isDeleted": False,
            "boundElements": [],
            "updated": 1,
            "link": None,
            "locked": False,
        }
        el.update(kw)
        self.els.append(el)
        return el

    def _base_text(self, content, font_size, container, align, vertical, color=TXT) -> dict:
        t = self._base("text", 0, 0, 0, 0, strokeColor=color)
        t.update(
            text=content,
            originalText=content,
            fontSize=font_size,
            fontFamily=SOURCE,
            textAlign=align,
            verticalAlign=vertical,
            containerId=container,
            lineHeight=1.25,
            autoResize=True,
        )
        self._measure(t)
        return t

    @staticmethod
    def _measure(t: dict) -> None:
        lines = t["text"].split("\n")
        t["width"] = round(max(len(line) for line in lines) * t["fontSize"] * 0.55, 1)
        t["height"] = round(len(lines) * t["fontSize"] * t.get("lineHeight", 1.25), 1)

    @staticmethod
    def _center(t: dict, box: dict) -> None:
        t["x"] = box["x"] + (box["width"] - t["width"]) / 2
        t["y"] = box["y"] + (box["height"] - t["height"]) / 2

    @staticmethod
    def _label_in_middle(t: dict, points) -> None:
        # meio do trecho mais longo
        snippets = list(zip(points, points[1:], strict=False))
        (ax, ay), (bx, by) = max(
            snippets, key=lambda s: abs(s[1][0] - s[0][0]) + abs(s[1][1] - s[0][1])
        )
        t["x"] = (ax + bx) / 2 - t["width"] / 2
        t["y"] = (ay + by) / 2 - t["height"] / 2
