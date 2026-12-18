"""Gera os diagramas (estilo C4 simples) em docs/img/.

Arquivos: contexto.png, componentes.png, componentes_fase2.png, componentes_fase3.png,
componentes_fase4.png e arquitetura_final.png.
"""

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch

OUTPUT = Path(__file__).resolve().parent.parent / "docs" / "img"
TXT = "#1f2933"

# Paleta única dos dois diagramas: papel -> (fundo claro, borda/cor forte).
# Cores fortes validadas com o validador de paleta da skill dataviz (modo claro, fundo branco,
# todos os pares): pessoa, nosso sistema, componente com modelo de linguagem e respostas fixas
# passam em faixa de luminosidade, croma, separação para daltonismo (pior ΔE 8,1), separação
# para visão normal (pior ΔE 21,5) e contraste >= 3:1. Externos ficam em cinza neutro (convenção
# C4) e o futuro em cinza mais claro com borda tracejada (codificação secundária).
# O fundo de cada caixa é a cor forte diluída em branco; o texto é sempre escuro (TXT).
PALETTE = {
    "pessoa": ("#f3dbea", "#b0368a"),  # magenta-ameixa
    "system_text": ("#d9e7f8", "#2a78d6"),  # azul: nosso sistema e nossos componentes sem modelo
    "llm": ("#d5eee4", "#159a6b"),  # verde-azulado: nosso componente que chama o modelo
    "fixed": ("#fbe5d4", "#e8701f"),  # laranja: respostas fixas
    "externo": ("#e8e9ea", "#5f6368"),  # cinza: serviço externo da Fase 1
    "future": ("#f6f7f8", "#9aa0a6"),  # cinza claro + tracejado: reservado (hoje sem uso)
}
COLOR_PERSON = PALETTE["pessoa"]
COLOR_SYSTEM = PALETTE["system_text"]
COLOR_NO_LLM = PALETTE["system_text"]
COLOR_LLM = PALETTE["llm"]
COLOR_EXTERNAL = PALETTE["externo"]
COLOR_FIXED = PALETTE["fixed"]
COLOR_PHASE2 = PALETTE["future"]


def new_figure(fig_width, alt, xmax, ymax, ymin=0):
    fig, ax = plt.subplots(figsize=(fig_width, alt), dpi=150)
    ax.set_xlim(0, xmax)
    ax.set_ylim(ymin, ymax)
    ax.axis("off")
    return fig, ax


def box(ax, x, y, w, h, colors, title, detail="", dashed=False, text_color=TXT):
    """Retângulo arredondado com título em negrito e detalhe abaixo."""
    ax.add_patch(
        FancyBboxPatch(
            (x, y),
            w,
            h,
            boxstyle="round,pad=0,rounding_size=0.8",
            fc=colors[0],
            ec=colors[1],
            lw=1.8,
            ls="--" if dashed else "-",
            zorder=2,
        )
    )
    center_x = x + w / 2
    if detail:
        ax.text(
            center_x,
            y + h - 1.2,
            title,
            ha="center",
            va="top",
            fontsize=10.5,
            fontweight="bold",
            color=text_color,
            zorder=3,
            linespacing=1.3,
        )
        ax.text(
            center_x,
            y + h - 3.8,
            detail,
            ha="center",
            va="top",
            fontsize=8.8,
            color=text_color,
            zorder=3,
            linespacing=1.35,
        )
    else:
        ax.text(
            center_x,
            y + h / 2,
            title,
            ha="center",
            va="center",
            fontsize=10.5,
            fontweight="bold",
            color=text_color,
            zorder=3,
            linespacing=1.3,
        )


def arrow(
    ax,
    p0,
    p1,
    label="",
    external=False,
    color="#374151",
    pos="acima",
    ha="center",
    font_size=8.5,
    dx=0,
    dy=0,
    style="-|>",
):
    """Seta cheia (interna) ou tracejada (externa) com rótulo."""
    ax.add_patch(
        FancyArrowPatch(
            p0,
            p1,
            arrowstyle=style,
            mutation_scale=14,
            lw=1.6,
            color=color,
            ls=(0, (5, 3)) if external else "-",
            zorder=1,
            shrinkA=0,
            shrinkB=0,
        )
    )
    if not label:
        return
    mx, my = (p0[0] + p1[0]) / 2 + dx, (p0[1] + p1[1]) / 2 + dy
    va = {"acima": "bottom", "abaixo": "top", "meio": "center"}[pos]
    off = {"acima": 0.5, "abaixo": -0.5, "meio": 0}[pos]
    ax.text(
        mx,
        my + off,
        label,
        ha=ha,
        va=va,
        fontsize=font_size,
        color=color,
        zorder=4,
        linespacing=1.3,
        bbox=dict(fc="white", ec="none", pad=1.2, alpha=0.9),
    )


def legend(ax, items, x, y, col_width, ncol=1, title="Legenda"):
    """Legenda desenhada dentro da imagem (lista de (rótulo, cores, tracejada|None))."""
    ax.text(x, y, title, fontsize=10.5, fontweight="bold", color=TXT, va="top")
    for i, (caption, colors, style) in enumerate(items):
        column, line_in_column = divmod(i, (len(items) + ncol - 1) // ncol)
        xi, yi = x + column * col_width, y - 2.6 - line_in_column * 2.4
        if colors:
            ax.add_patch(
                FancyBboxPatch(
                    (xi, yi - 0.8),
                    3,
                    1.6,
                    boxstyle="round,pad=0,rounding_size=0.3",
                    fc=colors[0],
                    ec=colors[1],
                    lw=1.5,
                    ls="--" if style else "-",
                )
            )
        else:
            ax.plot(
                [xi, xi + 3], [yi, yi], color="#374151", lw=1.8, ls=(0, (5, 3)) if style else "-"
            )
        ax.text(xi + 3.8, yi, caption, fontsize=8.8, va="center", color=TXT)


def context():
    fig, ax = new_figure(18, 8.6, 100, 47, -2)
    ax.text(
        50,
        46,
        "incident-agent: diagrama de contexto",
        ha="center",
        va="top",
        fontsize=15,
        fontweight="bold",
        color=TXT,
    )
    # pessoa e sistema na mesma faixa (centro y=32); externos da Fase 1 à direita, alinhados
    # com o sistema; externos da Fase 2 abaixo do sistema, com setas verticais.
    box(
        ax,
        2,
        27,
        19,
        10.5,
        COLOR_PERSON,
        "Engenheiro de plantão",
        "[pessoa]\ninvestiga o incidente",
    )
    box(
        ax,
        33,
        27,
        27,
        10.5,
        COLOR_SYSTEM,
        "incident-agent",
        "[sistema] agente investigador de incidentes\n"
        "mascara, modera, entende a intenção\ne investiga a causa",
    )
    arrow(ax, (21, 33.5), (33, 33.5), "pergunta +\nhistórico")
    arrow(ax, (33, 30.5), (21, 30.5), "resposta fixa ou\nanálise JSON", pos="abaixo")
    for y_center, name, outbound, back in [
        (
            35.5,
            "OpenAI Moderation API\n(omni-moderation-latest)",
            "texto mascarado",
            "pontuação por categoria",
        ),
        (
            28.5,
            "API de chat: OpenAI (gpt-4o-mini)\nou DeepSeek (deepseek-v4-flash)",
            "prompt",
            "análise em JSON",
        ),
    ]:
        box(ax, 76, y_center - 3, 22, 6, COLOR_EXTERNAL, name)
        arrow(ax, (60, y_center + 1.1), (76, y_center + 1.1), outbound, external=True, font_size=8)
        arrow(
            ax,
            (76, y_center - 1.1),
            (60, y_center - 1.1),
            back,
            external=True,
            pos="abaixo",
            font_size=8,
        )
    # serviços externos da Fase 2 (reais): cor do externo, sem tracejado, com nota de reserva
    box(
        ax,
        8,
        -1,
        32,
        10,
        COLOR_EXTERNAL,
        "GitHub API",
        "[serviço externo]\nsem rede: comparação gravada\n(dados_dummy/github/)",
    )
    box(
        ax,
        46,
        -1,
        34,
        10,
        COLOR_EXTERNAL,
        "incident-shop (LOJA_URL)",
        "[serviço externo]\nsem LOJA_URL: respostas gravadas\nem dados_dummy/",
    )
    for x_forward, x_back, outbound, back, ha_outbound, ha_return in [
        (
            34,
            37.5,
            "GET compare/{base}...{nova} (tags)",
            "commits, arquivos\ne trechos do diff",
            "right",
            "left",
        ),
        (
            56,
            60,
            "GET /logs, /metricas,\n/deploys (serviço +\njanela do cenário)",
            "logs, séries de\nmétricas, deploys",
            "right",
            "left",
        ),
    ]:
        arrow(
            ax,
            (x_forward, 27),
            (x_forward, 9),
            outbound,
            external=True,
            pos="meio",
            ha=ha_outbound,
            font_size=8,
            dx=-0.6,
        )
        arrow(
            ax,
            (x_back, 9),
            (x_back, 27),
            back,
            external=True,
            pos="meio",
            ha=ha_return,
            font_size=8,
            dx=0.6,
        )
    legend(
        ax,
        [
            ("pessoa", COLOR_PERSON, None),
            ("sistema (nosso)", COLOR_SYSTEM, None),
            ("serviço externo (Fases 1 e 2)", COLOR_EXTERNAL, None),
            ("seta cheia: interação direta do usuário", None, None),
            ("seta tracejada: chamada externa pela rede", None, True),
        ],
        82,
        22,
        0,
        ncol=1,
    )
    fig.savefig(OUTPUT / "contexto.png", bbox_inches="tight", facecolor="white")
    plt.close(fig)


STEPS = [
    ("1  máscara", "mascarar()  (regex local)\ninterno, sem modelo de linguagem", COLOR_NO_LLM),
    ("2  mensagem vazia", "_decide_empty\nchecagem interna, sem modelo de linguagem", COLOR_NO_LLM),
    (
        "3  moderação",
        "moderar()  com limiar por categoria (THRESHOLDS)\nchama serviço EXTERNO",
        COLOR_NO_LLM,
    ),
    (
        "4  compreensão de linguagem natural",
        "build_nlu: ChatPromptTemplate | llm.with_structured_output(NluAnalysis)\n"
        "chama modelo de linguagem (API de chat EXTERNA)",
        COLOR_LLM,
    ),
    (
        "5  roteador",
        "RunnableBranch, interno, sem modelo de linguagem\n"
        'lê só e["nlu"].intencao em FIXED_INTENTS',
        COLOR_NO_LLM,
    ),
    (
        "6  investigação",
        "preprocessar() + prompt + modelo + JsonOutputParser -> IncidentAnalysis\n"
        "chama modelo de linguagem (API de chat EXTERNA); with_retry: 1 nova tentativa",
        COLOR_LLM,
    ),
    ("7  resposta", "monta TurnResponse\ninterno, sem modelo de linguagem", COLOR_NO_LLM),
]


def components():
    height, interval, x_box, width = 9, 8.5, 31, 40
    top = 137
    ys = [top - i * (height + interval) - height for i in range(7)]  # base de cada caixa
    fig, ax = new_figure(18, 26, 100, 148, -12)
    ax.text(
        50,
        147,
        "incident-agent: componentes da chain (pipeline)",
        ha="center",
        va="top",
        fontsize=15,
        fontweight="bold",
        color=TXT,
    )
    for (heading, det_text, color), y in zip(STEPS, ys, strict=True):
        box(ax, x_box, y, width, height, (color[0], color[1]), heading, det_text)
    center_x, mid = x_box + width / 2, [y + height / 2 for y in ys]
    # entrada
    arrow(
        ax,
        (center_x, ys[0] + height + 6),
        (center_x, ys[0] + height),
        "entrada: {mensagem, historico}  (INTERNA: chamada do pipeline)",
        pos="meio",
        dx=0.0,
        dy=3.2 - 3.2,
        ha="left",
    )
    # setas verticais (chaves do dicionário + tipo de chamada)
    caption = [
        "{mensagem, historico} mascarados\nINTERNA: função",
        "+ resposta (None ou TurnResponse)\nINTERNA: função",
        "+ moderacao (ModerationResult)\n+ resposta\nINTERNA: classe/função",
        "+ nlu (NluAnalysis)\nINTERNA: função",
        "+ resposta (None ou TurnResponse)\nINTERNA: função",
        "+ resultado (IncidentAnalysis ou erro)\n+ resposta\nINTERNA: função",
    ]
    for index, label in enumerate(caption):
        arrow(
            ax,
            (center_x, ys[index]),
            (center_x, ys[index + 1] + height),
            label,
            pos="meio",
            ha="left",
            dx=1.0,
        )
    arrow(
        ax,
        (center_x, ys[6]),
        (center_x, ys[6] - 6),
        "TurnResponse  (saída)\nINTERNA: função",
        pos="meio",
        ha="left",
        dx=1.0,
    )
    # resposta fixa (esquerda)
    fy0, fy1 = ys[4] - 1, ys[1] + height + 1
    box(
        ax,
        1,
        fy0,
        17,
        fy1 - fy0,
        COLOR_FIXED,
        "Resposta fixa",
        "FixedResponse(texto, camada,\ncategoria) a partir de\nrespostas_fixas\n\n"
        "camada 1: sinalizada\n(passo 3)\ncamada 2: vazia (passo 2),\n"
        "intenção fixa (passo 5)\n\nsem modelo de linguagem;\nsegue pelo estado\naté o passo 7",
    )
    for index, label in [
        (1, "camada 2: vazia\nINTERNA: função"),
        (2, "camada 1: sinalizada\nINTERNA: função"),
        (4, "camada 2: intenção fixa\nINTERNA: função"),
    ]:
        arrow(ax, (x_box, mid[index]), (18, mid[index]), label, pos="acima", font_size=8, dx=0)
    # externos (direita)
    box(
        ax,
        82,
        ys[2] - 1,
        17,
        height + 2,
        COLOR_EXTERNAL,
        "OpenAI Moderation API",
        "omni-moderation-latest\n(serviço externo)",
    )
    arrow(
        ax,
        (x_box + width, mid[2] + 1.8),
        (82, mid[2] + 1.8),
        "EXTERNA:\nmoderar(mensagem)",
        external=True,
        font_size=8,
    )
    arrow(
        ax,
        (82, mid[2] - 1.8),
        (x_box + width, mid[2] - 1.8),
        "category_scores",
        external=True,
        pos="abaixo",
        font_size=8,
    )
    cy0, cy1 = ys[5] - 1, ys[3] + height + 1
    box(
        ax,
        82,
        cy0,
        17,
        cy1 - cy0,
        COLOR_EXTERNAL,
        "API de chat",
        "OpenAI (gpt-4o-mini)\nou DeepSeek\n(deepseek-v4-flash)\n\nserviço externo",
    )
    for index, outbound, back in [
        (3, "EXTERNA: prompt\n(passo 4)", "NluAnalysis\nestruturada"),
        (5, "EXTERNA: prompt\n(passo 6)", "JSON da\nanálise"),
    ]:
        arrow(
            ax,
            (x_box + width, mid[index] + 1.8),
            (82, mid[index] + 1.8),
            outbound,
            external=True,
            font_size=8,
        )
        arrow(
            ax,
            (82, mid[index] - 1.8),
            (x_box + width, mid[index] - 1.8),
            back,
            external=True,
            pos="abaixo",
            font_size=8,
        )
    legend(
        ax,
        [
            ("componente nosso, sem modelo de linguagem", COLOR_NO_LLM, None),
            ("componente nosso que chama modelo de linguagem", COLOR_LLM, None),
            ("serviço externo", COLOR_EXTERNAL, None),
            ("respostas fixas", COLOR_FIXED, None),
            ("seta cheia: chamada interna (função, regex ou classe)", None, None),
            ("seta tracejada: chamada externa (rede)", None, True),
        ],
        25,
        ys[6] - 12,
        0,
    )
    fig.savefig(OUTPUT / "componentes.png", bbox_inches="tight", facecolor="white")
    plt.close(fig)


TOOLS = [
    (
        "search_logs",
        "(servico, nivel)",
        "incident-shop",
        "(LOJA_URL)",
        "ida: GET /logs\nvolta: logs",
        "sem LOJA_URL",
    ),
    (
        "search_metrics",
        "(servico, metrica)",
        "incident-shop",
        "(LOJA_URL)",
        "ida: GET /metricas\nvolta: séries",
        "sem LOJA_URL",
    ),
    (
        "list_deploys",
        "(servico)",
        "incident-shop",
        "(LOJA_URL)",
        "ida: GET /deploys\nvolta: deploys",
        "sem LOJA_URL",
    ),
    (
        "compare_versions",
        "(tag_base, tag_nova)",
        "GitHub API",
        "",
        "ida: GET compare/\n{base}...{nova}\nvolta: commits,\narquivos, trechos",
        "sem rede",
    ),
]


def line(ax, pts, label="", xr=None, yr=None, ha="left", font_size=8):
    """Seta em ângulo reto: segmentos retos e ponta no último ponto."""
    for start, end in zip(pts[:-2], pts[1:-1], strict=True):
        ax.plot([start[0], end[0]], [start[1], end[1]], color="#374151", lw=1.6, zorder=1)
    arrow(ax, pts[-2], pts[-1])
    if label:
        ax.text(
            xr,
            yr,
            label,
            ha=ha,
            va="center",
            fontsize=font_size,
            color="#374151",
            zorder=4,
            linespacing=1.3,
            bbox=dict(fc="white", ec="none", pad=1.2, alpha=0.9),
        )


def _phase2_tools(ax):
    for position, (name, args, service_label, note, ext, res) in enumerate(TOOLS):
        x0 = 17 + position * 22
        xc = x0 + 10
        box(ax, x0, 43, 20, 9, COLOR_NO_LLM, name, args + "\ninterna, sem modelo de linguagem")
        arrow(
            ax,
            (xc - 6, 66),
            (xc - 6, 52),
            args.strip("()").replace(", ", ",\n"),
            pos="meio",
            ha="right",
            font_size=7.5,
            dx=-0.5,
        )
        arrow(
            ax,
            (xc - 3, 52),
            (xc - 3, 66),
            "",
        )
        ax.text(
            xc - 2.4,
            59,
            "observação\nmascarada",
            ha="left",
            va="center",
            fontsize=7.5,
            color="#374151",
            zorder=4,
            linespacing=1.3,
            bbox=dict(fc="white", ec="none", pad=1, alpha=0.9),
        )
        box(ax, x0, 27, 9.6, 9, COLOR_EXTERNAL, service_label, note)
        box(ax, x0 + 10.4, 27, 9.6, 9, COLOR_FIXED, "gravadas", "dados_dummy/")
        arrow(
            ax,
            (x0 + 4.8, 43),
            (x0 + 4.8, 36),
            "EXTERNA\n" + ext,
            external=True,
            pos="meio",
            ha="center",
            font_size=7,
            style="<|-|>",
        )
        arrow(
            ax,
            (x0 + 15.2, 43),
            (x0 + 15.2, 36),
            "INTERNA (reserva)\n" + res + ":\nlê arquivo",
            pos="meio",
            ha="center",
            font_size=7,
        )


def components_phase2():
    fig, ax = new_figure(27, 22, 140, 110, -24)
    ax.text(
        70,
        109.5,
        "incident-agent: componentes da Fase 2 (agente ReAct no passo 6)",
        ha="center",
        va="top",
        fontsize=15,
        fontweight="bold",
        color=TXT,
    )
    arrow(
        ax,
        (74, 106),
        (74, 100),
        "entrada: {mensagem, historico}  (INTERNA: chamada do pipeline)",
        pos="meio",
        ha="left",
        dx=1,
    )
    box(
        ax,
        40,
        91,
        70,
        9,
        COLOR_NO_LLM,
        "entrada da Fase 1 (passos 1 a 5)",
        "máscara, mensagem vazia, moderação, compreensão de linguagem natural, roteador\n"
        "(passos 3 e 4 chamam serviços externos; detalhes em componentes.png)",
    )
    arrow(
        ax,
        (74, 91),
        (74, 80),
        "+ mensagem mascarada, historico, nlu  (INTERNA: função)",
        pos="meio",
        ha="left",
        dx=1,
    )
    box(
        ax,
        118,
        91,
        20,
        9,
        COLOR_FIXED,
        "Resposta fixa",
        "FixedResponse (camada 1 ou 2)\nsem modelo de linguagem",
    )
    arrow(ax, (110, 95.5), (118, 95.5), "INTERNA:\ntexto fixo", pos="acima", font_size=7.5)
    arrow(
        ax,
        (134, 91),
        (134, 3),
        "FixedResponse\n(INTERNA: segue\npelo estado)",
        pos="meio",
        ha="left",
        dx=0.8,
        dy=-24,
        font_size=8,
    )
    # container do passo 6
    ax.add_patch(
        FancyBboxPatch(
            (6, 24),
            100,
            64,
            boxstyle="round,pad=0,rounding_size=0.8",
            fc="none",
            ec=COLOR_SYSTEM[1],
            lw=1.4,
            ls=":",
            zorder=0,
        )
    )
    ax.text(
        7,
        87,
        "6  Investigador: build_investigator (ReAct)",
        fontsize=10.5,
        fontweight="bold",
        color=TXT,
        va="top",
    )
    box(
        ax,
        17,
        66,
        86,
        14,
        COLOR_LLM,
        "agente ReAct (create_agent)",
        "prompt Persona-Tarefa-Contexto-Formato; ciclo: raciocina, chama ferramenta, observa\n"
        "limite de passos (max_steps = 8); observações mascaradas antes do modelo de linguagem\n"
        "chama modelo de linguagem (API de chat EXTERNA)",
    )
    box(
        ax,
        113,
        66,
        20,
        14,
        COLOR_EXTERNAL,
        "Modelo de linguagem",
        "API de chat\nOpenAI (gpt-4o-mini)\nou DeepSeek\n(serviço externo)",
    )
    arrow(
        ax,
        (103, 76.5),
        (113, 76.5),
        "EXTERNA:\nmensagens +\nferramentas",
        external=True,
        font_size=7.5,
    )
    arrow(
        ax,
        (113, 69.5),
        (103, 69.5),
        "EXTERNA: resposta\nou pedido de\nferramenta (ciclo)",
        external=True,
        pos="abaixo",
        font_size=7.5,
    )
    _phase2_tools(ax)
    box(
        ax,
        113,
        43,
        20,
        9,
        COLOR_NO_LLM,
        "TrajectoryCallback",
        "registra cada chamada\n(interna, sem modelo)",
    )
    arrow(
        ax,
        (103, 47.5),
        (113, 47.5),
        "INTERNA:\neventos das\nferramentas",
        pos="acima",
        font_size=7.5,
    )
    arrow(
        ax,
        (123, 43),
        (123, 3),
        "trajetoria\n(INTERNA: lista\nde chamadas)",
        pos="meio",
        ha="left",
        dx=0.8,
        dy=-8,
        font_size=8,
    )
    # parser (fora do container) e saída
    line(
        ax,
        [(17, 73), (14, 73), (14, 11.5), (40, 11.5)],
        "texto final\nINTERNA",
        13.5,
        50,
        ha="right",
        font_size=7.5,
    )
    box(
        ax,
        40,
        7,
        60,
        9,
        COLOR_NO_LLM,
        "parser JSON com nova tentativa e reserva",
        "JsonOutputParser + with_retry (2 tentativas) + with_fallbacks (erro legível)\n"
        "interno, sem modelo de linguagem",
    )
    arrow(
        ax, (70, 7), (70, 3), "IncidentAnalysis (INTERNA)", pos="meio", ha="left", dx=1, font_size=8
    )
    box(
        ax,
        17,
        -4,
        121,
        7,
        COLOR_NO_LLM,
        "7  resposta",
        "monta TurnResponse (+ trajetoria); interno, sem modelo de linguagem",
    )
    arrow(
        ax,
        (77, -4),
        (77, -8),
        "TurnResponse  (saída; INTERNA: função)",
        pos="meio",
        ha="left",
        dx=1,
        font_size=8,
    )
    legend(
        ax,
        [
            ("componente nosso, sem modelo de linguagem", COLOR_NO_LLM, None),
            ("componente nosso que chama modelo de linguagem", COLOR_LLM, None),
            ("serviço externo", COLOR_EXTERNAL, None),
            ("respostas fixas e respostas gravadas (reserva)", COLOR_FIXED, None),
            ("seta cheia: chamada interna (função, arquivo ou classe)", None, None),
            ("seta tracejada: chamada externa (rede)", None, True),
        ],
        17,
        -12,
        60,
        ncol=2,
    )
    fig.savefig(OUTPUT / "componentes_fase2.png", bbox_inches="tight", facecolor="white")
    plt.close(fig)


def _short_term(ax):
    ax.add_patch(
        FancyBboxPatch(
            (2, 71),
            84,
            20,
            boxstyle="round,pad=0,rounding_size=0.8",
            fc="none",
            ec=COLOR_SYSTEM[1],
            lw=1.4,
            ls=":",
            zorder=0,
        )
    )
    ax.text(
        3, 90.2, "memória de curto prazo", fontsize=10.5, fontweight="bold", color=TXT, va="top"
    )
    box(
        ax,
        44,
        73,
        40,
        14,
        COLOR_SYSTEM,
        "Conversa (RunnableWithMessageHistory)",
        "filtro de relevância e trim_messages;\n"
        "resumo híbrido acima do limite\nSessao com session_id uuid4",
    )
    box(
        ax,
        4,
        73,
        28,
        14,
        COLOR_SYSTEM,
        "InMemoryChatMessageHistory",
        "um por session_id:\nresumo + mensagens recentes",
    )
    arrow(ax, (44, 80), (32, 80), "INTERNA:\nlê e grava\no histórico", style="<|-|>", font_size=7.5)


def _long_term(ax):
    ax.add_patch(
        FancyBboxPatch(
            (2, 2),
            82,
            24,
            boxstyle="round,pad=0,rounding_size=0.8",
            fc="none",
            ec=COLOR_SYSTEM[1],
            lw=1.4,
            ls=":",
            zorder=0,
        )
    )
    ax.text(
        83,
        25.2,
        "memória de longo prazo: LongTermMemory (InMemoryVectorStore)",
        ha="right",
        fontsize=10.5,
        fontweight="bold",
        color=TXT,
        va="top",
    )
    box(
        ax,
        5,
        4.5,
        36,
        13,
        COLOR_SYSTEM,
        "memória episódica",
        "Document tipo=episodica: causa confirmada\nbusca com decaimento temporal",
    )
    box(
        ax,
        45,
        4.5,
        36,
        13,
        COLOR_PHASE2,
        "memória semântica (wiki)",
        "Document tipo=semantica: fato, fonte,\ndata e validade; uso na Fase 4",
        dashed=True,
    )
    box(
        ax,
        100,
        15,
        32,
        10,
        COLOR_EXTERNAL,
        "Embeddings OpenAI",
        "text-embedding-3-small\n(serviço externo)",
    )
    box(
        ax,
        100,
        1,
        32,
        10,
        COLOR_FIXED,
        "memoria_longo_prazo.json",
        "salvar() e carregar()\ndados_dummy/",
    )
    arrow(ax, (84, 20), (100, 20), "EXTERNA:\ntexto e consulta", external=True, font_size=7.5)
    arrow(ax, (84, 6), (100, 6), "INTERNA:\narquivo", style="<|-|>", font_size=7.5)


def _consumers(ax):
    box(
        ax,
        4,
        32,
        36,
        14,
        COLOR_LLM,
        "Registrador (passo 6, confirmação)",
        "só na intenção confirm_cause\nchama record_episode (com trava)\n"
        "chama modelo de linguagem (EXTERNA)",
    )
    box(
        ax,
        46,
        32,
        40,
        14,
        COLOR_LLM,
        "Investigador (agente ReAct, passo 6)",
        "ferramentas só leitura: logs, métricas,\ndeploys, GitHub e memória\n"
        "chama modelo de linguagem (EXTERNA)",
    )
    box(
        ax,
        96,
        32,
        32,
        14,
        COLOR_SYSTEM,
        "query_memory",
        "ferramenta só leitura\n(servico, descricao)\nresultado marcado como histórico",
    )
    arrow(
        ax, (50, 54), (22, 46), "INTERNA:\nconfirmar_causa", pos="meio", ha="center", font_size=7.5
    )
    arrow(
        ax,
        (66, 54),
        (66, 46),
        "INTERNA: demais\nintenções",
        pos="meio",
        ha="left",
        dx=0.6,
        font_size=7.5,
    )
    arrow(ax, (86, 39), (96, 39), "INTERNA:\nchamada", font_size=7.5)
    arrow(
        ax,
        (18, 32),
        (18, 17.5),
        "INTERNA: record_episode\n(única escrita)",
        pos="meio",
        ha="right",
        dx=-0.6,
        font_size=7.5,
    )
    line(
        ax,
        [(104, 32), (104, 29), (37, 29), (37, 17.5)],
        "INTERNA: query_episodes (só leitura)",
        70,
        30.2,
        ha="center",
        font_size=7.5,
    )


def components_phase3():
    fig, ax = new_figure(26, 23, 140, 110, -14)
    ax.text(
        70,
        109.5,
        "incident-agent: componentes da Fase 3 (memória de curto e longo prazo)",
        ha="center",
        va="top",
        fontsize=15,
        fontweight="bold",
        color=TXT,
    )
    box(ax, 44, 94, 40, 9, COLOR_PERSON, "Engenheiro de plantão", "uma sessão por incidente")
    arrow(ax, (54, 94), (54, 91), "message", pos="meio", ha="right", dx=-0.6, font_size=7.5)
    arrow(ax, (74, 91), (74, 94), "TurnResponse", pos="meio", ha="left", dx=0.6, font_size=7.5)
    _short_term(ax)
    box(
        ax,
        100,
        54,
        28,
        37,
        COLOR_EXTERNAL,
        "Modelo de linguagem",
        "API de chat\nOpenAI ou DeepSeek\n(serviço externo)\n\n"
        "resume a conversa,\ncompreensão, investigação\ne extração da causa",
    )
    arrow(ax, (84, 80), (100, 80), "EXTERNA:\nresumo", external=True, font_size=7.5)
    box(
        ax,
        44,
        54,
        40,
        14,
        COLOR_SYSTEM,
        "Pipeline (passos 1 a 7)",
        "máscara, moderação, compreensão, roteador,\ninvestigação e resposta",
    )
    arrow(
        ax,
        (54, 73),
        (54, 68),
        "{mensagem, historico,\nincidente_id}",
        pos="meio",
        ha="right",
        dx=-0.6,
        dy=-1.2,
        font_size=7.5,
    )
    arrow(ax, (74, 68), (74, 73), "TurnResponse", pos="meio", ha="left", dx=0.6, font_size=7.5)
    arrow(ax, (84, 61), (100, 61), "EXTERNA:\ncompreensão,\nagente", external=True, font_size=7.5)
    _consumers(ax)
    _long_term(ax)
    legend(
        ax,
        [
            ("componente nosso, sem modelo de linguagem", COLOR_NO_LLM, None),
            ("componente nosso que chama modelo de linguagem", COLOR_LLM, None),
            ("serviço externo", COLOR_EXTERNAL, None),
            ("arquivo de dados", COLOR_FIXED, None),
            ("interface pronta, uso na Fase 4 (tracejado)", COLOR_PHASE2, True),
            ("seta cheia: chamada interna (função, arquivo ou classe)", None, None),
            ("seta tracejada: chamada externa (rede)", None, True),
        ],
        4,
        -4,
        45,
        ncol=3,
    )
    fig.savefig(OUTPUT / "componentes_fase3.png", bbox_inches="tight", facecolor="white")
    plt.close(fig)


def title(ax, x, y, text):
    ax.text(x, y, text, ha="center", va="top", fontsize=15, fontweight="bold", color=TXT)


def outline(ax, x, y, w, h, label):
    """Container pontilhado com rótulo no canto superior esquerdo."""
    ax.add_patch(
        FancyBboxPatch(
            (x, y),
            w,
            h,
            boxstyle="round,pad=0,rounding_size=0.8",
            fc="none",
            ec=COLOR_SYSTEM[1],
            lw=1.4,
            ls=":",
            zorder=0,
        )
    )
    ax.text(x + 1, y + h - 0.8, label, fontsize=10.5, fontweight="bold", color=TXT, va="top")


PHASE4_TOOLS = [
    (
        "loja (incident-shop)",
        "contrato 1.1.0, API interna:\nsearch_logs\nsearch_metrics\nlist_deploys\n"
        "query_database_stats",
        COLOR_NO_LLM,
    ),
    ("GitHub", "compare_versions\n(API web)\ncommits, arquivos\ne trechos do diff", COLOR_NO_LLM),
    (
        "documentação",
        "search_documentation\nRAG (busca em documentos)\nsobre os runbooks",
        COLOR_NO_LLM,
    ),
    (
        "wiki",
        "query_wiki: memória semântica\ncom fonte, data e validade;\n"
        "grava fato da documentação;\n"
        "senão pergunta ao engenheiro",
        COLOR_NO_LLM,
    ),
    (
        "suggest_action",
        "ferramenta semântica:\nmodelo de linguagem\ndentro da ferramenta;\n"
        "ação sugerida, não executada",
        COLOR_LLM,
    ),
    (
        "memória episódica",
        "query_memory\ncausas já confirmadas\nem incidentes anteriores",
        COLOR_NO_LLM,
    ),
]


def _isolated_agents(ax):
    box(
        ax,
        2,
        92,
        34,
        14,
        COLOR_LLM,
        "Agente de consulta SQL",
        "query_sql sobre\ndados/incidentes.db\nsó SELECT (isolado)",
    )
    box(
        ax,
        2,
        74,
        34,
        14,
        COLOR_LLM,
        "Agente de recuperação",
        "pergunta reescrita em\ntermos técnicos\n(isolado)",
    )
    arrow(ax, (46, 99), (36, 99), "INTERNA:\ndelega", style="<|-|>", font_size=7.5)
    arrow(ax, (46, 90), (36, 90), "INTERNA:\ndelega", style="<|-|>", font_size=7.5)


def _phase4_services(ax):
    """Faixa de serviços e dados sob cada ferramenta."""
    destinations = [
        (COLOR_EXTERNAL, "incident-shop (LOJA_URL)", "serviço externo", True),
        (COLOR_EXTERNAL, "GitHub API", "serviço externo", True),
        (COLOR_FIXED, "índice FAISS", "dados/indice_faiss\nrunbooks em\ndados/documentos", False),
        (COLOR_SYSTEM, "memória semântica", "fato, fonte, data\ne validade", False),
        (COLOR_EXTERNAL, "Modelo de linguagem", "API de chat\n(serviço externo)", True),
        (COLOR_SYSTEM, "memória episódica", "causas confirmadas\n(episódios)", False),
    ]
    for position, (color, name, note, external) in enumerate(destinations):
        x0 = 4 + position * 22.5
        box(ax, x0, 26, 21, 12, color, name, note)
        arrow(ax, (x0 + 4, 50), (x0 + 4, 38), "", external=external, style="<|-|>")


def _phase4_recorder(ax):
    box(
        ax,
        4,
        4,
        44,
        12,
        COLOR_PERSON,
        "Engenheiro de plantão",
        "confirma a causa ou o fato;\nresponde quando a wiki pergunta",
    )
    box(
        ax,
        72,
        2,
        66,
        14,
        COLOR_LLM,
        "Registrador (única escrita)",
        "record_episode (trava: confirm_cause) e record_fact (trava: confirm_fact)\n"
        "só roda quando o engenheiro confirma; chama modelo de linguagem (EXTERNA)",
    )
    arrow(ax, (48, 10), (72, 10), "confirmação", pos="acima", font_size=8)
    arrow(ax, (76, 16), (76, 26), "")
    arrow(ax, (130, 16), (130, 26), "")


def components_phase4():
    fig, ax = new_figure(27, 21, 140, 109, -14)
    title(ax, 70, 108.5, "incident-agent: componentes da Fase 4 (ferramentas e agentes isolados)")
    box(
        ax,
        46,
        86,
        52,
        16,
        COLOR_LLM,
        "Investigador (agente ReAct, create_agent)",
        "ciclo: raciocina, chama ferramenta, observa;\n"
        "observações mascaradas antes do modelo de linguagem\n"
        "chama modelo de linguagem (API de chat EXTERNA)",
    )
    _isolated_agents(ax)
    outline(ax, 2, 48, 136, 23, "ferramentas do Investigador: só leitura (nada é alterado fora)")
    for position, (name, detail, color) in enumerate(PHASE4_TOOLS):
        box(ax, 4 + position * 22.5, 50, 21, 16, color, name, detail)
    arrow(
        ax,
        (72, 86),
        (72, 71),
        "INTERNA: chama as ferramentas e recebe\nas observações (só leitura)",
        pos="meio",
        ha="left",
        dx=1,
        style="<|-|>",
        font_size=8,
    )
    _phase4_services(ax)
    _phase4_recorder(ax)
    legend(
        ax,
        [
            ("pessoa", COLOR_PERSON, None),
            ("componente nosso, sem modelo de linguagem", COLOR_NO_LLM, None),
            ("componente nosso que chama modelo de linguagem", COLOR_LLM, None),
            ("serviço externo", COLOR_EXTERNAL, None),
            ("arquivo de dados", COLOR_FIXED, None),
            ("seta cheia: chamada interna (função, arquivo ou classe)", None, None),
            ("seta tracejada: chamada externa (rede)", None, True),
        ],
        4,
        -2,
        45,
        ncol=3,
    )
    fig.savefig(OUTPUT / "componentes_fase4.png", bbox_inches="tight", facecolor="white")
    plt.close(fig)


def _barrier(ax):
    outline(ax, 6, 59, 128, 19, "Barreira (antes de investigar)")
    steps = [
        (COLOR_NO_LLM, "máscara de segredos", "regex local\nsem modelo de linguagem"),
        (COLOR_NO_LLM, "moderação", "limiar por categoria;\nchama serviço externo"),
        (COLOR_LLM, "compreensão (NLU)", "entende a intenção;\nchama modelo de linguagem"),
        (COLOR_NO_LLM, "roteador", "escolhe o caminho\npela intenção"),
    ]
    for position, (color, name, note) in enumerate(steps):
        x0 = 10 + position * 31.5
        box(ax, x0, 60.5, 25, 12, color, name, note)
        if position:
            arrow(ax, (x0 - 6.5, 66.5), (x0, 66.5), "")


def _branches(ax):
    box(
        ax,
        4,
        32,
        66,
        22,
        COLOR_LLM,
        "Investigador (agente ReAct)",
        "todas as ferramentas, só leitura: loja (logs, métricas, deploys,\n"
        "estatísticas do banco), GitHub, SQL (agente isolado, só SELECT),\n"
        "documentação (RAG: busca em documentos), wiki, memória\n"
        "e suggest_action (ação sugerida, não executada)",
    )
    box(
        ax,
        74,
        32,
        30,
        22,
        COLOR_LLM,
        "Registrador",
        "pede confirmação do\nengenheiro antes de gravar:\n"
        "record_episode (causa)\ne record_fact (wiki)",
    )
    box(
        ax,
        108,
        32,
        30,
        22,
        COLOR_NO_LLM,
        "Post-mortem",
        "template em código gera o .md;\núnico atuador do sistema,\nsó a pedido do engenheiro",
    )
    for x, caption in [
        (37, "demais intenções"),
        (89, "confirmar causa\nou fato"),
        (123, "pedido de\npost-mortem"),
    ]:
        arrow(ax, (x, 59), (x, 54), caption, pos="meio", ha="left", dx=0.8, font_size=7.5)


def _auditor(ax):
    outline(
        ax,
        6,
        7,
        128,
        20,
        "Auditor (confere as análises do Investigador; confirmação e post-mortem vão direto à "
        "resposta)",
    )
    steps = [
        (
            COLOR_LLM,
            "extração de afirmações",
            "separa o que a resposta\nafirma (modelo de linguagem)",
        ),
        (COLOR_NO_LLM, "checagem determinística", "confere cada afirmação\ncontra as observações"),
        (COLOR_LLM, "coerência e falácias", "procura contradições e\nraciocínios falhos (modelo)"),
    ]
    for position, (color, name, note) in enumerate(steps):
        x0 = 10 + position * 41
        box(ax, x0, 8.5, 36, 12, color, name, note)
        if position:
            arrow(ax, (x0 - 5, 14.5), (x0, 14.5), "")
    arrow(ax, (37, 32), (37, 27), "análise", pos="meio", ha="left", dx=0.8, font_size=7.5)


def final_architecture():
    fig, ax = new_figure(22, 29, 140, 136, -46)
    title(ax, 70, 135.5, "incident-agent: arquitetura final (fluxo de um turno)")
    box(ax, 50, 118, 40, 8, COLOR_PERSON, "Engenheiro de plantão", "uma sessão por incidente")
    box(
        ax,
        40,
        101,
        60,
        10,
        COLOR_SYSTEM,
        "Interface web (FastAPI + HTML/CSS/JS)",
        "chat de uso (conversa) e painel de análise (registro dos turnos)",
    )
    box(
        ax,
        40,
        83,
        60,
        12,
        COLOR_SYSTEM,
        "Sessão (RunnableWithMessageHistory)",
        "um histórico por session_id;\nfiltro de relevância, janela e resumo",
    )
    arrow(ax, (70, 118), (70, 111), "message", pos="meio", ha="left", dx=1, font_size=8)
    arrow(ax, (70, 101), (70, 95), "", pos="meio")
    arrow(ax, (70, 83), (70, 78), "pergunta + histórico", pos="meio", ha="left", dx=1, font_size=8)
    _barrier(ax)
    _branches(ax)
    _auditor(ax)
    box(
        ax,
        30,
        -8,
        80,
        10,
        COLOR_SYSTEM,
        "Resposta",
        "entregue ao engenheiro; com aviso destacado se o Auditor reprovar",
    )
    arrow(ax, (70, 7), (70, 2), "")
    box(
        ax,
        6,
        -30,
        62,
        14,
        COLOR_SYSTEM,
        "Registro de turnos",
        "guarda cada turno (pergunta, ferramentas, veredito);\n"
        "alimenta o painel de análise da interface web",
    )
    box(
        ax,
        72,
        -30,
        62,
        14,
        COLOR_EXTERNAL,
        "Avaliação no LangSmith",
        "dataset dos 8 cenários;\ncausa certa, trajetória e auditor",
    )
    arrow(ax, (40, -8), (40, -16), "INTERNA: grava", pos="meio", ha="left", dx=1, font_size=8)
    arrow(
        ax,
        (100, -8),
        (100, -16),
        "EXTERNA: execuções",
        external=True,
        pos="meio",
        ha="left",
        dx=1,
        font_size=8,
    )
    legend(
        ax,
        [
            ("pessoa", COLOR_PERSON, None),
            ("componente nosso, sem modelo de linguagem", COLOR_NO_LLM, None),
            ("componente nosso que chama modelo de linguagem", COLOR_LLM, None),
            ("serviço externo", COLOR_EXTERNAL, None),
            ("seta cheia: chamada interna", None, None),
            ("seta tracejada: chamada externa (rede)", None, True),
        ],
        6,
        -36,
        65,
        ncol=2,
    )
    fig.savefig(OUTPUT / "arquitetura_final.png", bbox_inches="tight", facecolor="white")
    plt.close(fig)


if __name__ == "__main__":
    OUTPUT.mkdir(parents=True, exist_ok=True)
    context()
    components()
    components_phase2()
    components_phase3()
    components_phase4()
    final_architecture()
    print(
        "gerados:",
        OUTPUT / "contexto.png",
        OUTPUT / "componentes.png",
        OUTPUT / "componentes_fase2.png",
        OUTPUT / "componentes_fase3.png",
        OUTPUT / "componentes_fase4.png",
        OUTPUT / "arquitetura_final.png",
    )
