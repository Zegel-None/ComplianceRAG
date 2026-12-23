# SPDX-License-Identifier: MIT
"""Native OOXML Word (.docx) comment writeback & audit report exporter."""

from __future__ import annotations

import io
import pathlib
import xml.etree.ElementTree as ET
import zipfile
from datetime import UTC, datetime
from typing import Any

import docx

from .slicer import fix_docx_zip_casing

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
CT_NS = "http://schemas.openxmlformats.org/package/2006/content-types"
W_TAG = f"{{{W_NS}}}"
COMMENTS_REL_TYPE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/comments"
COMMENTS_CT = "application/vnd.openxmlformats-officedocument.wordprocessingml.comments+xml"

ET.register_namespace("w", W_NS)


def _format_finding_comment(finding: dict[str, Any]) -> str:
    verdict = str(finding.get("verdict") or finding.get("severity") or "VIOLATION")
    issue = str(finding.get("issue") or finding.get("message") or finding.get("detail") or "").strip()
    basis = str(finding.get("basis_anchor_uri") or finding.get("basis") or "").strip()
    suggestion = str(finding.get("suggestion") or "").strip()
    lines = [f"[{verdict}] {issue}"]
    if basis:
        lines.append(f"依据: {basis}")
    if suggestion:
        lines.append(f"建议: {suggestion}")
    return "\n".join(lines)


def _synthesize_docx_from_slices(slices: list[dict[str, Any]]) -> tuple[bytes, dict[str, int]]:
    doc = docx.Document()
    slice_to_para: dict[str, int] = {}
    p_idx = 0
    last_chap: str | None = None
    for sl in slices:
        chap = str(sl.get("chapter_label") or "").strip()
        txt = str(sl.get("slice_text") or "").strip()
        if chap and chap != last_chap and chap != txt:
            doc.add_heading(chap, level=1)
            p_idx += 1
            last_chap = chap
        elif chap == txt:
            doc.add_heading(txt, level=1)
            slice_to_para[str(sl["slice_id"])] = p_idx
            p_idx += 1
            last_chap = chap
            continue
        doc.add_paragraph(txt)
        slice_to_para[str(sl["slice_id"])] = p_idx
        p_idx += 1
    if p_idx == 0:
        doc.add_paragraph("审稿草稿正文")
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue(), slice_to_para


def _para_plain_text(p_el: ET.Element) -> str:
    return "".join((t.text or "") for t in p_el.iter(f"{W_TAG}t")).strip()


def export_commented_audit_docx(
    *,
    output_path: str | pathlib.Path,
    findings: list[dict[str, Any]],
    slices: list[dict[str, Any]],
    source_docx_path: str | pathlib.Path | None = None,
    author: str = "RAG-8 Audit",
) -> dict[str, Any]:
    """Export a .docx containing native OOXML Word comments anchored on audited paragraphs."""
    slice_para_map: dict[str, int] = {}
    src_path = pathlib.Path(source_docx_path) if source_docx_path else None
    if src_path and src_path.exists() and src_path.suffix.lower() == ".docx":
        base_bytes = fix_docx_zip_casing(src_path.read_bytes())
        for sl in slices:
            p_no = (sl.get("locator") or {}).get("para_index")
            if isinstance(p_no, int):
                slice_para_map[str(sl["slice_id"])] = p_no
    else:
        base_bytes, slice_para_map = _synthesize_docx_from_slices(slices)

    with zipfile.ZipFile(io.BytesIO(base_bytes), "r") as zin:
        entries = {name: zin.read(name) for name in zin.namelist()}

    doc_root = ET.fromstring(entries["word/document.xml"])
    body = doc_root.find(f"{W_TAG}body")
    if body is None:
        raise ValueError("Invalid DOCX: missing w:body")
    paras = [el for el in body if el.tag == f"{W_TAG}p"]
    if not paras:
        p_new = ET.Element(f"{W_TAG}p")
        r_new = ET.SubElement(p_new, f"{W_TAG}r")
        t_new = ET.SubElement(r_new, f"{W_TAG}t")
        t_new.text = "审稿报告锚点"
        body.insert(0, p_new)
        paras = [p_new]

    if "word/comments.xml" in entries:
        comments_root = ET.fromstring(entries["word/comments.xml"])
    else:
        comments_root = ET.Element(f"{W_TAG}comments")
    existing_ids = [
        int(c.get(f"{W_TAG}id", "0")) for c in comments_root.findall(f"{W_TAG}comment") if c.get(f"{W_TAG}id", "").isdigit()
    ]
    next_cid = (max(existing_ids) + 1) if existing_ids else 0
    iso_now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    initials = (author[:2] or "R8").upper()

    added = 0
    for fd in findings:
        target_idx: int | None = fd.get("para_index") if isinstance(fd.get("para_index"), int) else None
        if target_idx is None and fd.get("slice_id") in slice_para_map:
            target_idx = slice_para_map[str(fd["slice_id"])]
        target_text = str(fd.get("target_text") or fd.get("quote") or "").strip()
        if target_idx is None and target_text:
            for idx, p_el in enumerate(paras):
                if target_text in _para_plain_text(p_el):
                    target_idx = idx
                    break
        if target_idx is None or not (0 <= target_idx < len(paras)):
            target_idx = 0

        cid_str = str(next_cid)
        next_cid += 1
        p_target = paras[target_idx]

        c_start = ET.Element(f"{W_TAG}commentRangeStart", {f"{W_TAG}id": cid_str})
        c_end = ET.Element(f"{W_TAG}commentRangeEnd", {f"{W_TAG}id": cid_str})
        c_ref_run = ET.Element(f"{W_TAG}r")
        ET.SubElement(c_ref_run, f"{W_TAG}commentReference", {f"{W_TAG}id": cid_str})

        insert_pos = 1 if len(p_target) > 0 and p_target[0].tag == f"{W_TAG}pPr" else 0
        p_target.insert(insert_pos, c_start)
        p_target.append(c_end)
        p_target.append(c_ref_run)

        c_el = ET.SubElement(
            comments_root,
            f"{W_TAG}comment",
            {f"{W_TAG}id": cid_str, f"{W_TAG}author": author, f"{W_TAG}date": iso_now, f"{W_TAG}initials": initials},
        )
        for line in _format_finding_comment(fd).splitlines():
            cp = ET.SubElement(c_el, f"{W_TAG}p")
            cr = ET.SubElement(cp, f"{W_TAG}r")
            ct = ET.SubElement(cr, f"{W_TAG}t")
            ct.text = line
        added += 1

    entries["word/document.xml"] = ET.tostring(doc_root, xml_declaration=True, encoding="utf-8")
    entries["word/comments.xml"] = ET.tostring(comments_root, xml_declaration=True, encoding="utf-8")

    rels_key = "word/_rels/document.xml.rels"
    rels_root = ET.fromstring(entries[rels_key]) if rels_key in entries else ET.Element(f"{{{REL_NS}}}Relationships")
    if not any(r.get("Type") == COMMENTS_REL_TYPE for r in rels_root):
        used_rids = {r.get("Id", "") for r in rels_root}
        n = 1
        while f"rId{n}" in used_rids:
            n += 1
        ET.SubElement(rels_root, f"{{{REL_NS}}}Relationship", {"Id": f"rId{n}", "Type": COMMENTS_REL_TYPE, "Target": "comments.xml"})
    entries[rels_key] = ET.tostring(rels_root, xml_declaration=True, encoding="utf-8")

    ct_root = ET.fromstring(entries["[Content_Types].xml"])
    if not any(el.get("PartName") == "/word/comments.xml" for el in ct_root):
        ET.SubElement(ct_root, f"{{{CT_NS}}}Override", {"PartName": "/word/comments.xml", "ContentType": COMMENTS_CT})
    entries["[Content_Types].xml"] = ET.tostring(ct_root, xml_declaration=True, encoding="utf-8")

    dst = pathlib.Path(output_path).resolve()
    dst.parent.mkdir(parents=True, exist_ok=True)
    out_buf = io.BytesIO()
    with zipfile.ZipFile(out_buf, "w", compression=zipfile.ZIP_DEFLATED) as zout:
        for name, data in entries.items():
            zout.writestr(name, data)
    dst.write_bytes(out_buf.getvalue())
    return {"output_path": str(dst), "comment_count": added}


def extract_docx_comments(docx_path: str | pathlib.Path) -> list[dict[str, Any]]:
    """Inspect native OOXML comments and their anchored 0-based paragraph indices."""
    raw = fix_docx_zip_casing(pathlib.Path(docx_path).read_bytes())
    with zipfile.ZipFile(io.BytesIO(raw), "r") as zf:
        if "word/comments.xml" not in zf.namelist():
            return []
        c_root = ET.fromstring(zf.read("word/comments.xml"))
        d_root = ET.fromstring(zf.read("word/document.xml"))
    para_by_cid: dict[str, int] = {}
    body = d_root.find(f"{W_TAG}body")
    if body is not None:
        p_idx = 0
        for el in body:
            if el.tag == f"{W_TAG}p":
                for node in el.iter():
                    if node.tag in (f"{W_TAG}commentRangeStart", f"{W_TAG}commentReference"):
                        cid = node.get(f"{W_TAG}id")
                        if cid is not None and cid not in para_by_cid:
                            para_by_cid[cid] = p_idx
                p_idx += 1
    out: list[dict[str, Any]] = []
    for c_el in c_root.findall(f"{W_TAG}comment"):
        cid = c_el.get(f"{W_TAG}id", "")
        txt = "\n".join("".join((t.text or "") for t in p.iter(f"{W_TAG}t")) for p in c_el.findall(f"{W_TAG}p"))
        out.append(
            {
                "id": cid,
                "author": c_el.get(f"{W_TAG}author", ""),
                "date": c_el.get(f"{W_TAG}date", ""),
                "para_index": para_by_cid.get(cid),
                "text": txt,
            }
        )
    return out
