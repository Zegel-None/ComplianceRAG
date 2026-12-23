# SPDX-License-Identifier: MIT
"""Milestone B1 unit tests: ephemeral_sandbox.db slicing, TTL physical purge, and kb_store isolation."""

from __future__ import annotations

import io
import pathlib

import docx
import pytest
from pypdf import PdfWriter

from contracts.py.enums import AuditReviewMode, SubmissionKind
from packages.track_b_audit_mcp.sandbox_db import EphemeralSandboxStore
from packages.track_b_audit_mcp.slicer import fix_docx_zip_casing, parse_draft_file


def _make_sample_docx(path: pathlib.Path) -> None:
    d = docx.Document()
    d.add_heading("第一章 动火作业概况", level=1)
    d.add_paragraph("1.1 本方案适用于3号厂房管廊焊接，劳保按《A公司劳保制度》执行。")
    d.add_heading("第二章 安全防护措施", level=1)
    d.add_paragraph("2.1 现场本次不配连续气体检测仪，详见附件《动火作业票》并参照 GB/T 99999。")
    tbl = d.add_table(rows=2, cols=2)
    tbl.cell(0, 0).text = "项目"
    tbl.cell(0, 1).text = "距离"
    tbl.cell(1, 0).text = "灭火器配置"
    tbl.cell(1, 1).text = "8m"
    d.save(str(path))


def _make_minimal_pdf_with_text(path: pathlib.Path, text_ascii: str) -> None:
    writer = PdfWriter()
    page = writer.add_blank_page(width=400, height=400)
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    page[NameObject("/Resources")] = DictionaryObject(
        {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
    )
    stream = DecodedStreamObject()
    stream.set_data(f"BT /F1 12 Tf 40 350 Td ({text_ascii}) Tj ET".encode("latin1"))
    page[NameObject("/Contents")] = stream
    with path.open("wb") as fh:
        writer.write(fh)


def test_b1_physical_isolation_forbids_kb_store(tmp_path: pathlib.Path) -> None:
    with pytest.raises(PermissionError, match="PHYSICAL_ISOLATION_VIOLATION"):
        EphemeralSandboxStore(tmp_path / "kb_store.db")
    with pytest.raises(PermissionError, match="PHYSICAL_ISOLATION_VIOLATION"):
        EphemeralSandboxStore(tmp_path / "prod_kb_store.sqlite")


def test_b1_docx_pdf_and_text_slicing_and_oa_zip_casing(tmp_path: pathlib.Path) -> None:
    docx_path = tmp_path / "draft_plan.docx"
    _make_sample_docx(docx_path)

    # Corrupt zip entry casing to simulate domestic OA/WPS export
    import zipfile

    corrupted = io.BytesIO()
    with zipfile.ZipFile(docx_path, "r") as zin, zipfile.ZipFile(corrupted, "w") as zout:
        for item in zin.infolist():
            nm = "[content_types].xml" if item.filename == "[Content_Types].xml" else item.filename
            zout.writestr(nm, zin.read(item.filename))
    docx_path.write_bytes(corrupted.getvalue())
    fixed = fix_docx_zip_casing(docx_path.read_bytes())
    assert b"[Content_Types].xml" in fixed

    sha, slices = parse_draft_file(docx_path)
    assert len(sha) == 64 and len(slices) == 5
    assert slices[1].chapter_label == "第一章 动火作业概况"
    assert "《A公司劳保制度》" in slices[1].mentioned_docs
    assert slices[3].locator.get("negative_commitments") == ["本次不配连续气体检测仪"]
    assert set(slices[3].mentioned_docs) == {"《动火作业票》", "GB/T 99999"}
    assert slices[4].locator_type == "docx_table"

    pdf_path = tmp_path / "draft_intl.pdf"
    _make_minimal_pdf_with_text(pdf_path, "1.1 Exhaust system per NFPA 318 and SEMI S2")
    _, pdf_slices = parse_draft_file(pdf_path)
    assert len(pdf_slices) == 1
    assert pdf_slices[0].locator_type == "pdf_page"
    assert "NFPA 318" in pdf_slices[0].mentioned_docs
    assert "SEMI S2" in pdf_slices[0].mentioned_docs

    txt_path = tmp_path / "draft_note.txt"
    txt_path.write_text("# 第一章 总则\n执行《A公司动火安全管理规定》及 GB 30871-2022。\n", encoding="utf-8")
    _, txt_slices = parse_draft_file(txt_path)
    assert len(txt_slices) == 2
    assert txt_slices[1].chapter_label == "第一章 总则"
    assert set(txt_slices[1].mentioned_docs) == {"《A公司动火安全管理规定》", "GB 30871-2022"}


def test_b1_ttl_auto_physical_erasure_and_manual_purge(tmp_path: pathlib.Path) -> None:
    now_box = [1_700_000_000]
    db_file = tmp_path / "ephemeral_sandbox.db"
    store = EphemeralSandboxStore(db_file, default_ttl_seconds=3600, clock=lambda: now_box[0])

    txt_path = tmp_path / "secret_draft.txt"
    secret_marker = "SECRET_DRAFT_TOKEN_XYZ_987654"
    txt_path.write_text(f"第一章 机密方案\n{secret_marker}\n", encoding="utf-8")
    sha, slices = parse_draft_file(txt_path)

    meta = store.insert_doc_and_slices(
        session_id="sess-1",
        filename=txt_path.name,
        file_sha256=sha,
        review_mode=AuditReviewMode.SUBORDINATE_PLAN,
        submission_kind=SubmissionKind.NEW_OR_FULL_REVISION,
        target_corp_doc_id=None,
        slices=slices,
    )
    doc_id = meta["ephemeral_doc_id"]
    assert store.get_doc(doc_id) is not None
    assert len(store.list_slices_for_docs([doc_id])) == 2

    # Advance clock past TTL -> read methods immediately hide expired rows without VACUUM, sweeper purge erases bytes
    now_box[0] += 3601
    assert store.get_doc(doc_id) is None
    assert store.list_slices_for_docs([doc_id]) == []
    assert store.purge_expired_or_all(force_all=False) == 1
    assert secret_marker.encode("utf-8") not in db_file.read_bytes()

    # Re-stage and test manual one-click force_all purge
    meta2 = store.insert_doc_and_slices(
        session_id="sess-2",
        filename=txt_path.name,
        file_sha256=sha,
        review_mode=AuditReviewMode.SUBORDINATE_PLAN,
        submission_kind=SubmissionKind.NEW_OR_FULL_REVISION,
        target_corp_doc_id=None,
        slices=slices,
    )
    purged = store.purge_expired_or_all(force_all=True)
    assert purged == 1
    assert store.get_doc(meta2["ephemeral_doc_id"]) is None
    assert secret_marker.encode("utf-8") not in db_file.read_bytes()
    store.close()
