# SPDX-License-Identifier: MIT
"""Visual mechanical OCR sieves M1 (OpenCV residual ink + pixelmatch) & M2 (CPU RapidOCR cross-voting)."""

from __future__ import annotations

import os
import pathlib
import re
import threading
import uuid
from typing import Any

import cv2
import numpy as np
import pypdfium2 as pdfium
from PIL import Image
from pixelmatch.contrib.PIL import pixelmatch as pil_pixelmatch
from rapidfuzz.distance import Levenshtein

_RAPID_LOCK = threading.Lock()
_RAPID_ENGINE: Any | None = None
_HIGH_RISK_SYM_RE = re.compile(r"[≤≥±‰²³⁻]")
_NUMERIC_RISK_RE = re.compile(r"\d+(?:\.\d+)?|[≤≥±‰]")
_SUP_MAP = str.maketrans({"²": "2", "³": "3", "¹": "1", "⁻": "-", "≤": "<=", "≥": ">=", "，": ",", "：": ":"})


def get_lazy_cpu_rapid_ocr() -> Any:
    """Lazy-load CPU-only RapidOCR singleton with offline guard (0 GPU VRAM occupation)."""
    global _RAPID_ENGINE
    with _RAPID_LOCK:
        if _RAPID_ENGINE is None:
            os.environ.setdefault("HF_HUB_OFFLINE", "1")
            os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
            from rapidocr_onnxruntime import RapidOCR

            _RAPID_ENGINE = RapidOCR(det_use_cuda=False, cls_use_cuda=False, rec_use_cuda=False)
        return _RAPID_ENGINE


def render_pdf_page_rgb(pdf_path: pathlib.Path, page_no: int, *, scale: float = 1.6) -> np.ndarray | None:
    if not pdf_path.is_file():
        return None
    doc = pdfium.PdfDocument(str(pdf_path))
    try:
        if len(doc) == 0 or page_no < 1 or page_no > len(doc):
            return None
        pg = doc[page_no - 1]
        try:
            bmp = pg.render(scale=scale)
            pil_im = bmp.to_pil().convert("RGB")
            return np.asarray(pil_im, dtype=np.uint8)
        finally:
            pg.close()
    finally:
        doc.close()


def _save_padded_crop(
    rgb: np.ndarray,
    px_box: tuple[int, int, int, int],
    dest_path: pathlib.Path,
    *,                           
    pad_px: int = 15,
) -> str:
    h, w = rgb.shape[:2]
    x0, y0, x1, y1 = px_box
    cx0, cy0 = max(0, x0 - pad_px), max(0, y0 - pad_px)
    cx1, cy1 = min(w, x1 + pad_px), min(h, y1 + pad_px)
    if cx1 <= cx0 or cy1 <= cy0:
        return ""
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(rgb[cy0:cy1, cx0:cx1]).save(dest_path, format="PNG")
    return f"alerts/{dest_path.name}"


_UNIT_EXPONENT_SUFFIX_RE = re.compile(r"(/m|\b[cduμmk]?m)[²³¹23](?!\d)", re.IGNORECASE)
_LATEX_VAR_SUBSCRIPT_RE = re.compile(r"\b([A-Za-z])\s*(?:_\s*\{\d+\}|_\s*\d|[₀-₉])")


def numeric_skeleton(text: str) -> str:
    # Strip area/volume unit exponent suffixes (`m²`/`m³`) & single-letter math variable subscripts (`T_{1}`, `U_{0}`)
    # because PP-OCRv4_mobile lacks `³`/tiny italic math subscripts in its 6625-char dict (unit closure is verified by M4).
    cleaned = re.sub(r"\\(?:geqslant|geq|ge)\b", "≥", text)
    cleaned = re.sub(r"\\(?:leqslant|leq|le)\b", "≤", cleaned)
    cleaned = re.sub(r"\\pm\b", "±", cleaned).replace(r"\%", "%")
    cleaned = _LATEX_VAR_SUBSCRIPT_RE.sub(r"\1", cleaned)
    cleaned = _UNIT_EXPONENT_SUFFIX_RE.sub(r"\1", cleaned)
    norm = cleaned.translate(_SUP_MAP)
    tokens = re.findall(r"<=|>=|[<>±‰%=]|\d+(?:\.\d+)?", norm)
    return " ".join(tokens)


def _collect_known_page_boxes(res: dict[str, Any], page_no: int) -> tuple[list[list[float]], list[dict[str, Any]]]:
    known_bboxes: list[list[float]] = []
    text_boxes: list[dict[str, Any]] = []
    for cl in res.get("clauses") or []:
        cnum = str(cl.get("clause_number") or cl.get("clause_id") or "")
        full_txt = str(cl.get("plain_text") or "")
        c_stat = str(cl.get("confidence_status") or "VERIFIED_CLEAN")
        for sp in cl.get("page_spans") or []:
            if int(sp.get("page_no") or 0) != page_no:
                continue
            bx = sp.get("bbox_norm")
            if isinstance(bx, list) and len(bx) >= 4:
                nbx = [float(v) for v in bx[:4]]
                known_bboxes.append(nbx)
                cr = sp.get("char_range") or [0, len(full_txt)]
                seg = full_txt[int(cr[0]) : int(cr[1])] if len(cr) >= 2 else full_txt
                text_boxes.append(
                    {
                        "bbox": nbx,
                        "text": seg.strip(),
                        "owner_clause_id": cnum or None,
                        "owner_table_id": None,
                        "confidence_status": c_stat,
                    }
                )
    for tb in res.get("tables") or []:
        tid = str(tb.get("table_id") or "")
        if int(tb.get("page_no") or 0) == page_no or page_no in (tb.get("spanned_pages") or []):
            tbx = tb.get("bbox_norm")
            if isinstance(tbx, list) and len(tbx) >= 4 and len(tb.get("spanned_pages") or [1]) == 1:
                known_bboxes.append([float(v) for v in tbx[:4]])
            for cell in tb.get("cells") or []:
                if int(cell.get("page_no") or page_no) != page_no:
                    continue
                cbx = cell.get("bbox_norm")
                if isinstance(cbx, list) and len(cbx) >= 4:
                    nbx = [float(v) for v in cbx[:4]]
                    known_bboxes.append(nbx)
                    text_boxes.append(
                        {
                            "bbox": nbx,
                            "text": str(cell.get("text") or "").strip(),
                            "owner_clause_id": None,
                            "owner_table_id": tid or None,
                            "confidence_status": str(cell.get("confidence_status") or "VERIFIED_CLEAN"),
                        }
                    )
            for fn in tb.get("footnotes") or []:
                if isinstance(fn, dict) and int(fn.get("page_no") or page_no) == page_no:
                    fnbx = fn.get("bbox_norm")
                    if isinstance(fnbx, list) and len(fnbx) >= 4:
                        known_bboxes.append([float(v) for v in fnbx[:4]])
        for sp in tb.get("page_spans") or []:
            if isinstance(sp, dict) and int(sp.get("page_no") or 0) == page_no:
                spbx = sp.get("bbox_norm")
                if isinstance(spbx, list) and len(spbx) >= 4:
                    known_bboxes.append([float(v) for v in spbx[:4]])
    for fg in (res.get("figures") or []) + (res.get("formulas") or []):
        if int(fg.get("page_no") or 0) == page_no:
            fbx = fg.get("bbox_norm")
            if isinstance(fbx, list) and len(fbx) >= 4:
                known_bboxes.append([float(v) for v in fbx[:4]])
    for nb in (
        (res.get("header_footer_blocks") or [])
        + (res.get("discarded_blocks") or [])
        + (res.get("low_confidence_alerts") or [])
    ):
        if int(nb.get("page_no") or 0) == page_no:
            abx = nb.get("bbox_norm")
            if isinstance(abx, list) and len(abx) >= 4:
                known_bboxes.append([float(v) for v in abx[:4]])
    return known_bboxes, text_boxes


def run_sieve_m1_ink_and_glyphs(
    *,
    doc_id: str,
    page_no: int,
    raw_rgb: np.ndarray,
    recon_rgb: np.ndarray | None,
    res: dict[str, Any],
    parse_mode: str,
    garble_ratio_before: float,
    vault_doc_dir: pathlib.Path | None,
) -> list[dict[str, Any]]:
    """M1: OpenCV adaptive residual ink subtraction (`MISSED_INK`) + `pixelmatch` (`GLYPH_MISMATCH`)."""
    findings: list[dict[str, Any]] = []
    h, w = raw_rgb.shape[:2]
    if h < 40 or w < 40:
        return findings

    known_bboxes, text_boxes = _collect_known_page_boxes(res, page_no)

    # 1) MISSED_INK: neutral dark text ink minus colored seals/SAC watermarks, faint gray watermarks, running margins, & known bboxes
    gray = cv2.cvtColor(raw_rgb, cv2.COLOR_RGB2GRAY)
    adapt = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, 25, 18)
    chroma = np.max(raw_rgb, axis=2).astype(np.int16) - np.min(raw_rgb, axis=2).astype(np.int16)
    red_excess = raw_rgb[:, :, 0].astype(np.int16) - np.maximum(raw_rgb[:, :, 1], raw_rgb[:, :, 2]).astype(np.int16)
    neutral_dark_guard = (((gray < 164) & (chroma < 36) & ~((red_excess >= 20) & (gray >= 88))).astype(np.uint8)) * 255
    ink = cv2.bitwise_and(adapt, neutral_dark_guard)

    # Erase 2% outer scanner border + standard GB running header/footer bands when body content exists
    mx, my = max(3, int(w * 0.02)), max(3, int(h * 0.02))
    ink[:my, :] = 0
    ink[h - my :, :] = 0
    ink[:, :mx] = 0
    ink[:, w - mx :] = 0
    if known_bboxes:
        ink[: int(h * 0.106), :] = 0
        ink[int(h * 0.894) :, :] = 0

    for bx in known_bboxes:
        x0 = max(0, int(bx[0] * w) - 6)
        y0 = max(0, int(bx[1] * h) - 6)
        x1 = min(w, int(bx[2] * w) + 6)
        y1 = min(h, int(bx[3] * h) + 6)
        if x1 > x0 and y1 > y0:
            ink[y0:y1, x0:x1] = 0

    aligned_recon: np.ndarray | None = None
    if recon_rgb is not None and recon_rgb.size > 0:
        aligned_recon = (
            cv2.resize(recon_rgb, (w, h), interpolation=cv2.INTER_AREA)
            if recon_rgb.shape[:2] != (h, w)
            else recon_rgb
        )
        # Only subtract reconstructed_ocr.pdf ink on FULL_PAGE_OCR pages; on NATIVE_TEXT pages
        # recon_pdf mirrors src_pdf vector stream, so residual ink must be checked solely against known_bboxes.
        if parse_mode in ("FULL_PAGE_OCR", "HYBRID_PATCH_OCR"):
            r_gray = cv2.cvtColor(aligned_recon, cv2.COLOR_RGB2GRAY)
            r_ink = ((r_gray < 218).astype(np.uint8)) * 255
            r_dil = cv2.dilate(r_ink, cv2.getStructuringElement(cv2.MORPH_RECT, (11, 11)))
            ink = cv2.bitwise_and(ink, cv2.bitwise_not(r_dil))

    # Clean ungarbled NATIVE_TEXT pages extract directly from PDFium's vector text stream (no layout-detector crop loss)
    # and intentionally strip cover logos / running headers / page numbers from `clauses`, so MISSED_INK applies only to
    # OCR / garbled pages where layout detection can drop text islands.
    skip_missed_ink = parse_mode == "NATIVE_TEXT" and garble_ratio_before == 0.0

    # Erase table/header straight ruling lines via MORPH_OPEN
    h_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (max(26, w // 14), 1))
    v_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(26, h // 14)))
    lines = cv2.bitwise_or(cv2.morphologyEx(ink, cv2.MORPH_OPEN, h_kernel), cv2.morphologyEx(ink, cv2.MORPH_OPEN, v_kernel))
    lines = cv2.dilate(lines, cv2.getStructuringElement(cv2.MORPH_RECT, (5, 5)))
    residual = cv2.bitwise_and(ink, cv2.bitwise_not(lines))

    grouped = cv2.dilate(residual, cv2.getStructuringElement(cv2.MORPH_RECT, (15, 7)))
    num_labels, _, stats, _ = cv2.connectedComponentsWithStats(grouped, connectivity=8)
    for lbl in range(1, 0 if skip_missed_ink else num_labels):
        lx, ly, lw, lh, _ = (int(stats[lbl, i]) for i in range(5))
        if lw < 16 or lh < 8 or lw * lh < 180:
            continue
        aspect = lw / max(lh, 1)
        if aspect < 0.25 or aspect > 36.0:
            continue
        sub_res = residual[ly : ly + lh, lx : lx + lw]
        ys_nz = np.flatnonzero(np.any(sub_res > 0, axis=1))
        true_ink_h = (int(ys_nz[-1]) - int(ys_nz[0]) + 1) if len(ys_nz) > 0 else 0
        if true_ink_h <= 4:
            continue
        # Filter parallel vertical EAN-13 retail barcodes on standard back covers (`true_ink_h >= 42px` & vertical ink-column IoU `>= 0.72`)
        if true_ink_h >= 42 and lw >= 70:
            y_sub0 = int(ys_nz[0])
            r_top = sub_res[y_sub0 + int(true_ink_h * 0.22), :] > 0
            r_mid = sub_res[y_sub0 + int(true_ink_h * 0.50), :] > 0
            r_bot = sub_res[y_sub0 + int(true_ink_h * 0.74), :] > 0
            transitions = int(np.count_nonzero(np.diff(r_mid.astype(np.int8)) != 0))
            ink_union = int(np.count_nonzero(r_top | r_bot))
            ink_inter = int(np.count_nonzero(r_top & r_bot))
            if transitions >= 22 and ink_union >= 20 and (ink_inter / ink_union) >= 0.70:
                continue
        patch_ink = int(np.count_nonzero(sub_res))
        density = patch_ink / max(1, lw * lh)
        if patch_ink < 48 or density < 0.05 or density > 0.88:
            continue
        aid = f"al_{doc_id}_p{page_no}_ink_{uuid.uuid4().hex[:6]}"
        rel_crop = ""
        if vault_doc_dir is not None:
            rel_crop = _save_padded_crop(raw_rgb, (lx, ly, lx + lw, ly + lh), vault_doc_dir / "alerts" / f"{aid}_raw.png")
        findings.append(
            {
                "alert_id": aid,
                "page_no": page_no,
                "reason": "MISSED_INK",
                "suspect_text": "[漏墨残差孤岛] 原图存在未落入任何识别框的文字墨迹",
                "confidence_score": 0.38,
                "severity_score": 0.89,
                "diagnostic_detail": f"第 {page_no} 页像素残差筛查发现漏识墨迹孤岛 (ink_px={patch_ink})",
                "bbox": [round(lx / w, 4), round(ly / h, 4), round((lx + lw) / w, 4), round((ly + lh) / h, 4)],
                "raw_crop_image_rel_path": rel_crop,
                "owner_clause_id": None,
                "owner_table_id": None,
                "alt_candidates": {},
            }
        )

    # 2) GLYPH_MISMATCH: pixelmatch on compact comparator / exponent boxes
    if aligned_recon is not None:
        for tb in text_boxes:
            txt = tb["text"]
            bx = tb["bbox"]
            bw_n, bh_n = bx[2] - bx[0], bx[3] - bx[1]
            if not txt or len(txt) > 42 or bw_n > 0.42 or bh_n > 0.09 or not _HIGH_RISK_SYM_RE.search(txt):
                continue
            x0, y0 = max(0, int(bx[0] * w) - 2), max(0, int(bx[1] * h) - 2)
            x1, y1 = min(w, int(bx[2] * w) + 2), min(h, int(bx[3] * h) + 2)
            if x1 - x0 < 10 or y1 - y0 < 8:
                continue
            c_raw = raw_rgb[y0:y1, x0:x1]
            c_rec = aligned_recon[y0:y1, x0:x1]
            raw_ink_px = int(np.count_nonzero(cv2.cvtColor(c_raw, cv2.COLOR_RGB2GRAY) < 205))
            rec_ink_px = int(np.count_nonzero(cv2.cvtColor(c_rec, cv2.COLOR_RGB2GRAY) < 205))
            # Account for natural vertical row flow offset inside genuine editable Word `<w:tbl>` cells
            if rec_ink_px < raw_ink_px * 0.45 and tb["owner_table_id"]:
                pad_y = int(h * 0.065)
                pad_x = int(w * 0.025)
                ch_box, cw_box = y1 - y0, x1 - x0
                sy0, sy1 = max(0, y0 - pad_y), min(h, y1 + pad_y)
                sx0, sx1 = max(0, x0 - pad_x), min(w, x1 + pad_x)
                if (sy1 - sy0) >= ch_box and (sx1 - sx0) >= cw_box:
                    band_bin = (cv2.cvtColor(aligned_recon[sy0:sy1, sx0:sx1], cv2.COLOR_RGB2GRAY) < 205).astype(np.uint8)
                    integ = cv2.integral(band_bin)
                    step = 3
                    best_ink = rec_ink_px
                    best_dy, best_dx = 0, 0
                    for dy_s in range(0, (sy1 - sy0) - ch_box + 1, step):
                        for dx_s in range(0, (sx1 - sx0) - cw_box + 1, max(3, cw_box // 6)):
                            win_ink = int(
                                integ[dy_s + ch_box, dx_s + cw_box]
                                - integ[dy_s, dx_s + cw_box]
                                - integ[dy_s + ch_box, dx_s]
                                + integ[dy_s, dx_s]
                            )
                            if abs(win_ink - raw_ink_px) < abs(best_ink - raw_ink_px) and win_ink > best_ink:
                                best_ink = win_ink
                                best_dy, best_dx = dy_s, dx_s
                    if best_ink > rec_ink_px:
                        c_rec = aligned_recon[sy0 + best_dy : sy0 + best_dy + ch_box, sx0 + best_dx : sx0 + best_dx + cw_box]
                        rec_ink_px = best_ink
            if raw_ink_px < 12:
                continue
            diff_px = int(
                pil_pixelmatch(
                    Image.fromarray(c_raw),
                    Image.fromarray(c_rec),
                    threshold=0.22,
                    includeAA=False,
                )
            )
            ink_diff_ratio = diff_px / max(12, max(raw_ink_px, rec_ink_px))
            ink_delta_ratio = abs(rec_ink_px - raw_ink_px) / max(1, raw_ink_px)
            is_clean_native = parse_mode == "NATIVE_TEXT" and garble_ratio_before == 0.0
            if (
                rec_ink_px < raw_ink_px * 0.22
                or (is_clean_native and rec_ink_px < raw_ink_px * 0.42)
                or (not is_clean_native and rec_ink_px < raw_ink_px * 0.35 and ink_diff_ratio >= 0.72 and ink_delta_ratio >= 0.65)
            ):
                aid = f"al_{doc_id}_p{page_no}_glyph_{uuid.uuid4().hex[:6]}"
                rel_crop = ""
                if vault_doc_dir is not None:
                    rel_crop = _save_padded_crop(raw_rgb, (x0, y0, x1, y1), vault_doc_dir / "alerts" / f"{aid}_raw.png")
                findings.append(
                    {
                        "alert_id": aid,
                        "page_no": page_no,
                        "reason": "GLYPH_MISMATCH",
                        "suspect_text": txt,
                        "confidence_score": round(max(0.25, 1.0 - min(0.75, ink_diff_ratio)), 3),
                        "severity_score": 0.87,
                        "diagnostic_detail": (
                            f"第 {page_no} 页高危符号字形比对异常 (pixelmatch ink_diff={ink_diff_ratio:.2f}, ink_delta={ink_delta_ratio:.2f})"
                        ),
                        "bbox": [round(v, 4) for v in bx],
                        "raw_crop_image_rel_path": rel_crop,
                        "owner_clause_id": tb["owner_clause_id"],
                        "owner_table_id": tb["owner_table_id"],
                        "alt_candidates": {"primary_ocr": txt},
                    }
                )

    return findings


def run_sieve_m2_numeric_cross_vote(
    *,
    doc_id: str,
    page_no: int,
    raw_rgb: np.ndarray,
    res: dict[str, Any],
    parse_mode: str,
    garble_ratio_before: float,
    vault_doc_dir: pathlib.Path | None,
    remaining_budget: int,
) -> tuple[list[dict[str, Any]], int]:
    """M2: CPU RapidOCR secondary vote + `rapidfuzz.distance.Levenshtein.opcodes()` numeric/comparator diff."""
    findings: list[dict[str, Any]] = []
    if remaining_budget <= 0:
        return findings, 0
    force_m2 = os.environ.get("COMPLIANCE_RAG_QA_FORCE_M2", "0").strip() == "1"
    _, text_boxes = _collect_known_page_boxes(res, page_no)
    h, w = raw_rgb.shape[:2]
    used = 0

    for tb in text_boxes:
        if used >= remaining_budget:
            break
        txt = tb["text"]
        bx = tb["bbox"]
        bh_n = bx[3] - bx[1]
        if not txt or len(txt) > 64 or "\n" in txt or bh_n > 0.30 or not _NUMERIC_RISK_RE.search(txt):
            continue
        is_clean_native = (
            parse_mode == "NATIVE_TEXT"
            and garble_ratio_before == 0.0
            and tb["confidence_status"] == "VERIFIED_CLEAN"
        )
        if is_clean_native and not force_m2:
            continue

        x0, y0 = max(0, int(bx[0] * w) - 6), max(0, int(bx[1] * h) - 6)
        x1, y1 = min(w, int(bx[2] * w) + 6), min(h, int(bx[3] * h) + 6)
        if x1 - x0 < 12 or y1 - y0 < 8:
            continue

        raw_sub = raw_rgb[y0:y1, x0:x1]
        if raw_sub.shape[0] < 52:
            raw_sub = cv2.resize(raw_sub, (0, 0), fx=2.0, fy=2.0, interpolation=cv2.INTER_CUBIC)
        crop = cv2.copyMakeBorder(raw_sub, 8, 8, 8, 8, cv2.BORDER_CONSTANT, value=(255, 255, 255))
        engine = get_lazy_cpu_rapid_ocr()
        rapid_out, _ = engine(crop, return_word_box=True)
        used += 1
        if not rapid_out:
            continue
        alt_txt = " ".join(str(it[1]).strip() for it in rapid_out if len(it) >= 2 and str(it[1]).strip()).strip()
        if not alt_txt or not (0.68 <= len(alt_txt) / max(1, len(txt)) <= 1.45):
            continue

        skel_main = numeric_skeleton(txt)
        skel_alt = numeric_skeleton(alt_txt)
        if not skel_main or not skel_alt or skel_main == skel_alt:
            continue

        opcodes = Levenshtein.opcodes(skel_main, skel_alt)
        diff_ops: list[str] = []
        for op in opcodes:
            if op.tag == "equal":
                continue
            seg_a = skel_main[op.src_start : op.src_end]
            seg_b = skel_alt[op.dest_start : op.dest_end]
            if re.search(r"[\d.<>=±‰-]", seg_a + seg_b):
                diff_ops.append(f"{op.tag}:{seg_a!r}->{seg_b!r}")
        if not diff_ops:
            continue

        aid = f"al_{doc_id}_p{page_no}_num_{uuid.uuid4().hex[:6]}"
        rel_crop = ""
        if vault_doc_dir is not None:
            rel_crop = _save_padded_crop(raw_rgb, (x0, y0, x1, y1), vault_doc_dir / "alerts" / f"{aid}_raw.png")
        findings.append(
            {
                "alert_id": aid,
                "page_no": page_no,
                "reason": "NUMERIC_DISAGREEMENT",
                "suspect_text": txt,
                "confidence_score": 0.51,
                "severity_score": 0.91,
                "diagnostic_detail": (
                    f"第 {page_no} 页主副 OCR 数值/比较符分歧：主={skel_main!r} vs 副(RapidOCR)={skel_alt!r}"
                ),
                "bbox": [round(v, 4) for v in bx],
                "raw_crop_image_rel_path": rel_crop,
                "owner_clause_id": tb["owner_clause_id"],
                "owner_table_id": tb["owner_table_id"],
                "alt_candidates": {"primary_ocr": txt, "rapid_ocr": alt_txt},
                "opcodes": diff_ops[:6],
            }
        )

    return findings, used
