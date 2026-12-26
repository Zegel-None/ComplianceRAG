# SPDX-License-Identifier: MIT
"""Production 9-Dimension Mechanical OCR Self-Check Shield (`D1`-`D9` + `M1`-`M5`).

Compares original source PDFs/images directly against OCR `result.json` + genuine editable Word
(`.docx`) -> headless LibreOffice `reconstructed_ocr.pdf` outputs with ZERO human/AI visual peeking:
- `D1`: Page orientation, header/page-number polarity, horizontal aspect ratio, & caption reading order
- `D2`: Clean vector-layer ground-truth character, numeric/comparator, & table-footnote recall
- `D3` (`M1`): Neutral-dark pixel residual missed-ink islands (`MISSED_INK`) & high-risk symbol pixelmatch (`GLYPH_MISMATCH`)
- `D4` (`M2`): Independent CPU RapidOCR numeric/comparator skeleton cross-voting (`NUMERIC_DISAGREEMENT`)
- `D5` (`M3`): 2D `rowspan`/`colspan` matrix closure (0 holes/overlaps), `daff` HTML-vs-cells parity, & OpenCV grid check
- `D6` (`M4`): Physical unit exponent closure, PUA/C0/Latin-1/rare-CJK mojibake residual, HTML tag leak, & VLM repetition
- `D7` (`M5`): Partitioned clause sequence continuity (`CLAUSE_SEQUENCE_GAP`), internal table/figure ref integrity, & metadata match
- `D8`: Anti-cheat editable OpenXML `.docx` verification, 1:1 page parity, out-of-bounds (OOB), & text-box collision check
- `D9`: Downstream contract completeness (table footnotes, in-cell diagram `(row, col)` links, `1x1` example demotion,
        searchable `FORMULA` clauses, hierarchical `parent_clause_id` tree, & `context_anchor` fingerprints)
"""

from __future__ import annotations

import json
import pathlib
import re
import unicodedata
import zipfile
from collections import Counter
from typing import Any
from xml.etree import ElementTree as ET

import cv2
import numpy as np
import pypdfium2 as pdfium
from omega_ir import blackbox_result_to_handoff
from PIL import Image

from contracts.py.enums import AuthorityTier, GenreAdapterId
from packages.track_a_core_kb.adapters import (
    NormalizedAdapterSource,
    build_default_adapter_registry,
)
from packages.track_a_core_kb.bridges.ocr_postprocess import (
    _BARE_LT_RE,
    STD_CODE_RE,
    compute_native_garble_metrics,
)
from packages.track_a_core_kb.extractors import envelope_to_extracted_doc
from packages.track_a_core_kb.hashing import normalize_std_code_safe
from packages.track_a_core_kb.ocr_probe import evaluate_ocr_quality
from packages.track_a_core_kb.ocr_qa_gate import (
    run_sieve_m3_table_grid_drift,
    run_sieve_m4_unit_and_mojibake,
)
from packages.track_a_core_kb.ocr_qa_visual import (
    render_pdf_page_rgb,
    run_sieve_m1_ink_and_glyphs,
    run_sieve_m2_numeric_cross_vote,
)

_CJK_ALNUM_RE = re.compile(r"[\u4e00-\u9fffA-Za-z0-9]")
_NUM_COMP_RE = re.compile(r"(?:<=|>=|≤|≥|±|<|>)?\s*\d+(?:\.\d+)?(?:\s*%)?")
_HTML_LEAK_RE = re.compile(r"<(?:img|td|tr|th|table)\b", re.IGNORECASE)
_VLM_REPEAT_RE = re.compile(r"(.{2,32}?)\1{8,}")
_FIG_NUM_RE = re.compile(r"^图\s*(\d+)\b")
_TBL_NUM_RE = re.compile(r"^表\s*(\d+)\b")
_FOOTNOTE_HINT_RE = re.compile(
    r"^(?:(?:注\s*\d*|表注|说明|(?:Note|NOTE|note)\s*\d*)\s*[:：]|[*＊①-⑨]\s*\S|[a-f]\s+(?!\))\S)"
)
_IMAGE_EXTS = frozenset({".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp"})


def _normalize_numeric_compare_stream(s: str) -> str:
    """Normalize fullwidth ASCII, inline LaTeX comparators/percent, & ISO 80000-1 decimal/triad thin-space grouping."""
    s2 = unicodedata.normalize("NFKC", s)
    s2 = re.sub(r"\\(?:geqslant|geq|ge)(?![A-Za-z])", "≥", s2)
    s2 = re.sub(r"\\(?:leqslant|leq|le)(?![A-Za-z])", "≤", s2)
    s2 = re.sub(r"\\pm(?![A-Za-z])", "±", s2)
    s2 = s2.replace(r"\%", "%").replace("$", " ")
    s2 = re.sub(r"(\.\d{3})[ \u00a0\u2009\u202f](\d+)(?!\d*\.)", r"\1\2", s2)
    return re.sub(
        r"\b\d{1,3}(?:[\u00a0\u2009\u202f]\d{3}| 000)+\b",
        lambda m_obj: re.sub(r"[ \u00a0\u2009\u202f]+", "", m_obj.group(0)),
        s2,
    )


def rotate_rgb_by_angle(rgb: np.ndarray, angle: int) -> np.ndarray:
    a = int(angle) % 360
    if a == 90:
        return cv2.rotate(rgb, cv2.ROTATE_90_COUNTERCLOCKWISE)
    if a == 180:
        return cv2.rotate(rgb, cv2.ROTATE_180)
    if a == 270:
        return cv2.rotate(rgb, cv2.ROTATE_90_CLOCKWISE)
    return rgb


def load_source_page_rgb(source_path: pathlib.Path, page_no: int, *, scale: float = 1.5) -> np.ndarray | None:
    if source_path.suffix.lower() in _IMAGE_EXTS:
        if page_no != 1 or not source_path.is_file():
            return None
        with Image.open(source_path) as im:
            return np.asarray(im.convert("RGB"), dtype=np.uint8)
    return render_pdf_page_rgb(source_path, page_no, scale=scale)


_BACKCOVER_COPYRIGHT_KWS = ("版权专有", "侵权必究", "出版社出版", "书号：", "书号:", "印刷厂印刷")


def audit_d1_orientation(res: dict[str, Any], n_pages: int) -> list[dict[str, Any]]:
    """D1: Detect upside-down headers/page-numbers, sideways text boxes, & inverted caption sequences."""
    issues: list[dict[str, Any]] = []
    for pno in range(1, n_pages + 1):
        hfs = [h for h in (res.get("header_footer_blocks") or []) if int(h.get("page_no") or 0) == pno]
        cls = [
            c
            for c in (res.get("clauses") or [])
            if any(int(s.get("page_no") or 0) == pno for s in (c.get("page_spans") or []))
        ]
        page_horiz_txt = "\n".join(
            [str(h.get("text") or "") for h in hfs if str(h.get("label") or "") != "aside_text"]
            + [str(c.get("plain_text") or "") for c in cls]
        )
        bc_top_ys: list[float] = []
        bc_bot_ys: list[float] = []
        for h in hfs:
            if str(h.get("label") or "") == "aside_text":
                continue
            ht = str(h.get("text") or "")
            hbx = h.get("bbox_norm") or []
            if len(hbx) >= 4:
                ym = (float(hbx[1]) + float(hbx[3])) * 0.5
                if "中华人民共和国" in ht or "国家标准" in ht:
                    bc_top_ys.append(ym)
                if any(k in ht for k in ("版权专有", "侵权必究", "举报电话")):
                    bc_bot_ys.append(ym)
        for c in cls:
            ct = str(c.get("plain_text") or "")
            csp = next((s for s in (c.get("page_spans") or []) if int(s.get("page_no") or 0) == pno), None)
            if csp and len(csp.get("bbox_norm") or []) >= 4:
                cbx = csp["bbox_norm"]
                ym = (float(cbx[1]) + float(cbx[3])) * 0.5
                if "中华人民共和国" in ct or "国家标准" in ct:
                    bc_top_ys.append(ym)
                if any(k in ct for k in ("版权专有", "侵权必究", "举报电话")):
                    bc_bot_ys.append(ym)
        if bc_bot_ys and (min(bc_bot_ys) < 0.38 or (bc_top_ys and min(bc_bot_ys) < min(bc_top_ys) - 0.02)):
            issues.append({"page": pno, "type": "upside_down_backcover", "bot_y": round(min(bc_bot_ys), 3)})
        is_upright_backcover = any(kw in page_horiz_txt for kw in _BACKCOVER_COPYRIGHT_KWS) and not bc_bot_ys or (
            bool(bc_bot_ys) and min(bc_bot_ys) >= 0.38
        )

        for h in hfs:
            bx = h.get("bbox_norm") or []
            if len(bx) < 4:
                continue
            lbl = str(h.get("label") or "")
            if lbl == "aside_text":
                continue
            htxt = str(h.get("text") or "").strip()
            is_std = len(htxt) <= 40 and bool(STD_CODE_RE.fullmatch(htxt))
            if (lbl == "header" or (is_std and not (is_upright_backcover and lbl == "footer"))) and float(bx[1]) > 0.75:
                issues.append({"page": pno, "type": "upside_down_header", "text": htxt, "bbox": bx})
            elif lbl in ("number", "page_number") and htxt.isdigit() and float(bx[3]) < 0.24:
                issues.append({"page": pno, "type": "upside_down_pagenum", "text": htxt, "bbox": bx})

        vert_cnt = 0
        horiz_cnt = 0
        fig_seq_ys: list[tuple[int, float]] = []
        tbl_seq_ys: list[tuple[int, float]] = []
        for c in cls:
            txt = str(c.get("plain_text") or "").strip()
            sp = next((s for s in (c.get("page_spans") or []) if int(s.get("page_no") or 0) == pno), None)
            if sp is None:
                continue
            bx = sp.get("bbox_norm") or []
            if len(bx) < 4:
                continue
            if float(bx[1]) > 0.75 and len(txt) <= 40 and STD_CODE_RE.fullmatch(txt):
                issues.append({"page": pno, "type": "upside_down_std_banner", "text": txt, "bbox": bx})
            dx = float(bx[2]) - float(bx[0])
            dy = float(bx[3]) - float(bx[1])
            if len(txt) >= 5 and str(c.get("node_type") or "") != "FORMULA":
                if dy > dx * 1.45:
                    vert_cnt += 1
                elif dx > dy * 1.45:
                    horiz_cnt += 1
            m_fig = _FIG_NUM_RE.match(txt)
            if m_fig:
                fig_seq_ys.append((int(m_fig.group(1)), float(bx[1])))
            m_tbl = _TBL_NUM_RE.match(txt)
            if m_tbl:
                tbl_seq_ys.append((int(m_tbl.group(1)), float(bx[1])))

        if vert_cnt >= 2 and vert_cnt >= horiz_cnt:
            issues.append({"page": pno, "type": "sideways_aspect_inversion", "vert": vert_cnt, "horiz": horiz_cnt})
        for seq_name, seq in (("figure", fig_seq_ys), ("table", tbl_seq_ys)):
            for i in range(1, len(seq)):
                n_prev, y_prev = seq[i - 1]
                n_cur, y_cur = seq[i]
                if n_cur == n_prev + 1 and y_cur < y_prev - 0.12:
                    issues.append(
                        {
                            "page": pno,
                            "type": f"{seq_name}_reading_order_inversion",
                            "prev": (n_prev, round(y_prev, 3)),
                            "cur": (n_cur, round(y_cur, 3)),
                        }
                    )
    return issues


def audit_d2_ground_truth_recall(source_path: pathlib.Path, res: dict[str, Any]) -> dict[str, Any]:
    """D2: Compare clean vector PDF text stream against OCR output for char, numeric, & footnote recall."""
    if source_path.suffix.lower() in _IMAGE_EXTS or not source_path.is_file():
        return {
            "vector_pages_checked": 0,
            "avg_char_recall": None,
            "min_char_recall": None,
            "avg_num_recall": None,
            "low_recall_pages": [],
        }

    doc = pdfium.PdfDocument(str(source_path))
    low_recall_pages: list[dict[str, Any]] = []
    recalls: list[float] = []
    num_recalls: list[float] = []
    pages_meta = res.get("pages_meta") or []
    try:
        for pno in range(1, len(doc) + 1):
            pm = pages_meta[pno - 1] if pno - 1 < len(pages_meta) else {}
            pg_obj = doc[pno - 1]
            w_pt, h_pt = pg_obj.get_size()
            page_fig_bxs = [
                fg.get("bbox_norm")
                for fg in (res.get("figures") or [])
                if int(fg.get("page_no") or 0) == pno
                and fg.get("host_table_id") is None
                and len(fg.get("bbox_norm") or []) >= 4
                and (float(fg["bbox_norm"][2]) - float(fg["bbox_norm"][0]))
                * (float(fg["bbox_norm"][3]) - float(fg["bbox_norm"][1]))
                < 0.70
            ]
            tp = pg_obj.get_textpage()
            try:
                gt_probe_raw = tp.get_text_range() or ""
                n_ch = tp.count_chars()
                if n_ch > 0 and w_pt > 1.0 and h_pt > 1.0:
                    ch_buf: list[str] = []
                    prev_r: float | None = None
                    prev_b: float | None = None
                    for ci in range(n_ch):
                        ch = tp.get_text_range(ci, 1)
                        if not ch:
                            continue
                        if ch in ("\r", "\n"):
                            ch_buf.append(ch)
                            prev_r = None
                            continue
                        l_pt, b_pt, r_pt, t_pt = tp.get_charbox(ci)
                        if page_fig_bxs and r_pt > l_pt and t_pt > b_pt:
                            cx_n = ((l_pt + r_pt) * 0.5) / w_pt
                            cy_n = 1.0 - (((b_pt + t_pt) * 0.5) / h_pt)
                            if any(
                                float(fb[0]) - 0.008 <= cx_n <= float(fb[2]) + 0.008
                                and float(fb[1]) - 0.008 <= cy_n <= float(fb[3]) + 0.008
                                for fb in page_fig_bxs
                            ):
                                prev_r = None
                                continue
                        if (
                            prev_r is not None
                            and prev_b is not None
                            and abs(b_pt - prev_b) < 4.0
                            and (l_pt - prev_r) > 6.5
                            and (not ch_buf or not ch_buf[-1].isspace())
                            and not ch.isspace()
                        ):
                            ch_buf.append(" ")
                        ch_buf.append(ch)
                        if not ch.isspace() and r_pt > l_pt:
                            prev_r = r_pt
                            prev_b = b_pt
                    gt_raw = "".join(ch_buf)
                else:
                    gt_raw = gt_probe_raw
            finally:
                tp.close()
            g_probe, _ = compute_native_garble_metrics(gt_probe_raw)
            if max(float(pm.get("garble_ratio_before") or 0.0), g_probe) > 0.01:
                continue
            gt_clean = re.sub(
                r"www\.[A-Za-z0-9.\-]+(?:\s+\d{4}[-/.]\d{1,2}(?:[-/.]\d{1,2})?)?|Evaluation Only\. Created with Aspose\.PDF[^\r\n]*",
                "",
                gt_raw,
                flags=re.IGNORECASE,
            )
            gt_nfkc = unicodedata.normalize("NFKC", gt_clean)
            gt_chars = _CJK_ALNUM_RE.findall(gt_nfkc)
            if len(gt_chars) < 30:
                continue

            ocr_parts: list[str] = []
            for c in res.get("clauses") or []:
                if any(int(s.get("page_no") or 0) == pno for s in (c.get("page_spans") or [])):
                    ocr_parts.append(str(c.get("plain_text") or ""))
            for t in res.get("tables") or []:
                if pno in (t.get("spanned_pages") or []):
                    sp_html = ""
                    for sp in t.get("page_spans") or []:
                        if int(sp.get("page_no") or 0) == pno and sp.get("page_html"):
                            sp_html = str(sp["page_html"])
                            break
                    raw_h = sp_html or str(t.get("html") or "")
                    safe_h = _BARE_LT_RE.sub("&lt;", raw_h)
                    safe_h = re.sub(r"</?(?:sub|sup|b|strong|i|em|u|span)\b[^>]*>", "", safe_h, flags=re.IGNORECASE)
                    ocr_parts.append(re.sub(r"<[^>]+>", "\n", safe_h).replace("&lt;", "<").replace("&gt;", ">"))
                    for fn in t.get("footnotes") or []:
                        if not isinstance(fn, dict) or int(fn.get("page_no") or pno) == pno:
                            ocr_parts.append(str(fn.get("text") if isinstance(fn, dict) else fn))
            for f in res.get("formulas") or []:
                if int(f.get("page_no") or 0) == pno:
                    ocr_parts.append(str(f.get("latex") or ""))
            for fg in res.get("figures") or []:
                if int(fg.get("page_no") or 0) == pno and fg.get("caption_or_inner_labels"):
                    ocr_parts.append(str(fg.get("caption_or_inner_labels") or ""))
            for h in res.get("header_footer_blocks") or []:
                if int(h.get("page_no") or 0) == pno:
                    ocr_parts.append(str(h.get("text") or ""))
            ocr_str = "\n".join(ocr_parts)

            c_gt = Counter(gt_chars)
            c_ocr = Counter(_CJK_ALNUM_RE.findall(unicodedata.normalize("NFKC", ocr_str)))
            matched = sum(min(cnt, c_ocr[ch]) for ch, cnt in c_gt.items())
            recall = round(matched / max(1, len(gt_chars)), 4)
            recalls.append(recall)

            gt_num_norm = _normalize_numeric_compare_stream(gt_clean)
            # Align LaTeX superscripts (`10^{20}`) with pypdfium2's flat text stream (`1020`) for D2 parity
            ocr_for_d2 = re.sub(r"(\d)\s*\^\s*\{\s*([+-]?\d+)\s*\}", r"\1\2", ocr_str)
            ocr_for_d2 = re.sub(r"(\d)\s*\^\s*([+-]?\d+)", r"\1\2", ocr_for_d2)
            ocr_num_norm = _normalize_numeric_compare_stream(ocr_for_d2)
            gt_nums = [re.sub(r"\s+", "", m) for m in _NUM_COMP_RE.findall(gt_num_norm) if re.search(r"\d", m)]
            ocr_nums = Counter(re.sub(r"\s+", "", m) for m in _NUM_COMP_RE.findall(ocr_num_norm) if re.search(r"\d", m))
            if gt_nums:
                c_gtn = Counter(gt_nums)
                m_num = sum(min(cnt, ocr_nums[k]) for k, cnt in c_gtn.items())
                n_rec = round(m_num / max(1, len(gt_nums)), 4)
                num_recalls.append(n_rec)
            else:
                n_rec = 1.0

            if recall < 0.93 or n_rec < 0.88:
                ocr_compact = re.sub(r"\s+", "", ocr_str)
                missing_lines: list[str] = []
                drop_class = "layout_box_miss"
                for ln in gt_clean.splitlines():
                    ln_s = ln.strip()
                    ln_c = re.sub(r"\s+", "", ln_s)
                    if len(ln_c) >= 4 and ln_c[:8] not in ocr_compact and ln_c[-6:] not in ocr_compact:
                        missing_lines.append(ln_s[:80])
                        if _FOOTNOTE_HINT_RE.match(ln_s):
                            drop_class = "dropped_table_footnote"
                low_recall_pages.append(
                    {
                        "page": pno,
                        "char_recall": recall,
                        "num_recall": n_rec,
                        "gt_chars": len(gt_chars),
                        "drop_class": drop_class,
                        "missing_lines_sample": missing_lines[:6],
                    }
                )
    finally:
        doc.close()

    return {
        "vector_pages_checked": len(recalls),
        "avg_char_recall": round(sum(recalls) / len(recalls), 4) if recalls else None,
        "min_char_recall": min(recalls) if recalls else None,
        "avg_num_recall": round(sum(num_recalls) / len(num_recalls), 4) if num_recalls else None,
        "low_recall_pages": low_recall_pages,
    }


def audit_d8_docx_and_recon_pdf_geometry(
    source_path: pathlib.Path,
    recon_docx: pathlib.Path | None,
    recon_pdf: pathlib.Path | None,
    expected_pages: int,
) -> dict[str, Any]:
    """D8: Verify anti-cheat editable `.docx` XML, 1:1 page parity, OOB rects, & severe frame overlaps."""
    docx_ok = True
    docx_stats: dict[str, int] = {}
    if recon_docx is not None and recon_docx.is_file():
        w_ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
        m_ns = "http://schemas.openxmlformats.org/officeDocument/2006/math"
        with zipfile.ZipFile(recon_docx, "r") as zf:
            root = ET.fromstring(zf.read("word/document.xml"))
            media = [n for n in zf.namelist() if n.startswith("word/media/")]
        txt = "".join(t.text or "" for t in root.findall(f".//{{{w_ns}}}t"))
        docx_stats = {
            "paragraphs": len(root.findall(f".//{{{w_ns}}}p")),
            "tables": len(root.findall(f".//{{{w_ns}}}tbl")),
            "omath": len(root.findall(f".//{{{m_ns}}}oMath")),
            "vert_align": len(root.findall(f".//{{{w_ns}}}vertAlign")),
            "frames": len(root.findall(f".//{{{w_ns}}}framePr")),
            "media_count": len(media),
            "text_chars": len(txt),
        }
        docx_ok = docx_stats["paragraphs"] > 0 and (
            docx_stats["text_chars"] > 0 or docx_stats["tables"] > 0 or docx_stats["media_count"] > 0
        )

    n_src = 1 if source_path.suffix.lower() in _IMAGE_EXTS else expected_pages
    if source_path.suffix.lower() not in _IMAGE_EXTS and source_path.is_file():
        sdoc = pdfium.PdfDocument(str(source_path))
        try:
            n_src = len(sdoc)
        finally:
            sdoc.close()

    if recon_pdf is None or not recon_pdf.is_file():
        return {
            "anti_cheat_docx_ok": docx_ok,
            "docx_stats": docx_stats,
            "page_parity_ok": False,
            "src_pages": n_src,
            "recon_pages": 0,
            "oob_pages": [],
            "severe_overlap_pages": [],
        }

    rec_doc = pdfium.PdfDocument(str(recon_pdf))
    try:
        n_rec = len(rec_doc)
        oob_pages: list[int] = []
        severe_overlaps: list[dict[str, Any]] = []
        for idx in range(n_rec):
            pg = rec_doc[idx]
            try:
                w_pt, h_pt = pg.get_size()
                tp = pg.get_textpage()
                try:
                    n_rects = tp.count_rects()
                    rects: list[tuple[float, float, float, float]] = []
                    oob = False
                    for ri in range(n_rects):
                        left, bottom, right, top = tp.get_rect(ri)
                        if left < -10.0 or bottom < -10.0 or right > w_pt + 10.0 or top > h_pt + 10.0:
                            oob = True
                        if (right - left) > 4.0 and (top - bottom) > 4.0:
                            rects.append((left, bottom, right, top))
                    if oob:
                        oob_pages.append(idx + 1)
                    ov_cnt = 0
                    for i in range(len(rects)):
                        l1, b1, r1, t1 = rects[i]
                        a1 = (r1 - l1) * (t1 - b1)
                        for j in range(i + 1, min(len(rects), i + 25)):
                            l2, b2, r2, t2 = rects[j]
                            ix = min(r1, r2) - max(l1, l2)
                            iy = min(t1, t2) - max(b1, b2)
                            if ix > 2.5 and iy > 2.5:
                                a2 = (r2 - l2) * (t2 - b2)
                                if (ix * iy) / max(1.0, min(a1, a2)) > 0.50:
                                    ov_cnt += 1
                    if ov_cnt >= 8:
                        severe_overlaps.append({"page": idx + 1, "overlap_pairs": ov_cnt, "total_rects": len(rects)})
                finally:
                    tp.close()
            finally:
                pg.close()
        return {
            "anti_cheat_docx_ok": docx_ok,
            "docx_stats": docx_stats,
            "page_parity_ok": n_src == n_rec,
            "src_pages": n_src,
            "recon_pages": n_rec,
            "oob_pages": oob_pages,
            "severe_overlap_pages": severe_overlaps,
        }
    finally:
        rec_doc.close()


def audit_d9_contract_completeness(res: dict[str, Any]) -> dict[str, Any]:
    """D9: Verify table footnote capture, `(row, col)` figure links, 1x1 example demotion, formulas, tree, & anchors."""
    clauses = res.get("clauses") or []
    tables = res.get("tables") or []
    figures = res.get("figures") or []
    formulas = res.get("formulas") or []

    fig_by_id = {str(f.get("figure_id") or ""): f for f in figures}
    single_cell_examples = 0
    unlinked_tbl_figs = 0
    orphan_tbl_footnotes = 0

    for tbl in tables:
        t_cells = tbl.get("cells") or []
        if len(t_cells) == 1 and re.match(r"^(?:示例|EXAMPLE)\b", str(t_cells[0].get("text") or "").strip(), re.IGNORECASE):
            single_cell_examples += 1
        t_html = str(tbl.get("html") or "")
        inline_fig_ids = re.findall(r'figures/(fig_[A-Za-z0-9_]+)\.png', t_html)
        linked_ids = {fid for tc in t_cells for fid in (tc.get("embedded_figure_ids") or [])}
        for fid in inline_fig_ids:
            fg_obj = fig_by_id.get(fid) or {}
            if fid not in linked_ids or not fg_obj.get("host_table_id") or not fg_obj.get("host_cell"):
                unlinked_tbl_figs += 1

        for t_sp in tbl.get("page_spans") or []:
            tpno = int(t_sp.get("page_no") or 0)
            tbx = t_sp.get("bbox_norm") or [0, 0, 1, 1]
            for cl in clauses:
                c_txt = str(cl.get("plain_text") or "").strip()
                if not _FOOTNOTE_HINT_RE.match(c_txt):
                    continue
                csp = next((s for s in (cl.get("page_spans") or []) if int(s.get("page_no") or 0) == tpno), None)
                if csp is not None:
                    cbx = csp.get("bbox_norm") or [0, 0, 1, 1]
                    if -0.02 <= (float(cbx[1]) - float(tbx[3])) <= 0.14 and not (tbl.get("footnotes") or []):
                        # Exclude clauses separated from the table by an intervening section/clause heading
                        has_intervening_heading = any(
                            str(other.get("node_type") or "") == "SECTION_HEADER"
                            and any(
                                int(osp.get("page_no") or 0) == tpno
                                and float(tbx[3]) - 0.01 <= float((osp.get("bbox_norm") or [0, 0, 0, 0])[1]) < float(cbx[1])
                                for osp in (other.get("page_spans") or [])
                            )
                            for other in clauses
                        )
                        if not has_intervening_heading:
                            orphan_tbl_footnotes += 1

    unindexed_formulas = 0
    for fm in formulas:
        fpno = int(fm.get("page_no") or 0)
        fltx = re.sub(r"\\tag\{[^}]*\}", "", str(fm.get("latex") or "")).strip()
        if not fltx:
            continue
        key_snip = re.sub(r"\s+", "", fltx)[:12]
        page_cl_txt = "".join(
            re.sub(r"\s+", "", str(c.get("plain_text") or ""))
            for c in clauses
            if any(int(s.get("page_no") or 0) == fpno for s in (c.get("page_spans") or []))
        )
        if key_snip and key_snip not in page_cl_txt:
            unindexed_formulas += 1

    numbered_cls = [c for c in clauses if re.match(r"^(?:[A-Z]\.)?\d+(?:\.\d+)+$", str(c.get("clause_number") or ""))]
    has_tree = any(c.get("parent_clause_id") is not None for c in clauses)
    missing_anchors = sum(
        1
        for c in clauses
        if str(c.get("plain_text") or "").strip() and not ((c.get("context_anchor") or {}).get("prefix_16_chars"))
    )
    return {
        "single_cell_examples_as_table": single_cell_examples,
        "unlinked_table_figures": unlinked_tbl_figs,
        "orphan_table_footnotes": orphan_tbl_footnotes,
        "unindexed_display_formulas": unindexed_formulas,
        "flat_hierarchy_on_numbered_doc": (len(numbered_cls) >= 3 and not has_tree),
        "missing_context_anchors": missing_anchors,
    }


def run_nine_dimension_shield(
    *,
    doc_id: str,
    source_path: pathlib.Path,
    result_data: dict[str, Any],
    asset_dir: pathlib.Path,
    recon_docx: pathlib.Path | None = None,
    recon_pdf: pathlib.Path | None = None,
    run_m2: bool = True,
    m2_page_budget: int = 12,
    registry: Any | None = None,
) -> dict[str, Any]:
    """Execute full `D1`-`D9` + `M1`-`M5` mechanical audit on one OCR'd document."""
    reg = registry if registry is not None else build_default_adapter_registry()
    pages_meta = result_data.get("pages_meta") or []
    n_pages = max(1, len(pages_meta))

    d1 = audit_d1_orientation(result_data, n_pages)
    d2 = audit_d2_ground_truth_recall(source_path, result_data)

    diag_map = {int(pm.get("page_no") or 1): pm for pm in pages_meta if isinstance(pm, dict)}
    raw_rgb_by_page: dict[int, np.ndarray] = {}
    m1_hits_all: list[dict[str, Any]] = []
    m2_hits_all: list[dict[str, Any]] = []
    m1_counts: Counter[str] = Counter()
    m2_counts: Counter[str] = Counter()
    rem_m2 = m2_page_budget if run_m2 else 0

    for pno in range(1, n_pages + 1):
        p_rgb = load_source_page_rgb(source_path, pno, scale=1.5)
        if p_rgb is None:
            continue
        pd = diag_map.get(pno, {})
        p_rgb = rotate_rgb_by_angle(p_rgb, int(pd.get("body_rotation_deg") or 0))
        raw_rgb_by_page[pno] = p_rgb
        rec_rgb = (
            render_pdf_page_rgb(recon_pdf, pno, scale=1.5)
            if (recon_pdf is not None and recon_pdf.is_file())
            else None
        )
        pmode = str(pd.get("parse_mode") or "FULL_PAGE_OCR")
        g_ratio = float(pd.get("garble_ratio_before") or 0.0)

        p_m1 = run_sieve_m1_ink_and_glyphs(
            doc_id=doc_id,
            page_no=pno,
            raw_rgb=p_rgb,
            recon_rgb=rec_rgb,
            res=result_data,
            parse_mode=pmode,
            garble_ratio_before=g_ratio,
            vault_doc_dir=None,
        )
        m1_hits_all.extend(p_m1)
        for h in p_m1:
            m1_counts[str(h.get("reason") or "M1")] += 1

        if rem_m2 > 0:
            p_m2, used = run_sieve_m2_numeric_cross_vote(
                doc_id=doc_id,
                page_no=pno,
                raw_rgb=p_rgb,
                res=result_data,
                parse_mode=pmode,
                garble_ratio_before=g_ratio,
                vault_doc_dir=None,
                remaining_budget=rem_m2,
            )
            rem_m2 = max(0, rem_m2 - used)
            m2_hits_all.extend(p_m2)
            for h in p_m2:
                m2_counts[str(h.get("reason") or "M2")] += 1

    m3_hits = run_sieve_m3_table_grid_drift(
        doc_id=doc_id,
        res=result_data,
        raw_rgb_by_page=raw_rgb_by_page,
        vault_doc_dir=None,
    )
    m3_sub: Counter[str] = Counter()
    for h in m3_hits:
        det = str(h.get("diagnostic_detail") or "")
        for tag in ("span_matrix_hole_or_overlap", "daff_cells_vs_html_diff", "opencv_ruled_grid_mismatch"):
            if tag in det:
                m3_sub[tag] += 1

    # Synchronize result.json in asset_dir during M5 structural sieve so in-memory `result_data` is always evaluated
    asset_dir.mkdir(parents=True, exist_ok=True)
    res_json_p = asset_dir / "result.json"
    prev_res_bytes = res_json_p.read_bytes() if res_json_p.is_file() else None
    res_json_p.write_text(json.dumps(result_data, ensure_ascii=False), encoding="utf-8")
    try:
        env = blackbox_result_to_handoff(
            result_data, asset_root=asset_dir, corpus_layer="L2", source_tier="LOCAL_CONTROLLED"
        )
        extracted = envelope_to_extracted_doc(env, file_path=source_path, asset_dir=asset_dir)
        handoff_doc = extracted.handoff_payload.get("document") or {}
        raw_std = str(handoff_doc.get("std_code_raw") or (result_data.get("document") or {}).get("standard_code_raw") or "")
        if raw_std.upper() == "UNKNOWN":
            raw_std = ""
        raw_title = str(handoff_doc.get("title") or "").strip()
        eff_title = (
            extracted.title_hint
            if (not raw_title or raw_title.isdigit() or raw_title.upper() == "UNKNOWN")
            else raw_title
        )
        src_norm = NormalizedAdapterSource(
            doc_id=doc_id,
            title=eff_title,
            corpus_layer="L2",
            norm_std_code=normalize_std_code_safe(str(handoff_doc.get("norm_std_code") or raw_std or eff_title)),
            std_code_raw=raw_std,
            version_tag="current",
            authority_tier=AuthorityTier.STATUTE_MANDATORY.value,
            language="zh",
            blocks=extracted.blocks,
            tables=extracted.tables,
            figures=extracted.figures,
            raw_handoff=extracted.handoff_payload,
        )
        adapter = reg.resolve(src_norm, hint=GenreAdapterId.AUTO)
        doc_subject = adapter.extract_doc_subject(src_norm)
        cards, _ = adapter.compile_cards_and_probes(src_norm, doc_subject)
        q_flag, q_score, m5_alerts = evaluate_ocr_quality(extracted, doc_id=doc_id, doc_title=src_norm.title)
    finally:
        if prev_res_bytes is None:
            if res_json_p.is_file():
                res_json_p.unlink()
        else:
            res_json_p.write_bytes(prev_res_bytes)

    m4_hits = run_sieve_m4_unit_and_mojibake(
        doc_id=doc_id,
        cards=cards,
        raw_rgb_by_page=raw_rgb_by_page,
        vault_doc_dir=None,
    )
    m5_counts = Counter(str(a.reason) for a in m5_alerts)

    clauses = result_data.get("clauses") or []
    d6_garble = 0
    d6_html = 0
    d6_rep = 0
    for c in clauses:
        ptxt = str(c.get("plain_text") or "")
        g_ratio, _ = compute_native_garble_metrics(ptxt)
        if g_ratio >= 0.03:
            d6_garble += 1
        if _HTML_LEAK_RE.search(ptxt):
            d6_html += 1
        if _VLM_REPEAT_RE.search(ptxt):
            d6_rep += 1

    d8 = audit_d8_docx_and_recon_pdf_geometry(source_path, recon_docx, recon_pdf, expected_pages=n_pages)
    d9 = audit_d9_contract_completeness(result_data)

    has_any_defect = bool(
        d1
        or d2["low_recall_pages"]
        or m1_counts
        or m2_counts
        or m3_sub
        or m4_hits
        or d6_garble > 0
        or d6_html > 0
        or d6_rep > 0
        or m5_counts
        or not d8["page_parity_ok"]
        or not d8["anti_cheat_docx_ok"]
        or d8["oob_pages"]
        or d8["severe_overlap_pages"]
        or d9["single_cell_examples_as_table"] > 0
        or d9["unlinked_table_figures"] > 0
        or d9["orphan_table_footnotes"] > 0
        or d9["unindexed_display_formulas"] > 0
        or d9["flat_hierarchy_on_numbered_doc"]
        or d9["missing_context_anchors"] > 0
    )

    return {
        "doc_id": doc_id,
        "source_path": str(source_path),
        "shield_clean": not has_any_defect,
        "d1_orientation_issues": d1,
        "d2_gt_recall": d2,
        "d3_m1_counts": dict(m1_counts),
        "d3_m1_hits": m1_hits_all,
        "d4_m2_counts": dict(m2_counts),
        "d4_m2_hits": m2_hits_all,
        "d5_m3_sub_counts": dict(m3_sub),
        "d5_m3_hits": m3_hits,
        "d6_text_hygiene": {
            "m4_unit_mojibake": len(m4_hits),
            "garble_residual_clauses": d6_garble,
            "html_leak_clauses": d6_html,
            "vlm_repeat_clauses": d6_rep,
        },
        "d7_structure_m5": {
            "adapter": str(adapter.adapter_id),
            "cards_count": len(cards),
            "q_score": q_score,
            "q_flag": q_flag.value,
            "m5_reasons": dict(m5_counts),
        },
        "d8_recon_geometry": d8,
        "d9_contract_completeness": d9,
    }
