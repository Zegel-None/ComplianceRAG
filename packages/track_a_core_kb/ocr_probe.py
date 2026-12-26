# SPDX-License-Identifier: MIT
"""OcrQualityProbe: consumes authoritative `RAG-OCR` / `RAG-Office` `omega-ir` alerts & objective text garble checks.

Eliminates the legacy `0.42` normal-figure false-positive alert bug completely: normal diagrams and
embedded figures extracted by `RAG-OCR` produce ZERO `quality_alerts`.
"""

from __future__ import annotations

import re
import uuid
from typing import Any

from contracts.py.enums import OcrQualityFlag
from contracts.py.models import OcrAnomalyItem

from .extractors import RawExtractedDoc

_GARBLE_CHAR_RE = re.compile(r"[\ufffd\u25a1\u25a0\u25c6\u0000-\u0008\u000b\u000c\u000e-\u001f]|[?]{3,}|[乱码⊗⊘]{2,}")
_DOTTED_CLAUSE_RE = re.compile(r"^\s*(\d+\.\d+)\.(\d+)\b")
_UPSTREAM_NUM_RE = re.compile(r"^(?:([A-Z])\.(\d+(?:\.\d+)*)|(\d+\.\d+(?:\.\d+)*))$")
_REF_MENTION_NUM_RE = re.compile(r"(?:表|图|Table|Fig\.?|Figure)\s*([A-Z]?\.?\d+(?:[.-]\d+)*)", re.IGNORECASE)

_UPSTREAM_SEVERITY_BY_REASON: dict[str, tuple[float, str]] = {
    "RED_SEAL_OCCLUSION": (0.90, "检测到红色印章压盖文字，已保留去章前原图切片供人工复核"),
    "BLUE_STAMP_OCCLUSION": (0.88, "检测到蓝/紫色印章压盖文字，已保留原图切片供人工复核"),
    "BLURRY_NUMBER_OR_SYMBOL": (0.86, "检测到数值/量纲/比较符区域低置信度模糊字符，需核对工程限值"),
    "UNRECOVERABLE_GARBLE": (0.92, "检测到损坏字库或不可恢复乱码残差"),
    "FILENAME_METADATA_MISMATCH": (0.76, "外部文件名与正文识别标准号/标题存在差异"),
    "CACHE_STALE_DRIFT": (0.91, "Excel 公式缓存值与 Rust 引擎重算真值不一致（脏缓存漂移）"),
    "MISSED_INK": (0.89, "原图存在未落入任何识别框的文字墨迹孤岛（疑似漏识段落/注脚）"),
    "GLYPH_MISMATCH": (0.87, "高危比较符/上下标区域原图与矢量重建字形像素比对异常"),
    "NUMERIC_DISAGREEMENT": (0.91, "主副 OCR 引擎在数值、小数点或比较符上存在识别分歧"),
    "TABLE_GRID_DRIFT": (0.84, "表格结构单元格序列与 HTML/物理网格交叉点不一致"),
    "UNIT_DIMENSION_ANOMALY": (0.88, "物理化学量纲畸变或编码乱码（如指数丢失、单位不闭合）"),
    "CLAUSE_SEQUENCE_GAP": (0.82, "同层级连续条号存在断号，疑似整条漏识"),
    "BROKEN_INTERNAL_REF": (0.79, "正文引用的内部图表编号在文档资产列表中缺失"),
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

    # 2b. Sieve M5: Upstream structured clause sequence gap & internal table/figure reference integrity
    if has_authoritative_upstream:
        alerts.extend(_evaluate_upstream_structural_sieve(extracted, doc_id=doc_id, doc_title=doc_title))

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


def _evaluate_upstream_structural_sieve(
    extracted: RawExtractedDoc,
    *,
    doc_id: str,
    doc_title: str,
) -> list[OcrAnomalyItem]:
    """Sieve M5 on upstream structured `clauses` (partitioned by zone/prefix) & `cross_references`."""
    import json

    out: list[OcrAnomalyItem] = []
    raw_res: dict[str, Any] = {}
    if extracted.asset_dir is not None and (extracted.asset_dir / "result.json").is_file():
        try:
            raw_res = json.loads((extracted.asset_dir / "result.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raw_res = {}

    # 1) Partitioned clause numbering gap check (NORMATIVE_BODY vs ANNEX_X; skips BACK_COMMENTARY)
    clauses_list: list[dict[str, Any]] = []
    raw_clauses = raw_res.get("clauses")
    if isinstance(raw_clauses, list):
        clauses_list = [c for c in raw_clauses if isinstance(c, dict)]
    elif extracted.handoff_envelope is not None:
        clauses_list = [c.model_dump(mode="json") for c in extracted.handoff_envelope.clauses]

    last_num_by_scope: dict[tuple[str, str], int] = {}
    in_commentary = False
    for cl in clauses_list:
        role = str(cl.get("legal_section_role") or "NORMATIVE_BODY").upper()
        txt = str(cl.get("plain_text") or cl.get("body_text") or "").strip()
        cnum = str(cl.get("clause_number") or cl.get("clause_path") or "").strip()
        if "条文说明" in txt and len(txt) <= 30:
            in_commentary = True
        if in_commentary or role in ("BACK_COMMENTARY", "PREAMBLE_META", "TOC_INDEX"):
            continue
        m_num = _UPSTREAM_NUM_RE.match(cnum)
        if not m_num:
            continue
        if m_num.group(1):
            zone = f"ANNEX_{m_num.group(1)}"
            parts = [m_num.group(1), *m_num.group(2).split(".")]
        else:
            zone = "NORMATIVE_BODY"
            parts = m_num.group(3).split(".")
        if len(parts) < 2 or not parts[-1].isdigit():
            continue
        prefix = ".".join(parts[:-1])
        cur_idx = int(parts[-1])
        scope_key = (zone, prefix)
        prev_idx = last_num_by_scope.get(scope_key)
        raw_spans = cl.get("page_spans")
        spans = raw_spans if isinstance(raw_spans, list) else []
        sp0 = spans[0] if spans and isinstance(spans[0], dict) else {}
        pno = max(1, int(sp0.get("page_no") or cl.get("page_no") or 1))
        bx_raw = sp0.get("bbox_norm") or cl.get("bbox")
        bx = [float(v) for v in bx_raw[:4]] if isinstance(bx_raw, list) and len(bx_raw) >= 4 else [0.1, 0.1, 0.9, 0.22]
        if prev_idx is not None and cur_idx > prev_idx + 1 and (cur_idx - prev_idx) <= 5:
            missing = f"{prefix}.{prev_idx + 1}"
            out.append(
                OcrAnomalyItem(
                    alert_id=f"al_{doc_id}_gap_{missing.replace('.', '_')}_{uuid.uuid4().hex[:4]}",
                    doc_id=doc_id,
                    doc_title=doc_title,
                    owner_clause_id=cnum or None,
                    page_no=pno,
                    reason="CLAUSE_SEQUENCE_GAP",
                    suspect_text=f"{cnum} {txt[:90]}".strip(),
                    confidence_score=0.48,
                    severity_score=0.82,
                    diagnostic_detail=f"检测到上游结构化条号断号：同分区连续编号缺失 {missing}",
                    bbox=bx,
                )
            )
        if prev_idx is None or cur_idx > prev_idx:
            last_num_by_scope[scope_key] = cur_idx

    # 2) Internal table / figure cross-reference target existence check
    xrefs = raw_res.get("cross_references")
    if isinstance(xrefs, list) and xrefs:
        known_table_ids: set[str] = set()
        known_table_nums: set[str] = set()
        for tb in (raw_res.get("tables") or []) if isinstance(raw_res.get("tables"), list) else []:
            if isinstance(tb, dict):
                if tb.get("table_id"):
                    known_table_ids.add(str(tb["table_id"]))
                tnum = str(tb.get("table_number") or "").strip()
                if tnum:
                    known_table_nums.add(tnum.lstrip("表Table ").strip())
                m_cap = _REF_MENTION_NUM_RE.search(str(tb.get("caption") or ""))
                if m_cap:
                    known_table_nums.add(m_cap.group(1))
        known_fig_ids: set[str] = set()
        known_fig_nums: set[str] = set()
        for fg in (raw_res.get("figures") or []) if isinstance(raw_res.get("figures"), list) else []:
            if isinstance(fg, dict):
                if fg.get("figure_id"):
                    known_fig_ids.add(str(fg["figure_id"]))
                m_fcap = _REF_MENTION_NUM_RE.search(str(fg.get("caption_or_inner_labels") or ""))
                if m_fcap:
                    known_fig_nums.add(m_fcap.group(1))

        clause_page_bbox: dict[str, tuple[int, list[float]]] = {}
        for cl in clauses_list:
            cid = str(cl.get("clause_id") or "")
            cnum = str(cl.get("clause_number") or "")
            raw_spans = cl.get("page_spans")
            spans = raw_spans if isinstance(raw_spans, list) else []
            sp0 = spans[0] if spans and isinstance(spans[0], dict) else {}
            pno = max(1, int(sp0.get("page_no") or 1))
            bx_raw = sp0.get("bbox_norm")
            bx = [float(v) for v in bx_raw[:4]] if isinstance(bx_raw, list) and len(bx_raw) >= 4 else [0.1, 0.1, 0.9, 0.22]
            if cid:
                clause_page_bbox[cid] = (pno, bx)
            if cnum:
                clause_page_bbox[cnum] = (pno, bx)

        seen_missing_mentions: set[tuple[str, str]] = set()
        for xr in xrefs:
            if not isinstance(xr, dict):
                continue
            rtype = str(xr.get("ref_type") or "")
            if rtype not in ("REFERS_INTERNAL_TABLE", "REFERS_INTERNAL_FIGURE"):
                continue
            tgt_id = str(xr.get("target_internal_id") or "").strip()
            mention = str(xr.get("raw_mention") or "").strip()
            m_num = _REF_MENTION_NUM_RE.search(mention)
            ref_num = m_num.group(1) if m_num else ""
            if rtype == "REFERS_INTERNAL_TABLE":
                if (tgt_id and tgt_id in known_table_ids) or (ref_num and ref_num in known_table_nums):
                    continue
            else:
                if (tgt_id and tgt_id in known_fig_ids) or (ref_num and ref_num in known_fig_nums):
                    continue
            src_cid = str(xr.get("source_clause_id") or "")
            dedup_k = (src_cid, mention or tgt_id)
            if dedup_k in seen_missing_mentions:
                continue
            seen_missing_mentions.add(dedup_k)
            pno, bx = clause_page_bbox.get(src_cid, (1, [0.1, 0.1, 0.9, 0.22]))
            out.append(
                OcrAnomalyItem(
                    alert_id=f"al_{doc_id}_xref_{uuid.uuid4().hex[:6]}",
                    doc_id=doc_id,
                    doc_title=doc_title,
                    owner_clause_id=src_cid or None,
                    page_no=pno,
                    reason="BROKEN_INTERNAL_REF",
                    suspect_text=mention or tgt_id,
                    confidence_score=0.52,
                    severity_score=0.79,
                    diagnostic_detail=f"内部引用悬空：未找到与 {mention or tgt_id!r} 匹配的图表资产",
                    bbox=bx,
                )
            )

    return out
