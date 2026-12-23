# SPDX-License-Identifier: MIT
"""Milestone A3 tests (Part 2): Benchmark Redlines BM-04, BM-05, BM-06, BM-07, and BM-08."""

from __future__ import annotations

import io
import pathlib
import zipfile

import pytest

from contracts.api.routes_stub import BookmarkNoteUpsertRequest, EnterpriseUpsertRequest
from contracts.py.enums import AuthorityTier, BackupExportScope, DocRole
from contracts.py.models import BatchIngestRequest, SearchKbRequest
from packages.track_a_core_kb import CoreKbService


@pytest.mark.asyncio
async def test_bm04_upward_region_cascade_and_sanitized_online_query(tmp_path: pathlib.Path) -> None:
    svc = CoreKbService(tmp_path / "ws_bm04")
    await svc.upsert_enterprise(
        EnterpriseUpsertRequest(
            enterprise_id="ent_suzhou",
            enterprise_name="阿斯麦半导体（苏州）有限公司",
            region_code="320571",  # Suzhou Industrial Park -> ['CN', '320000', '320500', '320571']
            industry_tag="集成电路制造",
            background_note="核心产线 FAB-2 二车间湿法刻蚀工段",
        )
    )
    await svc.activate_enterprise("ent_suzhou")

    for fname, reg, title, body in [
        ("cn_nat.md", "CN", "GB 30871-2022 危险化学品企业特殊作业安全规范", "5.1.1 特级动火作业应采集全过程作业影像。"),
        ("js_prov.md", "320000", "江苏省工业企业动火作业安全管理规定", "4.2.1 江苏省内工业企业动火作业实行电子票证管理。"),
        ("sz_city.md", "320500", "苏州市危险作业现场监护细则", "3.1.1 苏州市企业动火监护人须持证在岗。"),
        ("shenzhen.md", "440300", "深圳市工贸企业动火安全指引", "3.1.1 深圳市特区专项动火备案要求。"),
    ]:
        p = tmp_path / fname
        p.write_text(f"# {title}\n{body}\n", encoding="utf-8")
        await svc.start_batch_ingest(BatchIngestRequest(folder_or_file_paths=[str(p)], region_code=reg))

    res = await svc.search_kb(SearchKbRequest(query="企业动火作业安全监护规定"))
    assert res.active_enterprise_summary is not None
    assert res.active_enterprise_summary["region_ancestor_chain"] == ["CN", "320000", "320500", "320571"]
    hit_titles = {h.doc_title for h in res.domestic_hits}
    assert "GB 30871-2022 危险化学品企业特殊作业安全规范" in hit_titles
    assert "江苏省工业企业动火作业安全管理规定" in hit_titles
    assert "苏州市危险作业现场监护细则" in hit_titles
    assert "深圳市工贸企业动火安全指引" not in hit_titles  # 440300 strictly filtered out!

    # Unindexed grassroots policy query -> local_not_found_notice + 100% sanitized online query (zero leaks!)
    miss = await svc.search_kb(
        SearchKbRequest(
            query="阿斯麦半导体（苏州）有限公司 FAB-2二车间 1500 m3/h 园区蓝藻专项补贴申报办法 Q/ASML-09",
        )
    )
    assert len(miss.domestic_hits) == 0
    assert miss.extra_meta["local_not_found_notice"] != ""
    sq = miss.extra_meta["sanitized_online_search_query"]
    for secret in ("阿斯麦", "FAB-2", "二车间", "1500", "Q/ASML-09"):
        assert secret not in sq
    assert "蓝藻专项补贴申报办法" in sq
    svc.close()


@pytest.mark.asyncio
async def test_bm05_bm06_bm07_doc_roles_revision_diff_and_tombstone_notes(tmp_path: pathlib.Path) -> None:
    svc = CoreKbService(tmp_path / "ws_bm05_07")
    await svc.upsert_enterprise(
        EnterpriseUpsertRequest(
            enterprise_id="ent_chem",
            enterprise_name="华东精细化工有限公司",
            region_code="320500",
        )
    )
    await svc.activate_enterprise("ent_chem")

    # 1) External norm, 2) Active corporate rule v2024, 3) Historical archive
    ext_p = tmp_path / "GB30871.md"
    ext_p.write_text("# GB 30871-2022 特殊作业安全规范\n6.1.1 受限空间作业氧含量应为 19.5%~21%。\n", encoding="utf-8")
    corp_p = tmp_path / "企标_受限空间管理制度_2024.md"
    corp_p.write_text("# 公司受限空间安全管理制度(2024现行版)\n4.1.1 进入受限空间前30分钟内必须完成采样分析。\n", encoding="utf-8")
    arch_p = tmp_path / "2021车间隐患排查旧台账.md"
    arch_p.write_text("# 2021年受限空间隐患历史归档台账\n1.1 历史整改记录：采样记录表归档。\n", encoding="utf-8")

    await svc.start_batch_ingest(BatchIngestRequest(folder_or_file_paths=[str(ext_p)], doc_role=DocRole.EXTERNAL_NORM))
    await svc.start_batch_ingest(
        BatchIngestRequest(
            folder_or_file_paths=[str(corp_p)],
            doc_role=DocRole.CORP_ACTIVE_RULE,
            authority_tier=AuthorityTier.CORP_BINDING,
            enterprise_id="ent_chem",
        )
    )
    await svc.start_batch_ingest(
        BatchIngestRequest(
            folder_or_file_paths=[str(arch_p)],
            doc_role=DocRole.HISTORICAL_ARCHIVE,
            enterprise_id="ent_chem",
        )
    )

    # BM-05: Subordinate plan search recalls EXTERNAL_NORM + CORP_ACTIVE_RULE, silences HISTORICAL_ARCHIVE by default
    res_plan = await svc.search_kb(SearchKbRequest(query="受限空间作业 采样分析 氧含量"))
    roles = {h.doc_role for h in res_plan.domestic_hits}
    assert DocRole.EXTERNAL_NORM in roles
    assert DocRole.CORP_ACTIVE_RULE in roles
    assert DocRole.HISTORICAL_ARCHIVE not in roles

    # BM-06: Revision mode excluding old corporate baseline doc routes it into baseline_diff_hits, not domestic_hits!
    corp_hit = next(h for h in res_plan.domestic_hits if h.doc_role == DocRole.CORP_ACTIVE_RULE)
    res_rev = await svc.search_kb(
        SearchKbRequest(
            query="受限空间作业 采样分析 氧含量",
            exclude_corp_doc_id_to_diff=corp_hit.doc_id,
        )
    )
    assert all(h.doc_id != corp_hit.doc_id for h in res_rev.domestic_hits)
    assert len(res_rev.baseline_diff_hits) >= 1
    assert res_rev.baseline_diff_hits[0].doc_id == corp_hit.doc_id

    # BM-07: Bookmark note survives physical deletion of private doc + graceful tombstone reader degradation
    await svc.upsert_note(
        BookmarkNoteUpsertRequest(
            note_id="note_corp_1",
            scope_type="ENTERPRISE_PRIVATE",
            enterprise_id="ent_chem",
            note_content="二期受限空间审批流待修订",
            todo_status="OPEN_TODO",
            bookmarked_uris=[corp_hit.anchor_uri],
        )
    )
    del_res = await svc.delete_kb_doc(corp_hit.doc_id)
    assert del_res["deleted"] is True

    notes_after = await svc.list_notes("ent_chem")
    assert len(notes_after) == 1
    assert notes_after[0]["has_doc_change_alert"] == 1
    assert "移除" in notes_after[0]["change_alert_hint"]

    reader_resp = await svc.lookup_clause_for_reader(corp_hit.anchor_uri)
    assert reader_resp.status == "SOURCE_REMOVED_BY_USER"
    assert "已由用户移除" in reader_resp.friendly_message
    svc.close()


@pytest.mark.asyncio
async def test_bm08_multi_enterprise_isolation_and_clean_personal_backup_restore(tmp_path: pathlib.Path) -> None:
    svc = CoreKbService(tmp_path / "ws_bm08_src")
    for eid, ename in [("ent_a", "甲半导体机密厂"), ("ent_b", "乙医药洁净厂")]:
        await svc.upsert_enterprise(EnterpriseUpsertRequest(enterprise_id=eid, enterprise_name=ename, region_code="320500"))

    pub_md = tmp_path / "GB50073_洁净厂房设计规范.md"
    pub_md.write_text("# GB 50073-2013 洁净厂房设计规范\n6.1.3 洁净室与周围的空间必须维持一定的压差。\n", encoding="utf-8")
    await svc.start_batch_ingest(BatchIngestRequest(folder_or_file_paths=[str(pub_md)], doc_role=DocRole.EXTERNAL_NORM))

    sec_a = tmp_path / "甲厂绝密排风家规.md"
    sec_a.write_text("# 甲厂绝密特种气体压差家规\n2.1.1 特种硅烷柜压差不得低于 -85Pa（甲厂绝密参数）。\n", encoding="utf-8")
    await svc.start_batch_ingest(
        BatchIngestRequest(
            folder_or_file_paths=[str(sec_a)],
            doc_role=DocRole.CORP_ACTIVE_RULE,
            enterprise_id="ent_a",
        )
    )

    # Apply personal hotfix on public GB 50073 clause + add 1 PERSONAL_GENERAL note & 1 ENTERPRISE_PRIVATE note
    pub_res = await svc.search_kb(SearchKbRequest(query="洁净室 压差", enterprise_id="ent_a"))
    pub_clause = next(h for h in pub_res.domestic_hits if "50073" in h.norm_std_code)
    await svc.apply_hotfix(pub_clause.clause_id, "TEXT_FIX", "洁净室与非洁净区之间的静压差不应小于 10Pa（勘误精修版）。")

    await svc.upsert_note(
        BookmarkNoteUpsertRequest(
            note_id="note_personal_pub",
            scope_type="PERSONAL_GENERAL",
            note_content="压差10Pa通用审计心得",
            bookmarked_uris=[pub_clause.anchor_uri],
        )
    )
    await svc.upsert_note(
        BookmarkNoteUpsertRequest(
            note_id="note_secret_a",
            scope_type="ENTERPRISE_PRIVATE",
            enterprise_id="ent_a",
            note_content="甲厂硅烷柜 -85Pa 绝密备注",
            bookmarked_uris=[pub_clause.anchor_uri],
        )
    )

    # Switch to Enterprise B: zero Enterprise A CORP_ACTIVE_RULE or ENTERPRISE_PRIVATE notes may ever appear!
    await svc.activate_enterprise("ent_b")
    res_b = await svc.search_kb(SearchKbRequest(query="洁净室 压差 硅烷柜"))
    assert all("甲厂绝密" not in h.body_text and h.doc_role != DocRole.CORP_ACTIVE_RULE for h in res_b.domestic_hits)
    b_pub_hit = next(h for h in res_b.domestic_hits if "50073" in h.norm_std_code)
    note_ids_b = {n["note_id"] for n in b_pub_hit.attached_notes}
    assert "note_personal_pub" in note_ids_b
    assert "note_secret_a" not in note_ids_b

    # Export PERSONAL_GENERAL_ONLY zip -> verify raw archive bytes contain ZERO bytes of Enterprise A secrets
    fname, zip_bytes = await svc.export_backup(BackupExportScope.PERSONAL_GENERAL_ONLY)
    assert fname.endswith(".zip")
    with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
        combined_payload = b"\n".join(zf.read(name) for name in zf.namelist()).decode("utf-8")
    for forbidden in ("甲半导体机密厂", "硅烷柜", "-85Pa", "note_secret_a", "ent_a"):
        assert forbidden not in combined_payload

    # Restore personal backup on a brand-new workspace after ingesting unpatched GB 50073 -> hotfix replays!
    svc_dst = CoreKbService(tmp_path / "ws_bm08_dst")
    await svc_dst.start_batch_ingest(BatchIngestRequest(folder_or_file_paths=[str(pub_md)]))
    restore_counts = await svc_dst.restore_backup(zip_bytes)
    assert restore_counts["override_ops"] == 1
    assert restore_counts["replayed_clauses"] == 1

    replayed_search = await svc_dst.search_kb(SearchKbRequest(query="静压差 勘误精修版"))
    assert len(replayed_search.domestic_hits) == 1
    assert "10Pa（勘误精修版）" in replayed_search.domestic_hits[0].body_text
    assert any(n["note_id"] == "note_personal_pub" for n in replayed_search.domestic_hits[0].attached_notes)

    svc.close()
    svc_dst.close()
