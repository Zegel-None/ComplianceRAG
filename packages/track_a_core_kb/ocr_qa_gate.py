# SPDX-License-Identifier: MIT
"""5-Way Permissive Mechanical OCR QA Gate (M1-M5) + optional local loopback VLM triage."""

from __future__ import annotations

import base64
import json
import os
import pathlib
import re
import unicodedata
import urllib.parse
import uuid
from html.parser import HTMLParser
from typing import Any

import cv2
import daff
import ftfy
import httpx
import numpy as np
import pint

from contracts.py.models import CanonicalClauseCard, OcrAnomalyItem, SearchProbeChunk

from .ocr_qa_visual import (
    _save_padded_crop,
    render_pdf_page_rgb,
    run_sieve_m1_ink_and_glyphs,
    run_sieve_m2_numeric_cross_vote,
)
from .units import _UREG

_WS_RE = re.compile(r"\s+")
_CONC_CTX_RE = re.compile(r"(?:浓度|限值|MAC|PC-TWA|PC-STEL|OEL|最高容许|排放|含量)", re.IGNORECASE)
_BROKEN_CONC_UNIT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(mg/m|ug/m|μg/m|g/m)(?![23²³\d]|[A-Za-z])")
_DANGLING_SCI_RE = re.compile(r"\b\d+(?:\.\d+)?\s*[×xX*]\s*10\s*(?=[A-Za-zμ/%]|$)")
_DOUBLE_SLASH_UNIT_RE = re.compile(r"\b(?:mg|ug|μg|kg|g|mL|L|mol|Pa|MPa|kPa)\s*//\s*[A-Za-z0-9²³]+")
_MOJIBAKE_HINT_RE = re.compile(r"[ÃÂâÐÑØÞßæøþ\ufffd]|(?:â‰|Â±|Â³|Â²)")


class _HtmlTableGridParser(HTMLParser):
    """Parse `<table><tr><td rowspan=.. colspan=..>` into a normalized 2D string matrix."""

    def __init__(self) -> None:
        super().__init__()
        self.rows: list[list[tuple[str, int, int]]] = []
        self._in_cell = False
        self._buf: list[str] = []
        self._rspan = 1
        self._cspan = 1

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t == "tr":
            self.rows.append([])
        elif t in ("td", "th"):
            if not self.rows:
                self.rows.append([])
            attr_map = {k.lower(): (v or "") for k, v in attrs}
            self._rspan = max(1, int(attr_map.get("rowspan") or 1)) if str(attr_map.get("rowspan") or "1").isdigit() else 1
            self._cspan = max(1, int(attr_map.get("colspan") or 1)) if str(attr_map.get("colspan") or "1").isdigit() else 1
            self._buf = []
            self._in_cell = True

    def handle_data(self, data: str) -> None:
        if self._in_cell:
            self._buf.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() in ("td", "th") and self._in_cell:
            txt = _WS_RE.sub(" ", "".join(self._buf)).strip()
            self.rows[-1].append((txt, self._rspan, self._cspan))
            self._in_cell = False

    def to_matrix(self) -> list[list[str]]:
        if not self.rows:
            return []
        occupied: dict[tuple[int, int], str] = {}
        max_r = 0
        max_c = 0
        for r_idx, row in enumerate(self.rows):
            c_cursor = 0
            for txt, rs, cs in row:
                while (r_idx, c_cursor) in occupied:
                    c_cursor += 1
                for dr in range(rs):
                    for dc in range(cs):
                        rr, cc = r_idx + dr, c_cursor + dc
                        occupied[(rr, cc)] = txt if (dr == 0 and dc == 0) else ""
                        max_r = max(max_r, rr + 1)
                        max_c = max(max_c, cc + 1)
                c_cursor += cs
        return [[occupied.get((r, c), "") for c in range(max_c)] for r in range(max_r)]


def _cluster_1d_positions(coords: np.ndarray, min_gap: int = 8) -> int:
    if coords.size == 0:
        return 0
    s = np.sort(coords)
    clusters = 1
    last = int(s[0])
    for v in s[1:]:
        iv = int(v)
        if iv - last >= min_gap:
            clusters += 1
        last = iv
    return clusters


def run_sieve_m3_table_grid_drift(
    *,
    doc_id: str,
    res: dict[str, Any],
    raw_rgb_by_page: dict[int, np.ndarray],
    vault_doc_dir: pathlib.Path | None,
) -> list[dict[str, Any]]:
    """M3: `daff` 2D cell-vs-HTML diff + span coverage matrix + OpenCV physical ruled-grid check."""
    findings: list[dict[str, Any]] = []
    for tb in res.get("tables") or []:
        if not isinstance(tb, dict):
            continue
        tid = str(tb.get("table_id") or "table")
        cells = tb.get("cells") or []
        if not isinstance(cells, list) or not cells:
            continue
        spanned = tb.get("spanned_pages") or [tb.get("page_no") or 1]
        pno = max(1, int(spanned[0] if spanned else 1))
        bx_raw = tb.get("bbox_norm")
        bx = [round(float(v), 4) for v in bx_raw[:4]] if isinstance(bx_raw, list) and len(bx_raw) >= 4 else [0.08, 0.12, 0.92, 0.55]

        max_r = max(int(c.get("row_idx") or 0) + max(1, int(c.get("row_span") or 1)) for c in cells if isinstance(c, dict))
        max_c = max(int(c.get("col_idx") or 0) + max(1, int(c.get("col_span") or 1)) for c in cells if isinstance(c, dict))
        if max_r <= 0 or max_c <= 0:
            continue

        occ = [[0 for _ in range(max_c)] for _ in range(max_r)]
        mat_cells = [["" for _ in range(max_c)] for _ in range(max_r)]
        span_overlap = False
        for c in cells:
            if not isinstance(c, dict):
                continue
            r0, c0 = int(c.get("row_idx") or 0), int(c.get("col_idx") or 0)
            rs, cs = max(1, int(c.get("row_span") or 1)), max(1, int(c.get("col_span") or 1))
            txt = _WS_RE.sub(" ", str(c.get("text") or "")).strip()
            for dr in range(rs):
                for dc in range(cs):
                    rr, cc = r0 + dr, c0 + dc
                    if 0 <= rr < max_r and 0 <= cc < max_c:
                        occ[rr][cc] += 1
                        if occ[rr][cc] > 1:
                            span_overlap = True
                        if dr == 0 and dc == 0:
                            mat_cells[rr][cc] = txt

        row_has = [any(occ[r][c] > 0 for c in range(max_c)) for r in range(max_r)]
        col_has = [any(occ[r][c] > 0 for r in range(max_r)) for c in range(max_c)]
        span_hole = any(occ[r][c] == 0 and row_has[r] and col_has[c] for r in range(max_r) for c in range(max_c))

        has_daff_diff = False
        html_str = str(tb.get("html") or "").strip()
        if html_str and "<tr" in html_str.lower():
            parser = _HtmlTableGridParser()
            parser.feed(html_str)
            mat_html = parser.to_matrix()
            if mat_html:
                mat_a = [[f"c{i}" for i in range(max_c)], *mat_cells]
                mat_b = [[f"c{i}" for i in range(len(mat_html[0]))], *mat_html]
                v_a = daff.PythonTableView(mat_a)
                v_b = daff.PythonTableView(mat_b)
                alignment = daff.Coopy.compareTables(v_a, v_b).align()
                diff_out = daff.PythonTableView([])
                highlighter = daff.TableDiff(alignment, daff.CompareFlags())
                highlighter.hilite(diff_out)
                has_daff_diff = bool(highlighter.hasDifference()) or mat_cells != mat_html

        phys_drift = False
        raw_rgb = raw_rgb_by_page.get(pno)
        if raw_rgb is not None and len(spanned) <= 1:
            rh, rw = raw_rgb.shape[:2]
            x0, y0 = max(0, int(bx[0] * rw)), max(0, int(bx[1] * rh))
            x1, y1 = min(rw, int(bx[2] * rw)), min(rh, int(bx[3] * rh))
            if x1 - x0 >= 60 and y1 - y0 >= 40:
                tcrop = cv2.cvtColor(raw_rgb[y0:y1, x0:x1], cv2.COLOR_RGB2GRAY)
                tbin = cv2.adaptiveThreshold(tcrop, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, 21, 12)
                th, tw = tbin.shape[:2]
                h_lines = cv2.morphologyEx(tbin, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (max(30, int(tw * 0.55)), 1)))
                v_lines = cv2.morphologyEx(tbin, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(24, int(th * 0.55)))))
                nh = _cluster_1d_positions(np.where(np.count_nonzero(h_lines, axis=1) >= int(tw * 0.5))[0])
                nv = _cluster_1d_positions(np.where(np.count_nonzero(v_lines, axis=0) >= int(th * 0.5))[0])
                if nh >= 3 and nv >= 3:
                    phys_r, phys_c = nh - 1, nv - 1
                    # Full-span (>=50%) OpenCV lines establish lower bounds on row/column counts (merged cells increase max_r/max_c)
                    if (phys_r - max_r) >= 2 or (phys_c - max_c) >= 2:
                        phys_drift = True

        if span_overlap or span_hole or has_daff_diff or phys_drift:
            reasons_sub: list[str] = []
            if span_overlap or span_hole:
                reasons_sub.append("span_matrix_hole_or_overlap")
            if has_daff_diff:
                reasons_sub.append("daff_cells_vs_html_diff")
            if phys_drift:
                reasons_sub.append("opencv_ruled_grid_mismatch")
            aid = f"al_{doc_id}_p{pno}_tbl_{uuid.uuid4().hex[:6]}"
            rel_crop = ""
            if vault_doc_dir is not None and raw_rgb is not None:
                rh, rw = raw_rgb.shape[:2]
                rel_crop = _save_padded_crop(
                    raw_rgb,
                    (int(bx[0] * rw), int(bx[1] * rh), int(bx[2] * rw), int(bx[3] * rh)),
                    vault_doc_dir / "alerts" / f"{aid}_raw.png",
                )
            cap = str(tb.get("caption") or tb.get("table_number") or tid)
            findings.append(
                {
                    "alert_id": aid,
                    "page_no": pno,
                    "reason": "TABLE_GRID_DRIFT",
                    "suspect_text": cap,
                    "confidence_score": 0.49,
                    "severity_score": 0.84,
                    "diagnostic_detail": f"第 {pno} 页表格 {cap} 网格结构拓扑漂移 ({','.join(reasons_sub)})",
                    "bbox": bx,
                    "raw_crop_image_rel_path": rel_crop,
                    "owner_clause_id": None,
                    "owner_table_id": tid,
                    "alt_candidates": {},
                }
            )
    return findings


def run_sieve_m4_unit_and_mojibake(
    *,
    doc_id: str,
    cards: list[CanonicalClauseCard],
    raw_rgb_by_page: dict[int, np.ndarray],
    vault_doc_dir: pathlib.Path | None,
) -> list[dict[str, Any]]:
    """M4: `ftfy` mojibake check + `pint` unit dimensionality anomaly check on clause texts."""
    findings: list[dict[str, Any]] = []
    ureg = _UREG
    conc_dim = ureg("mg / m**3").dimensionality

    for card in cards:
        txt = (card.body_text or "").strip()
        if not txt:
            continue
        loc = card.locator or {}
        pno = max(1, int(loc.get("page") or 1))
        bx_raw = loc.get("bbox")
        bx = [round(float(v), 4) for v in bx_raw[:4]] if isinstance(bx_raw, list) and len(bx_raw) >= 4 else [0.08, 0.12, 0.92, 0.24]

        alt_cands: dict[str, str] = {}
        diag_msg = ""

        # 1) ftfy encoding mojibake check
        if _MOJIBAKE_HINT_RE.search(txt):
            nfc_orig = unicodedata.normalize("NFC", txt)
            fixed = ftfy.fix_text(nfc_orig, normalization="NFC")
            if fixed != nfc_orig:
                alt_cands = {"primary_ocr": txt, "ftfy_repaired": fixed}
                diag_msg = f"第 {pno} 页检测到编码乱码或上下标字节错位 (ftfy 建议修复为: {fixed[:64]})"

        # 2) Pint physical dimensionality check for dropped exponent / corrupted concentration units
        if not diag_msg and _CONC_CTX_RE.search(txt):
            m_unit = _BROKEN_CONC_UNIT_RE.search(txt)
            if m_unit:
                u_str = m_unit.group(2).replace("μ", "u")
                try:
                    parsed_dim = ureg(u_str.replace("/", " / ")).dimensionality
                except (ValueError, TypeError, pint.PintError):
                    parsed_dim = None
                if parsed_dim != conc_dim:
                    repaired = txt[: m_unit.start(2)] + f"{m_unit.group(2)}³" + txt[m_unit.end(2) :]
                    alt_cands = {"primary_ocr": txt, "pint_suggested": repaired}
                    diag_msg = (
                        f"第 {pno} 页浓度限值量纲畸变：{m_unit.group(0)!r} 量纲为 {parsed_dim}，疑似漏识立方上标 '³'"
                    )

        if not diag_msg and (_DANGLING_SCI_RE.search(txt) or _DOUBLE_SLASH_UNIT_RE.search(txt)):
            alt_cands = {"primary_ocr": txt}
            diag_msg = f"第 {pno} 页检测到不完整科学计数法指数或非法双斜杠复合单位"

        if diag_msg:
            aid = f"al_{doc_id}_p{pno}_unit_{uuid.uuid4().hex[:6]}"
            rel_crop = ""
            raw_rgb = raw_rgb_by_page.get(pno)
            if vault_doc_dir is not None and raw_rgb is not None:
                rh, rw = raw_rgb.shape[:2]
                rel_crop = _save_padded_crop(
                    raw_rgb,
                    (int(bx[0] * rw), int(bx[1] * rh), int(bx[2] * rw), int(bx[3] * rh)),
                    vault_doc_dir / "alerts" / f"{aid}_raw.png",
                )
            findings.append(
                {
                    "alert_id": aid,
                    "page_no": pno,
                    "reason": "UNIT_DIMENSION_ANOMALY",
                    "suspect_text": txt[:180],
                    "confidence_score": 0.46,
                    "severity_score": 0.88,
                    "diagnostic_detail": diag_msg,
                    "bbox": bx,
                    "raw_crop_image_rel_path": rel_crop,
                    "owner_clause_id": card.clause_id,
                    "owner_table_id": None,
                    "alt_candidates": alt_cands,
                }
            )
    return findings


def _try_loopback_vlm_arbiter(
    finding: dict[str, Any],
    *,
    vault_doc_dir: pathlib.Path | None,
    is_mandatory_bold: bool,
) -> str | None:
    """Optional local loopback VLM arbiter (`COMPLIANCE_RAG_VLM_ARBITER_URL` on 127.0.0.1/localhost only)."""
    raw_url = os.environ.get("COMPLIANCE_RAG_VLM_ARBITER_URL", "").strip()
    if not raw_url:
        return None
    parsed = urllib.parse.urlparse(raw_url)
    if parsed.scheme not in ("http", "https") or parsed.hostname not in ("127.0.0.1", "localhost", "::1"):
        return None

    crop_b64 = ""
    rel = str(finding.get("raw_crop_image_rel_path") or "")
    if rel and vault_doc_dir is not None and (vault_doc_dir / rel).is_file():
        crop_b64 = base64.b64encode((vault_doc_dir / rel).read_bytes()).decode("ascii")

    cands = dict(finding.get("alt_candidates") or {})
    prompt_payload = {
        "reason": finding.get("reason"),
        "suspect_text": finding.get("suspect_text"),
        "alt_candidates": cands,
    }
    user_content: list[dict[str, Any]] = [
        {
            "type": "text",
            "text": (
                "Arbiter OCR doubt. Return strict JSON {\"resolved_text\": string, \"confidence\": float}: "
                + json.dumps(prompt_payload, ensure_ascii=False)
            ),
        }
    ]
    if crop_b64:
        user_content.append({"type": "image_url", "image_url": {"url": f"data:image/png;base64,{crop_b64}"}})

    body = json.dumps(
        {
            "model": os.environ.get("COMPLIANCE_RAG_VLM_ARBITER_MODEL", "local-vlm"),
            "temperature": 0.0,
            "messages": [{"role": "user", "content": user_content}],
        },
        ensure_ascii=False,
    ).encode("utf-8")
    host = str(parsed.hostname)
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    req_path = (parsed.path or "/") + (f"?{parsed.query}" if parsed.query else "")
    safe_url = f"{parsed.scheme}://{host}:{port}{req_path}"
    try:
        r = httpx.post(safe_url, content=body, headers={"Content-Type": "application/json"}, timeout=4.0)
        resp_data = r.json()
    except (OSError, ValueError, httpx.HTTPError):
        return None

    raw_msg = ""
    if isinstance(resp_data.get("resolved_text"), str):
        arb = resp_data
    else:
        choices = resp_data.get("choices") or []
        if choices and isinstance(choices[0], dict):
            raw_msg = str((choices[0].get("message") or {}).get("content") or "").strip()
        try:
            arb = json.loads(raw_msg) if raw_msg else {}
        except ValueError:
            return None

    resolved = str(arb.get("resolved_text") or "").strip()
    conf = float(arb.get("confidence") or 0.0)
    if not resolved or conf < 0.88:
        return None
    mech_values = {str(v).strip() for k, v in cands.items() if k != "primary_ocr" and str(v).strip()}
    if is_mandatory_bold and resolved not in mech_values:
        return None
    return resolved


def run_ocr_mechanical_qa_gate(
    *,
    doc_id: str,
    doc_title: str,
    cards: list[CanonicalClauseCard],
    probes: list[SearchProbeChunk],
    existing_alerts: list[OcrAnomalyItem],
    vault_doc_dir: pathlib.Path | None,
    raw_pdf_path: pathlib.Path | None,
) -> tuple[list[OcrAnomalyItem], list[dict[str, Any]]]:
    """Run 5-way mechanical sieves (M1-M4 here; M5 in `ocr_probe.py`) + optional loopback VLM triage."""
    from .hashing import compute_card_normative_digest, infer_deontic_level

    res: dict[str, Any] = {}
    if vault_doc_dir is not None and (vault_doc_dir / "result.json").is_file():
        try:
            res = json.loads((vault_doc_dir / "result.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            res = {}

    card_by_id = {c.clause_id: c for c in cards}
    card_by_path = {c.clause_path: c for c in cards}
    card_by_page: dict[int, CanonicalClauseCard] = {}
    for c in cards:
        card_by_page.setdefault(int((c.locator or {}).get("page") or 1), c)

    raw_rgb_by_page: dict[int, np.ndarray] = {}
    raw_Findings: list[dict[str, Any]] = []

    if res and raw_pdf_path is not None and raw_pdf_path.is_file() and raw_pdf_path.suffix.lower() == ".pdf":
        recon_pdf = (vault_doc_dir / "reconstructed_ocr.pdf") if vault_doc_dir is not None else None
        has_recon = recon_pdf is not None and recon_pdf.is_file()
        diag_map = {
            int(pd.get("page_no") or 1): pd
            for pd in (res.get("pages_meta") or res.get("page_diagnostics") or [])
            if isinstance(pd, dict)
        }
        max_p = max([1, *diag_map.keys()])
        for cl in res.get("clauses") or []:
            for sp in cl.get("page_spans") or []:
                max_p = max(max_p, int(sp.get("page_no") or 1))

        rem_budget = max(0, int(os.environ.get("COMPLIANCE_RAG_QA_MAX_CROPS_PER_DOC", "24")))
        for pno in range(1, max_p + 1):
            p_rgb = render_pdf_page_rgb(raw_pdf_path, pno, scale=1.5)
            if p_rgb is None:
                continue
            pd = diag_map.get(pno, {})
            body_rot = int(pd.get("body_rotation_deg") or 0) % 360
            if body_rot == 90:
                p_rgb = cv2.rotate(p_rgb, cv2.ROTATE_90_COUNTERCLOCKWISE)
            elif body_rot == 180:
                p_rgb = cv2.rotate(p_rgb, cv2.ROTATE_180)
            elif body_rot == 270:
                p_rgb = cv2.rotate(p_rgb, cv2.ROTATE_90_CLOCKWISE)
            raw_rgb_by_page[pno] = p_rgb
            rec_rgb = render_pdf_page_rgb(recon_pdf, pno, scale=1.5) if has_recon and recon_pdf is not None else None
            pmode = str(pd.get("parse_mode") or "NATIVE_TEXT")
            g_ratio = float(pd.get("garble_ratio_before") or 0.0)

            raw_Findings.extend(
                run_sieve_m1_ink_and_glyphs(
                    doc_id=doc_id,
                    page_no=pno,
                    raw_rgb=p_rgb,
                    recon_rgb=rec_rgb,
                    res=res,
                    parse_mode=pmode,
                    garble_ratio_before=g_ratio,
                    vault_doc_dir=vault_doc_dir,
                )
            )
            m2_hits, used = run_sieve_m2_numeric_cross_vote(
                doc_id=doc_id,
                page_no=pno,
                raw_rgb=p_rgb,
                res=res,
                parse_mode=pmode,
                garble_ratio_before=g_ratio,
                vault_doc_dir=vault_doc_dir,
                remaining_budget=rem_budget,
            )
            rem_budget = max(0, rem_budget - used)
            raw_Findings.extend(m2_hits)

    if res:
        raw_Findings.extend(
            run_sieve_m3_table_grid_drift(
                doc_id=doc_id,
                res=res,
                raw_rgb_by_page=raw_rgb_by_page,
                vault_doc_dir=vault_doc_dir,
            )
        )

    raw_Findings.extend(
        run_sieve_m4_unit_and_mojibake(
            doc_id=doc_id,
            cards=cards,
            raw_rgb_by_page=raw_rgb_by_page,
            vault_doc_dir=vault_doc_dir,
        )
    )

    manifest_qa: list[dict[str, Any]] = []
    for ex in existing_alerts:
        manifest_qa.append(
            {
                "alert_id": ex.alert_id,
                "page_no": ex.page_no,
                "reason": ex.reason,
                "suspect_text": ex.suspect_text,
                "confidence_score": ex.confidence_score,
                "bbox": ex.bbox,
                "owner_clause_id": ex.owner_clause_id,
                "owner_table_id": ex.owner_table_id,
                "qa_state": "DOUBT_PENDING",
                "alt_candidates": dict((ex.extensions or {}).get("alt_candidates") or {}),
            }
        )

    new_alerts: list[OcrAnomalyItem] = []
    seen_reason_page_clause = {(a.reason, a.page_no, a.owner_clause_id or "") for a in existing_alerts}

    for fd in raw_Findings:
        raw_cid = str(fd.get("owner_clause_id") or "")
        target_card = (
            card_by_id.get(raw_cid)
            or card_by_path.get(raw_cid)
            or (card_by_page.get(int(fd["page_no"])) if fd["reason"] != "MISSED_INK" else None)
        )
        scoped_cid = target_card.clause_id if target_card is not None else None
        fd["owner_clause_id"] = scoped_cid
        dedup_key = (str(fd["reason"]), int(fd["page_no"]), scoped_cid or str(fd["bbox"]))
        if dedup_key in seen_reason_page_clause:
            continue
        seen_reason_page_clause.add(dedup_key)

        vlm_fixed = _try_loopback_vlm_arbiter(
            fd,
            vault_doc_dir=vault_doc_dir,
            is_mandatory_bold=bool(target_card.is_mandatory_bold) if target_card is not None else False,
        )
        if vlm_fixed and target_card is not None:
            old_body = target_card.body_text
            new_body = old_body.replace(str(fd["suspect_text"]), vlm_fixed, 1) if str(fd["suspect_text"]) in old_body else vlm_fixed
            target_card.body_text = new_body
            target_card.deontic_level = infer_deontic_level(new_body)
            target_card.normative_digest = compute_card_normative_digest(
                new_body,
                deontic_level=target_card.deontic_level,
                is_mandatory_bold=target_card.is_mandatory_bold,
            )
            for pr in probes:
                if pr.clause_id == target_card.clause_id and pr.chunk_id.endswith("::p0"):
                    pr.bm25_body = new_body
                    pr.text_clean = f"{pr.bm25_crumb} {new_body}".strip()
                    pr.deontic_level = target_card.deontic_level
                    pr.normative_digest = target_card.normative_digest
            cands = dict(fd.get("alt_candidates") or {})
            cands["vlm_arbiter"] = vlm_fixed
            manifest_qa.append(
                {
                    **fd,
                    "qa_state": "AUTO_FIXED",
                    "patched_text": vlm_fixed,
                    "alt_candidates": cands,
                }
            )
            continue

        cands = dict(fd.get("alt_candidates") or {})
        ext_payload: dict[str, Any] = {"qa_state": "DOUBT_PENDING", "alt_candidates": cands}
        if fd.get("opcodes"):
            ext_payload["opcodes"] = fd["opcodes"]
        item = OcrAnomalyItem(
            alert_id=str(fd["alert_id"]),
            doc_id=doc_id,
            doc_title=doc_title,
            owner_clause_id=scoped_cid,
            owner_table_id=fd.get("owner_table_id"),
            page_no=int(fd["page_no"]),
            reason=str(fd["reason"]),
            suspect_text=str(fd["suspect_text"]),
            confidence_score=float(fd["confidence_score"]),
            severity_score=float(fd["severity_score"]),
            diagnostic_detail=str(fd["diagnostic_detail"]),
            bbox=list(fd["bbox"]),
            raw_crop_image_rel_path=str(fd.get("raw_crop_image_rel_path") or ""),
            extensions=ext_payload,
        )
        new_alerts.append(item)
        manifest_qa.append({**fd, "qa_state": "DOUBT_PENDING", "alt_candidates": cands})

    return new_alerts, manifest_qa
