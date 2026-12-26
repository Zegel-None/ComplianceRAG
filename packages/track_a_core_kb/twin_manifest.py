# SPDX-License-Identifier: MIT
"""1:1 OCR Twin Semantic Manifest builder (`ocr_twin_manifest.json`) & hotfix state sync."""

from __future__ import annotations

import json
import pathlib
import re
from typing import Any

from .twin_pdf_provenance import (
    CAPTION_LINE_RE,
    CHAPTER_HEAD_LINE_RE,
    EQ_LINE_RE,
    PROVISO_LINE_RE,
    ReconPageAtoms,
    bbox_containment,
    box_area,
    clamp_box,
    cluster_touching_boxes,
    extract_recon_pdf_atoms_by_page,
    from_upright,
    segment_upright_lines_into_blocks,
    to_upright,
    union_boxes,
)

SEMANTIC_KINDS = (
    "H1_CHAPTER",
    "H2_SECTION",
    "BODY_CLAUSE",
    "PROVISO_NOTE",
    "TABLE_GRID",
    "FORMULA_EXPR",
    "FIGURE_ASSET",
    "HEADER_NOISE",
)

_PROVISO_RE = re.compile(r"^(?:注\s*\d*\s*[：:]|表注\s*[：:]|说明\s*[：:]|示例\s*\d*\s*[：:]|但(?:书|下列|符合).*?(?:除外|不在此限))")
_LATEX_RE = re.compile(r"\$\$(.+?)\$\$|\\(?:frac|sum|sqrt|int|alpha|beta|gamma|Delta|times|leq|geq)\b", re.DOTALL)
_EQ_NUM_RE = re.compile(
    r"(?:[=≈≤≥].*[（(][A-Z]?\d+(?:[.-]\d+)*[)）]\s*$|按式\s*[（(][A-Z]?\d+(?:[.-]\d+)*[)）]|[…\.]{2,}\s*[（(][A-Z]?\d+(?:[.-]\d+)*[)）]|\n\s*式中[：:])"
)
_HEADER_META_RE = re.compile(
    r"^(?:ICS\b|CCS\b|中华人民共和国|国家市场监督|中国国家标准|GB[/／\s_]*T?\s*\d|[—\-\s]*(?:\d{1,4}|[IVXLCDM]{1,7})[—\-\s]*$)",
    re.IGNORECASE,
)
_H2_NUM_RE = re.compile(r"^(?:[A-ZＡ-Ｚ]|[1-9１-９]\d*)[.．]\d+$")
_H1_HEAD_RE = re.compile(r"^(?:第[一二三四五六七八九十百\d]+[章篇]|附录\s*[A-ZＡ-Ｚ]\b|前\s*言$|引\s*言$)")


def _bbox_iou(a: list[float], b: list[float]) -> float:
    if len(a) < 4 or len(b) < 4:
        return 0.0
    ix0, iy0 = max(float(a[0]), float(b[0])), max(float(a[1]), float(b[1]))
    ix1, iy1 = min(float(a[2]), float(b[2])), min(float(a[3]), float(b[3]))
    inter = max(0.0, ix1 - ix0) * max(0.0, iy1 - iy0)
    if inter <= 0.0:
        return 0.0
    area_a = max(1e-6, (float(a[2]) - float(a[0])) * (float(a[3]) - float(a[1])))
    area_b = max(1e-6, (float(b[2]) - float(b[0])) * (float(b[3]) - float(b[1])))
    return inter / max(1e-6, area_a + area_b - inter)


def classify_clause_semantic_kind(cl: dict[str, Any], seg_text: str, bbox: list[float]) -> tuple[str, str]:
    """Map a `result.json` clause span to one of the 8 standard `semantic_kind` enums + optional `latex_source`."""
    node_type = str(cl.get("node_type") or "").upper()
    role = str(cl.get("legal_section_role") or "").upper()
    cnum = str(cl.get("clause_number") or "").strip()
    rich = str(cl.get("rich_content_html_or_md") or seg_text)
    clean = seg_text.strip()

    first_line = clean.splitlines()[0].strip() if clean else ""
    norm_cnum = cnum.replace("．", ".")
    if len(bbox) >= 4 and (float(bbox[3]) <= 0.108 or float(bbox[1]) >= 0.892) and len(clean) <= 64 and not norm_cnum:
        return "HEADER_NOISE", ""
    if role == "PREAMBLE_META" and not norm_cnum and (
        (len(bbox) >= 4 and (float(bbox[3]) <= 0.12 or float(bbox[1]) >= 0.88))
        or bool(_HEADER_META_RE.match(clean))
    ):
        return "HEADER_NOISE", ""
    if node_type == "FORMULA" or (len(clean) <= 180 and (_LATEX_RE.search(rich) or _EQ_NUM_RE.search(clean) or EQ_LINE_RE.search(clean))):
        m_tex = re.search(r"\$\$(.+?)\$\$", rich, re.DOTALL)
        latex_src = m_tex.group(1).strip() if m_tex else clean
        return "FORMULA_EXPR", latex_src
    if node_type == "SECTION_HEADER":
        if "." not in norm_cnum and (norm_cnum or _H1_HEAD_RE.match(first_line) or not cl.get("parent_clause_id")):
            if len(clean) <= 80:
                return "H1_CHAPTER", ""
        elif len(clean) <= 80:
            return "H2_SECTION", ""
    if _H1_HEAD_RE.match(first_line) and len(clean) <= 48:
        return "H1_CHAPTER", ""
    if (_H2_NUM_RE.match(norm_cnum) or CHAPTER_HEAD_LINE_RE.match(first_line)) and len(clean) <= 45 and not clean.endswith(("。", "；", ";", "：", ":")):
        return "H1_CHAPTER" if "." not in norm_cnum and not re.match(r"^\d+\.\d+", first_line) else "H2_SECTION", ""
    if _PROVISO_RE.search(clean) or PROVISO_LINE_RE.search(clean) or CAPTION_LINE_RE.match(first_line):
        return "PROVISO_NOTE", ""
    return "BODY_CLAUSE", ""


def _is_clause_mandatory_bold(cl: dict[str, Any]) -> bool:
    style = cl.get("style_and_legal_force")
    if not isinstance(style, dict):
        return bool(cl.get("is_mandatory_bold", False))
    if bool(style.get("is_mandatory_bold")) or style.get("bold_semantic_type") == "MANDATORY_STRICT_CLAUSE":
        return True
    spans = style.get("bold_char_spans")
    return bool(isinstance(spans, list) and len(spans) > 0 and int(style.get("modal_severity_level") or 0) >= 4)


def _recompute_manifest_summary(manifest: dict[str, Any]) -> dict[str, Any]:
    total_boxes = 0
    doubt_pending = 0
    auto_fixed = 0
    human_verified = 0
    doubt_pages: list[int] = []
    for pg in manifest.get("pages") or []:
        p_doubt = 0
        p_auto = 0
        for bx in pg.get("boxes") or []:
            total_boxes += 1
            st = str(bx.get("qa_state") or "CLEAN")
            if st == "DOUBT_PENDING":
                doubt_pending += 1
                p_doubt += 1
            elif st == "AUTO_FIXED":
                auto_fixed += 1
                p_auto += 1
            elif st == "HUMAN_VERIFIED":
                human_verified += 1
        pg["doubt_count"] = p_doubt
        pg["auto_fixed_count"] = p_auto
        pg["has_doubt"] = p_doubt > 0
        if p_doubt > 0:
            doubt_pages.append(int(pg.get("page_no") or 1))
    manifest["summary"] = {
        "total_boxes": total_boxes,
        "doubt_pending_count": doubt_pending,
        "auto_fixed_count": auto_fixed,
        "human_verified_count": human_verified,
        "doubt_pages": sorted(set(doubt_pages)),
    }
    return manifest


def extract_semantic_overlays_for_page(
    res: dict[str, Any],
    page_no: int,
    *,
    doc_id: str,
    qa_entries: list[dict[str, Any]] | None = None,
    recon_pdf_path: pathlib.Path | None = None,
    recon_page_atoms: ReconPageAtoms | None = None,
) -> list[dict[str, Any]]:
    """Extract 8-kind semantic `OverlayBox` items + 1-to-1 QA state for `page_no`."""
    overlays: list[dict[str, Any]] = []
    seen_keys: set[tuple[tuple[float, ...], str]] = set()

    meta_list = res.get("pages_meta") or res.get("page_diagnostics") or []
    pm_map = {int(m.get("page_no") or 1): m for m in meta_list if isinstance(m, dict)}
    rot_deg = int((pm_map.get(page_no) or {}).get("body_rotation_deg") or 0) % 360

    atoms = recon_page_atoms
    if atoms is None and recon_pdf_path is not None and recon_pdf_path.is_file():
        atoms = extract_recon_pdf_atoms_by_page(recon_pdf_path, {page_no: rot_deg}).get(page_no)

    def _push(
        bbox_raw: Any,
        text: str,
        conf: float | None,
        semantic_kind: str,
        *,
        clause_id: str | None = None,
        clause_path: str = "",
        table_id: str | None = None,
        is_mandatory_bold: bool = False,
        latex_source: str = "",
        default_clean: bool = True,
    ) -> None:
        clean_txt = text.strip()
        if not clean_txt or not isinstance(bbox_raw, list) or len(bbox_raw) < 4:
            return
        bx = clamp_box([float(v) for v in bbox_raw[:4]])
        if bx[2] - bx[0] <= 0.0005 or bx[3] - bx[1] <= 0.0005:
            return
        dedup = (tuple(bx), semantic_kind)
        if dedup in seen_keys:
            return
        seen_keys.add(dedup)
        qa_state = "CLEAN" if default_clean else "DOUBT_PENDING"
        qa_reasons = [] if default_clean else ["LOW_OCR_CONFIDENCE"]
        alt_cands = {} if default_clean else {"primary_ocr": clean_txt}
        overlays.append(
            {
                "clause_id": clause_id,
                "owner_clause_id": clause_id,
                "owner_table_id": table_id,
                "clause_path": clause_path,
                "text": clean_txt,
                "body_text": clean_txt,
                "bbox": bx,
                "confidence": round(float(conf), 4) if conf is not None else None,
                "locator": {"page": page_no, "bbox": bx, "rot": rot_deg},
                "semantic_kind": semantic_kind,
                "is_mandatory_bold": bool(is_mandatory_bold),
                "qa_state": qa_state,
                "qa_reasons": qa_reasons,
                "alert_id": None,
                "alt_candidates": alt_cands,
                "latex_source": latex_source,
            }
        )

    # 1) Tables: ONE outer `TABLE_GRID` box per genuine table on `page_no` (demote false borderless table over figure)
    valid_table_boxes: list[list[float]] = []
    demoted_table_cells: list[dict[str, Any]] = []
    for tb in res.get("tables") or []:
        if page_no not in (tb.get("spanned_pages") or []):
            continue
        tid = str(tb.get("table_id") or "")
        t_label = f"table/{tb.get('table_number') or tid}".rstrip("/")
        cells_on_pg = [
            c
            for c in (tb.get("cells") or [])
            if int(c.get("page_no") or 0) == page_no and isinstance(c.get("bbox_norm"), list) and len(c["bbox_norm"]) >= 4
        ]
        span_boxes = [
            sp["bbox_norm"]
            for sp in (tb.get("page_spans") or [])
            if int(sp.get("page_no") or 0) == page_no and isinstance(sp.get("bbox_norm"), list) and len(sp["bbox_norm"]) >= 4
        ]
        base_boxes = [c["bbox_norm"] for c in cells_on_pg] or span_boxes
        if not base_boxes and isinstance(tb.get("bbox_norm"), list) and len(tb["bbox_norm"]) >= 4 and len(tb.get("spanned_pages") or []) == 1:
            base_boxes = [tb["bbox_norm"]]
        if not base_boxes:
            continue
        tb_box = union_boxes(base_boxes)

        if atoms is not None:
            grid_paths = [
                pb
                for pb in atoms.path_boxes
                if bbox_containment(pb, [tb_box[0] - 0.02, tb_box[1] - 0.02, tb_box[2] + 0.02, tb_box[3] + 0.02]) >= 0.70
                and ((pb[2] - pb[0]) >= 0.06 or (pb[3] - pb[1]) >= 0.03)
            ]
            overlaps_major_img = any(
                box_area(ib) >= 0.008 and bbox_containment(ib, tb_box) >= 0.35 for ib in atoms.img_boxes
            )
            if not grid_paths and overlaps_major_img:
                demoted_table_cells.extend(cells_on_pg)
                continue
            if grid_paths:
                tb_box = union_boxes([tb_box, *grid_paths])

        valid_table_boxes.append(tb_box)
        preview_cells = [str(c.get("text") or "").strip() for c in cells_on_pg if str(c.get("text") or "").strip()]
        tb_summary = str(tb.get("caption") or "").strip()
        if preview_cells:
            head_preview = " | ".join(preview_cells[:8])
            tb_summary = f"{tb_summary}\n{head_preview}".strip() if tb_summary else head_preview
        _push(tb_box, tb_summary or t_label, 0.97, "TABLE_GRID", clause_path=t_label, table_id=tid)
        for cell in cells_on_pg:
            if str(cell.get("confidence_status") or "VERIFIED_CLEAN") != "VERIFIED_CLEAN":
                _push(
                    cell.get("bbox_norm"),
                    str(cell.get("text") or t_label),
                    0.54,
                    "TABLE_GRID",
                    clause_path=t_label,
                    table_id=tid,
                    default_clean=False,
                )
        for fn in tb.get("footnotes") or []:
            if int(fn.get("page_no") or 0) == page_no:
                fn_txt = f"{fn.get('marker') or ''} {fn.get('text') or ''}".strip()
                _push(fn.get("bbox_norm"), fn_txt, 0.95, "PROVISO_NOTE", clause_path=f"{t_label}/note", table_id=tid)

    # 2) Figures & 2D Diagrams: reconcile `res["figures"]` with actual stitched PDF image & diagram path atoms
    figure_boxes: list[list[float]] = []
    res_figs = [
        fg
        for fg in (res.get("figures") or [])
        if int(fg.get("page_no") or 0) == page_no and isinstance(fg.get("bbox_norm"), list) and len(fg["bbox_norm"]) >= 4
    ]
    if atoms is not None and (atoms.img_boxes or atoms.path_boxes):
        diag_paths: list[list[float]] = []
        for pb in atoms.path_boxes:
            if any(bbox_containment(pb, tb) >= 0.65 for tb in valid_table_boxes):
                continue
            ub = to_upright(pb, rot_deg)
            uw, uh = ub[2] - ub[0], ub[3] - ub[1]
            if uh <= 0.006 and (ub[3] <= 0.116 or ub[1] >= 0.884):
                continue
            if uh <= 0.005 and uw <= 0.048:
                continue
            diag_paths.append(pb)

        clustered_diag_paths = [
            cb for cb in cluster_touching_boxes(diag_paths, pad=0.006) if box_area(cb) >= 0.0025
        ]
        stitched_fig_clusters = cluster_touching_boxes([*atoms.img_boxes, *clustered_diag_paths], pad=0.0035)
        auto_fig_seq = 1
        for fbx in stitched_fig_clusters:
            best_idx = -1
            best_score = 0.0
            for r_idx, fg in enumerate(res_figs):
                rf_bx = clamp_box(fg["bbox_norm"])
                score = max(_bbox_iou(fbx, rf_bx), 0.75 * bbox_containment(rf_bx, fbx), 0.75 * bbox_containment(fbx, rf_bx))
                if score > best_score:
                    best_score = score
                    best_idx = r_idx
            if best_idx >= 0 and best_score >= 0.15:
                fg = res_figs[best_idx]
                fid = str(fg.get("figure_id") or f"fig_p{page_no}_{auto_fig_seq}")
                cap = str(fg.get("caption_or_inner_labels") or fid).strip()
            else:
                fid = f"fig_p{page_no}_{auto_fig_seq:02d}"
                auto_fig_seq += 1
                ub_f = to_upright(fbx, rot_deg)
                cap = f"图示资产 ({fid})"
                for lbx, ltxt in atoms.text_lines:
                    if CAPTION_LINE_RE.match(ltxt):
                        ub_l = to_upright(lbx, rot_deg)
                        if abs(ub_l[1] - ub_f[3]) <= 0.06 and ub_l[2] >= ub_f[0] - 0.08 and ub_l[0] <= ub_f[2] + 0.08:
                            cap = ltxt
                            break
            figure_boxes.append(fbx)
            _push(fbx, cap, 0.99, "FIGURE_ASSET", clause_path=f"figure/{fid}")
    else:
        for fg in res_figs:
            fid = str(fg.get("figure_id") or "figure")
            cap = str(fg.get("caption_or_inner_labels") or fid)
            fbx = clamp_box(fg["bbox_norm"])
            figure_boxes.append(fbx)
            _push(fbx, cap, 0.99, "FIGURE_ASSET", clause_path=f"figure/{fid}")

    for dcell in demoted_table_cells:
        cbx = clamp_box(dcell["bbox_norm"])
        if any(bbox_containment(cbx, fb) >= 0.55 for fb in figure_boxes):
            continue
        ctxt = str(dcell.get("text") or "").strip()
        if ctxt:
            sk, ltx = classify_clause_semantic_kind({}, ctxt, cbx)
            _push(cbx, ctxt, 0.96, sk, latex_source=ltx)

    # 3) Clauses: segment oversized/obstacle-crossing spans along actual stitched PDF lines when available
    consumed_line_indices: set[int] = set()
    obstacle_up = [to_upright(b, rot_deg) for b in [*valid_table_boxes, *figure_boxes]]

    for cl in res.get("clauses") or []:
        cnum = str(cl.get("clause_number") or "")
        local_cid = str(cl.get("clause_id") or "")
        scoped_cid = f"{doc_id}::{cnum}" if cnum else (f"{doc_id}::{local_cid}" if local_cid else None)
        full_txt = str(cl.get("plain_text") or "")
        is_clean = str(cl.get("confidence_status") or "VERIFIED_CLEAN") == "VERIFIED_CLEAN"
        is_bold = _is_clause_mandatory_bold(cl)

        for sp in cl.get("page_spans") or []:
            if int(sp.get("page_no") or 0) != page_no:
                continue
            bx_raw = sp.get("bbox_norm") or []
            if not isinstance(bx_raw, list) or len(bx_raw) < 4:
                continue
            sp_bx = clamp_box([float(v) for v in bx_raw[:4]])
            cr = sp.get("char_range") or [0, len(full_txt)]
            seg = full_txt[int(cr[0]) : int(cr[1])] if len(cr) >= 2 else full_txt

            if atoms is not None and atoms.text_lines:
                sp_up = to_upright(sp_bx, rot_deg)
                needs_refine = (
                    (sp_up[3] - sp_up[1]) > 0.095
                    or any(_bbox_iou(sp_bx, ob) > 0.02 for ob in [*valid_table_boxes, *figure_boxes])
                )
                matched_lines: list[tuple[int, list[float], str]] = []
                for li, (lbx, ltxt) in enumerate(atoms.text_lines):
                    if li in consumed_line_indices:
                        continue
                    if any(bbox_containment(lbx, tb) >= 0.60 for tb in valid_table_boxes):
                        consumed_line_indices.add(li)
                        continue
                    if any(bbox_containment(lbx, fb) >= 0.72 for fb in figure_boxes) and not CAPTION_LINE_RE.match(ltxt):
                        consumed_line_indices.add(li)
                        continue
                    if bbox_containment(lbx, [sp_bx[0] - 0.015, sp_bx[1] - 0.012, sp_bx[2] + 0.015, sp_bx[3] + 0.012]) >= 0.55:
                        matched_lines.append((li, to_upright(lbx, rot_deg), ltxt))

                if needs_refine and len(matched_lines) >= 2:
                    for li, _, _ in matched_lines:
                        consumed_line_indices.add(li)
                    sub_blocks = segment_upright_lines_into_blocks([(ub, t) for _, ub, t in matched_lines], obstacle_up)
                    for sub_idx, (sub_ub, sub_txt) in enumerate(sub_blocks):
                        sub_bx = from_upright(sub_ub, rot_deg)
                        sub_cl = dict(cl) if sub_idx == 0 else {"legal_section_role": cl.get("legal_section_role")}
                        sem_kind, latex_src = classify_clause_semantic_kind(sub_cl, sub_txt, sub_bx)
                        _push(
                            sub_bx,
                            sub_txt,
                            0.98 if is_clean else 0.56,
                            sem_kind,
                            clause_id=scoped_cid,
                            clause_path=cnum or local_cid,
                            is_mandatory_bold=is_bold and sub_idx == 0,
                            latex_source=latex_src,
                            default_clean=is_clean,
                        )
                    continue
                if len(matched_lines) == 1:
                    consumed_line_indices.add(matched_lines[0][0])
                    sp_bx = from_upright(matched_lines[0][1], rot_deg)

            if any(bbox_containment(sp_bx, tb) >= 0.75 for tb in valid_table_boxes):
                continue
            sem_kind, latex_src = classify_clause_semantic_kind(cl, seg, sp_bx)
            _push(
                sp_bx,
                seg,
                0.98 if is_clean else 0.56,
                sem_kind,
                clause_id=scoped_cid,
                clause_path=cnum or local_cid,
                is_mandatory_bold=is_bold,
                latex_source=latex_src,
                default_clean=is_clean,
            )

    # 4) Sweep ALL remaining stitched text lines in `reconstructed_ocr.pdf` (0% unboxed text invariant!)
    if atoms is not None:
        for mbx, mtxt in atoms.margin_0deg_lines:
            _push(mbx, mtxt, 0.96, "HEADER_NOISE", clause_path="header_footer")

        leftover_up: list[tuple[list[float], str]] = []
        for li, (lbx, ltxt) in enumerate(atoms.text_lines):
            if li in consumed_line_indices:
                continue
            if any(bbox_containment(lbx, tb) >= 0.58 for tb in valid_table_boxes):
                continue
            if any(bbox_containment(lbx, fb) >= 0.72 for fb in figure_boxes) and not CAPTION_LINE_RE.match(ltxt):
                continue
            if any(bbox_containment(lbx, ov["bbox"]) >= 0.55 for ov in overlays):
                continue
            ub = to_upright(lbx, rot_deg)
            if ub[3] <= 0.108 or ub[1] >= 0.892 or _HEADER_META_RE.match(ltxt):
                _push(lbx, ltxt, 0.96, "HEADER_NOISE", clause_path="header_footer")
            else:
                leftover_up.append((ub, ltxt))

        for sub_ub, sub_txt in segment_upright_lines_into_blocks(leftover_up, obstacle_up):
            sub_bx = from_upright(sub_ub, rot_deg)
            sem_kind, latex_src = classify_clause_semantic_kind({}, sub_txt, sub_bx)
            _push(sub_bx, sub_txt, 0.95, sem_kind, latex_source=latex_src)

    # 5) Explicit header/footer noise blocks from result.json when no reconstructed PDF atoms
    for nb in res.get("header_footer_blocks") or res.get("noise_blocks") or []:
        if int(nb.get("page_no") or 0) == page_no:
            _push(nb.get("bbox_norm"), str(nb.get("text") or "页眉/页脚"), 0.95, "HEADER_NOISE", clause_path="noise")

    # 6) Strict 1-to-1 QA Alert Assignment (zero 1-to-80 table-cell fan-out!)
    page_qa: list[dict[str, Any]] = [q for q in (qa_entries or []) if int(q.get("page_no") or 1) == page_no]
    existing_alert_bboxes = [
        qbx for q in page_qa if isinstance((qbx := q.get("bbox")), list) and len(qbx) >= 4
    ]
    for al in res.get("low_confidence_alerts") or []:
        if int(al.get("page_no") or 0) != page_no:
            continue
        abx = al.get("bbox_norm") or []
        if isinstance(abx, list) and len(abx) >= 4 and any(_bbox_iou(abx, eb) >= 0.45 for eb in existing_alert_bboxes):
            continue
        page_qa.append(
            {
                "alert_id": al.get("alert_id"),
                "page_no": page_no,
                "reason": str(al.get("reason") or "LOW_OCR_CONFIDENCE"),
                "suspect_text": str(al.get("suspect_text") or ""),
                "confidence_score": float(al.get("confidence_score") or 0.45),
                "bbox": abx,
                "owner_clause_id": al.get("owner_clause_id"),
                "owner_table_id": al.get("owner_table_id"),
                "qa_state": "DOUBT_PENDING",
                "alt_candidates": {},
            }
        )

    for q in page_qa:
        q_cid = str(q.get("owner_clause_id") or "")
        q_tid = str(q.get("owner_table_id") or "")
        q_bx_raw = q.get("bbox") or []
        q_bx = clamp_box([float(v) for v in q_bx_raw[:4]]) if isinstance(q_bx_raw, list) and len(q_bx_raw) >= 4 else []
        r_code = str(q.get("reason") or "MISSED_INK")
        q_st = str(q.get("qa_state") or "DOUBT_PENDING")
        q_aid = str(q["alert_id"]) if q.get("alert_id") else None
        cands = {str(k): str(v) for k, v in (q.get("alt_candidates") or {}).items() if v}
        patched = str(q["patched_text"]).strip() if q.get("patched_text") else ""

        best_ov: dict[str, Any] | None = None
        best_score = 0.0
        for ov in overlays:
            ov_bx = ov["bbox"]
            iou = _bbox_iou(q_bx, ov_bx) if q_bx else 0.0
            ov_cid = str(ov.get("clause_id") or "")
            ov_tid = str(ov.get("owner_table_id") or "")
            cid_hit = bool(q_cid and ov_cid and (ov_cid == q_cid or ov_cid.endswith(f"::{q_cid}")))
            tid_hit = bool(q_tid and ov_tid and ov_tid == q_tid and ov.get("semantic_kind") == "TABLE_GRID")
            score = iou
            if cid_hit and (not q_bx or iou >= 0.15 or r_code in ("UNIT_DIMENSION_ANOMALY", "CLAUSE_SEQUENCE_GAP", "BROKEN_INTERNAL_REF")):
                score = max(score, 0.52 + 0.4 * iou)
            if tid_hit and r_code == "TABLE_GRID_DRIFT":
                score = max(score, 0.65 + 0.3 * iou)
            if score > best_score:
                best_score = score
                best_ov = ov

        use_pinpoint = bool(
            q_bx
            and r_code != "TABLE_GRID_DRIFT"
            and (
                best_ov is None
                or best_score < 0.28
                or (box_area(q_bx) > 0 and box_area(best_ov["bbox"]) > 3.2 * box_area(q_bx) and _bbox_iou(q_bx, best_ov["bbox"]) < 0.42)
            )
        )

        if not use_pinpoint and best_ov is not None and best_score >= 0.25:
            if r_code and r_code not in best_ov["qa_reasons"]:
                best_ov["qa_reasons"].append(r_code)
            if q_st == "HUMAN_VERIFIED":
                best_ov["qa_state"] = "HUMAN_VERIFIED"
            elif q_st == "DOUBT_PENDING" and best_ov["qa_state"] != "HUMAN_VERIFIED":
                best_ov["qa_state"] = "DOUBT_PENDING"
                best_ov["alert_id"] = best_ov["alert_id"] or q_aid
            elif q_st == "AUTO_FIXED" and best_ov["qa_state"] == "CLEAN":
                best_ov["qa_state"] = "AUTO_FIXED"
            best_ov["alt_candidates"].update(cands)
            if "primary_ocr" not in best_ov["alt_candidates"]:
                best_ov["alt_candidates"]["primary_ocr"] = best_ov["text"]
            if patched:
                best_ov["text"] = patched
                best_ov["body_text"] = patched
        else:
            pin_bx = q_bx if q_bx else [0.08, 0.08, 0.92, 0.22]
            txt = patched or str(q.get("suspect_text") or f"[{r_code}] 待核查区域").strip()
            if "primary_ocr" not in cands and txt:
                cands["primary_ocr"] = txt
            overlays.append(
                {
                    "clause_id": q.get("owner_clause_id"),
                    "owner_clause_id": q.get("owner_clause_id"),
                    "owner_table_id": q.get("owner_table_id"),
                    "clause_path": r_code,
                    "text": txt,
                    "body_text": txt,
                    "bbox": pin_bx,
                    "confidence": round(float(q.get("confidence_score") or 0.42), 4),
                    "locator": {"page": page_no, "bbox": pin_bx, "rot": rot_deg},
                    "semantic_kind": str(q.get("semantic_kind") or ("TABLE_GRID" if q_tid else "BODY_CLAUSE")),
                    "is_mandatory_bold": False,
                    "qa_state": q_st,
                    "qa_reasons": [r_code],
                    "alert_id": q_aid,
                    "alt_candidates": cands,
                    "latex_source": "",
                }
            )

    def _z_sort_key(ov: dict[str, Any]) -> tuple[int, float]:
        st = str(ov.get("qa_state") or "CLEAN")
        tier = 2 if st == "DOUBT_PENDING" else (1 if st in ("AUTO_FIXED", "HUMAN_VERIFIED") else 0)
        return (tier, -box_area(ov["bbox"]))

    overlays.sort(key=_z_sort_key)
    return overlays


def _synthesize_result_from_db_clauses(fallback_clauses: list[dict[str, Any]]) -> dict[str, Any]:
    by_page_count: dict[int, int] = {}
    syn_clauses: list[dict[str, Any]] = []
    for row in fallback_clauses:
        raw_loc = row.get("locator_json") or row.get("locator") or {}
        loc = (
            json.loads(str(raw_loc))
            if isinstance(raw_loc, str) and raw_loc.strip()
            else (raw_loc if isinstance(raw_loc, dict) else {})
        )
        pno = max(1, int(loc.get("page") or 1))
        idx = by_page_count.get(pno, 0)
        by_page_count[pno] = idx + 1
        raw_bx = loc.get("bbox")
        if isinstance(raw_bx, list) and len(raw_bx) >= 4:
            bx = [float(v) for v in raw_bx[:4]]
        else:
            y0 = min(0.86, 0.08 + (idx % 10) * 0.078)
            bx = [0.08, round(y0, 4), 0.92, round(min(0.93, y0 + 0.065), 4)]
        cpath = str(row.get("clause_path") or "")
        body = str(row.get("body_text") or row.get("title") or "").strip()
        v_state = str(row.get("verification_state") or "AUTO_VERIFIED")
        is_hdr = not body or (len(body) <= 28 and cpath.count(".") == 0)
        syn_clauses.append(
            {
                "clause_id": cpath or str(row.get("clause_id") or ""),
                "clause_number": cpath,
                "node_type": "SECTION_HEADER" if is_hdr else "CLAUSE",
                "plain_text": body or cpath,
                "is_mandatory_bold": bool(row.get("is_mandatory_bold", False)),
                "confidence_status": "VERIFIED_CLEAN" if v_state != "LOW_CONFIDENCE" else "NEEDS_REVIEW",
                "page_spans": [{"page_no": pno, "bbox_norm": bx, "char_range": [0, len(body or cpath)]}],
            }
        )
    return {"clauses": syn_clauses}


def build_doc_twin_manifest(
    *,
    doc_id: str,
    doc_title: str = "",
    result_data: dict[str, Any] | None = None,
    qa_entries: list[dict[str, Any]] | None = None,
    fallback_clauses: list[dict[str, Any]] | None = None,
    total_pages: int = 0,
    has_reconstructed_pdf: bool = False,
    recon_pdf_path: pathlib.Path | None = None,
) -> dict[str, Any]:
    """Build complete document-level `ocr_twin_manifest.json` structure across all pages."""
    res = dict(result_data) if isinstance(result_data, dict) and result_data else {}
    if not res and fallback_clauses:
        res = _synthesize_result_from_db_clauses(fallback_clauses)

    meta_entries = [pd for pd in (res.get("pages_meta") or res.get("page_diagnostics") or []) if isinstance(pd, dict)]

    max_p = max(1, int(total_pages or 0))
    for pd in meta_entries:
        max_p = max(max_p, int(pd.get("page_no") or 1))
    for cl in res.get("clauses") or []:
        for sp in cl.get("page_spans") or []:
            max_p = max(max_p, int(sp.get("page_no") or 1))
    for tb in res.get("tables") or []:
        for sp_p in tb.get("spanned_pages") or []:
            max_p = max(max_p, int(sp_p or 1))
    for fg in res.get("figures") or []:
        max_p = max(max_p, int(fg.get("page_no") or 1))
    for q in qa_entries or []:
        max_p = max(max_p, int(q.get("page_no") or 1))

    diag_by_page = {int(pd.get("page_no") or 1): pd for pd in meta_entries}
    rot_by_page = {
        pno: int((diag_by_page.get(pno) or {}).get("body_rotation_deg") or 0) % 360 for pno in range(1, max_p + 1)
    }
    atoms_by_page = extract_recon_pdf_atoms_by_page(recon_pdf_path, rot_by_page) if recon_pdf_path is not None else {}

    pages: list[dict[str, Any]] = []
    for pno in range(1, max_p + 1):
        p_diag = diag_by_page.get(pno, {})
        boxes = extract_semantic_overlays_for_page(
            res,
            pno,
            doc_id=doc_id,
            qa_entries=qa_entries,
            recon_page_atoms=atoms_by_page.get(pno),
        )
        pages.append(
            {
                "page_no": pno,
                "parse_mode": str(p_diag.get("parse_mode") or "NATIVE_TEXT"),
                "rotation_deg": int(p_diag.get("body_rotation_deg") or 0) % 360,
                "seal_detected": bool(p_diag.get("seal_detected", False)),
                "garble_before": round(float(p_diag.get("garble_ratio_before") or 0.0), 6),
                "boxes": boxes,
            }
        )

    manifest: dict[str, Any] = {
        "schema_version": "1.0",
        "doc_id": doc_id,
        "doc_title": doc_title,
        "total_pages": max_p,
        "has_reconstructed_pdf": bool(has_reconstructed_pdf),
        "reconstructed_pdf_artifact_id": f"{doc_id}::reconstructed_pdf" if has_reconstructed_pdf else None,
        "pages": pages,
    }
    return _recompute_manifest_summary(manifest)


def sync_twin_manifest_box_state(
    manifest_path: pathlib.Path,
    *,
    alert_id: str | None = None,
    clause_id: str | None = None,
    page_no: int | None = None,
    crop_bbox: list[float] | None = None,
    patched_text: str | None = None,
    qa_state: str = "HUMAN_VERIFIED",
    op_type: str = "TEXT_FIX",
) -> bool:
    """Synchronize `ocr_twin_manifest.json` in place after hotfix or anomaly resolution."""
    if not manifest_path.is_file():
        return False
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False

    touched = False
    clean_patch = patched_text.strip() if isinstance(patched_text, str) and patched_text.strip() else None
    norm_bbox = [round(float(v), 4) for v in crop_bbox[:4]] if isinstance(crop_bbox, list) and len(crop_bbox) >= 4 else []

    for pg in manifest.get("pages") or []:
        pno = int(pg.get("page_no") or 1)
        if page_no is not None and alert_id is None and pno != page_no:
            continue
        for bx in pg.get("boxes") or []:
            bx_aid = bx.get("alert_id")
            bx_cid = str(bx.get("clause_id") or bx.get("owner_clause_id") or "")
            bx_coords = bx.get("bbox") or []
            by_alert = bool(alert_id and bx_aid == alert_id)
            by_bbox = bool(page_no == pno and norm_bbox and _bbox_iou(norm_bbox, bx_coords) >= 0.30)
            by_clause = bool(
                clause_id
                and bx_cid
                and (bx_cid == clause_id or bx_cid.endswith(f"::{clause_id}"))
                and (not norm_bbox or _bbox_iou(norm_bbox, bx_coords) >= 0.15 or op_type == "TEXT_FIX")
            )
            if by_alert or by_bbox or by_clause:
                bx["qa_state"] = qa_state
                if clean_patch and (by_alert or by_bbox or op_type == "TEXT_FIX"):
                    bx["text"] = clean_patch
                    bx["body_text"] = clean_patch
                touched = True

        if op_type == "IMAGE_TO_TEXT" and page_no == pno and norm_bbox and clean_patch:
            has_overlap = any(_bbox_iou(norm_bbox, b.get("bbox") or []) >= 0.45 for b in (pg.get("boxes") or []))
            if not has_overlap:
                pg.setdefault("boxes", []).append(
                    {
                        "clause_id": clause_id,
                        "owner_clause_id": clause_id,
                        "owner_table_id": None,
                        "clause_path": "IMAGE_TO_TEXT",
                        "text": clean_patch,
                        "body_text": clean_patch,
                        "bbox": norm_bbox,
                        "confidence": 1.0,
                        "locator": {"page": pno, "bbox": norm_bbox, "rot": 0},
                        "semantic_kind": "BODY_CLAUSE",
                        "is_mandatory_bold": False,
                        "qa_state": qa_state,
                        "qa_reasons": ["MISSED_INK"],
                        "alert_id": alert_id,
                        "alt_candidates": {},
                        "latex_source": "",
                    }
                )
                touched = True

    if touched:
        _recompute_manifest_summary(manifest)
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return touched
