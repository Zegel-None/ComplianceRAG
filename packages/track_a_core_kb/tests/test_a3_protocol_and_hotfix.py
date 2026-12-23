# SPDX-License-Identifier: MIT
"""Milestone A3 tests (Part 1): CoreKbProtocol compliance and Benchmark BM-01, BM-02, BM-03."""

from __future__ import annotations

import pathlib

import pymupdf as fitz
import pytest

from contracts.api.routes_stub import HotfixRequest
from contracts.py.enums import (
    AuthorityTier,
    DocRole,
    GenreAdapterId,
    TrackScope,
    ValidityStatus,
)
from contracts.py.models import BatchIngestRequest, SearchKbRequest
from contracts.py.protocols import CoreKbProtocol
from packages.track_a_core_kb import CoreKbService


def _make_12page_pdf_with_ocr_garble_on_p12(pdf_path: pathlib.Path) -> None:
    doc = fitz.open()
    for pg_idx in range(1, 13):
        page = doc.new_page(width=595, height=842)
        if pg_idx == 1:
            text = (
                "GB 50016-2014 建筑设计防火规范\n"
                "3 厂房和仓库\n"
                "3.4.1 甲类厂房与重要公共建筑的防火间距不应小于 50m。\n"
                "条文说明\n"
                "3.4.1 本条为强制性条文，甲类厂房火灾危险性极高，必须严格保证50m间距。\n"
            )
        elif pg_idx == 12:
            # Low-confidence garbled OCR characters on page 12 to trigger quality_alerts
            text = "3.12.1 防爆泄压面积计算公式：□□□ C=0.110 m2/m3 □□□"
        else:
            text = f"3.{pg_idx}.1 一般厂房安全疏散通道第 {pg_idx} 节正常条文要求，通道净宽不宜小于 1.4m。"
        page.insert_text((50, 72), text, fontname="china-s", fontsize=11)
    doc.save(str(pdf_path))
    doc.close()


@pytest.mark.asyncio
async def test_bm01_protocol_batch_ingest_and_dual_mode_hotfix(tmp_path: pathlib.Path) -> None:
    svc = CoreKbService(tmp_path / "ws_bm01")
    proto_ref: CoreKbProtocol = svc
    for method_name in (
        "start_batch_ingest",
        "get_ingest_job",
        "list_ocr_anomalies",
        "search_kb",
        "apply_hotfix",
        "export_backup",
    ):
        assert callable(getattr(proto_ref, method_name))

    docs_dir = tmp_path / "ingest_batch"
    docs_dir.mkdir()

    # 1) 12-page PDF standard with garbled OCR on page 12
    pdf_std = docs_dir / "GB50016_2014.pdf"
    _make_12page_pdf_with_ocr_garble_on_p12(pdf_std)

    # 2) Statute law with obligation <-> penalty cross reference
    law_md = docs_dir / "中华人民共和国安全生产法.md"
    law_md.write_text(
        "# 中华人民共和国安全生产法\n"
        "第三章 安全生产的保障\n"
        "第三十六条 安全设备的设计、制造、安装、使用、检测、维修、改造和报废，应当符合国家标准或者行业标准。\n"
        "第六章 法律责任\n"
        "第九十九条 生产经营单位违反本法第三十六条规定，未对安全设备进行经常性维护、保养和定期检测的，责令限期改正，处五万元以下的罚款。\n",
        encoding="utf-8",
    )

    # 3) 16-section SDS with CAS 7664-39-3
    sds_md = docs_dir / "氢氟酸_SDS.md"
    sds_md.write_text(
        "# 氢氟酸化学品安全技术说明书\n"
        "第1部分 化学品及企业标识\n化学品中文名：氢氟酸\nCAS No.: 7664-39-3\n"
        "第8部分 接触控制和个体防护\n最高容许浓度 MAC: 2 mg/m³（按F计，依据 GBZ 2.1）。\n",
        encoding="utf-8",
    )

    job = await svc.start_batch_ingest(
        BatchIngestRequest(
            folder_or_file_paths=[str(docs_dir)],
            doc_role=DocRole.EXTERNAL_NORM,
            adapter_hint=GenreAdapterId.AUTO,
            authority_tier=AuthorityTier.STATUTE_MANDATORY,
        )
    )
    assert job.job_status == "COMPLETED"
    assert job.total_files == 3
    assert job.failed_files == 0
    assert job.low_conf_warn_files >= 1
    fetched_job = await svc.get_ingest_job(job.job_id)
    assert fetched_job.job_id == job.job_id

    # Verify page 12 anomaly was asynchronously queued without blocking ingest
    anomalies = await svc.list_ocr_anomalies(only_pending=True)
    p12_alerts = [a for a in anomalies if a.page_no == 12]
    assert len(p12_alerts) >= 1
    target_clause_id = p12_alerts[0].owner_clause_id
    assert target_clause_id is not None

    # Check pre-hotfix split hashes & embedder call count
    before_row = svc.kb.conn.execute(
        "SELECT normative_digest, meta_hash FROM clauses WHERE clause_id = ?", (target_clause_id,)
    ).fetchone()
    assert before_row is not None
    embeds_before = svc.lance.embedder.call_count

    # Mode A: TEXT_FIX via CoreKbProtocol signature
    res_text = await svc.apply_hotfix(
        target_clause_id,
        "TEXT_FIX",
        "有爆炸危险的甲、乙类厂房宜采用敞开或半敞开式，泄压比 C 应取 0.110 m2/m3。",
    )
    assert res_text["status"] == "SYNCED"
    assert res_text["normative_digest"] != before_row["normative_digest"]
    assert res_text["meta_hash"] == before_row["meta_hash"]
    assert svc.lance.embedder.call_count == embeds_before + 1  # Strictly 1 single-card incremental embed!

    # Mode B: IMAGE_TO_TEXT via Workbench HotfixRequest with crop_bbox
    res_img = await svc.apply_hotfix(
        HotfixRequest(
            anchor_uri=res_text["anchor_uri"],
            clause_id=target_clause_id,
            op_type="IMAGE_TO_TEXT",
            patched_text="防爆泄压面积公式 A = 10 * C * V^(2/3)，其中长径比大于3时应分段计算泄压面积。",
            crop_bbox=[0.12, 0.25, 0.88, 0.45],
            operator_note="补录第12页公式截图",
        )
    )
    assert res_img["status"] == "SYNCED"

    # Pending page 12 alert is auto-marked FIXED, and new formula text is immediately searchable!
    remaining_p12 = [a for a in await svc.list_ocr_anomalies(only_pending=True) if a.page_no == 12]
    assert len(remaining_p12) == 0

    hit_formula = await svc.search_kb(SearchKbRequest(query="长径比大于3 分段计算泄压面积"))
    assert any(h.clause_id == target_clause_id for h in hit_formula.domestic_hits)

    # Statute 1-hop cross_ref_uris & SDS CAS lookup
    hit_law = await svc.search_kb(SearchKbRequest(query="安全生产法 第三十六条 安全设备"))
    assert len(hit_law.domestic_hits) >= 1
    art36 = next(h for h in hit_law.domestic_hits if h.clause_path == "第36条")
    assert len(art36.cross_ref_uris) >= 1
    assert any("#99" in u or "第99条" in u for u in art36.cross_ref_uris)

    hit_cas = await svc.search_kb(SearchKbRequest(query="7664-39-3 最高容许浓度"))
    assert any("氢氟酸" in h.doc_title for h in hit_cas.domestic_hits)
    svc.close()


@pytest.mark.asyncio
async def test_bm02_amendment_superseding_explanation_and_figures(tmp_path: pathlib.Path) -> None:
    svc = CoreKbService(tmp_path / "ws_bm02")

    # Base standard PDF with embedded drawing/figure rectangle + 条文说明
    base_pdf = tmp_path / "GB50160_2018.pdf"
    doc = fitz.open()
    pg = doc.new_page(width=595, height=842)
    pg.insert_text(
        (50, 70),
        "GB 50160-2018 石油化工企业设计防火标准\n"
        "5.2.1 液化烃罐组与全厂性重要设施的防火间距不应小于 60m（见图 5.2.1 总平面布置示意图）。\n"
        "条文说明\n"
        "5.2.1 液化烃泄漏扩散距离远，须严格控制防火间距。\n",
        fontname="china-s",
        fontsize=11,
    )
    # Insert raster pixmap image so extractor captures RawFigureRef for 1-hop figure_assets
    pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 120, 90), False)
    pix.clear_with(200)
    pg.insert_image(fitz.Rect(80, 220, 320, 380), pixmap=pix)
    doc.save(str(base_pdf))
    doc.close()

    await svc.start_batch_ingest(BatchIngestRequest(folder_or_file_paths=[str(base_pdf)]))

    # Ingest Amendment Sheet No. 1 ('第1号修改单') updating clause 5.2.1 -> 70m
    amd_md = tmp_path / "GB50160_2018_第1号修改单.md"
    amd_md.write_text(
        "# GB 50160-2018 石油化工企业设计防火标准 第1号修改单\n"
        "5.2.1 液化烃罐组与全厂性重要设施的防火间距不应小于 70m，并应设置可燃气体激光在线监测系统。\n"
        "条文说明\n"
        "5.2.1 本次修改单将防火间距由60m提高至70m，强化本质安全。\n",
        encoding="utf-8",
    )
    await svc.start_batch_ingest(BatchIngestRequest(folder_or_file_paths=[str(amd_md)]))

    # Default search (include_superseded=False): ONLY returns ACTIVE 70m amendment, hiding old 60m clause
    res_active = await svc.search_kb(SearchKbRequest(query="液化烃罐组 防火间距", include_superseded=False))
    assert len(res_active.domestic_hits) >= 1
    assert all(h.validity_status == ValidityStatus.ACTIVE for h in res_active.domestic_hits)
    top_hit = res_active.domestic_hits[0]
    assert "70m" in top_hit.body_text
    assert "提高至70m" in top_hit.explanation_text
    assert top_hit.reader_deeplink_url.startswith("http://127.0.0.1:")

    # Historical mode (include_superseded=True): surfaces SUPERSEDED 60m clause with replaced_by_anchor_uri & figure_assets
    res_hist = await svc.search_kb(SearchKbRequest(query="液化烃罐组 防火间距", include_superseded=True))
    superseded_hits = [h for h in res_hist.domestic_hits if h.validity_status == ValidityStatus.SUPERSEDED]
    assert len(superseded_hits) == 1
    old_hit = superseded_hits[0]
    assert "60m" in old_hit.body_text
    assert old_hit.replaced_by_anchor_uri == top_hit.anchor_uri
    assert len(old_hit.figure_assets) >= 1
    assert "reader_deeplink_url" in old_hit.figure_assets[0]

    # Explicit query for a fully repealed old standard returns historical clause + replacement pointer even when include_superseded=False
    old_only_md = tmp_path / "AQ3013_2008.md"
    old_only_md.write_text("# AQ 3013-2008 危险化学品从业单位安全标准化通用规范\n5.3.2 旧版风险评价条款。\n", encoding="utf-8")
    await svc.start_batch_ingest(BatchIngestRequest(folder_or_file_paths=[str(old_only_md)]))
    old_cid = str(
        svc.kb.conn.execute("SELECT clause_id FROM clauses WHERE clause_path = '5.3.2'").fetchone()["clause_id"]
    )
    await svc.supersede_clause(old_cid, replaced_by_anchor_uri=top_hit.anchor_uri, status_note="已被 GB/T 33000 替代")

    explicit_old = await svc.search_kb(SearchKbRequest(query="AQ 3013-2008 5.3.2", include_superseded=False))
    assert len(explicit_old.domestic_hits) >= 1
    assert explicit_old.domestic_hits[0].clause_id == old_cid
    assert explicit_old.domestic_hits[0].validity_status == ValidityStatus.SUPERSEDED
    assert explicit_old.domestic_hits[0].replaced_by_anchor_uri == top_hit.anchor_uri
    svc.close()


@pytest.mark.asyncio
async def test_bm03_cross_lingual_dual_compare_and_unit_brackets(tmp_path: pathlib.Path) -> None:
    svc = CoreKbService(tmp_path / "ws_bm03")

    cn_std = tmp_path / "GB50727_清洗排风.md"
    cn_std.write_text(
        "# GB 50727-2011 电子工业洁净厂房安全排风规范\n"
        "6.2.1 湿法清洗设备的局部排风系统应设置负压联锁报警装置，确保有害气体不外溢。\n",
        encoding="utf-8",
    )
    en_std = tmp_path / "SEMI_S2_0724.md"
    en_std.write_text(
        "# SEMI S2-0724 Environmental, Health, and Safety Guideline for Semiconductor Manufacturing Equipment\n"
        "14.3.2 Wet cleaning bench exhaust ventilation system shall maintain minimum airflow of 100 cfm "
        "and safety interlock trip below 25% LFL (ELV) within 10 ft clearance.\n",
        encoding="utf-8",
    )
    await svc.start_batch_ingest(BatchIngestRequest(folder_or_file_paths=[str(cn_std), str(en_std)]))

    # CN_ONLY: strictly domestic hits, intl_hits empty, has_intl_stds_in_kb == True
    res_cn = await svc.search_kb(
        SearchKbRequest(query="湿法清洗设备排风与安全要求", track_scope=TrackScope.CN_ONLY)
    )
    assert res_cn.has_intl_stds_in_kb is True
    assert len(res_cn.domestic_hits) >= 1
    assert len(res_cn.intl_hits) == 0

    # DUAL_COMPARE: Chinese query cross-lingually recalls English SEMI S2 in intl_hits with Pint metric brackets!
    res_dual = await svc.search_kb(
        SearchKbRequest(query="湿法清洗设备排风与安全要求", track_scope=TrackScope.DUAL_COMPARE)
    )
    assert len(res_dual.domestic_hits) >= 1
    assert len(res_dual.intl_hits) >= 1
    semi_hit = res_dual.intl_hits[0]
    assert "SEMI" in semi_hit.norm_std_code
    assert "LFL" in semi_hit.body_text and "ELV" in semi_hit.body_text
    assert "[≈" in semi_hit.body_text  # Pure physical Pint reference conversion preserved original + [≈ metric]
    svc.close()
