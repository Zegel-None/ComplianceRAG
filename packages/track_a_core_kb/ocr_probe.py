# SPDX-License-Identifier: MIT
"""OcrQualityProbe: consumes authoritative `RAG-OCR` / `RAG-Office` `omega-ir` alerts & objective text garble checks.

Eliminates the legacy `0.42` normal-figure false-positive alert bug completely: normal diagrams and
embedded figures extracted by `RAG-OCR` produce ZERO `quality_alerts`.
"""

from __future__ import annotations

import re
import uuid

from contracts.py.enums import OcrQualityFlag
from contracts.py.models import OcrAnomalyItem

from .extractors import RawExtractedDoc

_GARBLE_CHAR_RE = re.compile(r"[\ufffd\u25a1\u25a0\u25c6\u0000-\u0008\u000b\u000c\u000e-\u001f]|[?]{3,}|[乱码⊗⊘]{2,}")
_DOTTED_CLAUSE_RE = re.compile(r"^\s*(\d+\.\d+)\.(\d+)\b")

_UPSTREAM_SEVERITY_BY_REASON: dict[str, tuple[float, str]] = {
    "RED_SEAL_OCCLUSION": (0.90, "检测到红色印章压盖文字，已保留去章前原图切片供人工复核"),
    "BLUE_STAMP_OCCLUSION": (0.88, "检测到蓝/紫色印章压盖文字，已保留原图切片供人工复核"),
    "BLURRY_NUMBER_OR_SYMBOL": (0.86, "检测到数值/量纲/比较符区域低置信度模糊字符，需核对工程限值"),
    "UNRECOVERABLE_GARBLE": (0.92, "检测到损坏字库或不可恢复乱码残差"),
    "FILENAME_METADATA_MISMATCH": (0.76, "外部文件名与正文识别标准号/标题存在差异"),
    "CACHE_STALE_DRIFT": (0.91, "Excel 公式缓存值与 Rust 引擎重算真值不一致（脏缓存漂移）"),
}


def evaluate_ocr_quality(
    extracted: RawExtractedDoc,
    *,
    doc_id: str,
    doc_title: str,
) -> tuple[OcrQualityFlag, float, list[OcrAnomalyItem]]:
    """Collect authoritative upstream alerts + objective garble checks without blocking batch ingestion."""
    alerts: list[OcrAnomalyItem] = []
    seen_alert_ids: set[str] = set()
    alerted_pages_garble: set[int] = set()

    has_authoritative_upstream = extracted.handoff_envelope is not None
    if not has_authoritative_upstream and isinstance(extracted.handoff_payload, dict):
        has_authoritative_upstream = bool(extracted.handoff_payload.get("producer"))

    # 0. Authoritative upstream `omega-ir` alerts from `RAG-OCR` (`alerts_gate`) or `RAG-Office` (`CACHE_STALE_DRIFT`)
    raw_alerts: list[dict[str, object]] = []
    if extracted.handoff_envelope is not None:
        raw_alerts = [al.model_dump(mode="json") for al in extracted.handoff_envelope.alerts]
    elif isinstance(extracted.handoff_payload, dict):
        raw_alerts = list(extracted.handoff_payload.get("alerts") or [])

    for raw_al in raw_alerts:
        aid = str(raw_al.get("alert_id") or f"al_{uuid.uuid4().hex[:10]}")
        if aid in seen_alert_ids:
            continue
        seen_alert_ids.add(aid)
        reason = str(raw_al.get("reason") or "LOW_OCR_CONFIDENCE")
        default_sev, default_diag = _UPSTREAM_SEVERITY_BY_REASON.get(
            reason, (0.78, f"上游解析引擎质检告警 ({reason})")
        )
        raw_pno = raw_al.get("page_no")
        pno = max(1, int(raw_pno)) if isinstance(raw_pno, (int, float, str)) and str(raw_pno).strip() else 1
        if reason in ("UNRECOVERABLE_GARBLE", "LOW_CHAR_CONFIDENCE_GARBLE"):
            alerted_pages_garble.add(pno)
        bbox_raw = raw_al.get("bbox")
        bbox = [float(v) for v in bbox_raw[:4]] if isinstance(bbox_raw, list) and len(bbox_raw) >= 4 else [0.1, 0.1, 0.9, 0.3]
        raw_conf = raw_al.get("confidence_score")
        conf_val = float(raw_conf) if isinstance(raw_conf, (int, float, str)) and str(raw_conf).strip() else 0.45
        raw_sev = raw_al.get("severity_score")
        sev_val = float(raw_sev) if isinstance(raw_sev, (int, float, str)) and str(raw_sev).strip() else default_sev
        alerts.append(
            OcrAnomalyItem(
                alert_id=aid,
                doc_id=doc_id,
                doc_title=doc_title,
                owner_clause_id=str(raw_al["owner_clause_id"]) if raw_al.get("owner_clause_id") else None,
                owner_table_id=str(raw_al["owner_table_id"]) if raw_al.get("owner_table_id") else None,
                page_no=pno,
                reason=reason,
                suspect_text=str(raw_al.get("suspect_text") or ""),
                confidence_score=conf_val,
                severity_score=sev_val,
                diagnostic_detail=str(raw_al.get("diagnostic_detail") or default_diag),
                bbox=bbox,
                raw_crop_image_rel_path=str(raw_al.get("raw_crop_image_rel_path") or ""),
            )
        )

    # 1. Explicit `[OCR_IMAGE_BOX]` test markers (only set in Markdown/text fixtures) & literal garble characters
    prev_sec_prefix: str | None = None
    prev_sec_num: int | None = None

    for blk in extracted.blocks:
        if blk.is_image_box:
            # Only explicit `[OCR_IMAGE_BOX]` markers in text fixtures set `is_image_box=True`;
            # real PDF figures from RAG-OCR are extracted into `extracted.figures` (0 false positives!).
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
                    diagnostic_detail=f"第 {blk.page_no} 页检测到疑似被误切为图片的条文区域",
                    bbox=blk.bbox,
                )
            )
            continue

        txt = blk.text.strip()
        if not txt:
            continue

        garble_hits = len(_GARBLE_CHAR_RE.findall(txt))
        garble_ratio = garble_hits / max(len(txt), 1)
        if blk.page_no not in alerted_pages_garble and (
            garble_hits >= 2
            or garble_ratio >= 0.04
            or (not has_authoritative_upstream and blk.char_confidence < 0.65)
        ):
            alerted_pages_garble.add(blk.page_no)
            conf = round(max(0.1, min(blk.char_confidence, 1.0 - garble_ratio * 4.0, 0.55)), 3)
            alerts.append(
                OcrAnomalyItem(
                    alert_id=f"al_{doc_id}_p{blk.page_no}_{uuid.uuid4().hex[:6]}",
                    doc_id=doc_id,
                    doc_title=doc_title,
                    page_no=max(1, blk.page_no),
                    reason="LOW_CHAR_CONFIDENCE_GARBLE",
                    suspect_text=txt[:160],
                    confidence_score=conf,
                    severity_score=round(min(0.95, 0.65 + garble_ratio * 3.0), 3),
                    diagnostic_detail=f"第 {blk.page_no} 页存在低置信度字符或乱码残差 (garble_hits={garble_hits})",
                    bbox=blk.bbox,
                )
            )

        # 2. Dotted clause numbering sequence gap check ONLY for raw non-upstream text/markdown files
        if not has_authoritative_upstream:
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

    # 3. Table grid closure integrity (for non-closed Markdown tables)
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
