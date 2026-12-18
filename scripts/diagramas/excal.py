"""Edição dos diagramas `.excalidraw` da etapa 2 direto no JSON.

O arquivo `.excalidraw` é a fonte. Este módulo acha elementos pelo texto, troca textos, move caixas
com o texto preso nelas, apaga elementos e acrescenta caixas, textos e setas no mesmo estilo dos que
já existem.
"""

import json
import random

FONTE = 2  # Helvetica no Excalidraw
TXT = "#1f2933"

# papel -> (traço, fundo); os mesmos tons usados nos diagramas
PAPEIS = {
    "llm": ("#159a6b", "#d5eee4"),
    "sistema": ("#2a78d6", "#d9e7f8"),
    "fixa": ("#e8701f", "#fbe5d4"),
    "externo": ("#5f6368", "#e8e9ea"),
    "grupo": ("#b0368a", "#f3dbea"),
}


class Diagrama:
    def __init__(self, caminho: str):
        self.caminho = caminho
        with open(caminho, encoding="utf-8") as f:
            self.doc = json.load(f)
        self.els = self.doc["elements"]
        self._seq = 1 + max(int(e["id"][1:]) for e in self.els if e["id"][1:].isdigit())

    # --- busca -------------------------------------------------------------------------------
    def por_id(self, id_: str) -> dict:
        return next(e for e in self.els if e["id"] == id_)

    def texto(self, trecho: str) -> dict:
        """O elemento de texto que contém o trecho (precisa ser único)."""
        achados = [
            e
            for e in self.els
            if e["type"] == "text" and trecho in e["text"] and not e.get("isDeleted")
        ]
        if len(achados) != 1:
            raise ValueError(f"{len(achados)} textos com {trecho!r}")
        return achados[0]

    def caixa(self, trecho: str) -> dict:
        """O contêiner do texto que contém o trecho."""
        return self.por_id(self.texto(trecho)["containerId"])

    # --- edição ------------------------------------------------------------------------------
    def trocar_texto(self, trecho: str, novo: str, tam: int | None = None) -> None:
        t = self.texto(trecho)
        t["text"] = t["originalText"] = novo
        if tam:
            t["fontSize"] = tam
        self._medir(t)
        if t.get("containerId"):
            cont = self.por_id(t["containerId"])
            if cont["type"] == "arrow":
                self._rotulo_no_meio(
                    t, [(cont["x"] + px, cont["y"] + py) for px, py in cont["points"]]
                )
            else:
                self._centralizar(t, cont)

    def posicionar_rotulo(self, seta: dict, cx: float, cy: float) -> None:
        """Centro do rótulo da seta num ponto escolhido."""
        for b in seta.get("boundElements") or []:
            if b["type"] == "text":
                t = self.por_id(b["id"])
                t["x"], t["y"] = cx - t["width"] / 2, cy - t["height"] / 2

    def mover(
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
                self._centralizar(self.por_id(b["id"]), el)

    def apagar(self, el: dict) -> None:
        """Apaga o elemento e o texto preso nele, e solta as setas ligadas a ele."""
        ids = {el["id"]} | {b["id"] for b in el.get("boundElements") or [] if b["type"] == "text"}
        for e in self.els:
            for lado in ("startBinding", "endBinding"):
                if (e.get(lado) or {}).get("elementId") in ids:
                    e[lado] = None
            if e.get("boundElements"):
                e["boundElements"] = [b for b in e["boundElements"] if b["id"] not in ids]
        self.els[:] = [e for e in self.els if e["id"] not in ids]

    def trajeto(self, seta: dict, pontos: list[tuple[float, float]]) -> None:
        """Novo trajeto da seta, em coordenadas absolutas; o rótulo vai para o meio."""
        x0, y0 = pontos[0]
        seta["x"], seta["y"] = x0, y0
        seta["points"] = [[px - x0, py - y0] for px, py in pontos]
        xs = [p[0] for p in seta["points"]]
        ys = [p[1] for p in seta["points"]]
        seta["width"], seta["height"] = max(xs) - min(xs), max(ys) - min(ys)
        for b in seta.get("boundElements") or []:
            if b["type"] == "text":
                self._rotulo_no_meio(self.por_id(b["id"]), pontos)

    # --- criação -----------------------------------------------------------------------------
    def nova_caixa(self, x, y, w, h, rotulo, papel="sistema", tam=16, tracejada=False) -> dict:
        traco, fundo = PAPEIS[papel]
        caixa = self._base(
            "rectangle",
            x,
            y,
            w,
            h,
            strokeColor=traco,
            backgroundColor=fundo,
            roundness={"type": 3},
            strokeStyle="dashed" if tracejada else "solid",
        )
        if rotulo:
            t = self._texto_base(rotulo, tam, caixa["id"], "center", "middle")
            self._centralizar(t, caixa)
            caixa["boundElements"] = [{"type": "text", "id": t["id"]}]
        return caixa

    def novo_texto(self, x, y, conteudo, tam=13, cor="#5f6368") -> dict:
        t = self._texto_base(conteudo, tam, None, "left", "top", cor)
        t["x"], t["y"] = x, y
        return t

    def nova_seta(
        self, origem: dict | None, destino: dict | None, pontos, rotulo="", tracejada=False
    ) -> dict:
        x0, y0 = pontos[0]
        seta = self._base(
            "arrow",
            x0,
            y0,
            0,
            0,
            strokeColor=TXT,
            backgroundColor="transparent",
            strokeStyle="dashed" if tracejada else "solid",
        )
        seta.update(
            points=[[0, 0]],
            lastCommittedPoint=None,
            startArrowhead=None,
            endArrowhead="arrow",
            elbowed=False,
            startBinding=None,
            endBinding=None,
        )
        for lado, alvo in (("startBinding", origem), ("endBinding", destino)):
            if alvo is not None:
                seta[lado] = {"elementId": alvo["id"], "focus": 0, "gap": 4}
                alvo.setdefault("boundElements", []).append({"type": "arrow", "id": seta["id"]})
        if rotulo:
            t = self._texto_base(rotulo, 12, seta["id"], "center", "middle")
            seta["boundElements"] = [{"type": "text", "id": t["id"]}]
        self.trajeto(seta, pontos)
        return seta

    def salvar(self) -> None:
        with open(self.caminho, "w", encoding="utf-8") as f:
            json.dump(self.doc, f, ensure_ascii=False, indent=1)

    # --- internos ----------------------------------------------------------------------------
    def _novo_id(self) -> str:
        self._seq += 1
        return f"e{self._seq}"

    def _base(self, tipo, x, y, w, h, **kw) -> dict:
        el = {
            "id": self._novo_id(),
            "type": tipo,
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

    def _texto_base(self, conteudo, tam, container, alinhar, vertical, cor=TXT) -> dict:
        t = self._base("text", 0, 0, 0, 0, strokeColor=cor)
        t.update(
            text=conteudo,
            originalText=conteudo,
            fontSize=tam,
            fontFamily=FONTE,
            textAlign=alinhar,
            verticalAlign=vertical,
            containerId=container,
            lineHeight=1.25,
            autoResize=True,
        )
        self._medir(t)
        return t

    @staticmethod
    def _medir(t: dict) -> None:
        linhas = t["text"].split("\n")
        t["width"] = round(max(len(linha) for linha in linhas) * t["fontSize"] * 0.55, 1)
        t["height"] = round(len(linhas) * t["fontSize"] * t.get("lineHeight", 1.25), 1)

    @staticmethod
    def _centralizar(t: dict, caixa: dict) -> None:
        t["x"] = caixa["x"] + (caixa["width"] - t["width"]) / 2
        t["y"] = caixa["y"] + (caixa["height"] - t["height"]) / 2

    @staticmethod
    def _rotulo_no_meio(t: dict, pontos) -> None:
        # meio do trecho mais longo
        trechos = list(zip(pontos, pontos[1:], strict=False))
        (ax, ay), (bx, by) = max(
            trechos, key=lambda s: abs(s[1][0] - s[0][0]) + abs(s[1][1] - s[0][1])
        )
        t["x"] = (ax + bx) / 2 - t["width"] / 2
        t["y"] = (ay + by) / 2 - t["height"] / 2
