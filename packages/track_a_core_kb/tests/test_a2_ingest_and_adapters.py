# SPDX-License-Identifier: MIT
"""Milestone A2 tests: Pint physical unit redline, 3+1 mechanical adapters, real PDF/DOCX batch ingest, and OCR quality_alerts."""

from __future__ import annotations

import pathlib

import docx
import pymupdf as fitz
import pytest

from contracts.py.enums import DocRole, GenreAdapterId
from contracts.py.models import BatchIngestRequest
from packages.track_a_core_kb.adapters import (
    CN_SDS_STATUTORY_BASIS,
    build_default_adapter_registry,
)
from packages.track_a_core_kb.ingest import BatchIngestEngine
from packages.track_a_core_kb.lance_index import LanceProbeIndex
from packages.track_a_core_kb.sqlite_kb import SqliteKbStore
from packages.track_a_core_kb.units import (
    DimensionalityConversionForbiddenError,
    append_metric_reference_brackets,
    convert_pure_physical_unit,
)


def test_a2_pint_pure_physical_conversions_and_ppm_mgm3_redline() -> None:
    assert convert_pure_physical_unit(10.0, "ft", "m") == pytest.approx(3.048, rel=1e-3)
    assert convert_pure_physical_unit(100.0, "cfm", "m3/h") == pytest.approx(169.9, rel=1e-2)
    assert convert_pure_physical_unit(150.0, "fpm", "m/s") == pytest.approx(0.762, rel=1e-2)

    # REDLINE 2: Strictly forbid ppm <-> mg/m3 without temperature, pressure, and molecular weight
    with pytest.raises(DimensionalityConversionForbiddenError):
        convert_pure_physical_unit(10.0, "ppm", "mg/m3")
    with pytest.raises(DimensionalityConversionForbiddenError):
        convert_pure_physical_unit(2.0, "mg/m³", "ppm")
    with pytest.raises(DimensionalityConversionForbiddenError):
        convert_pure_physical_unit(50.0, "ppb", "ug/m³")

    annotated = append_metric_reference_brackets("Exhaust velocity >= 150 fpm, HF limit 3 ppm (MAC 2 mg/m³).")
    assert "[≈ 0.762 m/s]" in annotated
    assert "3 ppm [" not in annotated
    assert "2 mg/m³ [" not in annotated


def _create_gb_pdf_with_page12_anomaly(pdf_path: pathlib.Path) -> None:
    doc = fitz.open()
    p1 = doc.new_page(width=595, height=842)
    p1.insert_text(
        (50, 70),
        "GB 50016-2014 建筑设计防火规范\n1 范围\n本规范适用于新建、扩建和改建的工业与民用建筑。\n"
        "3 厂房和仓库\n3.4.1 除满足下列条件外，严禁在甲类厂房内设置办公室：\n"
        "a) 采用耐火极限不低于 3.00h 的防爆墙隔开；\nb) 独立设置安全出口。",
        fontname="china-s",
        fontsize=11,
    )
    # Pad pages 2..11 quickly
    for pg_i in range(2, 12):
        pg = doc.new_page(width=595, height=842)
        pg.insert_text((50, 70), f"3.4.{pg_i} 一般防火构造条文第 {pg_i} 项规定。", fontname="china-s", fontsize=11)

    # Page 12: inject an uncaptioned embedded image box (suspected text miscut as image) + garble
    p12 = doc.new_page(width=595, height=842)
    p12.insert_text((50, 70), "3.4.12 防爆泄压面积计算要求：乱码□□□", fontname="china-s", fontsize=11)
    pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 120, 40), False)
    pix.clear_with(200)
    p12.insert_image(fitz.Rect(50, 300, 480, 420), pixmap=pix)

    # Page 13: post-matter 条文说明
    p13 = doc.new_page(width=595, height=842)
    p13.insert_text(
        (50, 70),
        "附：条文说明\n3.4.1 本条为强制性条文，明确了甲类厂房严禁设办公室的否定前提与防爆墙例外条件。",
        fontname="china-s",
        fontsize=11,
    )
    doc.save(str(pdf_path))
    doc.close()


def _create_generic_docx(docx_path: pathlib.Path) -> None:
    d = docx.Document()
    d.add_heading("设备日常巡检作业指导书", level=1)
    d.add_paragraph("文号：Q/GEN-SOP-2026")
    d.add_heading("一、巡检频次与记录要求", level=2)
    d.add_paragraph("每班次对排风风机压差表进行不少于 2 次点检并如实登记。")
    tbl = d.add_table(rows=2, cols=2)
    tbl.cell(0, 0).text = "巡检部位"
    tbl.cell(0, 1).text = "压差合格范围"
    tbl.cell(1, 0).text = "酸雾洗涤塔排风管"
    tbl.cell(1, 1).text = "-150 Pa ~ -350 Pa"
    d.save(str(docx_path))


def test_a2_batch_folder_ingest_3plus1_adapters_and_ocr_alerts(tmp_path: pathlib.Path) -> None:
    kb = SqliteKbStore(tmp_path / "kb_store.db")
    lance = LanceProbeIndex(tmp_path / "lance_store")
    engine = BatchIngestEngine(kb, lance, build_default_adapter_registry())

    batch_dir = tmp_path / "incoming_corpus"
    (batch_dir / "stds").mkdir(parents=True)
    (batch_dir / "laws").mkdir(parents=True)
    (batch_dir / "sds").mkdir(parents=True)
    (batch_dir / "misc").mkdir(parents=True)

    # 1. NAT_STANDARD real PDF with page 12 anomaly & post-matter 条文说明
    _create_gb_pdf_with_page12_anomaly(batch_dir / "stds" / "GB50016_2014.pdf")

    # 2. STATUTE_LAW multi-paragraph articles with obligation <-> penalty cross-reference
    (batch_dir / "laws" / "中华人民共和国安全生产法.txt").write_text(
        "中华人民共和国安全生产法\n中华人民共和国主席令 第八十八号\n自2021年9月1日起施行\n"
        "第二章 生产经营单位的安全生产保障\n"
        "第二十四条 矿山、金属冶炼、建筑施工、运输单位和危险物品的生产、经营、储存、装卸单位，应当设置安全生产管理机构或者配备专职安全生产管理人员。\n"
        "前款规定以外的其他生产经营单位，从业人员超过一百人的，应当设置安全生产管理机构或者配备专职安全生产管理人员。\n"
        "第六章 法律责任\n"
        "第九十七条 生产经营单位违反本法第二十四条规定，未按照规定设置安全生产管理机构的，责令限期改正，处十万元以下的罚款。\n",
        encoding="utf-8",
    )

    # 3. Two distinct 16-section SDS files (HF 7664-39-3 vs IPA 67-63-0)
    (batch_dir / "sds" / "氢氟酸_SDS.md").write_text(
        "化学品安全技术说明书\n第1部分 化学品及企业标识\n化学品中文名：氢氟酸\n化学品英文名：Hydrofluoric acid\n"
        "第3部分 成分/组成信息\n纯品/混合物：混合物 | CAS号：7664-39-3\n"
        "第8部分 接触控制和个体防护\n中国职业接触限值（GBZ 2.1）：最高容许浓度 MAC 2 mg/m³；必须佩戴氟橡胶手套与全面罩。\n"
        "第9部分 理化特性\n外观与性状：无色发烟液体，有强烈刺激性气味。\n",
        encoding="utf-8",
    )
    (batch_dir / "sds" / "异丙醇_SDS.md").write_text(
        "化学品安全技术说明书\n第1部分 化学品及企业标识\n化学品中文名：异丙醇\n化学品英文名：Isopropanol\n"
        "第3部分 成分/组成信息\nCAS号：67-63-0\n"
        "第8部分 接触控制和个体防护\n中国职业接触限值（GBZ 2.1）：PC-TWA 350 mg/m³，PC-STEL 700 mg/m³。\n"
        "第9部分 理化特性\n闪点：12 ℃（闭杯）。\n",
        encoding="utf-8",
    )

    # 4. GENERIC_FALLBACK DOCX
    _create_generic_docx(batch_dir / "misc" / "巡检作业指导书.docx")

    # 5. Corrupted PDF (verifies non-blocking PARSE_FAILED accounting)
    (batch_dir / "misc" / "corrupt_empty.pdf").write_bytes(b"NOT_A_VALID_PDF_BINARY")

    status = engine.run_batch(
        BatchIngestRequest(
            folder_or_file_paths=[str(batch_dir)],
            doc_role=DocRole.EXTERNAL_NORM,
            adapter_hint=GenreAdapterId.AUTO,
        )
    )
    assert status.job_status == "COMPLETED"
    assert status.total_files == 6
    assert status.failed_files == 1
    assert status.low_conf_warn_files == 1
    assert status.auto_passed_files == 4

    # Verify adapter routing across all 4 genres
    adapters_in_db = {
        r["title"]: (r["genre_adapter"], r["doc_subject_meta_json"])
        for r in kb.conn.execute("SELECT title, genre_adapter, doc_subject_meta_json FROM documents").fetchall()
    }
    detected_genres = {v[0] for v in adapters_in_db.values()}
    assert detected_genres == {"NAT_STANDARD", "STATUTE_LAW", "SDS_16SEC", "GENERIC_FALLBACK"}

    # Verify NAT_STANDARD locked lead-in negative stem + a)/b) items + bound 条文说明
    gb_cl = kb.conn.execute(
        "SELECT body_text, explanation_text FROM clauses WHERE clause_path = '3.4.1'"
    ).fetchone()
    assert gb_cl is not None
    assert "严禁在甲类厂房内设置办公室" in gb_cl["body_text"]
    assert "a) 采用耐火极限不低于 3.00h" in gb_cl["body_text"]
    assert "b) 独立设置安全出口" in gb_cl["body_text"]
    assert "强制性条文" in gb_cl["explanation_text"]

    # Verify STATUTE_LAW merged multi-paragraph '款' into 第24条 & created obligation<->penalty citations
    law_cl24 = kb.conn.execute(
        "SELECT clause_id, body_text FROM clauses WHERE clause_path = '第24条'"
    ).fetchone()
    assert law_cl24 is not None
    assert "前款规定以外的其他生产经营单位" in law_cl24["body_text"]
    cits = kb.conn.execute(
        "SELECT dst_clause_path, edge_type FROM citations WHERE src_clause_id = ?", (law_cl24["clause_id"],)
    ).fetchall()
    assert any(r["dst_clause_path"] == "第97条" for r in cits)

    # Verify SDS_16SEC locked China statutory basis & stamped CAS + ChemName on Section 8/9 probes (zero cross-chem leak)
    sds_docs = kb.conn.execute(
        "SELECT doc_id, doc_subject_meta_json FROM documents WHERE genre_adapter = 'SDS_16SEC'"
    ).fetchall()
    assert len(sds_docs) == 2
    for sd in sds_docs:
        assert CN_SDS_STATUTORY_BASIS in sd["doc_subject_meta_json"]

    hf_sec8_probes = kb.conn.execute(
        "SELECT text_clean FROM search_probes WHERE clause_path = 'sec_08' AND text_clean LIKE '%7664-39-3%'"
    ).fetchall()
    assert len(hf_sec8_probes) >= 1
    for p in hf_sec8_probes:
        assert "氢氟酸" in p["text_clean"]
        assert "中国法定口径" in p["text_clean"]
        assert "67-63-0" not in p["text_clean"]

    # Verify OCR page 12 anomaly was pushed asynchronously to quality_alerts
    p12_alerts = kb.conn.execute(
        "SELECT page_no, reason, review_status FROM quality_alerts WHERE page_no = 12"
    ).fetchall()
    assert len(p12_alerts) >= 1
    reasons = {r["reason"] for r in p12_alerts}
    assert "SUSPECTED_TEXT_MISCUT_AS_IMAGE" in reasons or "LOW_CHAR_CONFIDENCE_GARBLE" in reasons
    assert all(r["review_status"] == "PENDING" for r in p12_alerts)

    kb.close()
