# SPDX-License-Identifier: MIT
"""Multi-format document extractors bridging `RAG-OCR` (PDF) and `RAG-Office` (Word/Excel) via `omega-ir v1.2`.

REDLINE: Zero AGPL PDF library imports anywhere in Track A!
"""

from __future__ import annotations

import dataclasses
import hashlib
import html
import json
import pathlib
import re
import tempfile
from typing import Any

from omega_ir import (
    CanonicalIRBatch,
    IngestHandoffEnvelope,
    TableAsset,
    TableCellAsset,
    handoff_to_canonical_batch,
)


class DocumentParseFailure(RuntimeError):
    """Hard file-level parse failure (missing, empty, encrypted, or corrupted file)."""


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
    locator_type: str = "pdf_bbox"
    locator: dict[str, Any] = dataclasses.field(default_factory=dict)
    clause_path_hint: str = ""
    node_kind_hint: str = "clause"


@dataclasses.dataclass(slots=True)
class RawTableGrid:
    table_id: str
    page_no: int
    caption: str
    headers: list[str]
    rows: list[list[str]]
    bbox: list[float] = dataclasses.field(default_factory=lambda: [0.05, 0.1, 0.95, 0.9])
    grid_closed: bool = True
    table_number: str = ""
    spanned_pages: list[int] = dataclasses.field(default_factory=list)
    html: str = ""
    footnotes: list[str] = dataclasses.field(default_factory=list)
    global_conditions: list[str] = dataclasses.field(default_factory=list)
    owner_clause_path: str = ""
    locator_type: str = "pdf_bbox"
    locator: dict[str, Any] = dataclasses.field(default_factory=dict)

    def to_markdown(self) -> str:
        """Render clean structured Markdown table with caption, conditions, cells, and footnotes."""
        lines: list[str] = []
        title_str = self.caption.strip() or (f"表 {self.table_number}" if self.table_number else "")
        if title_str:
            if len(self.spanned_pages) > 1:
                lines.append(f"【{title_str}（跨页拼表: 第{self.spanned_pages[0]}~{self.spanned_pages[-1]}页）】")
            else:
                lines.append(f"【{title_str}】")
        if self.global_conditions:
            lines.append("适用条件：" + "；".join(c for c in self.global_conditions if c))

        col_count = max(
            len(self.headers),
            max((len(r) for r in self.rows), default=0),
        )
        if col_count > 0:
            hdrs = [
                (self.headers[i] if i < len(self.headers) and self.headers[i] else f"列{i + 1}")
                .replace("|", "\\|")
                .replace("\n", " ")
                for i in range(col_count)
            ]
            lines.append("| " + " | ".join(hdrs) + " |")
            lines.append("| " + " | ".join("---" for _ in range(col_count)) + " |")
            for r in self.rows:
                if not any(str(c).strip() for c in r):
                    continue
                vals = [
                    (str(r[i]).strip() if i < len(r) else "").replace("|", "\\|").replace("\n", " ")
                    for i in range(col_count)
                ]
                lines.append("| " + " | ".join(vals) + " |")
        if self.footnotes:
            lines.append("表注：" + "；".join(fn for fn in self.footnotes if fn))
        return "\n".join(lines)

    def to_html(self) -> str:
        """Return upstream HTML table or render deterministic `<table>...</table>`."""
        if self.html and "<table" in self.html.lower():
            return self.html
        col_count = max(len(self.headers), max((len(r) for r in self.rows), default=0))
        if col_count == 0:
            return ""
        parts: list[str] = ["<table>"]
        if self.caption:
            parts.append(f"<caption>{html.escape(self.caption)}</caption>")
        hdrs = [self.headers[i] if i < len(self.headers) else f"列{i + 1}" for i in range(col_count)]
        parts.append("<thead><tr>" + "".join(f"<th>{html.escape(h)}</th>" for h in hdrs) + "</tr></thead>")
        parts.append("<tbody>")
        for r in self.rows:
            if not any(str(c).strip() for c in r):
                continue
            vals = [str(r[i]).strip() if i < len(r) else "" for i in range(col_count)]
            parts.append("<tr>" + "".join(f"<td>{html.escape(v)}</td>" for v in vals) + "</tr>")
        parts.append("</tbody></table>")
        return "".join(parts)


@dataclasses.dataclass(slots=True)
class RawFigureRef:
    figure_id: str
    page_no: int
    caption: str
    bbox: list[float] = dataclasses.field(default_factory=lambda: [0.1, 0.2, 0.9, 0.7])
    rel_path: str = ""
    owner_clause_path: str = ""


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
    handoff_envelope: IngestHandoffEnvelope | None = None
    canonical_batch: CanonicalIRBatch | None = None
    asset_dir: pathlib.Path | None = None
    peak_gpu_memory_mb: float = 0.0

    @property
    def full_text(self) -> str:
        text_parts = [b.text for b in self.blocks if not b.is_image_box and b.text.strip()]
        if not text_parts and self.tables:
            text_parts = [tb.to_markdown() for tb in self.tables]
        return "\n".join(text_parts)


_MD_FIG_RE = re.compile(r"!\[(?P<caption>[^\]]*)\]\((?P<path>[^)]+)\)")
_PAGE_BREAK_RE = re.compile(r"^\s*(?:<!--\s*PAGE[:\s]+(?P<p1>\d+)\s*-->|\[PAGE[=:\s]+(?P<p2>\d+)\])\s*$", re.IGNORECASE)
_MISCUT_MARKER_RE = re.compile(
    r"^\s*\[(?:OCR_IMAGE_BOX|IMAGE_BLOCK)(?:\s+bbox=(?P<bbox>[0-9.,]+))?(?:\s+conf=(?P<conf>[0-9.]+))?\]\s*(?P<rest>.*)$",
    re.IGNORECASE,
)
_SYNTH_CLAUSE_PATH_RE = re.compile(r"^(?:body|hdr|ftr|fn|en)/\d+(?:~\d+)?$|^[^/]+/R\d+$|^table/|^figure/", re.IGNORECASE)


def table_asset_to_raw_grid(
    tb: TableAsset | dict[str, Any],
    *,
    clause_path_by_id: dict[str, str] | None = None,
    fallback_idx: int = 0,
) -> RawTableGrid:
    """Losslessly convert an `omega_ir.TableAsset` (or dict) with `cells` & `footnotes` into `RawTableGrid`."""
    tb_dict = tb.model_dump(mode="json") if isinstance(tb, TableAsset) else dict(tb)

    tid = str(tb_dict.get("table_id") or f"tbl_{fallback_idx}")
    loc = dict(tb_dict.get("locator") or {})
    spanned = [int(p) for p in (tb_dict.get("spanned_pages") or []) if p is not None]
    page_no = int(loc.get("page") or loc.get("page_no") or (spanned[0] if spanned else 1))
    if not spanned:
        spanned = [page_no]
    bbox_raw = loc.get("bbox") or loc.get("bbox_norm") or [0.05, 0.1, 0.95, 0.9]
    bbox = [float(v) for v in bbox_raw[:4]] if isinstance(bbox_raw, list) and len(bbox_raw) >= 4 else [0.05, 0.1, 0.95, 0.9]
    tnum = str(tb_dict.get("table_number") or "").strip()
    caption = str(tb_dict.get("caption") or (f"表 {tnum}" if tnum else f"表 {fallback_idx + 1}")).strip()
    loc_type = str(loc.get("locator_type") or "pdf_bbox")

    owner_cid = str(tb_dict.get("owner_clause_id") or "")
    owner_cpath = (clause_path_by_id or {}).get(owner_cid, "")

    footnotes: list[str] = []
    for fn in tb_dict.get("footnotes") or []:
        if isinstance(fn, dict):
            s = f"{fn.get('marker', '')} {fn.get('text', '')}".strip()
        else:
            s = str(fn).strip()
        if s:
            footnotes.append(s)

    global_conds = [str(gc).strip() for gc in (tb_dict.get("global_conditions") or []) if str(gc).strip()]
    html_str = str(tb_dict.get("html") or "")

    # Case 1: Legacy dict with direct `headers` / `rows`
    if not tb_dict.get("cells") and (tb_dict.get("headers") or tb_dict.get("rows")):
        rows_raw = tb_dict.get("rows") or []
        headers = [str(h) for h in (tb_dict.get("headers") or (rows_raw[0] if rows_raw else []))]
        data_rows = [
            [str(x) for x in r]
            for r in (rows_raw[1:] if (not tb_dict.get("headers") and len(rows_raw) > 1) else rows_raw)
        ]
        return RawTableGrid(
            table_id=tid,
            page_no=page_no,
            caption=caption,
            headers=headers,
            rows=data_rows,
            bbox=bbox,
            grid_closed=True,
            table_number=tnum,
            spanned_pages=spanned,
            html=html_str,
            footnotes=footnotes,
            global_conditions=global_conds,
            owner_clause_path=owner_cpath,
            locator_type=loc_type,
            locator=loc,
        )

    # Case 2: Canonical `omega_ir.TableAsset` with `cells: list[TableCellAsset]` (supports mergedspans & multi-row headers)
    raw_cells = [
        c if isinstance(c, TableCellAsset) else TableCellAsset.model_validate(c)
        for c in (tb_dict.get("cells") or [])
    ]
    if not raw_cells:
        return RawTableGrid(
            table_id=tid,
            page_no=page_no,
            caption=caption,
            headers=[],
            rows=[],
            bbox=bbox,
            table_number=tnum,
            spanned_pages=spanned,
            html=html_str,
            footnotes=footnotes,
            global_conditions=global_conds,
            owner_clause_path=owner_cpath,
            locator_type=loc_type,
            locator=loc,
        )

    max_r = max(c.row_idx + max(1, c.row_span) for c in raw_cells)
    max_c = max(c.col_idx + max(1, c.col_span) for c in raw_cells)

    grid_txt: list[list[str]] = [["" for _ in range(max_c)] for _ in range(max_r)]
    row_is_hdr: list[bool] = [True for _ in range(max_r)]
    col_hdr_paths: dict[int, list[str]] = {}

    for c in raw_cells:
        rs = max(1, c.row_span)
        cs = max(1, c.col_span)
        txt = c.text.strip()
        if c.footnote_markers:
            mk = "".join(f"[{m}]" for m in c.footnote_markers if m)
            if mk and mk not in txt:
                txt = f"{txt}{mk}"
        if c.col_header_path:
            for cc in range(c.col_idx, min(max_c, c.col_idx + cs)):
                cur_p = col_hdr_paths.setdefault(cc, [])
                for hp in c.col_header_path:
                    if hp and hp not in cur_p:
                        cur_p.append(hp)
        for rr in range(c.row_idx, min(max_r, c.row_idx + rs)):
            if not c.is_header:
                row_is_hdr[rr] = False
            for cc in range(c.col_idx, min(max_c, c.col_idx + cs)):
                if not grid_txt[rr][cc] and txt:
                    grid_txt[rr][cc] = txt

    all_hdr = all(row_is_hdr)
    headers: list[str] = []
    for cc in range(max_c):
        col_path = col_hdr_paths.get(cc)
        if col_path:
            headers.append(" / ".join(col_path))
        else:
            hdr_tokens: list[str] = []
            for rr in range(max_r):
                if row_is_hdr[rr] and grid_txt[rr][cc] and grid_txt[rr][cc] not in hdr_tokens:
                    hdr_tokens.append(grid_txt[rr][cc])
            headers.append(" / ".join(hdr_tokens) if hdr_tokens else f"列{cc + 1}")

    data_rows: list[list[str]] = []
    for rr in range(max_r):
        if not all_hdr and row_is_hdr[rr]:
            continue
        if any(grid_txt[rr]):
            data_rows.append(grid_txt[rr])

    return RawTableGrid(
        table_id=tid,
        page_no=page_no,
        caption=caption,
        headers=headers,
        rows=data_rows,
        bbox=bbox,
        grid_closed=True,
        table_number=tnum,
        spanned_pages=spanned,
        html=html_str,
        footnotes=footnotes,
        global_conditions=global_conds,
        owner_clause_path=owner_cpath,
        locator_type=loc_type,
        locator=loc,
    )


def envelope_to_extracted_doc(
    env: IngestHandoffEnvelope,
    *,
    file_path: pathlib.Path,
    asset_dir: pathlib.Path | None = None,
    peak_gpu_memory_mb: float = 0.0,
) -> RawExtractedDoc:
    """Project an `omega_ir.IngestHandoffEnvelope` into `RawExtractedDoc` while retaining the full envelope & batch."""
    batch = handoff_to_canonical_batch(
        env,
        include_table_clauses=False,
        include_figure_clauses=False,
    )
    clause_path_by_id = {c.clause_id: c.clause_path for c in env.clauses}

    blocks: list[RawPageBlock] = []
    in_back_commentary_emitted = False
    has_non_hdr_ftr = any(
        c.body_text.strip()
        and not str((c.locator or {}).get("scope") or "").startswith(("hdr", "ftr"))
        for c in env.clauses
    )

    for cl in env.clauses:
        txt = cl.body_text.strip()
        if not txt:
            continue
        loc_scope = str((cl.locator or {}).get("scope") or "")
        if has_non_hdr_ftr and loc_scope.startswith(("hdr", "ftr")):
            continue
        rag_ocr_ext = cl.extensions.get("rag_ocr") if isinstance(cl.extensions, dict) else None
        legal_role = str((rag_ocr_ext or {}).get("legal_section_role") or "")
        is_comm = cl.node_kind == "commentary" or legal_role == "BACK_COMMENTARY"

        loc = dict(cl.locator or {})
        page_no = int(loc.get("page") or loc.get("page_no") or 1)
        bbox_raw = loc.get("bbox") or loc.get("bbox_norm") or [0.08, 0.1, 0.92, 0.25]
        bbox = [float(v) for v in bbox_raw[:4]] if isinstance(bbox_raw, list) and len(bbox_raw) >= 4 else [0.08, 0.1, 0.92, 0.25]

        if is_comm and not in_back_commentary_emitted:
            in_back_commentary_emitted = True
            if cl.clause_path != "条文说明" and not txt.startswith("条文说明"):
                blocks.append(
                    RawPageBlock(
                        page_no=page_no,
                        text="条文说明",
                        bbox=bbox,
                        is_heading=True,
                        heading_level=1,
                        locator_type=cl.locator_type,
                        locator=loc,
                    )
                )

        cpath = cl.clause_path.strip()
        if (
            cpath
            and not _SYNTH_CLAUSE_PATH_RE.match(cpath)
            and not txt.startswith(cpath)
            and cl.node_kind not in ("section_header", "row_record")
        ):
            block_txt = f"{cpath} {txt}"
        else:
            block_txt = txt

        rag_off_ext = cl.extensions.get("rag_office") if isinstance(cl.extensions, dict) else None
        o_lvl = (rag_off_ext or {}).get("outline_level")
        is_hd = cl.node_kind == "section_header" or (isinstance(o_lvl, int) and 1 <= o_lvl <= 2)
        h_lvl = int(o_lvl) if isinstance(o_lvl, int) and o_lvl > 0 else (1 if is_hd else 0)

        blocks.append(
            RawPageBlock(
                page_no=page_no,
                text=block_txt,
                bbox=bbox,
                is_bold=bool(cl.is_mandatory_bold),
                is_heading=is_hd,
                heading_level=min(h_lvl, 2) if is_hd else 0,
                char_confidence=0.55 if cl.verification_state in ("LOW_CONF_NEEDS_HUMAN_CHECK", "OCR_SEAL_LOW_CONF") else 1.0,
                locator_type=cl.locator_type,
                locator=loc,
                clause_path_hint=cpath,
                node_kind_hint=cl.node_kind,
            )
        )

    tables = [
        table_asset_to_raw_grid(tb, clause_path_by_id=clause_path_by_id, fallback_idx=idx)
        for idx, tb in enumerate(env.tables)
    ]

    figures: list[RawFigureRef] = []
    for idx, fg in enumerate(env.figures):
        owner_cpath = clause_path_by_id.get(fg.owner_clause_id or "", "")
        figures.append(
            RawFigureRef(
                figure_id=fg.figure_id,
                page_no=max(1, int(fg.page_no)),
                caption=fg.caption or f"图 {idx + 1}",
                bbox=list(fg.bbox[:4]) if len(fg.bbox) >= 4 else [0.1, 0.2, 0.9, 0.7],
                rel_path=fg.image_rel_path,
                owner_clause_path=owner_cpath,
            )
        )

    total_pages = max(
        [len(env.pages)]
        + [p.page_no for p in env.pages]
        + [b.page_no for b in blocks]
        + [max(t.spanned_pages or [t.page_no]) for t in tables]
        + [1]
    )

    title_val = env.document.title.strip()
    if (not title_val or title_val.isdigit() or title_val.upper() == "UNKNOWN") and file_path.stem:
        title_val = file_path.stem

    payload_dict = env.model_dump(mode="json")
    return RawExtractedDoc(
        file_path=str(file_path),
        file_sha256=env.document.file_sha256,
        title_hint=title_val or file_path.stem,
        total_pages=total_pages,
        blocks=blocks,
        tables=tables,
        figures=figures,
        handoff_payload=payload_dict,
        handoff_envelope=env,
        canonical_batch=batch,
        asset_dir=asset_dir,
        peak_gpu_memory_mb=peak_gpu_memory_mb,
    )


def extract_raw_document(
    path: pathlib.Path | str,
    *,
    ocr_bridge: Any | None = None,
    staging_root: pathlib.Path | None = None,
    corpus_layer: str = "L2",
) -> RawExtractedDoc:
    """Extract raw document via `RAG-OCR` (PDF), `RAG-Office` (Word/Excel), `omega-ir` JSON, or Markdown/Text."""
    from .bridges.ocr_worker_bridge import IMAGE_OCR_EXTENSIONS, OcrWorkerBridge
    from .bridges.office_bridge import (
        OFFICE_EXTENSIONS,
        parse_office_document_to_handoff,
    )

    p = pathlib.Path(path)
    if not p.exists() or not p.is_file():
        raise DocumentParseFailure(f"File does not exist: {p}")
    raw_bytes = p.read_bytes()
    if not raw_bytes.strip():
        raise DocumentParseFailure(f"Empty 0-byte or whitespace file: {p}")
    sha256 = hashlib.sha256(raw_bytes).hexdigest()
    suffix = p.suffix.lower()
    title_hint = p.stem
    doc_id = f"doc_{sha256[:12]}"

    if suffix == ".pdf" or suffix in IMAGE_OCR_EXTENSIONS:
        stage_dir = (
            (staging_root / doc_id)
            if staging_root is not None
            else pathlib.Path(tempfile.mkdtemp(prefix=f"compliancerag_pdf_{doc_id}_"))
        )
        owns_bridge = ocr_bridge is None
        bridge = ocr_bridge if ocr_bridge is not None else OcrWorkerBridge()
        try:
            env, _, doc_peak = bridge.process_pdf(
                p,
                doc_id=doc_id,
                output_dir=stage_dir,
                corpus_layer=corpus_layer,
            )
            return envelope_to_extracted_doc(
                env,
                file_path=p,
                asset_dir=stage_dir,
                peak_gpu_memory_mb=doc_peak,
            )
        finally:
            if owns_bridge:
                bridge.close()

    if suffix in OFFICE_EXTENSIONS:
        stage_dir = (
            (staging_root / doc_id)
            if staging_root is not None
            else pathlib.Path(tempfile.mkdtemp(prefix=f"compliancerag_off_{doc_id}_"))
        )
        env = parse_office_document_to_handoff(
            p,
            doc_id=doc_id,
            asset_dir=stage_dir,
            corpus_layer=corpus_layer,
            title_hint=title_hint,
        )
        return envelope_to_extracted_doc(env, file_path=p, asset_dir=stage_dir)

    if suffix == ".json":
        return _extract_json_handoff(p, raw_bytes, sha256, title_hint)
    if suffix in {".txt", ".md", ".html", ".htm", ".csv"}:
        return _extract_text_or_markdown(p, raw_bytes, sha256, title_hint)
    raise DocumentParseFailure(f"Unsupported file extension: {suffix}")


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
                tables.append(
                    RawTableGrid(
                        table_id=f"md_tbl_p{page_no}_{len(tables)}",
                        page_no=page_no,
                        caption=f"表 p{page_no}-{len(tables) + 1}",
                        headers=clean_rows[0],
                        rows=clean_rows[1:],
                        grid_closed=closed,
                        spanned_pages=[page_no],
                    )
                )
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
            blocks.append(
                RawPageBlock(
                    page_no=page_no,
                    text=m_mc.group("rest") or "",
                    bbox=bx,
                    is_image_box=True,
                    char_confidence=conf,
                )
            )
            continue
        for fm in _MD_FIG_RE.finditer(s):
            figures.append(
                RawFigureRef(
                    figure_id=f"fig_p{page_no}_{len(figures)}",
                    page_no=page_no,
                    caption=fm.group("caption") or f"图 {len(figures) + 1}",
                    rel_path=fm.group("path"),
                )
            )
        h_lvl = len(s) - len(s.lstrip("#")) if s.startswith("#") else 0
        clean_s = s.lstrip("#").strip() if h_lvl else s
        is_bold = clean_s.startswith("**") and clean_s.endswith("**") and len(clean_s) > 4
        if is_bold:
            clean_s = clean_s[2:-2].strip()
        if clean_s:
            blocks.append(
                RawPageBlock(
                    page_no=page_no,
                    text=clean_s,
                    bbox=[0.08, 0.1, 0.92, 0.2],
                    is_bold=is_bold,
                    is_heading=0 < h_lvl <= 2,
                    heading_level=min(h_lvl, 2),
                )
            )
    _flush_md_table()
    if not blocks and not tables:
        raise DocumentParseFailure(f"No extractable blocks in {p}")
    first_title = next((b.text[:120] for b in blocks if b.text.strip()), title_hint)
    return RawExtractedDoc(
        file_path=str(p),
        file_sha256=sha256,
        title_hint=first_title,
        total_pages=max(page_no, 1),
        blocks=blocks,
        tables=tables,
        figures=figures,
    )


def _extract_json_handoff(p: pathlib.Path, raw_bytes: bytes, sha256: str, title_hint: str) -> RawExtractedDoc:
    try:
        data = json.loads(raw_bytes.decode("utf-8"))
    except Exception as exc:
        raise DocumentParseFailure(f"Invalid JSON handoff {p}: {exc}") from exc
    if not isinstance(data, dict) or ("document" not in data and "clauses" not in data):
        raise DocumentParseFailure(f"Unsupported JSON structure in {p}")

    if "producer" in data or "handoff_id" in data:
        try:
            env = IngestHandoffEnvelope.model_validate(data)
        except (ValueError, TypeError):
            env = None
        if env is not None:
            asset_dir: pathlib.Path | None = None
            raw_root = str(env.asset_root or "").strip()
            if raw_root:
                cand = pathlib.Path(raw_root)
                if not cand.is_absolute():
                    cand = p.parent / cand
                if cand.is_dir():
                    asset_dir = cand.resolve()
            if asset_dir is None and p.parent.is_dir():
                asset_dir = p.parent.resolve()
            return envelope_to_extracted_doc(env, file_path=p, asset_dir=asset_dir)

    doc_meta = data.get("document") or {}
    blocks = [
        RawPageBlock(
            page_no=int((c.get("locator") or {}).get("page", 1)),
            text=str(c.get("body_text", "")),
            bbox=list((c.get("locator") or {}).get("bbox", [0.1, 0.1, 0.9, 0.2])),
            is_bold=bool(c.get("is_mandatory_bold", False)),
            locator_type=str(c.get("locator_type") or "pdf_bbox"),
            locator=dict(c.get("locator") or {}),
            clause_path_hint=str(c.get("clause_path") or ""),
        )
        for c in data.get("clauses", [])
        if str(c.get("body_text", "")).strip()
    ]
    tables = [
        table_asset_to_raw_grid(tb, fallback_idx=idx)
        for idx, tb in enumerate(data.get("tables") or [])
    ]
    return RawExtractedDoc(
        file_path=str(p),
        file_sha256=str(doc_meta.get("file_sha256") or sha256),
        title_hint=str(doc_meta.get("title") or title_hint),
        total_pages=max([b.page_no for b in blocks] + [t.page_no for t in tables] + [1]),
        blocks=blocks,
        tables=tables,
        handoff_payload=data,
    )
