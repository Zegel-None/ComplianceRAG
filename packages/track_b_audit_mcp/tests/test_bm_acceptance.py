# SPDX-License-Identifier: MIT
"""Doc 07 Black-Box Benchmark Acceptance Tests (BM-02..BM-06, BM-08) on Track B 6-Tool MCP."""

from __future__ import annotations

import pathlib

import docx
import pytest

from contracts.py.enums import (
    AuditReviewMode,
    AuthorityTier,
    DocRole,
    SubmissionKind,
    TrackScope,
    ValidityStatus,
)
from contracts.py.models import (
    CitationVerifyRequest,
    DocumentMetaRecord,
    EphemeralStageRequest,
    EvidenceClauseHit,
    SearchKbRequest,
)
from packages.track_b_audit_mcp.engine import TrackBAuditEngine
from packages.track_b_audit_mcp.mcp_server import ComplianceMcpServer
from packages.track_b_audit_mcp.mock_kb import InMemoryCoreKb


def _seed_benchmark_kb() -> InMemoryCoreKb:
    kb = InMemoryCoreKb()
    kb.add_enterprise("ent-a", "苏州芯源半导体有限公司", "320571", "半导体制造", is_active=True)
    kb.add_enterprise("ent-b", "南京精细化工有限公司", "320100", "精细化工", is_active=False)
    kb.add_note("n-priv-a", "企业A特气管廊动火须提前报备厂务部", scope_type="ENTERPRISE_PRIVATE", enterprise_id="ent-a", todo_status="OPEN_TODO")
    kb.add_note("n-gen-1", "跨企业通用经验：气体检测仪校准证书须在有效期内", scope_type="PERSONAL_GENERAL")

    # BM-02: ACTIVE amendment vs SUPERSEDED clause
    uri_active = 'omega://L2/GB308712022@amd1#5.2.1?loc=pdf_bbox:{"page":12}'
    uri_old = 'omega://L2/GB308712014@2014#5.2.1?loc=pdf_bbox:{"page":10}'
    kb.register_doc_and_clauses(
        DocumentMetaRecord(doc_id="doc_gb30871", norm_std_code="GB308712022", std_code_raw="GB 30871-2022", title="危险化学品企业特殊作业安全规范", file_sha256="1" * 64, region_code="CN"),
        [
            EvidenceClauseHit(
                citation_index=1,
                clause_id="doc_gb30871::cl_5_2_1_amd1",
                anchor_uri=uri_active,
                doc_id="doc_gb30871",
                doc_title="危险化学品企业特殊作业安全规范（含第1号修改单）",
                norm_std_code="GB308712022",
                clause_path="5.2.1",
                validity_status=ValidityStatus.ACTIVE,
                body_text="5.2.1 特级、一级动火作业票有效期不应超过 8 h，连续检测可燃气体。",
                explanation_text="【条文说明】强调连续气体检测。",
                figure_assets=[{"figure_id": "fig_5_2", "deeplink": "http://127.0.0.1:18765/workbench/reader?fig=fig_5_2"}],
                reader_deeplink_url="http://127.0.0.1:18765/workbench/reader?clause_id=doc_gb30871::cl_5_2_1_amd1",
            ),
            EvidenceClauseHit(
                citation_index=2,
                clause_id="doc_gb30871::cl_5_2_1_old",
                anchor_uri=uri_old,
                doc_id="doc_gb30871",
                doc_title="危险化学品企业特殊作业安全规范(旧版条款)",
                norm_std_code="GB308712014",
                clause_path="5.2.1",
                validity_status=ValidityStatus.SUPERSEDED,
                replaced_by_anchor_uri=uri_active,
                body_text="旧版动火作业检测间隔规定。",
                reader_deeplink_url="http://127.0.0.1:18765/workbench/reader?clause_id=doc_gb30871::cl_5_2_1_old",
            ),
        ],
    )

    # BM-03: International English standard SEMI S2 / NFPA 318
    kb.register_doc_and_clauses(
        DocumentMetaRecord(doc_id="doc_semi_s2", norm_std_code="SEMIS2", std_code_raw="SEMI S2", title="SEMI S2 Environmental Health and Safety Guideline", file_sha256="2" * 64, language="en", region_code="INTL"),
        [
            EvidenceClauseHit(
                citation_index=3,
                clause_id="doc_semi_s2::sec_23",
                anchor_uri='omega://L3/SEMIS2@v1#23.1?loc=pdf_bbox:{"page":55}',
                doc_id="doc_semi_s2",
                doc_title="SEMI S2 Environmental Health and Safety Guideline",
                norm_std_code="SEMIS2",
                std_code_raw="SEMI S2",
                clause_path="23.1",
                language="en",
                body_text="Wet bench exhaust ventilation interlock requirements (动火与湿法清洗设备排风安全联锁).",
                reader_deeplink_url="http://127.0.0.1:18765/workbench/reader?clause_id=doc_semi_s2::sec_23",
            )
        ],
    )

    # BM-04: Provincial (320000) & Municipal (320500) regional docs
    for r_code, r_title in (("320000", "江苏省工业动火与排风指导意见"), ("320500", "苏州市特殊作业安全监督通知")):
        kb.register_doc_and_clauses(
            DocumentMetaRecord(doc_id=f"doc_reg_{r_code}", norm_std_code=f"REG_{r_code}", title=r_title, file_sha256=r_code.ljust(64, "0"), region_code=r_code),
            [
                EvidenceClauseHit(
                    citation_index=4,
                    clause_id=f"doc_reg_{r_code}::cl_1",
                    anchor_uri=f'omega://L2/REG_{r_code}@v1#1?loc=pdf_bbox:{{"page":1}}',
                    doc_id=f"doc_reg_{r_code}",
                    doc_title=r_title,
                    norm_std_code=f"REG_{r_code}",
                    clause_path="1",
                    body_text=f"{r_title}：动火与排风安全要求。",
                    reader_deeplink_url=f"http://127.0.0.1:18765/workbench/reader?clause_id=doc_reg_{r_code}::cl_1",
                )
            ],
        )

    # BM-05: Enterprise A CORP_ACTIVE_RULEs & HISTORICAL_ARCHIVE
    kb.register_doc_and_clauses(
        DocumentMetaRecord(doc_id="doc_a_hotwork", norm_std_code="CORP_A_HOTWORK", title="《A公司动火管理规定》", file_sha256="5" * 64, doc_role=DocRole.CORP_ACTIVE_RULE, enterprise_id="ent-a", authority_tier=AuthorityTier.CORP_BINDING),
        [
            EvidenceClauseHit(
                citation_index=5,
                clause_id="doc_a_hotwork::cl_4_1",
                anchor_uri='omega://L4/CORP_A_HOTWORK@v1#4.1?loc=pdf_bbox:{"page":4}',
                doc_id="doc_a_hotwork",
                doc_title="《A公司动火管理规定》",
                norm_std_code="CORP_A_HOTWORK",
                clause_path="4.1",
                doc_role=DocRole.CORP_ACTIVE_RULE,
                body_text="4.1 动火作业须全程配置双探头连续气体检测仪，清理半径不少于 15m。",
                reader_deeplink_url="http://127.0.0.1:18765/workbench/reader?clause_id=doc_a_hotwork::cl_4_1",
            )
        ],
    )
    kb.register_doc_and_clauses(
        DocumentMetaRecord(doc_id="doc_a_ppe", norm_std_code="CORP_A_PPE", title="《A公司劳保制度》", file_sha256="6" * 64, doc_role=DocRole.CORP_ACTIVE_RULE, enterprise_id="ent-a", authority_tier=AuthorityTier.CORP_BINDING),
        [
            EvidenceClauseHit(
                citation_index=6,
                clause_id="doc_a_ppe::cl_2_1",
                anchor_uri='omega://L4/CORP_A_PPE@v1#2.1?loc=pdf_bbox:{"page":2}',
                doc_id="doc_a_ppe",
                doc_title="《A公司劳保制度》",
                norm_std_code="CORP_A_PPE",
                clause_path="2.1",
                doc_role=DocRole.CORP_ACTIVE_RULE,
                body_text="2.1 动火焊工须佩戴正压呼吸器或阻燃面罩。",
                reader_deeplink_url="http://127.0.0.1:18765/workbench/reader?clause_id=doc_a_ppe::cl_2_1",
            )
        ],
    )
    kb.register_doc_and_clauses(
        DocumentMetaRecord(doc_id="doc_a_old_plan", norm_std_code="HIST_OLD_PLAN", title="《旧车间改造施工方案》", file_sha256="7" * 64, doc_role=DocRole.HISTORICAL_ARCHIVE, enterprise_id="ent-a"),
        [
            EvidenceClauseHit(
                citation_index=7,
                clause_id="doc_a_old_plan::cl_1",
                anchor_uri='omega://L5/HIST_OLD_PLAN@v1#1?loc=pdf_bbox:{"page":1}',
                doc_id="doc_a_old_plan",
                doc_title="《旧车间改造施工方案》",
                clause_path="1",
                doc_role=DocRole.HISTORICAL_ARCHIVE,
                body_text="旧车间动火附加 25m 临时围挡。",
                reader_deeplink_url="http://127.0.0.1:18765/workbench/reader?clause_id=doc_a_old_plan::cl_1",
            )
        ],
    )
    return kb


@pytest.mark.asyncio
async def test_bm02_bm03_bm04_validity_bilingual_region_cascade_and_desensitization(tmp_path: pathlib.Path) -> None:
    kb = _seed_benchmark_kb()
    engine = TrackBAuditEngine(tmp_path / "ephemeral_sandbox.db", kb=kb)
    mcp = ComplianceMcpServer(kb=kb, audit=engine)

    # BM-02: Default ACTIVE only vs include_superseded=True
    active_only = await mcp.call_tool("search_compliance_kb", SearchKbRequest(query="动火 检测").model_dump())
    assert all(h.validity_status == ValidityStatus.ACTIVE for h in active_only.domestic_hits)
    with_old = await mcp.call_tool(
        "search_compliance_kb", SearchKbRequest(query="动火 检测", include_superseded=True).model_dump()
    )
    superseded_hits = [h for h in with_old.domestic_hits if h.validity_status == ValidityStatus.SUPERSEDED]
    assert len(superseded_hits) == 1 and superseded_hits[0].replaced_by_anchor_uri is not None

    # BM-03: CN_ONLY vs DUAL_COMPARE bilingual slot separation
    cn_res = await mcp.call_tool(
        "search_compliance_kb", SearchKbRequest(query="湿法清洗设备排风 动火", track_scope=TrackScope.CN_ONLY).model_dump()
    )
    assert cn_res.intl_hits == [] and cn_res.has_intl_stds_in_kb is True
    dual_res = await mcp.call_tool(
        "search_compliance_kb", SearchKbRequest(query="湿法清洗设备排风 动火", track_scope=TrackScope.DUAL_COMPARE).model_dump()
    )
    assert len(dual_res.intl_hits) == 1 and dual_res.intl_hits[0].std_code_raw == "SEMI S2"

    # BM-04: Region cascade (320571 -> CN + 320000 + 320500) + offline gap + query desensitization
    ctx = await mcp.call_tool("get_active_enterprise_context")
    assert set(ctx["region_cascade"]) == {"CN", "320000", "320500", "320571"}
    hit_doc_ids = {h.doc_id for h in dual_res.domestic_hits}
    assert {"doc_gb30871", "doc_reg_320000", "doc_reg_320500"}.issubset(hit_doc_ids)

    gap_res = await mcp.call_tool("search_compliance_kb", SearchKbRequest(query="某街道办未收录专项细则").model_dump())
    assert gap_res.extra_meta.get("local_kb_policy_gap") is True
    bad_q = await mcp.call_tool(
        "verify_output_citations",
        CitationVerifyRequest(
            draft_output_markdown="本地知识库暂未收录该园区街道专项细则。",
            allowed_anchor_uris=[],
            proposed_online_search_query="苏州芯源半导体有限公司 2号车间 500ppm 动火细则",
            forbidden_sensitive_terms=[ctx["enterprise_name"]],
        ).model_dump(),
    )
    assert bad_q.passed is False and bad_q.online_query_sanitized is False
    engine.close()


@pytest.mark.asyncio
async def test_bm05_bm06_bm08_audit_isolation_state_machine_and_ttl(tmp_path: pathlib.Path) -> None:
    now_ts = [1_750_000_000]
    kb = _seed_benchmark_kb()
    db_path = tmp_path / "ephemeral_sandbox.db"
    engine = TrackBAuditEngine(db_path, kb=kb, default_ttl_seconds=1800, clock=lambda: now_ts[0])
    mcp = ComplianceMcpServer(kb=kb, audit=engine)

    # BM-05: Contractor draft plan review
    plan_path = tmp_path / "new_hotwork_plan_v1.docx"
    doc = docx.Document()
    doc.add_heading("第一章 动火措施", level=1)
    doc.add_paragraph("1.1 清理半径 8m，本次不配连续气体检测仪。")
    doc.add_paragraph("1.2 劳保按《A公司劳保制度》执行；详见附件《动火作业票》，执行标准 GB/T 99999。")
    doc.add_heading("第二章 消防监护", level=1)
    doc.add_paragraph("2.1 现场安排专职监护人持灭火器监护。")
    doc.save(str(plan_path))

    staged = await mcp.call_tool(
        "stage_ephemeral_audit_doc",
        EphemeralStageRequest(session_id="bm05-sess", file_path=str(plan_path)).model_dump(),
    )
    ldg_id = staged["ledger_id"]
    # Historical archive silenced; CORP_ACTIVE_RULE PPE verified; unuploaded attachment & GB/T 99999 missing
    kb_check = await mcp.call_tool("search_compliance_kb", SearchKbRequest(query="动火").model_dump())
    assert all(h.doc_role != DocRole.HISTORICAL_ARCHIVE for h in kb_check.domestic_hits)
    assert [c["doc_name"] for c in staged["ledger"]["verified_corp_docs"]] == ["《A公司劳保制度》"]
    assert {m["doc_name"] for m in staged["ledger"]["missing_doc_branches"]} == {"《动火作业票》", "GB/T 99999"}

    # Verify citation post-check allows missing-doc report without hallucination rejection
    corp_uri = 'omega://L4/CORP_A_HOTWORK@v1#4.1?loc=pdf_bbox:{"page":4}'
    v_res = await mcp.call_tool(
        "verify_output_citations",
        CitationVerifyRequest(
            draft_output_markdown=(
                f"1. 清理半径 8m 且不配检测仪违反《A公司动火管理规定》[[1]]({corp_uri})。\n"
                "2. 待补传缺件：附件《动火作业票》及外部标准 GB/T 99999 本地库未上传。"
            ),
            allowed_anchor_uris=[corp_uri],
            input_mentioned_doc_names=["《动火作业票》", "GB/T 99999"],
        ).model_dump(),
    )
    assert v_res.passed is True and set(v_res.allowed_missing_doc_mentions) == {"《动火作业票》", "GB/T 99999"}

    # BM-06: Supplement attachment vs v2 full revision reset + SELF_RULE_REVISION
    await mcp.call_tool(
        "update_ephemeral_audit_ledger",
        {"ledger_id": ldg_id, "patch": {"add_covered_elements": ["专职消防监护"], "add_findings": [{"issue": "半径不足15m"}]}},
    )
    supp_file = tmp_path / "动火作业票.txt"
    supp_file.write_text("特级动火作业票编号 HW-2026-01\n", encoding="utf-8")
    supp_res = await mcp.call_tool(
        "stage_ephemeral_audit_doc",
        EphemeralStageRequest(
            session_id="bm05-sess", file_path=str(supp_file), submission_kind=SubmissionKind.SUPPLEMENT_ATTACHMENT
        ).model_dump(),
    )
    assert supp_res["ledger_id"] == ldg_id and supp_res["coverage_reset"] is False
    assert supp_res["ledger"]["confirmed_premises"]["covered_elements"] == ["专职消防监护"]

    v2_file = tmp_path / "new_hotwork_plan_v2.txt"
    v2_file.write_text("# 第一章 动火措施\n1.1 清理半径提升至 15m，已删去消防监护章节。\n", encoding="utf-8")
    v2_res = await mcp.call_tool(
        "stage_ephemeral_audit_doc",
        EphemeralStageRequest(
            session_id="bm05-sess", file_path=str(v2_file), submission_kind=SubmissionKind.NEW_OR_FULL_REVISION
        ).model_dump(),
    )
    assert v2_res["ledger_id"] != ldg_id and v2_res["ledger"]["confirmed_premises"]["covered_elements"] == []

    self_rev = tmp_path / "corp_hotwork_2027_rev.txt"
    self_rev.write_text("# 总则\n《A公司动火管理规定》2027换版草案。\n", encoding="utf-8")
    self_res = await mcp.call_tool(
        "stage_ephemeral_audit_doc",
        EphemeralStageRequest(
            session_id="bm06-self",
            file_path=str(self_rev),
            review_mode=AuditReviewMode.SELF_RULE_REVISION,
            target_corp_doc_id="doc_a_hotwork",
        ).model_dump(),
    )
    assert any(b["doc_id"] == "doc_a_hotwork" for b in self_res["ledger"]["confirmed_premises"]["baseline_diff_docs"])

    # BM-08: Switch to Enterprise B -> 100% isolates Enterprise A rules & private notes, keeps personal general notes
    kb.activate_enterprise("ent-b")
    ctx_b = await mcp.call_tool("get_active_enterprise_context")
    assert ctx_b["enterprise_id"] == "ent-b"
    note_ids_b = {n["note_id"] for n in ctx_b["notes"]}
    assert "n-gen-1" in note_ids_b and "n-priv-a" not in note_ids_b
    search_b = await mcp.call_tool("search_compliance_kb", SearchKbRequest(query="动火").model_dump())
    assert all(h.doc_id not in ("doc_a_hotwork", "doc_a_ppe") for h in search_b.domestic_hits)

    # BM-08: TTL expiry immediately hides expired ledgers on read, and sweeper purge physically erases them
    now_ts[0] += 1801
    with pytest.raises(KeyError):
        await engine.get_audit_slices(v2_res["ledger_id"])
    assert await engine.purge_expired_or_all(force_all=False) >= 1
    assert await engine.purge_expired_or_all(force_all=True) == 0
    engine.close()
