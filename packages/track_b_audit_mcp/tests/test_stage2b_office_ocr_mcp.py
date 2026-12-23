# SPDX-License-Identifier: MIT
"""Stage 2B tests: RAG-Office Word/Excel deep slicing, cell-level comments, Track Changes, Redline, RAG-OCR PDF, Citation & MCP Prompts."""

from __future__ import annotations

import asyncio
import io
import json
import pathlib
import zipfile
from typing import Any

import docx
import docx_scalpel
import lxml.etree as LET
import pypdfium2 as pdfium
import pytest
import xlsxwriter
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls

from contracts.py.enums import AuditReviewMode, AuthorityTier, DocRole, SubmissionKind
from contracts.py.models import (
    CitationVerifyRequest,
    DocumentMetaRecord,
    EphemeralStageRequest,
    EvidenceClauseHit,
    SearchKbRequest,
)
from packages.track_a_core_kb.tests._pdf_helpers import write_multipage_vector_pdf
from packages.track_b_audit_mcp.citation_check import CitationPostChecker
from packages.track_b_audit_mcp.docx_comments import extract_docx_comments
from packages.track_b_audit_mcp.engine import TrackBAuditEngine
from packages.track_b_audit_mcp.mcp_server import ComplianceMcpServer, serve_mcp_streams
from packages.track_b_audit_mcp.mock_kb import InMemoryCoreKb
from packages.track_b_audit_mcp.slicer import parse_draft_file

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
W14_NS = "http://schemas.microsoft.com/office/word/2010/wordml"
REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
CT_NS = "http://schemas.openxmlformats.org/package/2006/content-types"
NUM_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/numbering"
NUM_CT = "application/vnd.openxmlformats-officedocument.wordprocessingml.numbering+xml"


def _build_complex_enterprise_docx(path: pathlib.Path) -> None:
    """
    Create a realistic enterprise .docx with:
    - Multi-level `w:numPr` numbering (`3.2`, `3.2.1`, `（1）`)
    - `<w:sdt>` content control BEFORE an OMML `<m:oMath>` formula paragraph
    - Pending `<w:del>` / `<w:ins>` revision (`5m` deleted, `12m` inserted) + `w14:paraId` extended namespace
    - Merged multi-row header table + nested sub-table + cell violation (`最大间距 28m（超标）`)
    """
    d = docx.Document()
    d.add_heading("第三章 特殊作业与危险源管控", level=1)
    d.add_paragraph("特气管廊动火前须完成能量隔离。")
    d.add_paragraph("隔离盲板须挂牌上锁并双人确认。")
    d.add_paragraph("全过程视频监控留存不少于30天。")

    p_formula = d.add_paragraph()
    sdt_el = parse_xml(
        f'<w:sdt {nsdecls("w")}>'
        '<w:sdtPr><w:alias w:val="SafetyControl"/><w:tag w:val="ppe_bind"/></w:sdtPr>'
        "<w:sdtContent>"
        "<w:p><w:r><w:t>劳保与监护按《A公司劳保制度》执行。</w:t></w:r></w:p>"
        "</w:sdtContent>"
        "</w:sdt>"
    )
    p_formula._p.addprevious(sdt_el)

    p_formula.add_run("重大危险源辨识指标计算式：")
    omml_el = parse_xml(
        '<m:oMath xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math" '
        f'{nsdecls("w")}>'
        "<m:f><m:num><m:r><m:t>q_1</m:t></m:r></m:num><m:den><m:r><m:t>Q_1</m:t></m:r></m:den></m:f>"
        "</m:oMath>"
    )
    p_formula._p.append(omml_el)

    rev_p = parse_xml(
        f'<w:p {nsdecls("w")} xmlns:w14="{W14_NS}" w14:paraId="1A2B3C4D">'
        "<w:r><w:t>动火点周围可燃物清理半径设为 </w:t></w:r>"
        '<w:del w:id="10" w:author="DraftAuthor"><w:r><w:delText>5m</w:delText></w:r></w:del>'
        '<w:ins w:id="11" w:author="DraftAuthor"><w:r><w:t>12m</w:t></w:r></w:ins>'
        "<w:r><w:t>。</w:t></w:r>"
        "</w:p>"
    )
    p_formula._p.addnext(rev_p)

    tbl = d.add_table(rows=4, cols=3)
    tbl.cell(0, 0).text = "区域部位"
    tbl.cell(0, 1).merge(tbl.cell(0, 2))
    tbl.cell(0, 1).text = "消防与监测配置"
    tbl.cell(1, 0).merge(tbl.cell(0, 0))
    tbl.cell(1, 1).text = "灭火器要求"
    tbl.cell(1, 2).text = "气体监测与子表"
    tbl.cell(2, 0).text = "3号特气管廊"
    tbl.cell(2, 1).text = "最大间距 28m（超标）"
    tbl.cell(2, 2).text = "本次不配连续气体检测仪"
    tbl.cell(3, 0).text = "危化品暂存间"
    tbl.cell(3, 1).text = "磷酸铵盐干粉 4具"
    nested = tbl.cell(3, 2).add_table(rows=2, cols=2)
    nested.cell(0, 0).text = "报警器类型"
    nested.cell(0, 1).text = "动作阈值"
    nested.cell(1, 0).text = "HF电化学探头"
    nested.cell(1, 1).text = "2ppm联锁排风"

    buf = io.BytesIO()
    d.save(buf)

    num_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:numbering xmlns:w="{W_NS}">'
        '<w:abstractNum w:abstractNumId="50">'
        '<w:multiLevelType w:val="multilevel"/>'
        '<w:lvl w:ilvl="0"><w:start w:val="3"/><w:numFmt w:val="decimal"/><w:lvlText w:val="%1"/></w:lvl>'
        '<w:lvl w:ilvl="1"><w:start w:val="2"/><w:numFmt w:val="decimal"/><w:lvlText w:val="%1.%2"/></w:lvl>'
        '<w:lvl w:ilvl="2"><w:start w:val="1"/><w:numFmt w:val="decimal"/><w:lvlText w:val="%1.%2.%3"/></w:lvl>'
        "</w:abstractNum>"
        '<w:abstractNum w:abstractNumId="51">'
        '<w:lvl w:ilvl="0"><w:start w:val="1"/><w:numFmt w:val="chineseCounting"/><w:lvlText w:val="（%1）"/></w:lvl>'
        "</w:abstractNum>"
        '<w:num w:numId="60"><w:abstractNumId w:val="50"/></w:num>'
        '<w:num w:numId="61"><w:abstractNumId w:val="51"/></w:num>'
        "</w:numbering>"
    ).encode()

    with zipfile.ZipFile(io.BytesIO(buf.getvalue()), "r") as zin:
        entries = {n: zin.read(n) for n in zin.namelist()}

    W = f"{{{W_NS}}}"
    doc_root = LET.fromstring(entries["word/document.xml"])
    body = doc_root.find(f"{W}body")
    assert body is not None
    top_ps = [el for el in body if el.tag == f"{W}p"]
    for p_el, nid, ilvl in ((top_ps[1], "60", "1"), (top_ps[2], "60", "2"), (top_ps[3], "61", "0")):
        p_pr = p_el.find(f"{W}pPr")
        if p_pr is None:
            p_pr = LET.Element(f"{W}pPr")
            p_el.insert(0, p_pr)
        num_pr = LET.SubElement(p_pr, f"{W}numPr")
        LET.SubElement(num_pr, f"{W}ilvl", {f"{W}val": ilvl})
        LET.SubElement(num_pr, f"{W}numId", {f"{W}val": nid})

    entries["word/document.xml"] = LET.tostring(doc_root, xml_declaration=True, encoding="utf-8")
    entries["word/numbering.xml"] = num_xml

    rels_root = LET.fromstring(entries["word/_rels/document.xml.rels"])
    if not any(r.get("Type") == NUM_REL for r in rels_root):
        LET.SubElement(rels_root, f"{{{REL_NS}}}Relationship", {"Id": "rId88", "Type": NUM_REL, "Target": "numbering.xml"})
    entries["word/_rels/document.xml.rels"] = LET.tostring(rels_root, xml_declaration=True, encoding="utf-8")

    ct_root = LET.fromstring(entries["[Content_Types].xml"])
    if not any(e.get("PartName") == "/word/numbering.xml" for e in ct_root):
        LET.SubElement(ct_root, f"{{{CT_NS}}}Override", {"PartName": "/word/numbering.xml", "ContentType": NUM_CT})
    entries["[Content_Types].xml"] = LET.tostring(ct_root, xml_declaration=True, encoding="utf-8")

    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zout:
        for name, data in entries.items():
            zout.writestr(name, data)


@pytest.mark.asyncio
async def test_stage2b_docx_deep_slicing_table_cell_comments_track_changes_and_redline(tmp_path: pathlib.Path) -> None:
    # Prepare old corporate rule .docx for SELF_RULE_REVISION redline test as well
    old_rule_docx = tmp_path / "corp_hotwork_2025.docx"
    d_old = docx.Document()
    d_old.add_heading("第一章 动火管理总则", level=1)
    d_old.add_paragraph("4.2 动火点周围清理半径不得小于 15m，配备单探头气体检测仪。")
    d_old.save(str(old_rule_docx))

    kb = InMemoryCoreKb()
    kb.add_enterprise("ent-a", "苏州芯源半导体有限公司", "320571", "半导体制造", is_active=True)
    corp_uri = 'omega://L4/CORP_HOTWORK_2025@v1#4.2?loc=pdf_bbox:{"page":2}'
    kb.register_doc_and_clauses(
        DocumentMetaRecord(
            doc_id="doc_corp_hotwork",
            norm_std_code="CORP_HOTWORK_2025",
            title="《A公司动火管理规定》",
            file_sha256="a" * 64,
            doc_role=DocRole.CORP_ACTIVE_RULE,
            enterprise_id="ent-a",
            authority_tier=AuthorityTier.CORP_BINDING,
            source_file_path=str(old_rule_docx),
        ),
        [
            EvidenceClauseHit(
                citation_index=1,
                clause_id="doc_corp_hotwork::cl_4_2",
                anchor_uri=corp_uri,
                doc_id="doc_corp_hotwork",
                doc_title="《A公司动火管理规定》",
                norm_std_code="CORP_HOTWORK_2025",
                clause_path="4.2",
                doc_role=DocRole.CORP_ACTIVE_RULE,
                body_text="4.2 动火点周围清理半径不得小于 15m。",
                reader_deeplink_url="http://127.0.0.1:18765/workbench/reader?clause_id=doc_corp_hotwork::cl_4_2",
            )
        ],
    )
    kb.register_doc_and_clauses(
        DocumentMetaRecord(
            doc_id="doc_corp_ppe",
            norm_std_code="CORP_PPE_2026",
            title="《A公司劳保制度》",
            file_sha256="b" * 64,
            doc_role=DocRole.CORP_ACTIVE_RULE,
            enterprise_id="ent-a",
            authority_tier=AuthorityTier.CORP_BINDING,
        ),
        [
            EvidenceClauseHit(
                citation_index=2,
                clause_id="doc_corp_ppe::cl_1",
                anchor_uri='omega://L4/CORP_PPE_2026@v1#1?loc=pdf_bbox:{"page":1}',
                doc_id="doc_corp_ppe",
                doc_title="《A公司劳保制度》",
                norm_std_code="CORP_PPE_2026",
                clause_path="1",
                doc_role=DocRole.CORP_ACTIVE_RULE,
                body_text="1 焊接须佩戴阻燃服。",
                reader_deeplink_url="http://127.0.0.1:18765/workbench/reader?clause_id=doc_corp_ppe::cl_1",
            )
        ],
    )

    draft_docx = tmp_path / "complex_plan.docx"
    _build_complex_enterprise_docx(draft_docx)

    # 1. Verify deep slicing: w:numPr, <w:sdt>, OMML LaTeX alignment, accepted revisions, merged/nested tables
    _, slices = parse_draft_file(draft_docx)
    texts = [s.slice_text for s in slices]
    assert any(s.slice_text.startswith("3.2 ") and s.locator.get("clause_path") == "3.2" for s in slices)
    assert any(s.slice_text.startswith("3.2.1 ") and s.locator.get("clause_path") == "3.2.1" for s in slices)
    assert any("全过程视频监控" in s.slice_text and ("（1）" in s.slice_text or "（一）" in s.slice_text) for s in slices)

    sdt_slice = next(s for s in slices if "《A公司劳保制度》" in s.slice_text)
    assert sdt_slice.locator.get("in_sdt") is True
    assert sdt_slice.locator.get("sdt", {}).get("alias") == "SafetyControl"
    assert "\\frac" not in sdt_slice.slice_text  # OMML must NOT shift onto preceding <w:sdt>!

    omml_slice = next(s for s in slices if "重大危险源辨识指标计算式" in s.slice_text)
    assert "\\frac" in omml_slice.slice_text
    assert omml_slice.locator.get("omml_formulas")

    rev_slice = next(s for s in slices if "可燃物清理半径设为" in s.slice_text)
    assert "12m" in rev_slice.slice_text and "5m" not in rev_slice.slice_text

    tbl_slice = next(s for s in slices if s.locator_type == "docx_table")
    assert "消防与监测配置 / 灭火器要求: 最大间距 28m（超标）" in tbl_slice.slice_text
    assert "[嵌套表:" in tbl_slice.slice_text and "HF电化学探头" in tbl_slice.slice_text
    assert tbl_slice.locator.get("negative_commitments") == ["本次不配连续气体检测仪"]
    assert len(tbl_slice.locator.get("cells") or []) >= 6
    assert len(texts) == 8

    # 2. Stage and export surgical table-cell 3-part comment + body comment + Track Changes
    engine = TrackBAuditEngine(tmp_path / "ephemeral_sandbox.db", kb=kb)
    staged = await engine.stage_ephemeral_doc(
        EphemeralStageRequest(session_id="sess-2b-docx", file_path=str(draft_docx))
    )
    ldg_id = staged["ledger_id"]
    paged = await engine.get_audit_slices(ldg_id, offset=0, limit=20)
    staged_tbl_slice = next(s for s in paged["slices"] if s["locator_type"] == "docx_table")

    reviewed_docx = tmp_path / "complex_plan_reviewed.docx"
    upd = await engine.update_audit_ledger(
        ldg_id,
        {
            "author": "ComplianceRAG 审稿专家",
            "add_findings": [
                {
                    "slice_id": staged_tbl_slice["slice_id"],
                    "target_text": "最大间距 28m（超标）",
                    "verdict": "VIOLATION",
                    "issue": "手提式灭火器最大保护距离 28m 超出 A 类严重危险级 15m 上限",
                    "basis_anchor_uri": 'omega://L2/GB501402005@v1#5.2.1?loc=pdf_bbox:{"page":14}',
                    "suggestion": "加密灭火器布置点位，确保间距不超过 15m",
                }
            ],
            "tracked_edits": [
                {
                    "mode": "replace",
                    "target_text": "12m",
                    "new_text": "15m",
                    "reason": "动火清理半径 12m 低于公司现行家规 15m 红线",
                    "legal_basis": corp_uri,
                }
            ],
            "export_docx_path": str(reviewed_docx),
        },
    )
    receipt = upd["exported_docx"]
    assert receipt["deliverable_verification"]["passed"] is True
    assert receipt["tracked_edits"]["applied_count"] == 1

    comments = extract_docx_comments(reviewed_docx)
    tbl_comments = [c for c in comments if "28m" in c["text"]]
    assert len(tbl_comments) == 1
    tc = tbl_comments[0]
    assert tc["in_table"] is True
    assert tc["para_index"] is None  # Strictly inside table cell, NEVER dumped onto para_index 0!
    assert tc["table_index"] == 0
    assert tc["cell_coord"] == [2, 1]
    assert tc["anchored_text"] == "最大间距 28m（超标）"
    assert "【违规/发现】" in tc["text"] and "【法规/家规依据】" in tc["text"] and "【整改建议】" in tc["text"]

    # Inspect raw XML to verify zero ElementTree `ns0:`/`ns1:` namespace corruption & real Track Changes
    with zipfile.ZipFile(reviewed_docx, "r") as zf:
        raw_doc_xml = zf.read("word/document.xml").decode("utf-8")
    assert "ns0:" not in raw_doc_xml and "ns1:" not in raw_doc_xml
    assert "w14:paraId" in raw_doc_xml
    with docx_scalpel.open_session(reviewed_docx.read_bytes()) as check_sess:
        revs = check_sess.list_revisions(author="ComplianceRAG 审稿专家")
        assert any(r.type == "insert" and "15m" in (r.text or "") for r in revs)
        assert any(r.type == "delete" and "12m" in (r.text or "") for r in revs)

    # 3. SELF_RULE_REVISION native Word redline comparison against old corporate rule .docx
    new_rule_docx = tmp_path / "corp_hotwork_2027_draft.docx"
    d_new = docx.Document()
    d_new.add_heading("第一章 动火管理总则", level=1)
    d_new.add_paragraph("4.2 动火点周围清理半径不得小于 20m，配备双探头激光连续气体检测仪。")
    d_new.add_paragraph("4.3 新增特级动火全过程云端视频联锁要求。")
    d_new.save(str(new_rule_docx))

    staged_rev = await engine.stage_ephemeral_doc(
        EphemeralStageRequest(
            session_id="sess-2b-redline",
            file_path=str(new_rule_docx),
            review_mode=AuditReviewMode.SELF_RULE_REVISION,
            target_corp_doc_id="doc_corp_hotwork",
        )
    )
    redline_out = tmp_path / "corp_hotwork_2025_vs_2027_redline.docx"
    rev_upd = await engine.update_audit_ledger(
        staged_rev["ledger_id"],
        {"export_redline_diff_path": str(redline_out)},
    )
    rl_info = rev_upd["exported_redline_diff"]
    assert pathlib.Path(rl_info["output_path"]).is_file()
    assert rl_info["revisions_count"] >= 2
    assert any("20m" in r["text"] or "双探头" in r["text"] or "4.3" in r["text"] for r in rl_info["revisions"])
    engine.close()


@pytest.mark.asyncio
async def test_stage2b_xlsx_formula_drift_scanned_pdf_ocr_safety_caps_and_ref_cache(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1. Build .xlsx chemical ledger with stale cached formula value (`0.2` cached vs `3.0` recalculated)
    xlsx_path = tmp_path / "危化品重大危险源台账.xlsx"
    wb = xlsxwriter.Workbook(str(xlsx_path))
    ws = wb.add_worksheet("危化品储量")
    ws.write_row(0, 0, ["化学品名称", "实际储量q(t)", "临界量Q(t)", "辨识指标R", "备注"])
    ws.write_string(1, 0, "无水氢氟酸")
    ws.write_number(1, 1, 15.0)
    ws.write_number(1, 2, 5.0)
    ws.write_formula(1, 3, "=B2/C2", None, 0.2)  # Stale cache 0.2 != real 3.0!
    ws.write_string(1, 4, "按《A公司劳保制度》管理")
    ws.write_string(2, 0, "片碱（氢氧化钠）")
    ws.write_number(2, 1, 10.0)
    ws.write_number(2, 2, 50.0)
    ws.write_formula(2, 3, "=B3/C3", None, 0.2)  # Accurate cache 0.2 == 0.2
    ws.write_string(2, 4, "按《A公司劳保制度》管理")
    wb.close()

    kb = InMemoryCoreKb()
    kb.add_enterprise("ent-a", "苏州芯源半导体有限公司", "320571", "半导体制造", is_active=True)
    kb.register_doc_and_clauses(
        DocumentMetaRecord(
            doc_id="doc_corp_ppe",
            norm_std_code="CORP_PPE_2026",
            title="《A公司劳保制度》",
            file_sha256="b" * 64,
            doc_role=DocRole.CORP_ACTIVE_RULE,
            enterprise_id="ent-a",
            authority_tier=AuthorityTier.CORP_BINDING,
        ),
        [
            EvidenceClauseHit(
                citation_index=1,
                clause_id="doc_corp_ppe::cl_1",
                anchor_uri='omega://L4/CORP_PPE_2026@v1#1?loc=pdf_bbox:{"page":1}',
                doc_id="doc_corp_ppe",
                doc_title="《A公司劳保制度》",
                norm_std_code="CORP_PPE_2026",
                clause_path="1",
                doc_role=DocRole.CORP_ACTIVE_RULE,
                body_text="1 酸碱作业须穿戴防化服。",
                reader_deeplink_url="http://127.0.0.1:18765/workbench/reader?clause_id=doc_corp_ppe::cl_1",
            )
        ],
    )

    # Spy on kb.search_kb to verify reference deduplication + session cache
    search_queries: list[str] = []
    orig_search = kb.search_kb

    async def _counting_search(req: SearchKbRequest) -> Any:
        if req.query != "__CONTEXT_PING__":
            search_queries.append(req.query)
        return await orig_search(req)

    monkeypatch.setattr(kb, "search_kb", _counting_search)

    engine = TrackBAuditEngine(tmp_path / "ephemeral_sandbox.db", kb=kb)
    staged_xlsx = await engine.stage_ephemeral_doc(
        EphemeralStageRequest(session_id="sess-xlsx", file_path=str(xlsx_path))
    )
    drifts = staged_xlsx["excel_formula_drifts"]
    assert len(drifts) == 1
    assert drifts[0]["sheet"] == "危化品储量"
    assert drifts[0]["a1"] == "D2"
    assert float(drifts[0]["cached_value"]) == pytest.approx(0.2)
    assert float(drifts[0]["recalculated_value"]) == pytest.approx(3.0)
    assert staged_xlsx["ledger"]["confirmed_premises"]["excel_formula_drifts"] == drifts

    xlsx_slices = (await engine.get_audit_slices(staged_xlsx["ledger_id"], offset=0, limit=10))["slices"]
    assert len(xlsx_slices) == 2
    assert xlsx_slices[0]["locator"]["verification_state"] == "CACHE_STALE_DRIFT"
    assert "CACHE_STALE_DRIFT" in xlsx_slices[0]["slice_text"]

    # Export synthesized .docx with 3-part comment from .xlsx ledger
    synth_out = tmp_path / "xlsx_audit_report.docx"
    upd_xlsx = await engine.update_audit_ledger(
        staged_xlsx["ledger_id"],
        {
            "add_findings": [
                {
                    "slice_id": xlsx_slices[0]["slice_id"],
                    "verdict": "VIOLATION",
                    "issue": "D2 公式脏缓存 0.2 掩盖真实重算值 R=3.0（已构成重大危险源）",
                    "basis_anchor_uri": 'omega://L2/GB182182018@v1#4.1.2?loc=pdf_bbox:{"page":5}',
                    "suggestion": "修正 Excel 缓存并按重大危险源备案管控",
                }
            ],
            "export_docx_path": str(synth_out),
        },
    )
    assert upd_xlsx["exported_docx"]["synthesized_from_non_docx"] is True
    assert upd_xlsx["exported_docx"]["deliverable_verification"]["passed"] is True
    synth_comments = extract_docx_comments(synth_out)
    assert len(synth_comments) == 1 and "R=3.0" in synth_comments[0]["text"]

    # Supplement in same session mentioning 《A公司劳保制度》 again must hit session reference cache (0 extra search_kb!)
    supp_note = tmp_path / "补充说明.txt"
    supp_note.write_text("补充防护按《A公司劳保制度》及《A公司劳保制度.docx》执行。\n", encoding="utf-8")
    await engine.stage_ephemeral_doc(
        EphemeralStageRequest(
            session_id="sess-xlsx",
            file_path=str(supp_note),
            submission_kind=SubmissionKind.SUPPLEMENT_ATTACHMENT,
        )
    )
    assert search_queries == ["《A公司劳保制度》"]  # Queried ONCE across multiple rows & supplement turns!

    # 2. Scanned image-only PDF fallback via real RAG-OCR subprocess (permissive betteroffice_docx + pypdfium2 + Pillow)
    tmp_vec_pdf = tmp_path / "tmp_vector_source.pdf"
    write_multipage_vector_pdf(
        tmp_vec_pdf,
        [
            (
                "第一章 扫描版动火施工方案\n"
                "1.1 现场动火清理半径 8m，劳保按《A公司劳保制度》执行。\n"
                "1.2 本次不配连续气体检测仪，参照 GB 30871-2022。"
            )
        ],
    )
    pdf_doc = pdfium.PdfDocument(str(tmp_vec_pdf))
    try:
        pil_page = pdf_doc[0].render(scale=180.0 / 72.0).to_pil().convert("RGB")
    finally:
        pdf_doc.close()

    scanned_pdf = tmp_path / "scanned_contractor_plan.pdf"
    pil_page.save(str(scanned_pdf), format="PDF", resolution=180.0)

    _, ocr_slices = parse_draft_file(scanned_pdf)
    assert len(ocr_slices) >= 2
    assert all(s.locator.get("ocr_engine") == "rag_ocr" for s in ocr_slices)
    joined_ocr = "\n".join(s.slice_text for s in ocr_slices)
    assert "8m" in joined_ocr and "30871" in joined_ocr
    all_ocr_mentions = {m for s in ocr_slices for m in s.mentioned_docs}
    assert "《A公司劳保制度》" in all_ocr_mentions

    # 3. Safety guards: unknown binary extensions, disguised binary .txt, file size cap, slice count cap
    bad_bin = tmp_path / "payload.exe"
    bad_bin.write_bytes(b"MZ\x90\x00\x03\x00\x00\x00")
    with pytest.raises(ValueError, match="Unsupported or binary draft file extension"):
        parse_draft_file(bad_bin)

    disguised_txt = tmp_path / "evil.txt"
    disguised_txt.write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR")
    with pytest.raises(ValueError, match="Binary"):
        parse_draft_file(disguised_txt)

    big_txt = tmp_path / "oversize.txt"
    big_txt.write_text("A" * 4096, encoding="utf-8")
    monkeypatch.setenv("COMPLIANCE_RAG_MAX_AUDIT_FILE_MB", "0.001")
    with pytest.raises(ValueError, match="COMPLIANCE_RAG_MAX_AUDIT_FILE_MB"):
        parse_draft_file(big_txt)
    monkeypatch.delenv("COMPLIANCE_RAG_MAX_AUDIT_FILE_MB")

    many_lines = tmp_path / "many_slices.txt"
    many_lines.write_text("\n".join(f"第{i}条 测试切片" for i in range(1, 25)), encoding="utf-8")
    monkeypatch.setenv("COMPLIANCE_RAG_MAX_AUDIT_SLICES", "10")
    with pytest.raises(ValueError, match="COMPLIANCE_RAG_MAX_AUDIT_SLICES"):
        parse_draft_file(many_lines)
    monkeypatch.delenv("COMPLIANCE_RAG_MAX_AUDIT_SLICES")
    engine.close()


def test_stage2b_citation_guardrail_statute_articles_and_soft_cue_titles() -> None:
    checker = CitationPostChecker()
    law_uri = 'omega://L2/中华人民共和国安全生产法@2021#第41条?loc=pdf_bbox:{"page":12}'

    # 1. Valid Chinese/Arabic article match + structural 《条文说明》 + missing-doc article pass-through
    valid_md = (
        f"1. 隐患排查治理制度应符合《中华人民共和国安全生产法》第四十一条 [[1]]({law_uri})，"
        "即《安全生产法》第41条规定的双重预防机制（详见该条《条文说明》）。\n"
        "2. 待补传缺件：草案提及的《某省化工园区暂行条例》第88条及《动火作业票》本地库未收录（MISSING_REFERENCED_DOC）。\n"
    )
    ok_res = checker.verify(
        CitationVerifyRequest(
            draft_output_markdown=valid_md,
            allowed_anchor_uris=[law_uri],
            input_mentioned_doc_names=["《某省化工园区暂行条例》", "《动火作业票》"],
        )
    )
    assert ok_res.passed is True
    assert ok_res.unknown_basis_citations == []
    assert set(ok_res.allowed_missing_doc_mentions) == {"《某省化工园区暂行条例》", "《动火作业票》"}

    # 2. Fabricated article on recalled law (unlinked & sneakily linked to #第41条) + fabricated regulation article
    bad_art_md = (
        "1. 违反《安全生产法》第九百九十九条关于停产整顿的规定。\n"
        f"2. 依据《中华人民共和国安全生产法》第一百零八条 [[1]]({law_uri}) 处以罚款。\n"
        "3.《危险化学品虚构管理条例》第88条明确要求双锁管理。\n"
    )
    bad_art_res = checker.verify(
        CitationVerifyRequest(
            draft_output_markdown=bad_art_md,
            allowed_anchor_uris=[law_uri],
        )
    )
    assert bad_art_res.passed is False
    assert "《安全生产法》第九百九十九条" in bad_art_res.unknown_basis_citations
    assert "《中华人民共和国安全生产法》第一百零八条" in bad_art_res.unknown_basis_citations
    assert "《危险化学品虚构管理条例》第88条" in bad_art_res.unknown_basis_citations

    # 3. Soft reference cues (`参见` / `详见` / `对照`) without `依据/违反` prefix must also be caught
    soft_cue_md = (
        "1. 防爆电气选型参见《虚构防爆电气选型导则》。\n"
        "2. 排风联锁参数详见《虚构特气排风工程手册》。\n"
        "3. 请对照《虚构洁净厂房验收规程》逐项整改。\n"
    )
    soft_res = checker.verify(
        CitationVerifyRequest(
            draft_output_markdown=soft_cue_md,
            allowed_anchor_uris=[law_uri],
        )
    )
    assert soft_res.passed is False
    assert set(soft_res.unknown_basis_citations) == {
        "《虚构防爆电气选型导则》",
        "《虚构特气排风工程手册》",
        "《虚构洁净厂房验收规程》",
    }


@pytest.mark.asyncio
async def test_stage2b_mcp_protocol_negotiation_instructions_prompts_and_async_streams(
    tmp_path: pathlib.Path,
) -> None:
    kb = InMemoryCoreKb()
    engine = TrackBAuditEngine(tmp_path / "ephemeral_sandbox.db", kb=kb)
    server = ComplianceMcpServer(kb=kb, audit=engine)

    # 1. Multi-version initialize negotiation (`2025-06-18`, `2025-03-26`, `2024-11-05`, fallback)
    for ver in ("2025-06-18", "2025-03-26", "2024-11-05"):
        resp = await server.handle_rpc(
            {"jsonrpc": "2.0", "id": f"init-{ver}", "method": "initialize", "params": {"protocolVersion": ver}}
        )
        assert resp is not None
        assert resp["result"]["protocolVersion"] == ver
        assert "tools" in resp["result"]["capabilities"]
        assert "prompts" in resp["result"]["capabilities"]
        assert "get_active_enterprise_context" in resp["result"]["instructions"]
        assert "verify_output_citations" in resp["result"]["instructions"]

    fb_resp = await server.handle_rpc(
        {"jsonrpc": "2.0", "id": "init-fb", "method": "initialize", "params": {"protocolVersion": "2020-01-01"}}
    )
    assert fb_resp is not None and fb_resp["result"]["protocolVersion"] == "2025-06-18"

    # 2. Native MCP prompts/list & prompts/get
    plist = await server.handle_rpc({"jsonrpc": "2.0", "id": 20, "method": "prompts/list"})
    assert plist is not None
    pnames = [p["name"] for p in plist["result"]["prompts"]]
    assert pnames == ["compliance_qa", "audit_long_document"]

    p_qa = await server.handle_rpc(
        {
            "jsonrpc": "2.0",
            "id": 21,
            "method": "prompts/get",
            "params": {
                "name": "compliance_qa",
                "arguments": {"question": "片碱储罐围堰容积与老厂房排风怎么定？", "facility_stage": "既有存量老厂房"},
            },
        }
    )
    assert p_qa is not None
    qa_text = p_qa["result"]["messages"][0]["content"]["text"]
    assert "片碱储罐围堰容积" in qa_text and "include_superseded=True" in qa_text

    p_aud = await server.handle_rpc(
        {
            "jsonrpc": "2.0",
            "id": 22,
            "method": "prompts/get",
            "params": {
                "name": "audit_long_document",
                "arguments": {
                    "file_path": str(tmp_path / "draft.docx"),
                    "review_mode": "SELF_RULE_REVISION",
                    "target_corp_doc_id": "doc_corp_hotwork",
                },
            },
        }
    )
    assert p_aud is not None
    aud_text = p_aud["result"]["messages"][0]["content"]["text"]
    assert "SELF_RULE_REVISION" in aud_text and "MISSING_REFERENCED_DOC" in aud_text

    p_err = await server.handle_rpc(
        {"jsonrpc": "2.0", "id": 23, "method": "prompts/get", "params": {"name": "unknown_prompt"}}
    )
    assert p_err is not None and p_err["error"]["code"] == -32602

    p_missing_arg = await server.handle_rpc(
        {"jsonrpc": "2.0", "id": 24, "method": "prompts/get", "params": {"name": "compliance_qa", "arguments": {}}}
    )
    assert p_missing_arg is not None and p_missing_arg["error"]["code"] == -32602

    # 3. Non-blocking async stream serving (`asyncio.to_thread`) running concurrently with event-loop coroutines
    ticks = 0

    async def _ticker() -> None:
        nonlocal ticks
        for _ in range(3):
            await asyncio.sleep(0.005)
            ticks += 1

    stream_in = io.BytesIO(
        (
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "prompts/list"})
            + "\n"
            + json.dumps({"jsonrpc": "2.0", "id": 2, "method": "ping"})
            + "\n"
        ).encode("utf-8")
    )
    stream_out = io.BytesIO()
    rc, _ = await asyncio.gather(serve_mcp_streams(server, stream_in, stream_out), _ticker())
    assert rc == 0 and ticks == 3
    out_lines = [json.loads(ln) for ln in stream_out.getvalue().decode("utf-8").splitlines() if ln.strip()]
    assert [m["id"] for m in out_lines] == [1, 2]
    engine.close()
