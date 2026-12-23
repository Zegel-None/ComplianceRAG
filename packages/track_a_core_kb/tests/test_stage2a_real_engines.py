# SPDX-License-Identifier: MIT
"""Stage 2A Real-Engine Integration Tests under `COMPLIANCE_RAG_REQUIRE_REAL_ENGINES=1`.

Verifies all 4 real local engines end-to-end with zero stubs/pseudo-vectors:
1. `omega-ir v1.2` hashing delegation, 9 structured SQLite tables, and cross-page pure-table continuation binding.
2. `RAG-OCR` persistent hot worker (`rag_ocr.batch_worker`) on real `难题集` PDFs: 0 false-positive alerts on normal
   figures, real `crop.png` & `overlays` / `reconstructed_image_url` on anomaly pages, and `0.0 MB` post-exit VRAM.
3. `RAG-Office` `.docx` (`<w:numPr>` numbering + OMML math formula + merged table + HTML/PNG previews) and `.xlsx`
   (merged headers + Rust formula recalculation catching `CACHE_STALE_DRIFT` + `metrics` + preview PNG).
4. `RAG-Retrieval` Rank-Core v2 + real `1024`-dim `Qwen3-Embedding-0.6B` cross-lingual recall, chemical/special-gas
   colloquial alias bridge (拷问 51B), `AbstainGate` OOD/fictional-standard abstention, and `cpu_lexical` profile.
"""

from __future__ import annotations

import pathlib
from typing import Any

import docx
import pytest
import xlsxwriter
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import qn

import packages.track_a_core_kb.lance_index as lance_mod
from contracts.py.enums import DocRole, TrackScope
from contracts.py.models import BatchIngestRequest, SearchKbRequest
from packages.track_a_core_kb import CoreKbService
from packages.track_a_core_kb.bridges.ocr_worker_bridge import resolve_rag_ocr_paths
from packages.track_a_core_kb.ingest import SUPPORTED_EXTENSIONS


def _read_stream_bytes(payload: pathlib.Path | bytes) -> bytes:
    if isinstance(payload, pathlib.Path):
        return payload.read_bytes()
    return payload


def _set_word_numpr(paragraph: Any, *, num_id: int = 1, ilvl: int = 0) -> None:
    p_pr = paragraph._p.get_or_add_pPr()
    num_pr = p_pr.find(qn("w:numPr"))
    if num_pr is None:
        num_pr = OxmlElement("w:numPr")
        p_pr.append(num_pr)
    ilvl_el = num_pr.find(qn("w:ilvl"))
    if ilvl_el is None:
        ilvl_el = OxmlElement("w:ilvl")
        num_pr.append(ilvl_el)
    ilvl_el.set(qn("w:val"), str(ilvl))
    num_el = num_pr.find(qn("w:numId"))
    if num_el is None:
        num_el = OxmlElement("w:numId")
        num_pr.append(num_el)
    num_el.set(qn("w:val"), str(num_id))


def test_stage2a_zero_agpl_zero_pseudo_vectors_and_anti_cheat_guard(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("COMPLIANCE_RAG_REQUIRE_REAL_ENGINES", "1")

    # 1. Verify 1024-dim schema & preserved integration_server exports, with pseudo-vectors physically deleted
    assert lance_mod.DEFAULT_EMBED_DIM == 1024
    assert lance_mod.LANCE_TABLE_NAME == "rag_chunks"
    schema = lance_mod.build_rag_chunks_schema()
    assert schema.field("dense_vec").type.list_size == 1024
    assert not hasattr(lance_mod, "_BILINGUAL_CONCEPT_PAIRS")
    assert not hasattr(lance_mod, "_hash_embed_one")

    # 2. Verify SUPPORTED_EXTENSIONS includes spreadsheets
    for ext in (".docx", ".xlsx", ".xls", ".xlsb", ".ods", ".pdf"):
        assert ext in SUPPORTED_EXTENSIONS

    # 3. Verify zero pymupdf/fitz imports anywhere in Track A & pyproject.toml
    track_a_root = pathlib.Path(lance_mod.__file__).resolve().parent
    repo_root = track_a_root.parents[1]
    pyproject_txt = (repo_root / "pyproject.toml").read_text(encoding="utf-8").lower()
    assert "pymupdf" not in pyproject_txt

    for py_file in track_a_root.rglob("*.py"):
        if py_file.name == "test_stage2a_real_engines.py":
            continue
        src = py_file.read_text(encoding="utf-8")
        assert "import pymupdf" not in src, f"Forbidden import in {py_file}"
        assert "import fitz" not in src, f"Forbidden import in {py_file}"

    # 4. Anti-cheat hard failure when upstream engine binary/python is missing
    monkeypatch.setenv("COMPLIANCE_RAG_OCR_PYTHON", str(repo_root / "_missing_python_.exe"))
    with pytest.raises(FileNotFoundError):
        resolve_rag_ocr_paths()


@pytest.mark.asyncio
async def test_stage2a_real_rag_ocr_hard_corpus_figures_crops_overlays_and_zero_vram(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("COMPLIANCE_RAG_REQUIRE_REAL_ENGINES", "1")
    ocr_repo, _ = resolve_rag_ocr_paths()
    hard_dir = ocr_repo / "难题集"
    assert hard_dir.is_dir(), f"Expected real RAG-OCR hard corpus at {hard_dir}"

    clean_fig_pdf = hard_dir / "GB_T 48167-2026 定量核磁共振波谱氢谱内标法分析通则.pdf"
    anomaly_pdf = hard_dir / "GB／T 20001.2-2015 标准编写规则 第2部分：符号标准.pdf"
    assert clean_fig_pdf.is_file()
    assert anomaly_pdf.is_file()

    svc = CoreKbService(tmp_path / "ws_stage2a_ocr")
    try:
        # 1) Clean 6-page multi-figure (4 figures) + multi-table (4 tables) GB/T PDF -> 0 false-positive alerts!
        job_clean = await svc.start_batch_ingest(
            BatchIngestRequest(folder_or_file_paths=[str(clean_fig_pdf)], doc_role=DocRole.EXTERNAL_NORM)
        )
        assert job_clean.job_status == "COMPLETED"
        assert job_clean.failed_files == 0
        assert job_clean.low_conf_warn_files == 0
        assert job_clean.auto_passed_files == 1
        assert svc.ingestor.ocr_bridge.last_post_exit_gpu_memory_mb == 0.0

        clean_anomalies = await svc.list_ocr_anomalies(only_pending=False)
        assert clean_anomalies == []

        # Verify figure artifacts were copied to vault/{doc_id}/figures/*.png and stream real PNG bytes
        fig_art_row = svc.kb.conn.execute(
            "SELECT artifact_id, media_type, rel_path FROM artifacts WHERE artifact_kind IN ('figure', 'figure_crop') LIMIT 1"
        ).fetchone()
        assert fig_art_row is not None
        fig_payload, media_type = await svc.stream_reader_artifact(str(fig_art_row["artifact_id"]))
        fig_png = _read_stream_bytes(fig_payload)
        assert media_type == "image/png"
        assert fig_png.startswith(b"\x89PNG\r\n\x1a\n")
        assert len(fig_png) > 300

        # Verify structured omega-ir tables are populated in kb_store.db
        for tbl_name in (
            "table_assets",
            "table_cells",
            "page_manifests",
            "artifacts",
            "handoff_manifests",
            "index_outbox",
            "sync_watermark",
        ):
            cnt = svc.kb.conn.execute(f"SELECT COUNT(*) AS c FROM {tbl_name}").fetchone()["c"]
            assert cnt >= 1, f"Expected non-empty {tbl_name}, got 0 rows"

        # 2) Real OCR anomaly PDF -> real crop.png + overlays + reconstructed_image_url + 0.0 MB post-exit VRAM
        job_anom = await svc.start_batch_ingest(
            BatchIngestRequest(folder_or_file_paths=[str(anomaly_pdf)], doc_role=DocRole.EXTERNAL_NORM)
        )
        assert job_anom.job_status == "COMPLETED"
        assert job_anom.low_conf_warn_files == 1
        assert job_anom.peak_gpu_memory_mb >= 0.0
        assert svc.ingestor.ocr_bridge.last_post_exit_gpu_memory_mb == 0.0

        anomalies = await svc.list_ocr_anomalies(only_pending=True)
        assert len(anomalies) >= 1
        target_alert = anomalies[0]
        assert target_alert.raw_crop_image_rel_path != ""

        crop_payload = await svc.stream_ocr_crop_png(target_alert.alert_id)
        crop_bytes = _read_stream_bytes(crop_payload)
        assert crop_bytes.startswith(b"\x89PNG\r\n\x1a\n")
        assert len(crop_bytes) > 250  # Real PNG crop, never 1x1 fallback

        preview = await svc.get_anomaly_reconstruct_preview(target_alert.alert_id)
        assert preview["crop_image_url"].endswith(f"/api/v1/ocr-review/{target_alert.alert_id}/crop.png")
        assert len(preview["overlays"]) >= 1
        assert all(len(ov["bbox"]) == 4 and ov["text"] for ov in preview["overlays"])
        assert preview["reconstructed_image_url"] is not None
        recon_art_id = preview["reconstructed_image_url"].rsplit("/", 1)[-1]
        recon_payload, recon_mime = await svc.stream_reader_artifact(recon_art_id)
        recon_bytes = _read_stream_bytes(recon_payload)
        assert recon_mime == "image/png"
        assert recon_bytes.startswith(b"\x89PNG\r\n\x1a\n")
        assert len(recon_bytes) > 500
    finally:
        svc.close()
        assert svc.ingestor.ocr_bridge.last_post_exit_gpu_memory_mb == 0.0


@pytest.mark.asyncio
async def test_stage2a_rag_office_docx_xlsx_and_pure_table_continuation_page(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("COMPLIANCE_RAG_REQUIRE_REAL_ENGINES", "1")
    svc = CoreKbService(tmp_path / "ws_stage2a_office")
    try:
        # 1) DOCX with <w:numPr> automatic numbering + OMML superscript formula + Word table + header/footer noise
        docx_path = tmp_path / "防爆与毒物接触控制细则.docx"
        d = docx.Document()
        d.sections[0].header.paragraphs[0].text = "内部受控页眉噪声_勿入正文"
        d.sections[0].footer.paragraphs[0].text = "内部受控页脚噪声_第1页"

        d.add_heading("1 防爆泄压与毒物控制要求", level=1)
        p_num1 = d.add_paragraph("甲类厂房必须设置独立防爆泄压设施。", style="List Number")
        _set_word_numpr(p_num1, num_id=1, ilvl=0)
        p_num2 = d.add_paragraph("泄压面积按下列公式核算：", style="List Number")
        _set_word_numpr(p_num2, num_id=1, ilvl=0)
        omath = parse_xml(
            '<m:oMath xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math">'
            "<m:r><m:t>A=10CV</m:t></m:r>"
            "<m:sSup><m:e><m:r><m:t>V</m:t></m:r></m:e><m:sup><m:r><m:t>2/3</m:t></m:r></m:sup></m:sSup>"
            "</m:oMath>"
        )
        p_num2._p.append(omath)

        tbl = d.add_table(rows=2, cols=3)
        tbl.cell(0, 0).text = "危害因子"
        tbl.cell(0, 1).text = "PC-TWA限值"
        tbl.cell(0, 2).text = "监测频次"
        tbl.cell(1, 0).text = "四甲基氢氧化铵"
        tbl.cell(1, 1).text = "0.5 mg/m³"
        tbl.cell(1, 2).text = "每季度1次"
        d.save(str(docx_path))

        # 2) XLSX with multi-column merged headers + quantitative metrics + tampered formula cache (CACHE_STALE_DRIFT)
        xlsx_path = tmp_path / "危化品临界量与压力台账.xlsx"
        xw = xlsxwriter.Workbook(str(xlsx_path))
        ws = xw.add_worksheet("危化品台账")
        ws.merge_range("A1:B1", "储存单元信息")
        ws.merge_range("C1:E1", "安全限值与统计")
        ws.write("A2", "单元名称")
        ws.write("B2", "介质")
        ws.write("C2", "临界量（t）")
        ws.write("D2", "设计压力 / MPa")
        ws.write("E2", "罐体数量")

        ws.write("A3", "特气间1号柜")
        ws.write("B3", "甲硅烷")
        ws.write("C3", "不超过 5")
        ws.write("D3", "不小于 1.8")
        ws.write("E3", 4)

        ws.write("A4", "溶剂罐区2号罐")
        ws.write("B4", "异丙醇")
        ws.write("C4", "不超过 50")
        ws.write("D4", "不小于 0.6")
        ws.write("E4", 6)

        ws.write("A5", "合计")
        ws.write_formula("E5", "=SUM(E3:E4)", value=888)  # Stale cached 888 != true recalculated 10
        xw.close()

        # 3) Multi-page pure-table continuation document (Page 2 has ONLY a table & zero new clause heading)
        cont_md = tmp_path / "GBZ_续页附表测试.md"
        cont_md.write_text(
            "# GBZ 2.1-2019 工作场所有害因素职业接触限值\n"
            "4.1 工作场所空气中化学有害因素职业接触限值应符合表1规定。\n"
            "<!-- PAGE: 2 -->\n"
            "| 化学物质 | CAS号 | PC-TWA (mg/m³) | PC-STEL (mg/m³) |\n"
            "| --- | --- | --- | --- |\n"
            "| 丙二醇甲醚醋酸酯 | 108-65-6 | 50 | 100 |\n"
            "| N-甲基吡咯烷酮 | 872-50-4 | 40 | 80 |\n",
            encoding="utf-8",
        )

        job = await svc.start_batch_ingest(
            BatchIngestRequest(
                folder_or_file_paths=[str(docx_path), str(xlsx_path), str(cont_md)],
                doc_role=DocRole.EXTERNAL_NORM,
            )
        )
        assert job.job_status == "COMPLETED"
        assert job.total_files == 3
        assert job.failed_files == 0

        # Verify DOCX formula + table body + running header isolation + HTML/PNG preview artifacts
        docx_clauses = svc.kb.conn.execute(
            "SELECT c.body_text, c.rich_content FROM clauses c "
            "JOIN documents d ON d.doc_id = c.doc_id WHERE d.title LIKE '%防爆与毒物接触控制细则%'"
        ).fetchall()
        assert len(docx_clauses) >= 1
        combined_docx_body = "\n".join(str(r["body_text"]) for r in docx_clauses)
        combined_docx_html = "\n".join(str(r["rich_content"] or "") for r in docx_clauses)
        assert "2/3" in combined_docx_body
        assert "四甲基氢氧化铵" in combined_docx_body
        assert "0.5 mg/m³" in combined_docx_body
        assert "<table" in combined_docx_html.lower()
        assert "内部受控页眉噪声_勿入正文" not in combined_docx_body

        docx_arts = {
            r["artifact_kind"]: r["artifact_id"]
            for r in svc.kb.conn.execute(
                "SELECT a.artifact_kind, a.artifact_id FROM artifacts a "
                "JOIN documents d ON d.doc_id = a.doc_id WHERE d.title LIKE '%防爆与毒物接触控制细则%'"
            ).fetchall()
        }
        assert "html_preview" in docx_arts
        assert "page_image" in docx_arts
        html_payload, html_mime = await svc.stream_reader_artifact(str(docx_arts["html_preview"]))
        html_bytes = _read_stream_bytes(html_payload)
        assert "html" in html_mime
        assert "四甲基氢氧化铵" in html_bytes.decode("utf-8")

        # Verify XLSX CACHE_STALE_DRIFT alert + extracted quantitative metrics + sheet_preview_png
        drift_alerts = [a for a in await svc.list_ocr_anomalies(only_pending=False) if a.reason == "CACHE_STALE_DRIFT"]
        assert len(drift_alerts) >= 1

        metrics_cnt = svc.kb.conn.execute("SELECT COUNT(*) AS c FROM metrics").fetchone()["c"]
        assert metrics_cnt >= 4

        xlsx_preview_row = svc.kb.conn.execute(
            "SELECT artifact_id FROM artifacts WHERE artifact_kind = 'sheet_preview_png' LIMIT 1"
        ).fetchone()
        assert xlsx_preview_row is not None
        sheet_payload, sheet_mime = await svc.stream_reader_artifact(str(xlsx_preview_row["artifact_id"]))
        sheet_png = _read_stream_bytes(sheet_payload)
        assert sheet_mime == "image/png"
        assert sheet_png.startswith(b"\x89PNG\r\n\x1a\n")

        # Verify Page 2 pure-table continuation attached to Clause 4.1 with full cell limits in hit.body_text & SQLite rich_content
        hit_cont = await svc.search_kb(SearchKbRequest(query="丙二醇甲醚醋酸酯 PC-TWA 限值"))
        assert len(hit_cont.domestic_hits) >= 1
        top_c = next(h for h in hit_cont.domestic_hits if h.clause_path == "4.1")
        assert "丙二醇甲醚醋酸酯" in top_c.body_text
        assert "50" in top_c.body_text and "100" in top_c.body_text
        rich_row = svc.kb.conn.execute(
            "SELECT rich_content FROM clauses WHERE clause_id = ?", (top_c.clause_id,)
        ).fetchone()
        assert rich_row is not None and "<table" in str(rich_row["rich_content"] or "").lower()
    finally:
        svc.close()


@pytest.mark.asyncio
async def test_stage2a_qwen3_1024_cross_lingual_chemical_alias_bridge_abstain_and_cpu_lexical(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("COMPLIANCE_RAG_REQUIRE_REAL_ENGINES", "1")
    svc = CoreKbService(tmp_path / "ws_stage2a_ret")
    try:
        # 1) Novel cross-lingual pair completely outside old deleted 10-concept dictionary
        cn_cs = tmp_path / "GB30871_受限空间.md"
        cn_cs.write_text(
            "# GB 30871-2022 危险化学品企业特殊作业安全规范\n"
            "6.1.2 受限空间作业前应对受限空间内气体进行采样分析，氧含量合格范围为 19.5%～21%（体积分数）。\n",
            encoding="utf-8",
        )
        en_osha = tmp_path / "OSHA_1910_146.md"
        en_osha.write_text(
            "# OSHA 1910.146 Permit-Required Confined Spaces\n"
            "1910.146.2 Confined space entry: oxygen deficiency threshold is defined as an atmosphere "
            "containing less than 19.5% oxygen by volume, requiring supplied-air respirator protection.\n",
            encoding="utf-8",
        )

        # 2) SDS corpus WITHOUT colloquialisms in body text ("片碱" absent from NaOH SDS; "白电油" absent from n-Hexane SDS)
        naoh_sds = tmp_path / "氢氧化钠_SDS.md"
        naoh_sds.write_text(
            "# 化学品安全技术说明书\n"
            "第1部分 化学品及企业标识\n化学品中文名：氢氧化钠\n化学品英文名：Sodium hydroxide\n"
            "第3部分 成分/组成信息\nCAS号：1310-73-2\n"
            "第8部分 接触控制和个体防护\n中国职业接触限值（GBZ 2.1）：最高容许浓度 MAC 2 mg/m³；操作时佩戴防碱护目镜。\n",
            encoding="utf-8",
        )
        hexane_sds = tmp_path / "正己烷_SDS.md"
        hexane_sds.write_text(
            "# 化学品安全技术说明书\n"
            "第1部分 化学品及企业标识\n化学品中文名：正己烷\n化学品英文名：n-Hexane\n"
            "第3部分 成分/组成信息\nCAS号：110-54-3\n"
            "第8部分 接触控制和个体防护\n中国职业接触限值（GBZ 2.1）：PC-TWA 100 mg/m³，PC-STEL 180 mg/m³。\n",
            encoding="utf-8",
        )
        n2o_sds = tmp_path / "一氧化二氮_SDS.md"
        n2o_sds.write_text(
            "# 化学品安全技术说明书\n"
            "第1部分 化学品及企业标识\n化学品中文名：一氧化二氮\n化学品英文名：Nitrous oxide\n别名：高纯氧化亚氮特气\n"
            "第3部分 成分/组成信息\nCAS号：10024-97-2\n"
            "第8部分 接触控制和个体防护\n半导体CVD间排风联锁浓度报警设定值不应高于 25 ppm。\n",
            encoding="utf-8",
        )

        await svc.start_batch_ingest(
            BatchIngestRequest(
                folder_or_file_paths=[str(cn_cs), str(en_osha), str(naoh_sds), str(hexane_sds), str(n2o_sds)],
                doc_role=DocRole.EXTERNAL_NORM,
            )
        )

        # Verify embedder actually produced real 1024-dim Qwen3 vectors
        q_vec = lance_mod._embed_query_with_ruler(svc.lance.embedder, "受限空间缺氧氧含量阈值")
        assert q_vec is not None
        assert len(q_vec) == 1024
        assert any(abs(v) > 1e-4 for v in q_vec)

        # A) Novel cross-lingual Chinese -> English recall in DUAL_COMPARE
        res_xling = await svc.search_kb(
            SearchKbRequest(query="受限空间缺氧氧含量阈值", track_scope=TrackScope.DUAL_COMPARE)
        )
        assert len(res_xling.domestic_hits) >= 1
        assert len(res_xling.intl_hits) >= 1
        assert any("19.5%" in h.body_text and "oxygen deficiency" in h.body_text.lower() for h in res_xling.intl_hits)

        # B) Colloquialism "片碱" -> "氢氧化钠" (1310-73-2) + extra_meta["matched_chemical_aliases"]
        res_naoh = await svc.search_kb(SearchKbRequest(query="片碱职业接触限值 MAC"))
        assert len(res_naoh.domestic_hits) >= 1
        assert "氢氧化钠" in res_naoh.domestic_hits[0].doc_title
        assert "1310732" in res_naoh.domestic_hits[0].norm_std_code
        aliases_meta = res_naoh.extra_meta.get("matched_chemical_aliases") or []
        assert any(
            m["matched_term"] == "片碱"
            and m["canonical_name_zh"] == "氢氧化钠"
            and "1310-73-2" in m["cas_numbers"]
            and m["ambiguous"] is False
            for m in aliases_meta
        )

        # C) Semiconductor special-gas colloquialism "笑气" -> "一氧化二氮" (10024-97-2)
        res_n2o = await svc.search_kb(SearchKbRequest(query="笑气排风联锁报警"))
        assert any("10024972" in h.norm_std_code and "一氧化二氮" in h.doc_title for h in res_n2o.domestic_hits)
        assert any(m["matched_term"] == "笑气" for m in res_n2o.extra_meta["matched_chemical_aliases"])

        # D) Ambiguous colloquialism "白电油" -> surfaces n-Hexane AND flags ambiguity_note in extra_meta
        res_amb = await svc.search_kb(SearchKbRequest(query="白电油职业接触限值"))
        assert any("正己烷" in h.doc_title and "110543" in h.norm_std_code for h in res_amb.domestic_hits)
        amb_meta = res_amb.extra_meta.get("matched_chemical_aliases") or []
        assert any(
            m["matched_term"] == "白电油" and m["ambiguous"] is True and "110-54-3" in m["ambiguity_note"]
            for m in amb_meta
        )

        # E) AbstainGate: fictional standard code & unrelated OOD query cleanly abstain (0 hits!)
        res_fictional = await svc.search_kb(SearchKbRequest(query="GB 99999-2099 量子反重力反应堆防火间距要求"))
        assert res_fictional.domestic_hits == []
        assert res_fictional.intl_hits == []
        assert res_fictional.extra_meta.get("abstained") is True

        res_ood = await svc.search_kb(SearchKbRequest(query="红烧肉怎么做才好吃放多少冰糖和八角"))
        assert res_ood.domestic_hits == []
        assert res_ood.intl_hits == []
        assert res_ood.extra_meta.get("abstained") is True
    finally:
        svc.close()

    # F) Explicit `COMPLIANCE_RAG_RETRIEVAL_PROFILE=cpu_lexical` mode (Rank-Core v2 Tantivy dual-field Jieba BM25 + FTS5 trigram)
    monkeypatch.setenv("COMPLIANCE_RAG_RETRIEVAL_PROFILE", "cpu_lexical")
    svc_lex = CoreKbService(tmp_path / "ws_stage2a_lex")
    try:
        await svc_lex.start_batch_ingest(
            BatchIngestRequest(folder_or_file_paths=[str(cn_cs), str(naoh_sds)], doc_role=DocRole.EXTERNAL_NORM)
        )
        res_lex = await svc_lex.search_kb(SearchKbRequest(query="烧碱职业接触限值"))
        assert res_lex.extra_meta.get("ranking_profile") == "cpu_lexical"
        assert any("氢氧化钠" in h.doc_title for h in res_lex.domestic_hits)

        res_lex_miss = await svc_lex.search_kb(SearchKbRequest(query="GB 88888-2099 虚构超光速标准"))
        assert res_lex_miss.domestic_hits == []
        assert res_lex_miss.extra_meta.get("abstained") is True
    finally:
        svc_lex.close()
