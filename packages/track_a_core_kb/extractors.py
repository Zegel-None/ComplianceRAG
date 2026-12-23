# SPDX-License-Identifier: MIT
"""Dual-channel native digital (DOCX/Text/Vector PDF) & layout block/table extractors."""

from __future__ import annotations

import contextlib
import dataclasses
import hashlib
import json
import pathlib
import re
from typing import Any


class DocumentParseFailure(RuntimeError):
    """Hard parse failure (missing, empty, encrypted, or corrupted file)."""


@dataclasses.dataclass(slots=True)
class RawPageBlock:
    page_no: int
    text: str
    bbox: list[float] = dataclasses.field(default_factory=lambda: [0.0, 0.0, 1.0, 1.0])
    is_bold: bool = False
    is_heading: bool = False
    heading_level: int = 0
    is_image_box: bool = False
    char_confidence: float = 1.0


@dataclasses.dataclass(slots=True)
class RawTableGrid:
    table_id: str
    page_no: int
    caption: str
    headers: list[str]
    rows: list[list[str]]
    bbox: list[float] = dataclasses.field(default_factory=lambda: [0.05, 0.1, 0.95, 0.9])
    grid_closed: bool = True


@dataclasses.dataclass(slots=True)
class RawFigureRef:
    figure_id: str
    page_no: int
    caption: str
    bbox: list[float] = dataclasses.field(default_factory=lambda: [0.1, 0.2, 0.9, 0.7])
    rel_path: str = ""


@dataclasses.dataclass(slots=True)
class RawExtractedDoc:
    file_path: str
    file_sha256: str
    title_hint: str
    total_pages: int = 1
    blocks: list[RawPageBlock] = dataclasses.field(default_factory=list)
    tables: list[RawTableGrid] = dataclasses.field(default_factory=list)
    figures: list[RawFigureRef] = dataclasses.field(default_factory=list)
    handoff_payload: Any | None = None

    @property
    def full_text(self) -> str:
        return "\n".join(b.text for b in self.blocks if not b.is_image_box and b.text.strip())


_MD_FIG_RE = re.compile(r"!\[(?P<caption>[^\]]*)\]\((?P<path>[^)]+)\)")
_PAGE_BREAK_RE = re.compile(r"^\s*(?:<!--\s*PAGE[:\s]+(?P<p1>\d+)\s*-->|\[PAGE[=:\s]+(?P<p2>\d+)\])\s*$", re.IGNORECASE)
_MISCUT_MARKER_RE = re.compile(
    r"^\s*\[(?:OCR_IMAGE_BOX|IMAGE_BLOCK)(?:\s+bbox=(?P<bbox>[0-9.,]+))?(?:\s+conf=(?P<conf>[0-9.]+))?\]\s*(?P<rest>.*)$",
    re.IGNORECASE,
)


def extract_raw_document(path: pathlib.Path | str) -> RawExtractedDoc:
    p = pathlib.Path(path)
    if not p.exists() or not p.is_file():
        raise DocumentParseFailure(f"File does not exist: {p}")
    raw_bytes = p.read_bytes()
    if not raw_bytes.strip():
        raise DocumentParseFailure(f"Empty 0-byte or whitespace file: {p}")
    sha256 = hashlib.sha256(raw_bytes).hexdigest()
    suffix = p.suffix.lower()
    title_hint = p.stem

    if suffix == ".pdf":
        return _extract_pdf(p, raw_bytes, sha256, title_hint)
    if suffix == ".docx":
        return _extract_docx(p, sha256, title_hint)
    if suffix == ".json":
        return _extract_json_handoff(p, raw_bytes, sha256, title_hint)
    if suffix in {".txt", ".md", ".html", ".htm", ".csv"}:
        return _extract_text_or_markdown(p, raw_bytes, sha256, title_hint)
    raise DocumentParseFailure(f"Unsupported file extension: {suffix}")


def _extract_pdf(p: pathlib.Path, raw_bytes: bytes, sha256: str, title_hint: str) -> RawExtractedDoc:
    import pymupdf as fitz

    try:
        pdf = fitz.open(stream=raw_bytes, filetype="pdf")
    except Exception as exc:
        raise DocumentParseFailure(f"Corrupted PDF {p}: {exc}") from exc
    if pdf.needs_pass:
        pdf.close()
        raise DocumentParseFailure(f"Encrypted PDF not readable: {p}")
    if pdf.page_count == 0:
        pdf.close()
        raise DocumentParseFailure(f"Zero-page PDF: {p}")

    blocks: list[RawPageBlock] = []
    tables: list[RawTableGrid] = []
    figures: list[RawFigureRef] = []
    total_pages = pdf.page_count

    for page_idx in range(total_pages):
        page_no = page_idx + 1
        page = pdf[page_idx]
        w = max(1.0, float(page.rect.width))
        h = max(1.0, float(page.rect.height))
        pdict = page.get_text("dict")
        for b_idx, blk in enumerate(pdict.get("blocks", [])):
            bx = [round(float(blk["bbox"][0]) / w, 4), round(float(blk["bbox"][1]) / h, 4),
                  round(float(blk["bbox"][2]) / w, 4), round(float(blk["bbox"][3]) / h, 4)]
            bx = [min(1.0, max(0.0, v)) for v in bx]
            if blk.get("type") == 1:
                blocks.append(RawPageBlock(page_no=page_no, text="", bbox=bx, is_image_box=True, char_confidence=0.42))
                figures.append(RawFigureRef(figure_id=f"fig_p{page_no}_{b_idx}", page_no=page_no, caption=f"Page {page_no} Figure", bbox=bx))
                continue
            lines_txt: list[str] = []
            bold_chars = 0
            total_chars = 0
            for ln in blk.get("lines", []):
                spans_txt: list[str] = []
                for sp in ln.get("spans", []):
                    st = str(sp.get("text", ""))
                    if st.strip():
                        spans_txt.append(st)
                        font_name = str(sp.get("font", "")).lower()
                        flags = int(sp.get("flags", 0))
                        is_sp_bold = bool(flags & 16) or ("bold" in font_name) or ("hei" in font_name)
                        total_chars += len(st)
                        if is_sp_bold:
                            bold_chars += len(st)
                if spans_txt:
                    lines_txt.append("".join(spans_txt).strip())
            joined = "\n".join(x for x in lines_txt if x)
            if joined:
                is_b = total_chars > 0 and (bold_chars / total_chars) >= 0.6
                blocks.append(RawPageBlock(page_no=page_no, text=joined, bbox=bx, is_bold=is_b))
        raw_blocks = pdict.get("blocks", [])
        if hasattr(page, "find_tables") and (len(raw_blocks) > 1 or bool(page.get_drawings())):
            with contextlib.suppress(RuntimeError, ValueError, TypeError, AttributeError):
                tf = page.find_tables()
                for t_idx, tb in enumerate(getattr(tf, "tables", [])):
                    extracted = [[str(c or "").strip() for c in row] for row in tb.extract()]
                    if len(extracted) >= 2:
                        tables.append(RawTableGrid(
                            table_id=f"tbl_p{page_no}_{t_idx}",
                            page_no=page_no,
                            caption=f"表 p{page_no}-{t_idx + 1}",
                            headers=extracted[0],
                            rows=extracted[1:],
                        ))
    pdf.close()
    if not any(b.text.strip() or b.is_image_box for b in blocks):
        raise DocumentParseFailure(f"Blank PDF with zero text/image blocks: {p}")
    first_text = next((b.text.splitlines()[0].strip() for b in blocks if b.text.strip()), title_hint)
    return RawExtractedDoc(
        file_path=str(p), file_sha256=sha256, title_hint=first_text[:120] or title_hint,
        total_pages=total_pages, blocks=blocks, tables=tables, figures=figures,
    )


def _extract_docx(p: pathlib.Path, sha256: str, title_hint: str) -> RawExtractedDoc:
    import docx

    try:
        d = docx.Document(str(p))
    except Exception as exc:
        raise DocumentParseFailure(f"Corrupted DOCX {p}: {exc}") from exc
    blocks: list[RawPageBlock] = []
    for idx, para in enumerate(d.paragraphs):
        txt = para.text.strip()
        if not txt:
            continue
        style_name = (para.style.name if para.style and para.style.name else "").lower()
        h_lvl = 0
        if "heading 1" in style_name or "标题 1" in style_name:
            h_lvl = 1
        elif "heading 2" in style_name or "标题 2" in style_name:
            h_lvl = 2
        runs = [r for r in para.runs if r.text.strip()]
        is_bold = bool(runs) and all(bool(r.bold) for r in runs)
        blocks.append(RawPageBlock(
            page_no=1 + (idx // 35), text=txt, bbox=[0.08, 0.1, 0.92, 0.18],
            is_bold=is_bold, is_heading=h_lvl > 0, heading_level=h_lvl,
        ))
    tables: list[RawTableGrid] = []
    for t_idx, tbl in enumerate(d.tables):
        grid = [[c.text.strip().replace("\n", " ") for c in row.cells] for row in tbl.rows]
        if grid:
            headers = grid[0]
            rows = grid[1:] if len(grid) > 1 else [grid[0]]
            closed = len({len(r) for r in grid}) == 1
            tables.append(RawTableGrid(
                table_id=f"docx_tbl_{t_idx}", page_no=1, caption=f"表格 {t_idx + 1}",
                headers=headers, rows=rows, grid_closed=closed,
            ))
    if not blocks and not tables:
        raise DocumentParseFailure(f"Blank DOCX with zero content: {p}")
    first_title = blocks[0].text[:120] if blocks else title_hint
    return RawExtractedDoc(file_path=str(p), file_sha256=sha256, title_hint=first_title, blocks=blocks, tables=tables)


def _extract_text_or_markdown(p: pathlib.Path, raw_bytes: bytes, sha256: str, title_hint: str) -> RawExtractedDoc:
    try:
        text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError:
        text = raw_bytes.decode("gb18030", errors="replace")
    blocks: list[RawPageBlock] = []
    tables: list[RawTableGrid] = []
    figures: list[RawFigureRef] = []
    page_no = 1
    md_table_buf: list[list[str]] = []

    def _flush_md_table() -> None:
        nonlocal md_table_buf
        if len(md_table_buf) >= 2:
            clean_rows = [r for r in md_table_buf if not all(set(c) <= {"-", ":"} for c in r)]
            if clean_rows:
                closed = len({len(r) for r in clean_rows}) == 1
                tables.append(RawTableGrid(
                    table_id=f"md_tbl_p{page_no}_{len(tables)}", page_no=page_no,
                    caption=f"表 p{page_no}-{len(tables) + 1}",
                    headers=clean_rows[0], rows=clean_rows[1:], grid_closed=closed,
                ))
        md_table_buf = []

    for raw_line in text.splitlines():
        m_pg = _PAGE_BREAK_RE.match(raw_line)
        if m_pg:
            _flush_md_table()
            page_no = int(m_pg.group("p1") or m_pg.group("p2"))
            continue
        s = raw_line.strip()
        if not s:
            _flush_md_table()
            continue
        if s.startswith("|") and s.endswith("|") and s.count("|") >= 2:
            md_table_buf.append([c.strip() for c in s.strip("|").split("|")])
            continue
        _flush_md_table()
        m_mc = _MISCUT_MARKER_RE.match(s)
        if m_mc:
            bx = [float(x) for x in (m_mc.group("bbox") or "0.1,0.5,0.9,0.7").split(",")]
            conf = float(m_mc.group("conf") or "0.35")
            blocks.append(RawPageBlock(page_no=page_no, text=m_mc.group("rest") or "", bbox=bx, is_image_box=True, char_confidence=conf))
            continue
        for fm in _MD_FIG_RE.finditer(s):
            figures.append(RawFigureRef(
                figure_id=f"fig_p{page_no}_{len(figures)}", page_no=page_no,
                caption=fm.group("caption") or f"图 {len(figures) + 1}", rel_path=fm.group("path"),
            ))
        h_lvl = len(s) - len(s.lstrip("#")) if s.startswith("#") else 0
        clean_s = s.lstrip("#").strip() if h_lvl else s
        is_bold = clean_s.startswith("**") and clean_s.endswith("**") and len(clean_s) > 4
        if is_bold:
            clean_s = clean_s[2:-2].strip()
        if clean_s:
            blocks.append(RawPageBlock(
                page_no=page_no, text=clean_s, bbox=[0.08, 0.1, 0.92, 0.2],
                is_bold=is_bold, is_heading=0 < h_lvl <= 2, heading_level=min(h_lvl, 2),
            ))
    _flush_md_table()
    if not blocks and not tables:
        raise DocumentParseFailure(f"No extractable blocks in {p}")
    first_title = next((b.text[:120] for b in blocks if b.text.strip()), title_hint)
    return RawExtractedDoc(
        file_path=str(p), file_sha256=sha256, title_hint=first_title,
        total_pages=max(page_no, 1), blocks=blocks, tables=tables, figures=figures,
    )


def _extract_json_handoff(p: pathlib.Path, raw_bytes: bytes, sha256: str, title_hint: str) -> RawExtractedDoc:
    try:
        data = json.loads(raw_bytes.decode("utf-8"))
    except Exception as exc:
        raise DocumentParseFailure(f"Invalid JSON handoff {p}: {exc}") from exc
    if not isinstance(data, dict) or ("document" not in data and "clauses" not in data):
        raise DocumentParseFailure(f"Unsupported JSON structure in {p}")
    doc_meta = data.get("document") or {}
    blocks = [
        RawPageBlock(
            page_no=int((c.get("locator") or {}).get("page", 1)),
            text=str(c.get("body_text", "")),
            bbox=list((c.get("locator") or {}).get("bbox", [0.1, 0.1, 0.9, 0.2])),
            is_bold=bool(c.get("is_mandatory_bold", False)),
        )
        for c in data.get("clauses", [])
        if str(c.get("body_text", "")).strip()
    ]
    return RawExtractedDoc(
        file_path=str(p),
        file_sha256=str(doc_meta.get("file_sha256") or sha256),
        title_hint=str(doc_meta.get("title") or title_hint),
        total_pages=max([b.page_no for b in blocks] + [1]),
        blocks=blocks,
        handoff_payload=data,
    )
