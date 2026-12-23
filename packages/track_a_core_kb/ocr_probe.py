# SPDX-License-Identifier: MIT
"""OcrQualityProbe: 4-metric objective OCR quality probe & non-blocking quality_alerts generator."""

from __future__ import annotations

import re
import uuid

from contracts.py.enums import OcrQualityFlag
from contracts.py.models import OcrAnomalyItem

from .extractors import RawExtractedDoc

_GARBLE_CHAR_RE = re.compile(r"[\ufffd\u25a1\u25a0\u25c6\u0000-\u0008\u000b\u000c\u000e-\u001f]|[?]{3,}|[乱码⊗⊘]{2,}")
_DOTTED_CLAUSE_RE = re.compile(r"^\s*(\d+\.\d+)\.(\d+)\b")


def evaluate_ocr_quality(
    extracted: RawExtractedDoc,
    *,
    doc_id: str,
    doc_title: str,
) -> tuple[OcrQualityFlag, float, list[OcrAnomalyItem]]:
    """Run objective OCR quality checks across pages without blocking ingestion."""
    alerts: list[OcrAnomalyItem] = []

    # 0. Preserve any upstream omega-ir alerts in handoff_payload
    if isinstance(extracted.handoff_payload, dict):
        for raw_al in extracted.handoff_payload.get("alerts", []):
            alerts.append(
                OcrAnomalyItem(
                    alert_id=str(raw_al.get("alert_id") or f"al_{uuid.uuid4().hex[:10]}"),
                    doc_id=doc_id,
                    doc_title=doc_title,
                    owner_clause_id=raw_al.get("owner_clause_id"),
                    owner_table_id=raw_al.get("owner_table_id"),
                    page_no=max(1, int(raw_al.get("page_no", 1))),
                    reason=str(raw_al.get("reason", "LOW_OCR_CONFIDENCE")),
                    suspect_text=str(raw_al.get("suspect_text", "")),
                    confidence_score=float(raw_al.get("confidence_score", 0.4)),
                    severity_score=float(raw_al.get("severity_score", 0.75)),
                    diagnostic_detail=str(raw_al.get("diagnostic_detail", "Upstream OCR alert")),
                    bbox=list(raw_al.get("bbox", [0.1, 0.1, 0.9, 0.3])),
                    raw_crop_image_rel_path=str(raw_al.get("raw_crop_image_rel_path", "")),
                )
            )

    figure_pages_with_explicit_caption = {
        b.page_no
        for b in extracted.blocks
        if not b.is_image_box and re.search(r"(?:^|\s)(?:图|Figure|Fig\.)\s*\d+", b.text, re.IGNORECASE)
    }

    # 1. Per-block garble ratio (char_conf_p10) & suspected miscut text-as-image residual
    prev_sec_prefix: str | None = None
    prev_sec_num: int | None = None

    for blk in extracted.blocks:
        if blk.is_image_box:
            # Image box without figure caption or with explicit low confidence -> suspected miscut text
            if blk.page_no not in figure_pages_with_explicit_caption or blk.char_confidence < 0.6:
                alerts.append(
                    OcrAnomalyItem(
                        alert_id=f"al_{doc_id}_p{blk.page_no}_{uuid.uuid4().hex[:6]}",
                        doc_id=doc_id,
                        doc_title=doc_title,
                        page_no=max(1, blk.page_no),
                        reason="SUSPECTED_TEXT_MISCUT_AS_IMAGE",
                        suspect_text=blk.text[:160],
                        confidence_score=round(min(blk.char_confidence, 0.45), 3),
                        severity_score=0.88,
                        diagnostic_detail=f"第 {blk.page_no} 页检测到无图题高墨迹图片框，疑似局部条文文字被误切为图片",
                        bbox=blk.bbox,
                    )
                )
            continue

        txt = blk.text.strip()
        if not txt:
            continue
        garble_hits = len(_GARBLE_CHAR_RE.findall(txt))
        garble_ratio = garble_hits / max(len(txt), 1)
        if garble_hits >= 2 or garble_ratio >= 0.04 or blk.char_confidence < 0.65:
            conf = round(max(0.1, min(blk.char_confidence, 1.0 - garble_ratio * 4.0)), 3)
            alerts.append(
                OcrAnomalyItem(
                    alert_id=f"al_{doc_id}_p{blk.page_no}_{uuid.uuid4().hex[:6]}",
                    doc_id=doc_id,
                    doc_title=doc_title,
                    page_no=max(1, blk.page_no),
                    reason="LOW_CHAR_CONFIDENCE_GARBLE",
                    suspect_text=txt[:160],
                    confidence_score=conf,
                    severity_score=round(min(0.95, 0.6 + garble_ratio * 3.0), 3),
                    diagnostic_detail=f"第 {blk.page_no} 页存在低置信度字符或乱码残差 (garble_hits={garble_hits})",
                    bbox=blk.bbox,
                )
            )

        # 2. Dotted clause numbering sequence gap check (e.g. 3.4.1 -> 3.4.3)
        for ln in txt.splitlines():
            m_cl = _DOTTED_CLAUSE_RE.match(ln)
            if m_cl:
                sec_prefix, sec_num = m_cl.group(1), int(m_cl.group(2))
                if prev_sec_prefix == sec_prefix and prev_sec_num is not None and sec_num > prev_sec_num + 1:
                    missing = f"{sec_prefix}.{prev_sec_num + 1}"
                    alerts.append(
                        OcrAnomalyItem(
                            alert_id=f"al_{doc_id}_gap_{missing.replace('.', '_')}_{uuid.uuid4().hex[:4]}",
                            doc_id=doc_id,
                            doc_title=doc_title,
                            page_no=max(1, blk.page_no),
                            reason="CLAUSE_SEQUENCE_GAP",
                            suspect_text=ln[:120],
                            confidence_score=0.48,
                            severity_score=0.82,
                            diagnostic_detail=f"检测到连续条号断号：疑似漏识条文 {missing}",
                            bbox=blk.bbox,
                        )
                    )
                prev_sec_prefix, prev_sec_num = sec_prefix, sec_num

    # 3. Table grid closure integrity
    for tbl in extracted.tables:
        if not tbl.grid_closed:
            alerts.append(
                OcrAnomalyItem(
                    alert_id=f"al_{doc_id}_{tbl.table_id}",
                    doc_id=doc_id,
                    doc_title=doc_title,
                    owner_table_id=tbl.table_id,
                    page_no=max(1, tbl.page_no),
                    reason="BROKEN_TABLE_GRID",
                    suspect_text=tbl.caption,
                    confidence_score=0.52,
                    severity_score=0.72,
                    diagnostic_detail=f"第 {tbl.page_no} 页表格 {tbl.caption} 行列网格未闭合",
                    bbox=tbl.bbox,
                )
            )

    if not alerts:
        return OcrQualityFlag.AUTO_PASSED, 1.0, []
    min_conf = min(a.confidence_score for a in alerts)
    score = round(max(0.15, min(0.89, min_conf)), 3)
    return OcrQualityFlag.LOW_CONFIDENCE_WARN, score, alerts
