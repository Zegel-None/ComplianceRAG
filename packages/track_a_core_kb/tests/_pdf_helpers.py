# SPDX-License-Identifier: MIT
"""Permissive (Apache-2.0 / MIT) synthetic multi-page vector PDF helpers for Track A tests."""

from __future__ import annotations

import io
import pathlib

import betteroffice_docx
import docx
from docx.oxml.ns import qn
from docx.shared import Inches, Pt
from PIL import Image, ImageDraw


def make_schematic_figure_png(width_px: int = 420, height_px: int = 260) -> bytes:
    """Create a realistic non-blank technical schematic diagram PNG (pure geometry, zero text)
    so `RAG-OCR` extracts a clean `FigureItem` with 0 false-positive OCR text alerts."""
    img = Image.new("RGB", (width_px, height_px), (248, 250, 252))
    draw = ImageDraw.Draw(img)
    draw.rectangle([8, 8, width_px - 9, height_px - 9], outline=(30, 64, 175), width=3)
    draw.rectangle([36, 48, 168, 204], fill=(219, 234, 254), outline=(29, 78, 216), width=3)
    draw.ellipse([232, 54, 376, 198], fill=(220, 252, 231), outline=(21, 128, 61), width=3)
    draw.line([168, 126, 232, 126], fill=(220, 38, 38), width=4)
    draw.polygon([(232, 126), (218, 118), (218, 134)], fill=(220, 38, 38))
    draw.line([40, 224, width_px - 40, 224], fill=(71, 85, 105), width=2)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def write_multipage_vector_pdf(
    pdf_path: pathlib.Path,
    pages_text: list[str],
    *,
    figure_pages: set[int] | None = None,
) -> None:
    """Synthesize a native embedded-CJK-font multi-page vector PDF via `python-docx` + `betteroffice_docx`."""
    d = docx.Document()
    fig_bytes = make_schematic_figure_png(260, 160) if figure_pages else None
    for idx, page_body in enumerate(pages_text, start=1):
        if idx > 1:
            d.add_page_break()
        lines = [ln for ln in page_body.splitlines() if ln.strip()]
        inserted_fig = False
        for ln in lines:
            if (
                figure_pages
                and idx in figure_pages
                and fig_bytes is not None
                and not inserted_fig
                and ln.strip().startswith("图")
            ):
                d.add_picture(io.BytesIO(fig_bytes), width=Inches(1.8))
                inserted_fig = True
            p = d.add_paragraph()
            p.paragraph_format.space_after = Pt(4)
            run = p.add_run(ln)
            run.font.name = "SimSun"
            run.font.size = Pt(11)
            run._element.get_or_add_rPr().get_or_add_rFonts().set(qn("w:eastAsia"), "SimSun")
        if figure_pages and idx in figure_pages and fig_bytes is not None and not inserted_fig:
            d.add_picture(io.BytesIO(fig_bytes), width=Inches(1.8))

    docx_buf = io.BytesIO()
    d.save(docx_buf)
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    betteroffice_docx.Document.open(docx_buf.getvalue()).export_pdf().write(str(pdf_path))
