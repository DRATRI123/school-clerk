"""HTML templates → print-ready PDF via headless Chromium.

Chromium uses HarfBuzz text shaping, so Gujarati conjuncts and vowel signs
render correctly (ReportLab does not shape Indic scripts). The bundled
Noto Sans Gujarati (SIL OFL) is embedded so output never depends on fonts
installed on the server.

Templates are Jinja2 in a *sandboxed* environment with autoescaping, so a
template author cannot reach Python internals or inject markup via data.
"""

from __future__ import annotations

import base64
import glob
import os
from functools import lru_cache
from pathlib import Path

from jinja2 import StrictUndefined, select_autoescape
from jinja2.sandbox import SandboxedEnvironment

from .formatting import apply_filter, display

FONT_DIR = Path(__file__).parent / "fonts"
PAGE_SIZES = {"A4", "A3", "Letter", "Legal"}


@lru_cache
def font_css() -> str:
    faces = []
    for weight in (400, 700):
        for subset, rng in (
            ("gujarati", "U+0951-0952, U+0964-0965, U+0A80-0AFF, U+200C-200D, U+20B9, U+25CC, U+A830-A839"),
            ("latin", "U+0000-00FF, U+0131, U+0152-0153, U+02BB-02BC, U+2000-206F, U+20AC, U+2122"),
        ):
            data = (FONT_DIR / f"noto-sans-gujarati-{subset}-{weight}-normal.woff2").read_bytes()
            faces.append(
                "@font-face{font-family:'Noto Sans Gujarati';font-style:normal;font-display:block;"
                f"font-weight:{weight};src:url(data:font/woff2;base64,{base64.b64encode(data).decode()}) "
                f"format('woff2');unicode-range:{rng};}}"
            )
    return "\n".join(faces)


def _env() -> SandboxedEnvironment:
    env = SandboxedEnvironment(
        autoescape=select_autoescape(default=True, default_for_string=True), undefined=StrictUndefined
    )
    for name in ("date", "money", "amount", "words", "upper", "gu_digits"):
        env.filters[name] = lambda v, _n=name: apply_filter(v, _n)
    env.filters["show"] = display
    return env


def render_html(template: str, context: dict, *, page: dict | None = None) -> str:
    body = _env().from_string(template).render(**context)
    page = page or {}
    size = page.get("size", "A4")
    if size not in PAGE_SIZES:
        w, h = page.get("width_mm"), page.get("height_mm")
        size = f"{float(w)}mm {float(h)}mm" if w and h else "A4"
    if page.get("orientation") == "landscape" and size in PAGE_SIZES:
        size += " landscape"
    margin = page.get("margin_mm", 15)
    return f"""<!DOCTYPE html><html lang="gu"><head><meta charset="utf-8"><style>
{font_css()}
@page {{ size: {size}; margin: {float(margin)}mm; }}
html,body {{ font-family: 'Noto Sans Gujarati', sans-serif; font-size: 11pt; line-height: 1.5; }}
table {{ border-collapse: collapse; width: 100%; }} td,th {{ border: 1px solid #444; padding: 4px 6px; }}
.page-break {{ break-after: page; }}
</style></head><body>{body}</body></html>"""


def chromium_path() -> str | None:
    explicit = os.environ.get("SCP_CHROMIUM_PATH")
    if explicit:
        return explicit
    found = sorted(glob.glob("/opt/pw-browsers/chromium-*/chrome-linux*/chrome"))
    return found[-1] if found else None


def html_to_pdf(html: str, *, footer_page_numbers: bool = True) -> bytes:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=chromium_path(), args=["--no-sandbox"])
        try:
            ctx = browser.new_context(java_script_enabled=False, offline=True)
            page = ctx.new_page()
            page.set_content(html, wait_until="load")
            return page.pdf(
                prefer_css_page_size=True,
                print_background=True,
                display_header_footer=footer_page_numbers,
                header_template="<span></span>",
                footer_template=(
                    '<div style="font-size:8pt;width:100%;text-align:center;">'
                    '<span class="pageNumber"></span> / <span class="totalPages"></span></div>'
                ),
            )
        finally:
            browser.close()


def render_pdf(template: str, context: dict, *, page: dict | None = None) -> bytes:
    return html_to_pdf(render_html(template, context, page=page))
