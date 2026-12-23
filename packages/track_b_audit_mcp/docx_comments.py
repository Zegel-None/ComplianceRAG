# SPDX-License-Identifier: MIT
"""Native Word (.docx) compliance review exporter via `rag_office.word.review` (`docx-scalpel`)."""

from __future__ import annotations

import io
import pathlib
import re
import tempfile
import zipfile
from typing import Any

import docx_scalpel
import lxml.etree as LET
from rag_office.word.review import apply_tracked_edits, compare_docx_redline
from rag_office.word.typesetting import create_formatted_docx
from rag_office.word.xml_helpers import fix_zip_filename_casing

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
W_TAG = f"{{{W_NS}}}"
_SAFE_XML_PARSER = LET.XMLParser(resolve_entities=False, no_network=True, recover=False)
_CAND_SPAN_RE = re.compile(r"[0-9]+(?:\.[0-9]+)?\s*[A-Za-z%℃㎡㎥/]+|[\u4e00-\u9fa5A-Za-z0-9]{3,16}")


def _format_finding_comment(finding: dict[str, Any]) -> str:
    raw_comment = str(finding.get("comment") or "").strip()
    if raw_comment.startswith("【违规/发现】"):
        return raw_comment
    verdict = str(finding.get("verdict") or finding.get("severity") or "VIOLATION").strip()
    issue = str(finding.get("issue") or finding.get("message") or finding.get("detail") or "合规审查发现项").strip()
    raw_anchor_uri = str(finding.get("anchor_uri") or "").strip()
    basis = str(
        finding.get("basis_anchor_uri")
        or finding.get("legal_basis")
        or finding.get("basis")
        or (raw_anchor_uri if raw_anchor_uri.startswith("omega://") else "")
        or "待核对适用法规/企业现行制度"
    ).strip()
    suggestion = str(
        finding.get("suggestion") or finding.get("remediation") or "请对照上述法规/家规依据整改并复核"
    ).strip()
    return f"【违规/发现】[{verdict}] {issue}\n【法规/家规依据】{basis}\n【整改建议】{suggestion}"


def synthesize_baseline_docx_from_slices(
    slices: list[dict[str, Any]],
    output_path: str | pathlib.Path,
    *,
    title: str | None = None,
    preset: str = "clean_report",
) -> tuple[bytes, dict[str, int]]:
    """
    Synthesize a properly typeset `.docx` via `rag_office.word.typesetting.create_formatted_docx`
    for non-DOCX drafts (`.pdf` / `.xlsx` / `.txt`), returning `(docx_bytes, slice_id_to_body_block_idx)`.
    """
    sections: list[dict[str, Any]] = []
    slice_to_block_idx: dict[str, int] = {}
    blk_idx = 0
    if title:
        blk_idx += 1
    last_chap: str | None = None

    for sl in slices:
        sid = str(sl.get("slice_id") or "")
        chap = str(sl.get("chapter_label") or "").strip()
        txt = str(sl.get("slice_text") or "").strip()
        if not txt:
            continue
        if chap and chap != last_chap and chap != txt:
            sections.append({"type": "heading", "level": 1, "text": chap})
            blk_idx += 1
            last_chap = chap
        elif chap == txt:
            sections.append({"type": "heading", "level": 1, "text": txt})
            if sid:
                slice_to_block_idx[sid] = blk_idx
            blk_idx += 1
            last_chap = chap
            continue

        loc = sl.get("locator") or {}
        if sl.get("locator_type") == "xlsx_cell" and loc.get("a1"):
            sheet = loc.get("sheet") or "Sheet1"
            txt = f"[{sheet}!{loc['a1']}] {txt}"
        sections.append({"type": "paragraph", "text": txt})
        if sid:
            slice_to_block_idx[sid] = blk_idx
        blk_idx += 1

    if not sections:
        sections.append({"type": "paragraph", "text": "审稿草稿正文"})

    dst = pathlib.Path(output_path).resolve()
    create_formatted_docx(
        {
            "title": title or "",
            "add_page_numbers": False,
            "include_toc": False,
            "sections": sections,
        },
        dst,
        preset=preset,
    )
    return dst.read_bytes(), slice_to_block_idx


def _verify_deliverable_strict(session: docx_scalpel.DocxSession) -> dict[str, Any]:
    vr = session.verify_deliverable()
    decision_obj = getattr(vr, "decision", None)
    decision_val = str(getattr(decision_obj, "value", decision_obj) or "").lower()
    findings = list(getattr(vr, "findings", ()) or ())
    blocking = [f for f in findings if bool(getattr(f, "blocks_delivery", False))]
    passed = decision_val.startswith("passed") and not blocking
    if not passed:
        raise RuntimeError(
            f"DOCX deliverable integrity verification failed: decision={decision_val}, blocking={blocking}"
        )
    return {"passed": True, "decision": decision_val, "findings_count": len(findings)}


def _anchor_full_span_hit(session: docx_scalpel.DocxSession, anchor_id: str) -> Any | None:
    infos = session.get_anchor_infos([anchor_id])
    info = infos.get(anchor_id)
    vtxt = (getattr(info, "visible_text", None) or "").strip() if info is not None else ""
    if not vtxt:
        proj = session.project()
        blk = proj.anchor_index.get(anchor_id)
        vtxt = (getattr(blk, "text_preview", None) or "").strip() if blk is not None else ""
    if not vtxt:
        return None
    for probe in (vtxt, vtxt.splitlines()[0].strip(), vtxt[:24].strip()):
        if not probe:
            continue
        hits = [h for h in session.grep(probe) if h.enclosing_anchor.id == anchor_id]
        if hits:
            return hits[0]
    return None


def _collect_table_cell_candidates(
    session: docx_scalpel.DocxSession,
    tbl_anchor_id: str,
    locator_cells: list[dict[str, Any]],
) -> list[tuple[tuple[int, int], str, str, bool]]:
    """Return `((row_idx, col_idx), para_or_cell_anchor_id, visible_text, is_header)` for a table."""
    out: list[tuple[tuple[int, int], str, str, bool]] = []
    if locator_cells:
        for c in locator_cells:
            aid = str(c.get("anchor_id") or c.get("cell_anchor_id") or "")
            txt = str(c.get("text") or "").strip()
            if aid and txt:
                out.append(((int(c.get("row_idx", 0)), int(c.get("col_idx", 0))), aid, txt, bool(c.get("is_header"))))
        if out:
            return out

    if not tbl_anchor_id:
        return out
    tm_res = session.get_table_metadata(tbl_anchor_id)
    tm = tm_res.metadata if getattr(tm_res, "success", False) else None
    if tm is None or not getattr(tm, "rows", None):
        return out
    fetch_ids = [
        pa.id
        for r in tm.rows
        for tc in r.cells
        for pa in (getattr(tc, "paragraph_anchors", None) or [tc.anchor])
    ]
    infos = session.get_anchor_infos(fetch_ids) if fetch_ids else {}
    for r in tm.rows:
        for tc in r.cells:
            p_anchors = getattr(tc, "paragraph_anchors", None) or ()
            aid = p_anchors[0].id if p_anchors else tc.anchor.id
            inf = infos.get(aid) or infos.get(tc.anchor.id)
            txt = (getattr(inf, "visible_text", None) or "").strip() if inf else ""
            if txt:
                out.append(((int(tc.row_index), int(tc.column_index)), aid, txt, int(tc.row_index) == 0))
    return out


def _best_issue_phrase_hit(
    session: docx_scalpel.DocxSession,
    issue_text: str,
    allowed_anchors: set[str] | None = None,
) -> Any | None:
    if not issue_text:
        return None
    tokens = sorted(set(_CAND_SPAN_RE.findall(issue_text)), key=len, reverse=True)
    for tok in tokens:
        if len(tok.strip()) < 2:
            continue
        hits = session.grep(tok.strip())
        if allowed_anchors is not None:
            hits = [h for h in hits if h.enclosing_anchor.id in allowed_anchors]
        if hits:
            return hits[0]
    return None


def _resolve_comment_hit(
    session: docx_scalpel.DocxSession,
    finding: dict[str, Any],
    *,
    slice_by_id: dict[str, dict[str, Any]],
    synth_block_map: dict[str, int],
    top_body_para_anchors: list[str],
    all_table_anchors: list[str],
) -> Any | None:
    proj = session.project()
    target_text = str(finding.get("target_text") or finding.get("quote") or finding.get("evidence_text") or "").strip()
    issue_text = str(finding.get("issue") or finding.get("message") or finding.get("detail") or "").strip()
    explicit_aid = str(finding.get("anchor_id") or finding.get("docx_anchor_id") or "").strip()
    if explicit_aid and explicit_aid not in proj.anchor_index:
        explicit_aid = ""

    sid = str(finding.get("slice_id") or "")
    sl = slice_by_id.get(sid) if sid else None

    # 1. Explicit table slice or cell coordinate finding -> strictly anchor inside table cell (`<w:tc>/<w:p>`)
    if sl is not None and sl.get("locator_type") == "docx_table":
        loc = sl.get("locator") or {}
        tbl_aid = explicit_aid or str(loc.get("anchor_id") or "")
        if not tbl_aid:
            t_idx = loc.get("table_index")
            if isinstance(t_idx, int) and 0 <= t_idx < len(all_table_anchors):
                tbl_aid = all_table_anchors[t_idx]
        cell_cands = _collect_table_cell_candidates(session, tbl_aid, list(loc.get("cells") or []))
        coord = finding.get("cell_coord")
        want_rc: tuple[int, int] | None = None
        if isinstance(coord, (list, tuple)) and len(coord) == 2:
            want_rc = (int(coord[0]), int(coord[1]))
        elif finding.get("cell_row") is not None and finding.get("cell_col") is not None:
            want_rc = (int(finding["cell_row"]), int(finding["cell_col"]))

        scoped_cands = [c for c in cell_cands if want_rc is None or c[0] == want_rc] or cell_cands
        cell_anchor_set = {c[1] for c in scoped_cands}

        if target_text:
            hits = [h for h in session.grep(target_text) if not cell_anchor_set or h.enclosing_anchor.id in cell_anchor_set]
            if hits:
                return hits[0]

        hit = _best_issue_phrase_hit(session, issue_text, cell_anchor_set if cell_anchor_set else None)
        if hit is not None:
            return hit

        data_cands = [c for c in scoped_cands if not c[3]] or scoped_cands
        for _, c_aid, _, _ in data_cands:
            fh = _anchor_full_span_hit(session, c_aid)
            if fh is not None:
                return fh

    # 2. Paragraph slice or synthesized non-DOCX slice
    para_aid = explicit_aid
    if not para_aid and sl is not None:
        loc = sl.get("locator") or {}
        cand_aid = str(loc.get("anchor_id") or "")
        if cand_aid in proj.anchor_index:
            para_aid = cand_aid
        elif sid in synth_block_map and 0 <= synth_block_map[sid] < len(top_body_para_anchors):
            para_aid = top_body_para_anchors[synth_block_map[sid]]
        elif isinstance(loc.get("para_index"), int) and 0 <= int(loc["para_index"]) < len(top_body_para_anchors):
            para_aid = top_body_para_anchors[int(loc["para_index"])]

    if not para_aid and isinstance(finding.get("para_index"), int):
        p_i = int(finding["para_index"])
        if 0 <= p_i < len(top_body_para_anchors):
            para_aid = top_body_para_anchors[p_i]

    if target_text:
        hits = session.grep(target_text)
        if para_aid:
            scoped = [h for h in hits if h.enclosing_anchor.id == para_aid]
            if scoped:
                return scoped[0]
        if hits:
            return hits[0]

    if para_aid:
        scoped_issue_hit = _best_issue_phrase_hit(session, issue_text, {para_aid})
        if scoped_issue_hit is not None:
            return scoped_issue_hit
        fh = _anchor_full_span_hit(session, para_aid)
        if fh is not None:
            return fh

    # 3. Unscoped finding (no slice_id / para_index): match phrase from issue across entire document (including tables)
    global_issue_hit = _best_issue_phrase_hit(session, issue_text, None)
    if global_issue_hit is not None:
        return global_issue_hit

    for fallback_aid in (*top_body_para_anchors, *proj.anchor_index.keys()):
        fh = _anchor_full_span_hit(session, fallback_aid)
        if fh is not None:
            return fh
    return None


def export_commented_audit_docx(
    *,
    output_path: str | pathlib.Path,
    findings: list[dict[str, Any]],
    slices: list[dict[str, Any]],
    source_docx_path: str | pathlib.Path | None = None,
    tracked_edits: list[dict[str, Any]] | None = None,
    author: str = "ComplianceRAG Audit",
) -> dict[str, Any]:
    """
    Export a verified `.docx` with surgical word/cell-level 3-part compliance comments
    and optional native Word Track Changes (`w:ins` / `w:del`) via `rag_office.word.review`.
    """
    dst = pathlib.Path(output_path).resolve()
    dst.parent.mkdir(parents=True, exist_ok=True)

    src_path = pathlib.Path(source_docx_path) if source_docx_path else None
    synth_block_map: dict[str, int] = {}
    if src_path and src_path.is_file() and src_path.suffix.lower() == ".docx":
        base_bytes = fix_zip_filename_casing(src_path.read_bytes())
        synthesized = False
    else:
        with tempfile.TemporaryDirectory(prefix="compliancerag_synth_docx_") as td:
            tmp_synth = pathlib.Path(td) / "synthesized_base.docx"
            title_hint = f"{src_path.name} 合规审阅基准稿" if src_path else None
            base_bytes, synth_block_map = synthesize_baseline_docx_from_slices(
                slices, tmp_synth, title=title_hint
            )
            synthesized = True

    slice_by_id = {str(sl["slice_id"]): sl for sl in slices if sl.get("slice_id")}
    initials = (re.sub(r"\s+", "", author)[:2] or "R8").upper()

    added_comments = 0
    with docx_scalpel.open_session(base_bytes) as session:
        proj = session.project()
        all_table_anchors = [
            aid
            for aid, blk in proj.anchor_index.items()
            if getattr(blk, "scope", "") == "body" and getattr(blk, "kind", "") in ("tbl", "t", "table")
        ]
        table_cell_para_aids: set[str] = set()
        for t_aid in all_table_anchors:
            tm_res = session.get_table_metadata(t_aid)
            tm = tm_res.metadata if getattr(tm_res, "success", False) else None
            if tm is not None and getattr(tm, "rows", None):
                for r in tm.rows:
                    for tc in r.cells:
                        for pa in getattr(tc, "paragraph_anchors", None) or ():
                            table_cell_para_aids.add(pa.id)

        top_body_para_anchors = [
            aid
            for aid, blk in proj.anchor_index.items()
            if getattr(blk, "scope", "") == "body"
            and getattr(blk, "kind", "") in ("p", "h", "li")
            and aid not in table_cell_para_aids
        ]

        for fd in findings:
            hit = _resolve_comment_hit(
                session,
                fd,
                slice_by_id=slice_by_id,
                synth_block_map=synth_block_map,
                top_body_para_anchors=top_body_para_anchors,
                all_table_anchors=all_table_anchors,
            )
            if hit is None:
                ins_target = top_body_para_anchors[0] if top_body_para_anchors else next(iter(proj.anchor_index))
                session.insert_paragraph(ins_target, docx_scalpel.Position.AFTER, "审稿报告批注锚点")
                hit = _best_issue_phrase_hit(session, "审稿报告批注锚点", None)
                if hit is None:
                    raise RuntimeError("Unable to locate or create comment anchor in DOCX session")

            comment_body = _format_finding_comment(fd)
            cres = session.add_comment(
                hit.enclosing_anchor.id,
                hit.span,
                author,
                comment_body,
                initials=initials,
            )
            if not cres.success:
                raise RuntimeError(f"docx_scalpel add_comment failed: {cres.error}")
            added_comments += 1

        verification = _verify_deliverable_strict(session)
        commented_bytes = session.save()

    dst.write_bytes(commented_bytes)

    tracked_summary: dict[str, Any] | None = None
    if tracked_edits:
        tracked_summary = apply_tracked_edits(
            dst,
            dst,
            tracked_edits,
            author=author,
            initials=initials,
            keep_tracked=True,
            verify=True,
        )
        with docx_scalpel.open_session(dst.read_bytes()) as check_sess:
            verification = _verify_deliverable_strict(check_sess)
            total_comments = len(check_sess.list_comments())
    else:
        total_comments = added_comments

    receipt: dict[str, Any] = {
        "output_path": str(dst),
        "comment_count": total_comments,
        "finding_comments_added": added_comments,
        "synthesized_from_non_docx": synthesized,
        "deliverable_verification": verification,
    }
    if tracked_summary is not None:
        receipt["tracked_edits"] = tracked_summary
    return receipt


def export_redline_comparison_docx(
    *,
    baseline_docx_path: str | pathlib.Path,
    revised_docx_path: str | pathlib.Path,
    output_path: str | pathlib.Path,
    author: str = "ComplianceRAG Redline",
) -> dict[str, Any]:
    """Compare baseline corporate rule `.docx` vs revised draft `.docx` into a native Word redline `.docx`."""
    return compare_docx_redline(
        baseline_docx_path,
        revised_docx_path,
        output_path,
        author=author,
        detect_moves=True,
        track_formatting=True,
        pre_accept_inputs=True,
    )


def extract_docx_comments(docx_path: str | pathlib.Path) -> list[dict[str, Any]]:
    """
    Inspect native OOXML comments with exact body `para_index` (for non-table paragraphs)
    OR `in_table=True` + `(table_index, [row_idx, col_idx])` for table-cell anchored comments.
    """
    raw = fix_zip_filename_casing(pathlib.Path(docx_path).read_bytes())
    with zipfile.ZipFile(io.BytesIO(raw), "r") as zf:
        if "word/comments.xml" not in zf.namelist():
            return []
        d_root = LET.fromstring(zf.read("word/document.xml"), parser=_SAFE_XML_PARSER)

    body = d_root.find(f"{W_TAG}body")
    para_by_cid: dict[str, int] = {}
    table_loc_by_cid: dict[str, tuple[int, int, int, str]] = {}
    anchored_span_by_cid: dict[str, str] = {}

    def _collect_anchored_spans(container: LET._Element) -> None:
        active: dict[str, list[str]] = {}
        for node in container.iter():
            tag = node.tag
            if tag == f"{W_TAG}commentRangeStart":
                cid = node.get(f"{W_TAG}id")
                if cid is not None:
                    active[cid] = []
            elif tag == f"{W_TAG}commentRangeEnd":
                cid = node.get(f"{W_TAG}id")
                if cid is not None and cid in active:
                    anchored_span_by_cid[cid] = "".join(active.pop(cid)).strip()
            elif tag == f"{W_TAG}t" and node.text and active:
                for buf in active.values():
                    buf.append(node.text)

    if body is not None:
        _collect_anchored_spans(body)
        p_idx = 0
        t_idx = 0

        def _walk_top(container: LET._Element) -> None:
            nonlocal p_idx, t_idx
            for el in container:
                if el.tag == f"{W_TAG}sdt":
                    sc = el.find(f"{W_TAG}sdtContent")
                    if sc is not None:
                        _walk_top(sc)
                elif el.tag == f"{W_TAG}p":
                    for node in el.iter():
                        if node.tag in (f"{W_TAG}commentRangeStart", f"{W_TAG}commentReference"):
                            cid = node.get(f"{W_TAG}id")
                            if cid is not None and cid not in para_by_cid:
                                para_by_cid[cid] = p_idx
                    p_idx += 1
                elif el.tag == f"{W_TAG}tbl":
                    cur_t = t_idx
                    for r_i, tr in enumerate(el.findall(f"{W_TAG}tr")):
                        for c_i, tc in enumerate(tr.findall(f"{W_TAG}tc")):
                            cell_txt = "".join((t.text or "") for t in tc.iter(f"{W_TAG}t")).strip()
                            for node in tc.iter():
                                if node.tag in (f"{W_TAG}commentRangeStart", f"{W_TAG}commentReference"):
                                    cid = node.get(f"{W_TAG}id")
                                    if cid is not None and cid not in table_loc_by_cid:
                                        table_loc_by_cid[cid] = (cur_t, r_i, c_i, cell_txt)
                    t_idx += 1

        _walk_top(body)

    with docx_scalpel.open_session(raw) as session:
        scalpel_comments = session.list_comments()

    out: list[dict[str, Any]] = []
    for cm in scalpel_comments:
        cid_str = str(cm.id)
        t_info = table_loc_by_cid.get(cid_str)
        item: dict[str, Any] = {
            "id": cid_str,
            "anchor_id": str(cm.anchor_id),
            "author": cm.author or "",
            "date": cm.date or "",
            "para_index": None if t_info is not None else para_by_cid.get(cid_str),
            "in_table": t_info is not None,
            "text": cm.text or "",
            "anchored_text": anchored_span_by_cid.get(cid_str, ""),
        }
        if t_info is not None:
            item["table_index"] = t_info[0]
            item["cell_coord"] = [t_info[1], t_info[2]]
            item["cell_text"] = t_info[3]
        out.append(item)
    return out
