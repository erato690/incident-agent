"""Converte `docs/relatorio.md` para PDF no padrão acadêmico Infnet (capa, sumário e figuras).

Uso:
    .venv/bin/python scripts/build_report_pdf.py
    .venv/bin/python scripts/build_report_pdf.py --date "21 de Dezembro de 2026"
"""

from __future__ import annotations

import argparse
import html
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import markdown
from pypdf import PdfReader

DEFAULT_INPUT = Path("docs/relatorio.md")
DEFAULT_OUTPUT = Path("docs/rafael_dias_ai-agents_langgraph-multiagent.pdf")
DEFAULT_LOGO = Path("docs/img/logo-infnet.png")
DEFAULT_TITLE = "Agente investigador de incidentes de produção: sistema multiagente"
DEFAULT_AUTHOR = "Rafael de Oliveira Macena Dias"
DEFAULT_PROFESSOR = "Profº: Gabriel Scaldas"
DEFAULT_DATE = "20 de Dezembro de 2026"

_RE_IMG = re.compile(r'<p><img alt="([^"]*)" src="([^"]+)"\s*/?></p>')
_RE_HEADING = re.compile(r"<(h[23])([^>]*)>(.*?)</\1>", re.DOTALL)
_RE_TAGS = re.compile(r"<[^>]+>")

CSS = """
@page {
  size: A4;
  margin: 25mm 22mm 24mm 22mm;
}
body {
  font-family: Arial, "Liberation Sans", Helvetica, sans-serif;
  font-size: 11pt;
  line-height: 1.48;
  color: #111111;
  margin: 0;
}
.cover {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: space-between;
  min-height: 242mm;
  text-align: center;
  page-break-after: always;
}
.cover-top {
  font-size: 20pt;
  font-weight: 700;
  margin-top: 8mm;
}
.cover-logo {
  width: 78mm;
  height: auto;
  margin: 10mm 0;
}
.cover-title {
  font-size: 15pt;
  font-weight: 400;
  max-width: 145mm;
  margin: 6mm 0 12mm 0;
}
.cover-meta {
  font-size: 11.5pt;
  line-height: 1.9;
}
.cover-date {
  font-size: 11.5pt;
  font-weight: 700;
  margin-bottom: 10mm;
}
.toc-page {
  page-break-after: always;
}
.toc-list {
  list-style: none;
  padding: 0;
  margin: 0;
}
.toc-row {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  padding: 2.2pt 0;
  font-size: 10.5pt;
}
.toc-row.level-1 {
  padding-left: 8pt;
}
.toc-row.level-2 {
  font-weight: 700;
}
.toc-row.level-3 {
  padding-left: 16pt;
  font-weight: 400;
}
.toc-page-num {
  margin-left: 12pt;
  white-space: nowrap;
}
h1, h2, h3, h4 {
  color: #000000;
  page-break-after: avoid;
  font-weight: 400;
}
h2 {
  font-size: 17pt;
  margin-top: 18pt;
  margin-bottom: 8pt;
}
h3 {
  font-size: 13pt;
  font-weight: 600;
  margin-top: 14pt;
  margin-bottom: 6pt;
}
h4 {
  font-size: 11.5pt;
  font-weight: 700;
  margin-top: 11pt;
  margin-bottom: 4pt;
}
p {
  margin: 0 0 8pt 0;
  text-align: left;
}
ul, ol {
  margin: 4pt 0 10pt 0;
  padding-left: 20pt;
}
li {
  margin-bottom: 3pt;
}
table {
  width: 100%;
  border-collapse: collapse;
  margin: 12pt 0;
  font-size: 9.5pt;
  page-break-inside: auto;
}
tr {
  page-break-inside: avoid;
}
th, td {
  border: 1px solid #222222;
  padding: 5.5pt 7pt;
  vertical-align: top;
}
th {
  background: #6d9eeb;
  color: #000000;
  font-weight: 700;
  text-align: center;
}
td {
  background: #ffffff;
  text-align: left;
}
code {
  font-family: "JetBrains Mono", "DejaVu Sans Mono", monospace;
  font-size: 9pt;
  background: #f1f5f9;
  padding: 1pt 3pt;
  border-radius: 2px;
}
pre {
  background: #f8fafc;
  border: 1px solid #cbd5e1;
  border-radius: 3px;
  padding: 8pt 10pt;
  overflow-x: auto;
  page-break-inside: avoid;
  margin: 8pt 0 10pt 0;
}
pre code {
  background: none;
  padding: 0;
  font-size: 8.5pt;
}
figure {
  margin: 12pt 0 14pt 0;
  text-align: center;
  page-break-inside: avoid;
}
figure img {
  display: block;
  max-width: 100%;
  max-height: 195mm;
  width: auto;
  height: auto;
  margin: 0 auto 6pt auto;
  border: 1px solid #e2e8f0;
}
figcaption {
  font-size: 10pt;
  color: #222222;
  text-align: left;
  margin-top: 4pt;
}
a {
  color: #1155cc;
  text-decoration: underline;
  word-break: break-word;
}
mark {
  background: #fff3b0;
  padding: 2pt 4pt;
  border-radius: 3px;
}
.quebra {
  page-break-after: always;
}
"""


def find_browser() -> str:
    """Encontra Chromium/Chrome disponível no PATH."""
    for name in ("chromium", "chromium-browser", "google-chrome", "google-chrome-stable"):
        found = shutil.which(name)
        if found:
            return found
    raise FileNotFoundError("Nenhum binário Chromium/Chrome encontrado no PATH.")


def _strip_front_matter(md_text: str) -> str:
    """Remove o bloco inicial de título/metadados antes da primeira `<div class="quebra">`."""
    marker = '<div class="quebra"></div>'
    if marker in md_text:
        _, rest = md_text.split(marker, 1)
        return rest.lstrip()
    return md_text


def _add_figure_captions(body_html: str) -> str:
    """Converte `<p><img alt="..." src="..."/></p>` em `<figure>` numerada (`Figura N. ...`)."""
    counter = 0

    def _replace(match: re.Match[str]) -> str:
        nonlocal counter
        counter += 1
        alt_text, src = match.group(1), match.group(2)
        caption = f"Figura {counter}. {alt_text}." if alt_text else f"Figura {counter}."
        return (
            f'<figure><img src="{src}" alt="{alt_text}"><figcaption>{caption}</figcaption></figure>'
        )

    return _RE_IMG.sub(_replace, body_html)


def _extract_headings(body_html: str) -> list[tuple[int, str]]:
    """Extrai lista de `(nivel, texto)` para todos os `<h2>` e `<h3>` do corpo."""
    headings: list[tuple[int, str]] = []
    for match in _RE_HEADING.finditer(body_html):
        level = 2 if match.group(1) == "h2" else 3
        clean = html.unescape(_RE_TAGS.sub("", match.group(3))).strip()
        headings.append((level, clean))
    return headings


def _render_cover(title: str, author: str, professor: str, date: str, logo: Path) -> str:
    logo_html = (
        f'<img class="cover-logo" src="{logo.resolve().as_uri()}" alt="Instituto Infnet">'
        if logo.exists()
        else ""
    )
    return (
        '<section class="cover">'
        '<div class="cover-top">Projeto de Disciplina</div>'
        f"{logo_html}"
        f'<div class="cover-title">{html.escape(title)}</div>'
        f'<div class="cover-meta">{html.escape(author)}<br>{html.escape(professor)}</div>'
        f'<div class="cover-date">{html.escape(date)}</div>'
        "</section>"
    )


def _render_toc(title: str, headings: list[tuple[int, str]], pages: dict[str, int]) -> str:
    rows = [
        '<li class="toc-row level-1">'
        f"<span>{html.escape(title)}</span>"
        '<span class="toc-page-num">1</span></li>'
    ]
    for level, text in headings:
        num = pages.get(text, "")
        rows.append(
            f'<li class="toc-row level-{level}">'
            f"<span>{html.escape(text)}</span>"
            f'<span class="toc-page-num">{num}</span></li>'
        )
    return f'<section class="toc-page"><ul class="toc-list">{"".join(rows)}</ul></section>'


def _print_html_to_pdf(browser: str, html_doc: str, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w", suffix=".html", encoding="utf-8", delete=True
    ) as tmp:
        tmp.write(html_doc)
        tmp.flush()
        cmd = [
            browser,
            "--headless",
            "--disable-gpu",
            "--no-sandbox",
            "--no-pdf-header-footer",
            f"--print-to-pdf={target}",
            Path(tmp.name).as_uri(),
        ]
        subprocess.run(cmd, check=True, capture_output=True, text=True)


def _locate_heading_pages(pdf_path: Path, headings: list[tuple[int, str]]) -> dict[str, int]:
    """Lê o PDF do 1º passo e localiza o número exato da página de cada heading (pág. >= 3)."""
    reader = PdfReader(str(pdf_path))
    page_texts = [re.sub(r"\s+", " ", (page.extract_text() or "")) for page in reader.pages]
    found: dict[str, int] = {}
    cursor = 2  # pula capa (índice 0) e sumário (índice 1)
    for _, heading in headings:
        needle = re.sub(r"\s+", " ", heading).strip()
        for idx in range(cursor, len(page_texts)):
            if needle in page_texts[idx]:
                found[heading] = idx + 1
                cursor = idx
                break
        else:
            for idx in range(2, len(page_texts)):
                if needle in page_texts[idx]:
                    found[heading] = idx + 1
                    break
    return found


def build_pdf(
    input_md: Path,
    output_pdf: Path,
    *,
    title: str = DEFAULT_TITLE,
    author: str = DEFAULT_AUTHOR,
    professor: str = DEFAULT_PROFESSOR,
    date: str = DEFAULT_DATE,
    logo: Path = DEFAULT_LOGO,
) -> Path:
    """Renderiza Markdown no padrão Infnet (capa + sumário 2-pass + corpo) e gera PDF."""
    source = input_md.resolve()
    target = output_pdf.resolve()
    raw_md = _strip_front_matter(source.read_text(encoding="utf-8"))
    body_html = markdown.markdown(
        raw_md,
        extensions=["tables", "fenced_code", "sane_lists"],
    )
    body_html = _add_figure_captions(body_html)
    headings = _extract_headings(body_html)
    cover_html = _render_cover(title, author, professor, date, logo)
    browser = find_browser()

    def _assemble(pages: dict[str, int]) -> str:
        toc_html = _render_toc(title, headings, pages)
        return (
            "<!DOCTYPE html><html lang='pt-BR'><head><meta charset='utf-8'>"
            f"<base href='{source.parent.as_uri()}/'>"
            f"<style>{CSS}</style></head>"
            f"<body>{cover_html}{toc_html}<main>{body_html}</main></body></html>"
        )

    # Passo 1: mede os números exatos de página de cada seção
    _print_html_to_pdf(browser, _assemble({}), target)
    pages = _locate_heading_pages(target, headings)
    # Passo 2: gera o PDF final com o sumário paginado com precisão
    _print_html_to_pdf(browser, _assemble(pages), target)
    return target


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Gera o PDF do relatório técnico no padrão Infnet."
    )
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--title", default=DEFAULT_TITLE)
    parser.add_argument("--author", default=DEFAULT_AUTHOR)
    parser.add_argument("--professor", default=DEFAULT_PROFESSOR)
    parser.add_argument("--date", default=DEFAULT_DATE)
    parser.add_argument("--logo", type=Path, default=DEFAULT_LOGO)
    args = parser.parse_args(argv)
    out = build_pdf(
        args.input,
        args.output,
        title=args.title,
        author=args.author,
        professor=args.professor,
        date=args.date,
        logo=args.logo,
    )
    pages = len(PdfReader(str(out)).pages)
    print(f"PDF gerado: {out} ({out.stat().st_size:,} bytes, {pages} páginas)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
