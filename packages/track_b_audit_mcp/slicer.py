# SPDX-License-Identifier: MIT
"""Deterministic draft slicer (.docx / .xlsx / .xls / .xlsb / .ods / .pdf / text) via RAG-Office & RAG-OCR."""

from __future__ import annotations

import hashlib
import io
import json
import os
import pathlib
import re
import subprocess
import tempfile
import zipfile
from dataclasses import dataclass
from typing import Any

import docx_scalpel
import lxml.etree as LET
from pypdf import PdfReader
from pypdf.errors import PdfStreamError
from rag_office.excel.engine import audit_spreadsheet, parse_spreadsheet_to_handoff
from rag_office.word.omml_latex.omml import oMath2Latex
from rag_office.word.parser import parse_docx_to_handoff
from rag_office.word.xml_helpers import fix_zip_filename_casing

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
M_NS = "http://schemas.openxmlformats.org/officeDocument/2006/math"
MC_NS = "http://schemas.openxmlformats.org/markup-compatibility/2006"
W_TAG = f"{{{W_NS}}}"
M_TAG = f"{{{M_NS}}}"
MC_TAG = f"{{{MC_NS}}}"

_SAFE_XML_PARSER = LET.XMLParser(resolve_entities=False, no_network=True, recover=False)

_DEFAULT_RAG_OCR_PYTHON = pathlib.Path(
    r"D:\Agent-Studio\Web-MCP-Gemini-GoogleAIbuild\Gemini\RAG-OCR\.venv\Scripts\python.exe"
)

_SPREADSHEET_EXTS: frozenset[str] = frozenset({".xlsx", ".xls", ".xlsb", ".ods"})
_PLAIN_TEXT_EXTS: frozenset[str] = frozenset(
    {
        ".txt",
        ".md",
        ".markdown",
        ".rst",
        ".csv",
        ".tsv",
        ".json",
        ".yaml",
        ".yml",
        ".html",
        ".htm",
        ".xml",
        ".ini",
        ".cfg",
        ".toml",
        ".log",
    }
)
_SUPPORTED_DRAFT_EXTS: frozenset[str] = frozenset({".docx", ".pdf"}) | _SPREADSHEET_EXTS | _PLAIN_TEXT_EXTS

_BINARY_MAGIC_PREFIXES: tuple[bytes, ...] = (
    b"PK\x03\x04",
    b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1",
    b"%PDF-",
    b"\x89PNG\r\n\x1a\n",
    b"\xff\xd8\xff",
    b"GIF87a",
    b"GIF89a",
    b"MZ",
    b"\x7fELF",
    b"\x1f\x8b\x08",
    b"Rar!\x1a\x07",
    b"7z\xbc\xaf\x27\x1c",
    b"SQLite format 3\x00",
)

_HEADING_RE = re.compile(
    r"^(?:第[一二三四五六七八九十百千万0-9]+[章节篇部分条]|[一二三四五六七八九十]+、|\d+(?:\.\d+){0,3}\s+\S)"
)
_CHAPTER_HEADING_RE = re.compile(
    r"^(?:第[一二三四五六七八九十百千万0-9]+[章节篇部分]|[一二三四五六七八九十]+、)"
)
_GUILLEMET_RE = re.compile(r"《([^《》\r\n]{2,80})》")
_STD_CODE_RE = re.compile(
    r"\b(?:(?:GB/T|GBZ/T|GBZ|GB|AQ/T|AQ|HG/T|HG|SH/T|SH|JGJ|HJ|DB\d{2}(?:/T)?"
    r"|NFPA|SEMI|ISO|IEC|ASTM|OSHA)\s*[A-Z0-9]+(?:[.\-/][A-Z0-9]+)*(?:-\d{4})?"
    r"|Q/[A-Za-z0-9._-]+)\b"
)
_NEG_COMMIT_RE = re.compile(
    r"(?:本次|现场|暂|本方案|施工期间|一律)?"
    r"(?:(?:暂不|不再|不予|不|未|免于|免|取消|无需)"
    r"(?:配备|配置|配|设置|设|铺设|敷设|装设|安装|加装|采取|提供|佩戴|穿戴|办理))"
    r"[^\n。；;，,]{1,32}"
)
_PDF_GARBLE_RE = re.compile(
    r"[\uE000-\uF8FF\uFFFD\uFFFE\x00-\x08\x0B\x0C\x0E-\x1F\x7F-\x9F]|\(cid:\d+\)"
)


@dataclass(slots=True)
class ParsedDraftSlice:
    seq_no: int
    chapter_label: str
    locator_type: str
    locator: dict[str, Any]
    slice_text: str
    mentioned_docs: list[str]


def _max_audit_file_bytes() -> int:
    raw_mb = float(os.environ.get("COMPLIANCE_RAG_MAX_AUDIT_FILE_MB", "64"))
    if raw_mb <= 0:
        raise ValueError(f"COMPLIANCE_RAG_MAX_AUDIT_FILE_MB must be positive, got {raw_mb}")
    return int(raw_mb * 1024 * 1024)


def _max_audit_slices() -> int:
    max_s = int(os.environ.get("COMPLIANCE_RAG_MAX_AUDIT_SLICES", "5000"))
    if max_s <= 0:
        raise ValueError(f"COMPLIANCE_RAG_MAX_AUDIT_SLICES must be positive, got {max_s}")
    return max_s


def _enforce_slice_cap(slices: list[ParsedDraftSlice], path: pathlib.Path) -> list[ParsedDraftSlice]:
    limit = _max_audit_slices()
    if len(slices) > limit:
        raise ValueError(
            f"Draft slice count ({len(slices)}) exceeds COMPLIANCE_RAG_MAX_AUDIT_SLICES ({limit}) for {path.name}"
        )
    return slices


def fix_docx_zip_casing(raw_bytes: bytes) -> bytes:
    """Normalize OA/WPS non-canonical OOXML archive entry names in memory via RAG-Office."""
    return fix_zip_filename_casing(raw_bytes)


def extract_mentioned_docs(text: str) -> list[str]:
    seen: dict[str, None] = {}
    for m in _GUILLEMET_RE.finditer(text):
        seen[f"《{m.group(1).strip()}》"] = None
    for m in _STD_CODE_RE.finditer(text):
        seen[re.sub(r"\s+", " ", m.group(0).strip())] = None
    return list(seen.keys())


def extract_negative_commitments(text: str) -> list[str]:
    return [m.group(0).strip() for m in _NEG_COMMIT_RE.finditer(text)]


def _is_plain_heading(text: str) -> bool:
    if len(text) > 48 or text.endswith(("。", "；", "！", "？", "：", ";", ":")):
        return False
    return bool(_HEADING_RE.match(text))


def _is_chapter_heading(text: str) -> bool:
    if len(text) > 48 or text.endswith(("。", "；", "！", "？", "：", ";", ":")):
        return False
    return bool(_CHAPTER_HEADING_RE.match(text))


def _collect_omath_latex(node: LET._Element, out: list[str]) -> None:
    tag = node.tag
    if not isinstance(tag, str):
        return
    if tag in (f"{W_TAG}del", f"{W_TAG}moveFrom", f"{MC_TAG}Fallback"):
        return
    if tag in (f"{M_TAG}oMathPara", f"{M_TAG}oMath"):
        target = node.find(f"{M_TAG}oMath") if tag == f"{M_TAG}oMathPara" else node
        if target is not None:
            conv = oMath2Latex(target)
            ltx = (conv.latex or "").strip()
            if ltx:
                out.append(ltx)
        return
    for child in node:
        _collect_omath_latex(child, out)


def _extract_sdt_meta(sdt_node: LET._Element) -> dict[str, str]:
    meta: dict[str, str] = {}
    sdt_pr = sdt_node.find(f"{W_TAG}sdtPr")
    if sdt_pr is not None:
        alias_el = sdt_pr.find(f"{W_TAG}alias")
        if alias_el is not None and alias_el.get(f"{W_TAG}val"):
            meta["alias"] = str(alias_el.get(f"{W_TAG}val"))
        tag_el = sdt_pr.find(f"{W_TAG}tag")
        if tag_el is not None and tag_el.get(f"{W_TAG}val"):
            meta["tag"] = str(tag_el.get(f"{W_TAG}val"))
    return meta


def _extract_body_para_omml_and_sdt(
    repaired_bytes: bytes,
) -> tuple[bool, list[tuple[list[str], dict[str, str] | None]]]:
    """
    Walk `<w:body>` in full XML DFS order (descending into `<w:sdt>`, `<w:tbl>/<w:tr>/<w:tc>`)
    so paragraph records align 1-to-1 with all `scope=='body'` `('p', 'h', 'li')` anchors in `docx_scalpel`.
    """
    with zipfile.ZipFile(io.BytesIO(repaired_bytes), "r") as zf:
        if "word/document.xml" not in zf.namelist():
            return False, []
        doc_xml = zf.read("word/document.xml")

    root = LET.fromstring(doc_xml, parser=_SAFE_XML_PARSER)
    body = root.find(f"{W_TAG}body")
    if body is None:
        return False, []

    has_sdt = False
    para_records: list[tuple[list[str], dict[str, str] | None]] = []

    def _walk(container: LET._Element, active_sdt: dict[str, str] | None) -> None:
        nonlocal has_sdt
        for child in container:
            tag = child.tag
            if not isinstance(tag, str):
                continue
            if tag in (f"{W_TAG}del", f"{W_TAG}moveFrom", f"{MC_TAG}Fallback"):
                continue
            if tag == f"{W_TAG}sdt":
                has_sdt = True
                meta = _extract_sdt_meta(child)
                merged_meta = {**(active_sdt or {}), **meta}
                sdt_content = child.find(f"{W_TAG}sdtContent")
                if sdt_content is not None:
                    _walk(sdt_content, merged_meta)
            elif tag in (f"{W_TAG}tbl", f"{W_TAG}tr", f"{W_TAG}tc"):
                _walk(child, active_sdt)
            elif tag == f"{W_TAG}p":
                formulas: list[str] = []
                _collect_omath_latex(child, formulas)
                para_records.append((formulas, active_sdt))

    _walk(body, None)
    return has_sdt, para_records


def _extract_scalpel_table_detail(
    session: docx_scalpel.DocxSession,
    tbl_anchor_id: str,
    nested_by_cell: dict[str, list[str]],
) -> tuple[str, list[list[str]], list[dict[str, Any]]]:
    """Extract cell-level anchor IDs, merged multi-row/col header paths, and nested table text from a table anchor."""
    tm_res = session.get_table_metadata(tbl_anchor_id)
    tm = tm_res.metadata if getattr(tm_res, "success", False) else None
    if tm is None or not getattr(tm, "rows", None):
        return "", [], []

    fetch_ids: list[str] = []
    seen_fetch: set[str] = set()
    for t_row in tm.rows:
        for t_cell in t_row.cells:
            vm_val = getattr(getattr(t_cell, "vertical_merge", None), "value", "none")
            rs_val = int(getattr(t_cell, "row_span", 1) or 0)
            if vm_val == "continue" or rs_val <= 0:
                continue
            for pa in getattr(t_cell, "paragraph_anchors", None) or ():
                if pa.id not in seen_fetch:
                    seen_fetch.add(pa.id)
                    fetch_ids.append(pa.id)
            if t_cell.anchor.id not in seen_fetch:
                seen_fetch.add(t_cell.anchor.id)
                fetch_ids.append(t_cell.anchor.id)
    anchor_infos = session.get_anchor_infos(fetch_ids) if fetch_ids else {}

    def _cell_direct_text_and_anchor(tc: Any) -> tuple[str, str]:
        p_anchors = getattr(tc, "paragraph_anchors", None) or ()
        primary_aid = p_anchors[0].id if p_anchors else tc.anchor.id
        parts: list[str] = []
        for pa in p_anchors:
            inf = anchor_infos.get(pa.id)
            if inf is not None:
                vt = (getattr(inf, "visible_text", None) or "").strip()
                if vt:
                    parts.append(vt)
        if not parts and not nested_by_cell.get(tc.anchor.id):
            inf = anchor_infos.get(tc.anchor.id)
            if inf is not None:
                vt = (getattr(inf, "visible_text", None) or "").strip()
                if vt:
                    parts.append(vt)
        return "\n".join(parts), primary_aid

    total_rows = len(tm.rows)
    header_end_row = 1
    if total_rows > 1 and tm.rows[0].cells:
        row0_max_end = max(
            (
                int(tc.row_index) + max(1, int(getattr(tc, "row_span", 1) or 1))
                for tc in tm.rows[0].cells
                if getattr(getattr(tc, "vertical_merge", None), "value", "none") != "continue"
                and int(getattr(tc, "row_span", 1) or 0) >= 1
            ),
            default=1,
        )
        if 1 < row0_max_end < total_rows:
            header_end_row = row0_max_end

    col_headers: dict[int, list[str]] = {}
    col0_group_by_row: dict[int, str] = {}
    for t_row in tm.rows:
        r_i = int(t_row.row_index)
        for t_cell in t_row.cells:
            vm_val = getattr(getattr(t_cell, "vertical_merge", None), "value", "none")
            rs = int(getattr(t_cell, "row_span", 1) or 0)
            cs = max(1, int(getattr(t_cell, "column_span", 1) or 1))
            c_i = int(t_cell.column_index)
            if vm_val == "continue" or rs <= 0:
                continue
            txt, _ = _cell_direct_text_and_anchor(t_cell)
            if r_i < header_end_row:
                if txt:
                    for cc in range(c_i, c_i + cs):
                        bucket = col_headers.setdefault(cc, [])
                        if not bucket or bucket[-1] != txt:
                            bucket.append(txt)
            elif c_i == 0 and rs > 1 and txt:
                for rr in range(r_i, r_i + rs):
                    col0_group_by_row[rr] = txt

    ordered_col_paths = [col_headers[k] for k in sorted(col_headers) if col_headers[k]]
    cell_locators: list[dict[str, Any]] = []
    rendered_rows: list[str] = []
    if ordered_col_paths:
        rendered_rows.append(" | ".join(" / ".join(p) for p in ordered_col_paths))

    for t_row in tm.rows:
        r_i = int(t_row.row_index)
        is_hdr = r_i < header_end_row
        row_segments: list[str] = []
        for t_cell in t_row.cells:
            vm_val = getattr(getattr(t_cell, "vertical_merge", None), "value", "none")
            rs = int(getattr(t_cell, "row_span", 1) or 0)
            cs = max(1, int(getattr(t_cell, "column_span", 1) or 1))
            c_i = int(t_cell.column_index)
            if vm_val == "continue" or rs <= 0:
                continue
            direct_txt, p_aid = _cell_direct_text_and_anchor(t_cell)
            nested_aids = nested_by_cell.get(t_cell.anchor.id, [])
            nested_txts: list[str] = []
            for n_aid in nested_aids:
                n_txt, _, n_cells = _extract_scalpel_table_detail(session, n_aid, nested_by_cell)
                if n_txt:
                    flat_n = " ; ".join(ln.strip() for ln in n_txt.splitlines() if ln.strip())
                    nested_txts.append(f"[嵌套表: {flat_n}]")
                for nc in n_cells:
                    cell_locators.append({**nc, "nested_in_table": n_aid})

            full_cell_txt = " ".join(x for x in (direct_txt, *nested_txts) if x).strip()
            ch_path: list[str] = []
            rh_path: list[str] = []
            if not is_hdr:
                for cc in range(c_i, c_i + cs):
                    for h_tok in col_headers.get(cc, []):
                        if h_tok not in ch_path:
                            ch_path.append(h_tok)
                if c_i > 0 and r_i in col0_group_by_row:
                    rh_path = [col0_group_by_row[r_i]]

            cell_locators.append(
                {
                    "row_idx": r_i,
                    "col_idx": c_i,
                    "row_span": rs,
                    "col_span": cs,
                    "is_header": is_hdr,
                    "anchor_id": p_aid,
                    "cell_anchor_id": t_cell.anchor.id,
                    "paragraph_anchor_ids": [pa.id for pa in (getattr(t_cell, "paragraph_anchors", None) or ())],
                    "col_header_path": ch_path,
                    "row_header_path": rh_path,
                    "text": direct_txt or full_cell_txt,
                }
            )
            if not is_hdr and full_cell_txt:
                prefix_parts = [*rh_path, *ch_path]
                if prefix_parts:
                    row_segments.append(f"{' / '.join(prefix_parts)}: {full_cell_txt}")
                else:
                    row_segments.append(full_cell_txt)
            elif is_hdr and not ordered_col_paths and full_cell_txt:
                row_segments.append(full_cell_txt)
        if row_segments:
            rendered_rows.append(" | ".join(row_segments))

    return "\n".join(rendered_rows), ordered_col_paths, cell_locators


def _slice_docx(path: pathlib.Path, raw_bytes: bytes) -> list[ParsedDraftSlice]:
    repaired_bytes = fix_docx_zip_casing(raw_bytes)
    has_sdt, para_omml_sdt = _extract_body_para_omml_and_sdt(repaired_bytes)

    # Invoke RAG-Office Word parser on repaired archive (handles OA/WPS lowercase zip entries cleanly)
    if repaired_bytes != raw_bytes:
        with tempfile.TemporaryDirectory(prefix="compliancerag_docx_norm_") as td:
            norm_path = pathlib.Path(td) / path.name
            norm_path.write_bytes(repaired_bytes)
            env = parse_docx_to_handoff(norm_path, render_preview_html=False)
    else:
        env = parse_docx_to_handoff(path, render_preview_html=False)

    top_table_aids = {str(t.locator.get("anchor_id") or "") for t in env.tables if t.locator.get("anchor_id")}

    with docx_scalpel.open_session(repaired_bytes) as session:
        proj = session.project()
        anchor_items = list(proj.anchor_index.items())
        anchor_order = {aid: idx for idx, (aid, _) in enumerate(anchor_items)}

        # Map nested tables (any body `tbl` not in `top_table_aids`) to their enclosing `tc` anchor
        nested_by_cell: dict[str, list[str]] = {}
        current_tc_aid: str | None = None
        for aid, blk in anchor_items:
            kind = getattr(blk, "kind", "")
            scope = getattr(blk, "scope", "")
            if scope != "body":
                continue
            if kind == "tc":
                current_tc_aid = aid
            elif kind in ("tbl", "t", "table") and aid not in top_table_aids and current_tc_aid:
                nested_by_cell.setdefault(current_tc_aid, []).append(aid)

        table_details: dict[str, tuple[str, list[list[str]], list[dict[str, Any]]]] = {}
        for t in env.tables:
            t_aid = str(t.locator.get("anchor_id") or "")
            if t_aid and t.locator.get("scope", "body") == "body":
                table_details[t_aid] = _extract_scalpel_table_detail(session, t_aid, nested_by_cell)

        # All `scope=='body'` `('p', 'h', 'li')` anchors in DFS order align 1-to-1 with `para_omml_sdt`
        body_para_aids_in_order = [
            aid
            for aid, blk in anchor_items
            if getattr(blk, "scope", "") == "body" and getattr(blk, "kind", "") in ("p", "h", "li")
        ]
        omml_sdt_by_aid: dict[str, tuple[list[str], dict[str, str] | None]] = {}
        if len(body_para_aids_in_order) == len(para_omml_sdt):
            for aid, rec in zip(body_para_aids_in_order, para_omml_sdt, strict=True):
                omml_sdt_by_aid[aid] = rec

    ordered_events: list[tuple[int, str, Any]] = []
    for c in env.clauses:
        if c.locator.get("scope", "body") != "body":
            continue
        aid = str(c.locator.get("anchor_id") or "")
        ordered_events.append((anchor_order.get(aid, 10**9), "clause", c))
    for t in env.tables:
        if t.locator.get("scope", "body") != "body":
            continue
        aid = str(t.locator.get("anchor_id") or "")
        ordered_events.append((anchor_order.get(aid, 10**9), "table", t))
    ordered_events.sort(key=lambda item: item[0])

    slices: list[ParsedDraftSlice] = []
    chapter = "总则/正文"
    p_idx = 0
    t_idx = 0
    seq = 0

    for _, kind, obj in ordered_events:
        if kind == "clause":
            aid = str(obj.locator.get("anchor_id") or "")
            txt = str(obj.body_text or "").strip()
            ro_ext = (obj.extensions or {}).get("rag_office") or {}
            ro_formulas: list[str] = list(ro_ext.get("omml_formulas") or [])
            sdt_meta: dict[str, str] | None = None

            if has_sdt and aid in omml_sdt_by_aid:
                true_formulas, sdt_meta = omml_sdt_by_aid[aid]
                if ro_formulas != true_formulas:
                    if ro_formulas:
                        wrong_suffix = " ".join(f"${f}$" for f in ro_formulas)
                        if txt.endswith(f"\n{wrong_suffix}"):
                            txt = txt[: -len(wrong_suffix) - 1].strip()
                        elif txt == wrong_suffix:
                            txt = ""
                    if true_formulas:
                        true_suffix = " ".join(f"${f}$" for f in true_formulas)
                        txt = f"{txt}\n{true_suffix}" if txt else true_suffix
                ro_formulas = true_formulas
            elif aid in omml_sdt_by_aid:
                _, sdt_meta = omml_sdt_by_aid[aid]

            if not txt:
                p_idx += 1
                continue

            loc_kind = str(obj.locator.get("kind") or "p")
            is_heading = (
                loc_kind == "h"
                or obj.node_kind == "section_header"
                or ro_ext.get("outline_level") is not None
                or _is_chapter_heading(txt)
            )
            if is_heading:
                chapter = txt.splitlines()[0].strip()

            seq += 1
            loc: dict[str, Any] = {
                "para_index": p_idx,
                "anchor_id": aid,
                "clause_path": obj.clause_path,
                "node_kind": obj.node_kind,
            }
            if ro_formulas:
                loc["omml_formulas"] = ro_formulas
            if sdt_meta is not None:
                loc["in_sdt"] = True
                if sdt_meta:
                    loc["sdt"] = sdt_meta
            if ro_ext.get("has_pending_revisions"):
                loc["has_pending_revisions"] = True
                loc["revisions"] = ro_ext.get("revisions", [])
            negs = extract_negative_commitments(txt)
            if negs:
                loc["negative_commitments"] = negs
            slices.append(
                ParsedDraftSlice(
                    seq_no=seq,
                    chapter_label=chapter,
                    locator_type="docx_para",
                    locator=loc,
                    slice_text=txt,
                    mentioned_docs=extract_mentioned_docs(txt),
                )
            )
            p_idx += 1

        elif kind == "table":
            t_aid = str(obj.locator.get("anchor_id") or "")
            rendered_txt, header_paths, cell_locs = table_details.get(t_aid, ("", [], []))
            if not rendered_txt:
                fallback_rows: list[str] = []
                by_row: dict[int, list[str]] = {}
                for cell in obj.cells:
                    label = (
                        f"{' / '.join([*cell.row_header_path, *cell.col_header_path])}: {cell.text}"
                        if (not cell.is_header and (cell.col_header_path or cell.row_header_path))
                        else cell.text
                    )
                    if label.strip():
                        by_row.setdefault(cell.row_idx, []).append(label.strip())
                for r_k in sorted(by_row):
                    fallback_rows.append(" | ".join(by_row[r_k]))
                rendered_txt = "\n".join(fallback_rows)

            if rendered_txt.strip():
                seq += 1
                t_loc: dict[str, Any] = {
                    "table_index": t_idx,
                    "anchor_id": t_aid,
                    "header_paths": header_paths,
                    "cells": cell_locs,
                }
                negs = extract_negative_commitments(rendered_txt)
                if negs:
                    t_loc["negative_commitments"] = negs
                slices.append(
                    ParsedDraftSlice(
                        seq_no=seq,
                        chapter_label=chapter,
                        locator_type="docx_table",
                        locator=t_loc,
                        slice_text=rendered_txt,
                        mentioned_docs=extract_mentioned_docs(rendered_txt),
                    )
                )
            t_idx += 1

    return slices


def _slice_spreadsheet(path: pathlib.Path) -> list[ParsedDraftSlice]:
    audit_report = audit_spreadsheet(path)
    env = parse_spreadsheet_to_handoff(path, render_preview_png=False)
    report_drifts = [d.model_dump() for d in audit_report.stale_drifts]

    slices: list[ParsedDraftSlice] = []
    for seq, clause in enumerate(env.clauses, start=1):
        txt = str(clause.body_text or "").strip()
        if not txt:
            continue
        sheet_name = str(clause.locator.get("sheet") or "Sheet1")
        ro_ext = (clause.extensions or {}).get("rag_office") or {}
        row_drifts = list(ro_ext.get("drifts") or [])
        row_formulas = list(ro_ext.get("formulas") or [])

        loc: dict[str, Any] = {
            **clause.locator,
            "clause_path": clause.clause_path,
            "verification_state": clause.verification_state,
        }
        if row_formulas:
            loc["formulas"] = row_formulas
        if row_drifts:
            loc["excel_formula_drifts"] = row_drifts
        if seq == 1 and report_drifts and "workbook_drift_count" not in loc:
            loc["workbook_drift_count"] = len(report_drifts)
        negs = extract_negative_commitments(txt)
        if negs:
            loc["negative_commitments"] = negs

        slices.append(
            ParsedDraftSlice(
                seq_no=seq,
                chapter_label=f"工作表: {sheet_name}",
                locator_type="xlsx_cell",
                locator=loc,
                slice_text=txt,
                mentioned_docs=extract_mentioned_docs(txt),
            )
        )
    return slices


def _page_has_xobject_image(page: Any) -> bool:
    resources = page.get("/Resources")
    if not isinstance(resources, dict):
        return False
    xobj = resources.get("/XObject")
    if xobj is None:
        return False
    try:
        resolved = xobj.get_object() if hasattr(xobj, "get_object") else xobj
        return bool(resolved)
    except Exception:  # noqa: BLE001
        return True


def _text_is_garbled(txt: str) -> bool:
    non_ws = re.sub(r"\s+", "", txt)
    if not non_ws:
        return False
    bad_hits = len(_PDF_GARBLE_RE.findall(txt))
    return (bad_hits / len(non_ws)) >= 0.05


def _format_ocr_table_text(tbl: dict[str, Any]) -> str:
    caption = str(tbl.get("caption") or "").strip()
    cells = list(tbl.get("cells") or [])
    by_row: dict[int, list[str]] = {}
    hdr_cols: list[str] = []
    for c in cells:
        r_i = int(c.get("row_idx", 0))
        txt = str(c.get("text") or "").strip()
        if not txt:
            continue
        is_hdr = bool(c.get("is_header", False))
        ch_path = [str(x).strip() for x in (c.get("col_header_path") or []) if str(x).strip()]
        rh_path = [str(x).strip() for x in (c.get("row_header_path") or []) if str(x).strip()]
        if is_hdr:
            if txt not in hdr_cols:
                hdr_cols.append(txt)
            by_row.setdefault(r_i, []).append(txt)
        else:
            prefix = [*rh_path, *ch_path]
            seg = f"{' / '.join(prefix)}: {txt}" if prefix else txt
            by_row.setdefault(r_i, []).append(seg)
    lines: list[str] = []
    if caption:
        lines.append(caption)
    for r_k in sorted(by_row):
        lines.append(" | ".join(by_row[r_k]))
    return "\n".join(lines).strip()


def _slice_pdf_via_rag_ocr(path: pathlib.Path, sha256: str) -> list[ParsedDraftSlice]:
    env_ocr_py = os.environ.get("COMPLIANCE_RAG_OCR_PYTHON", "").strip()
    ocr_python = pathlib.Path(env_ocr_py) if env_ocr_py else _DEFAULT_RAG_OCR_PYTHON
    if not ocr_python.is_file():
        raise RuntimeError(
            f"Scanned/garbled PDF requires RAG-OCR runtime, but executable was not found: {ocr_python}"
        )
    profile = os.environ.get("COMPLIANCE_RAG_OCR_PROFILE", "8gb_dgpu").strip() or "8gb_dgpu"
    timeout_sec = int(os.environ.get("COMPLIANCE_RAG_OCR_TIMEOUT_SEC", "300"))
    creationflags = 0x08000000 if os.name == "nt" else 0

    with tempfile.TemporaryDirectory(prefix="compliancerag_audit_ocr_") as tmp_dir:
        out_dir = pathlib.Path(tmp_dir) / "ocr_out"
        cmd = [
            str(ocr_python),
            "-m",
            "rag_ocr.cli",
            "run",
            "--pdf",
            str(path),
            "--output-dir",
            str(out_dir),
            "--doc-id",
            f"edoc_{sha256[:12]}",
            "--profile",
            profile,
            "--no-canonical-ir",
        ]
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_sec,
            check=False,
            shell=False,
            creationflags=creationflags,
        )
        result_file = out_dir / "result.json"
        if proc.returncode != 0 or not result_file.is_file():
            detail = (proc.stderr or proc.stdout or "").strip()[-800:]
            raise RuntimeError(f"RAG-OCR subprocess failed (rc={proc.returncode}) on {path.name}: {detail}")
        payload = json.loads(result_file.read_text(encoding="utf-8"))

    events: list[tuple[tuple[int, float, float, int], str, dict[str, Any]]] = []
    for idx, cl in enumerate(payload.get("clauses") or []):
        pb = cl.get("primary_bbox") or {}
        pno = int(pb.get("page_no", 1))
        bbox = list(pb.get("bbox_norm") or [0.0, 0.0, 1.0, 1.0])
        events.append(((pno, float(bbox[1]), float(bbox[0]), idx), "clause", cl))

    for idx, tb in enumerate(payload.get("tables") or []):
        pspans = list(tb.get("page_spans") or [])
        spages = list(tb.get("spanned_pages") or [1])
        pno = int(pspans[0]["page_no"]) if pspans else int(spages[0])
        bbox = list(pspans[0].get("bbox_norm") or [0.0, 0.5, 1.0, 0.9]) if pspans else [0.0, 0.5, 1.0, 0.9]
        events.append(((pno, float(bbox[1]), float(bbox[0]), 100_000 + idx), "table", tb))

    events.sort(key=lambda item: item[0])

    slices: list[ParsedDraftSlice] = []
    chapter = "总则/正文"
    seq = 0
    for (pno, _, _, _), kind, obj in events:
        if kind == "clause":
            txt = str(obj.get("plain_text") or "").strip()
            if not txt:
                continue
            ntype = str(obj.get("node_type") or "")
            if ntype == "SECTION_HEADER" or _is_plain_heading(txt):
                chapter = txt.splitlines()[0].strip()
            pb = obj.get("primary_bbox") or {}
            seq += 1
            loc: dict[str, Any] = {
                "page": pno,
                "bbox": list(pb.get("bbox_norm") or [0.0, 0.0, 1.0, 1.0]),
                "clause_number": str(obj.get("clause_number") or ""),
                "node_type": ntype,
                "confidence_status": str(obj.get("confidence_status") or "VERIFIED_CLEAN"),
                "ocr_engine": "rag_ocr",
            }
            negs = extract_negative_commitments(txt)
            if negs:
                loc["negative_commitments"] = negs
            slices.append(
                ParsedDraftSlice(
                    seq_no=seq,
                    chapter_label=chapter if chapter != "总则/正文" else f"Page {pno}",
                    locator_type="pdf_bbox",
                    locator=loc,
                    slice_text=txt,
                    mentioned_docs=extract_mentioned_docs(txt),
                )
            )
        else:
            txt = _format_ocr_table_text(obj)
            if not txt:
                continue
            pspans = list(obj.get("page_spans") or [])
            bbox = list(pspans[0].get("bbox_norm") or [0.0, 0.0, 1.0, 1.0]) if pspans else [0.0, 0.0, 1.0, 1.0]
            seq += 1
            t_loc: dict[str, Any] = {
                "page": pno,
                "bbox": bbox,
                "table_id": str(obj.get("table_id") or ""),
                "spanned_pages": list(obj.get("spanned_pages") or [pno]),
                "ocr_engine": "rag_ocr",
            }
            negs = extract_negative_commitments(txt)
            if negs:
                t_loc["negative_commitments"] = negs
            slices.append(
                ParsedDraftSlice(
                    seq_no=seq,
                    chapter_label=chapter if chapter != "总则/正文" else f"Page {pno}",
                    locator_type="pdf_table",
                    locator=t_loc,
                    slice_text=txt,
                    mentioned_docs=extract_mentioned_docs(txt),
                )
            )
    return slices


def _slice_pdf(path: pathlib.Path, raw_bytes: bytes, sha256: str) -> list[ParsedDraftSlice]:
    if not raw_bytes.lstrip().startswith(b"%PDF-"):
        raise ValueError(f"Invalid PDF file header: {path.name}")
    try:
        reader = PdfReader(io.BytesIO(raw_bytes))
    except PdfStreamError as exc:
        raise ValueError(f"Corrupted PDF draft {path.name}: {exc}") from exc

    if len(reader.pages) == 0:
        raise ValueError(f"Zero-page PDF draft: {path.name}")

    native_slices: list[ParsedDraftSlice] = []
    needs_ocr = False
    for idx, page in enumerate(reader.pages, start=1):
        txt = (page.extract_text() or "").strip()
        if not txt:
            if _page_has_xobject_image(page):
                needs_ocr = True
            continue
        if _text_is_garbled(txt) or (len(re.sub(r"\s+", "", txt)) < 8 and _page_has_xobject_image(page)):
            needs_ocr = True
        first_line = txt.splitlines()[0].strip()
        chap = first_line if _is_plain_heading(first_line) else f"Page {idx}"
        loc: dict[str, Any] = {"page": idx}
        negs = extract_negative_commitments(txt)
        if negs:
            loc["negative_commitments"] = negs
        native_slices.append(
            ParsedDraftSlice(
                seq_no=len(native_slices) + 1,
                chapter_label=chap,
                locator_type="pdf_page",
                locator=loc,
                slice_text=txt,
                mentioned_docs=extract_mentioned_docs(txt),
            )
        )

    if not native_slices or needs_ocr:
        require_real = os.environ.get("COMPLIANCE_RAG_REQUIRE_REAL_ENGINES") == "1"
        try:
            ocr_slices = _slice_pdf_via_rag_ocr(path, sha256)
            if ocr_slices:
                return ocr_slices
        except RuntimeError:
            if require_real or not native_slices:
                raise
    return native_slices


def _decode_strict_text(raw: bytes, path: pathlib.Path) -> str:
    if b"\x00" in raw:
        raise ValueError(f"Binary NUL bytes detected in text draft: {path.name}")
    for magic in _BINARY_MAGIC_PREFIXES:
        if raw.startswith(magic):
            raise ValueError(f"Binary archive/image magic header detected in text draft: {path.name}")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            return raw.decode("gb18030")
        except UnicodeDecodeError as exc:
            raise ValueError(f"Undecodable binary content in {path.name}") from exc


def parse_draft_file(file_path: str | pathlib.Path) -> tuple[str, list[ParsedDraftSlice]]:
    """Return `(file_sha256, slices)` for `.docx`, `.xlsx/.xls/.xlsb/.ods`, `.pdf`, or plain-text draft."""
    path = pathlib.Path(file_path)
    if not path.is_file():
        raise FileNotFoundError(f"Draft file not found: {path}")

    suffix = path.suffix.lower()
    if suffix not in _SUPPORTED_DRAFT_EXTS:
        raise ValueError(
            f"Unsupported or binary draft file extension {suffix or '<none>'!r} for {path.name}; "
            f"supported={sorted(_SUPPORTED_DRAFT_EXTS)}"
        )

    max_bytes = _max_audit_file_bytes()
    file_size = path.stat().st_size
    if file_size > max_bytes:
        max_mb = max_bytes / (1024 * 1024)
        raise ValueError(f"Draft file {path.name} ({file_size} bytes) exceeds COMPLIANCE_RAG_MAX_AUDIT_FILE_MB ({max_mb:.1f} MB)")

    raw = path.read_bytes()
    sha256 = hashlib.sha256(raw).hexdigest()

    if suffix == ".docx":
        return sha256, _enforce_slice_cap(_slice_docx(path, raw), path)
    if suffix in _SPREADSHEET_EXTS:
        return sha256, _enforce_slice_cap(_slice_spreadsheet(path), path)
    if suffix == ".pdf":
        return sha256, _enforce_slice_cap(_slice_pdf(path, raw, sha256), path)

    text = _decode_strict_text(raw, path)
    chapter = "总则/正文"
    out: list[ParsedDraftSlice] = []
    seq = 0
    for line_no, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("#") or _is_plain_heading(line):
            chapter = line.lstrip("# ").strip() or chapter
        seq += 1
        loc: dict[str, Any] = {"line_no": line_no}
        negs = extract_negative_commitments(line)
        if negs:
            loc["negative_commitments"] = negs
        out.append(ParsedDraftSlice(seq, chapter, "text_line", loc, line, extract_mentioned_docs(line)))
    return sha256, _enforce_slice_cap(out, path)
