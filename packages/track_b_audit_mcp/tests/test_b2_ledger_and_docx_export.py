# SPDX-License-Identifier: MIT
"""Milestone B2 tests: AuditHandoffLedger state machine & native OOXML commented .docx export."""

from __future__ import annotations

import pathlib

import docx
import pytest

from contracts.py.enums import AuditReviewMode, AuthorityTier, DocRole, SubmissionKind
from contracts.py.models import (
    DocumentMetaRecord,
    EphemeralStageRequest,
    EvidenceClauseHit,
)
from packages.track_b_audit_mcp.docx_comments import extract_docx_comments
from packages.track_b_audit_mcp.ledger import AuditHandoffService
from packages.track_b_audit_mcp.mock_kb import InMemoryCoreKb
from packages.track_b_audit_mcp.sandbox_db import EphemeralSandboxStore


def _build_enterprise_a_kb() -> InMemoryCoreKb:
    kb = InMemoryCoreKb()
    kb.add_enterprise("ent-a", "某半导体制造（苏州）有限公司", "320571", "半导体制造", is_active=True)
    kb.register_doc_and_clauses(
        DocumentMetaRecord(
            doc_id="doc_corp_hotwork",
            norm_std_code="CORP_HOTWORK_2026",
            std_code_raw="Q/ENT-A-EHS-01",
            title="《A公司动火管理规定》",
            file_sha256="a" * 64,
            doc_role=DocRole.CORP_ACTIVE_RULE,
            enterprise_id="ent-a",
            authority_tier=AuthorityTier.CORP_BINDING,
        ),
        [
            EvidenceClauseHit(
                citation_index=1,
                clause_id="doc_corp_hotwork::cl_4_2",
                anchor_uri='omega://L4/CORP_HOTWORK_2026@v1#4.2?loc=pdf_bbox:{"page":3}',
                doc_id="doc_corp_hotwork",
                doc_title="《A公司动火管理规定》",
                norm_std_code="CORP_HOTWORK_2026",
                clause_path="4.2",
                doc_role=DocRole.CORP_ACTIVE_RULE,
                body_text="4.2 动火点周围 15m 内严禁存在易燃物，且必须全程配备连续气体检测仪。",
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
                clause_id="doc_corp_ppe::cl_3_1",
                anchor_uri='omega://L4/CORP_PPE_2026@v1#3.1?loc=pdf_bbox:{"page":2}',
                doc_id="doc_corp_ppe",
                doc_title="《A公司劳保制度》",
                norm_std_code="CORP_PPE_2026",
                clause_path="3.1",
                doc_role=DocRole.CORP_ACTIVE_RULE,
                body_text="3.1 焊接作业须穿戴阻燃防护服与焊接面罩。",
                reader_deeplink_url="http://127.0.0.1:18765/workbench/reader?clause_id=doc_corp_ppe::cl_3_1",
            )
        ],
    )
    kb.register_doc_and_clauses(
        DocumentMetaRecord(
            doc_id="doc_hist_plan_2024",
            norm_std_code="HIST_PLAN_2024",
            title="《旧车间改造施工方案》",
            file_sha256="c" * 64,
            doc_role=DocRole.HISTORICAL_ARCHIVE,
            enterprise_id="ent-a",
        ),
        [
            EvidenceClauseHit(
                citation_index=3,
                clause_id="doc_hist_plan_2024::cl_1",
                anchor_uri='omega://L5/HIST_PLAN_2024@v1#1?loc=pdf_bbox:{"page":1}',
                doc_id="doc_hist_plan_2024",
                doc_title="《旧车间改造施工方案》",
                clause_path="1",
                doc_role=DocRole.HISTORICAL_ARCHIVE,
                body_text="历史施工方案动火距离 20m。",
                reader_deeplink_url="http://127.0.0.1:18765/workbench/reader?clause_id=doc_hist_plan_2024::cl_1",
            )
        ],
    )
    return kb


@pytest.mark.asyncio
async def test_b2_supplement_vs_v2_reset_and_commented_docx_export(tmp_path: pathlib.Path) -> None:
    kb = _build_enterprise_a_kb()
    store = EphemeralSandboxStore(tmp_path / "ephemeral_sandbox.db")
    svc = AuditHandoffService(store, kb=kb)

    v1_docx = tmp_path / "hotwork_plan_v1.docx"
    d1 = docx.Document()
    d1.add_heading("第一章 作业参数与防护", level=1)
    d1.add_paragraph("1.1 动火点周围 10m 清理可燃物，本次不配连续气体检测仪。")
    d1.add_paragraph("1.2 劳保按《A公司劳保制度》执行，详见附件《动火作业票》并参照 GB/T 99999。")
    d1.add_heading("第二章 消防监护", level=1)
    d1.add_paragraph("2.1 配备两名专职消防监护人全程值守。")
    d1.save(str(v1_docx))

    res_v1 = await svc.stage_ephemeral_doc(
        EphemeralStageRequest(
            session_id="sess-bm06",
            file_path=str(v1_docx),
            review_mode=AuditReviewMode.SUBORDINATE_PLAN,
            submission_kind=SubmissionKind.NEW_OR_FULL_REVISION,
        )
    )
    ldg_v1 = res_v1["ledger_id"]
    assert res_v1["coverage_reset"] is True
    verified_names = [c["doc_name"] for c in res_v1["ledger"]["verified_corp_docs"]]
    assert "《A公司劳保制度》" in verified_names
    missing_map = {m["doc_name"]: m["status"] for m in res_v1["ledger"]["missing_doc_branches"]}
    assert missing_map == {"《动火作业票》": "MISSING_REFERENCED_DOC", "GB/T 99999": "MISSING_REFERENCED_DOC"}

    # Record positive coverage on fire watch + test negative commitment anti-clearance guard + add finding
    slices_page = await svc.get_audit_slices(ldg_v1, offset=0, limit=10)
    assert slices_page["total_slices"] == 5
    target_slice_id = slices_page["slices"][1]["slice_id"]

    upd = await svc.update_audit_ledger(
        ldg_v1,
        {
            "add_covered_elements": [
                {"element": "专职消防监护", "evidence_text": "配备两名专职消防监护人全程值守"},
                {"element": "连续气体检测仪", "evidence_text": "本次不配连续气体检测仪"},
            ],
            "add_findings": [
                {
                    "slice_id": target_slice_id,
                    "verdict": "VIOLATION",
                    "issue": "清理半径 10m 低于公司家规 15m 要求",
                    "basis_anchor_uri": 'omega://L4/CORP_HOTWORK_2026@v1#4.2?loc=pdf_bbox:{"page":3}',
                    "suggestion": "将动火清理半径提升至至少 15m",
                }
            ],
            "export_docx_path": str(tmp_path / "audit_report_v1.docx"),
        },
    )
    cov = upd["ledger"]["confirmed_premises"]["covered_elements"]
    assert len(cov) == 1 and cov[0]["element"] == "专职消防监护"
    assert len(upd["ledger"]["confirmed_premises"]["rejected_negative_coverages"]) == 1
    assert len(upd["ledger"]["findings"]) == 2

    # Verify native OOXML Word comments in exported .docx
    exported_path = pathlib.Path(upd["exported_docx"]["output_path"])
    assert exported_path.exists()
    reopened_doc = docx.Document(str(exported_path))
    assert len(reopened_doc.paragraphs) == 5
    comments = extract_docx_comments(exported_path)
    assert len(comments) == 2
    assert any("15m" in c["text"] and c["para_index"] == 1 for c in comments)

    # Step 2: SUPPLEMENT_ATTACHMENT preserves findings & fire-watch coverage while resolving 《动火作业票》
    permit_txt = tmp_path / "动火作业票.txt"
    permit_txt.write_text("一级动火作业票：签发人已签字，有效期 8 小时。\n", encoding="utf-8")
    res_supp = await svc.stage_ephemeral_doc(
        EphemeralStageRequest(
            session_id="sess-bm06",
            file_path=str(permit_txt),
            review_mode=AuditReviewMode.SUBORDINATE_PLAN,
            submission_kind=SubmissionKind.SUPPLEMENT_ATTACHMENT,
        )
    )
    assert res_supp["ledger_id"] == ldg_v1
    assert res_supp["coverage_reset"] is False
    assert "《动火作业票》" in res_supp["resolved_missing_branches"]
    supp_branches = {m["doc_name"]: m["status"] for m in res_supp["ledger"]["missing_doc_branches"]}
    assert supp_branches["《动火作业票》"] == "SUPPLEMENTED"
    assert supp_branches["GB/T 99999"] == "MISSING_REFERENCED_DOC"
    assert len(res_supp["ledger"]["findings"]) == 2
    assert (await svc.get_audit_slices(ldg_v1, offset=0, limit=20))["total_slices"] == 6

    # Step 3: NEW_OR_FULL_REVISION v2 (deleted fire-watch chapter!) resets coverage cache cleanly
    v2_docx = tmp_path / "hotwork_plan_v2.docx"
    d2 = docx.Document()
    d2.add_heading("第一章 作业参数与防护", level=1)
    d2.add_paragraph("1.1 动火点周围 15m 清理可燃物，全程配备连续气体检测仪。")
    d2.save(str(v2_docx))

    res_v2 = await svc.stage_ephemeral_doc(
        EphemeralStageRequest(
            session_id="sess-bm06",
            file_path=str(v2_docx),
            review_mode=AuditReviewMode.SUBORDINATE_PLAN,
            submission_kind=SubmissionKind.NEW_OR_FULL_REVISION,
        )
    )
    assert res_v2["ledger_id"] != ldg_v1
    assert res_v2["coverage_reset"] is True
    assert res_v2["ledger"]["confirmed_premises"]["covered_elements"] == []
    assert res_v2["ledger"]["findings"] == []
    old_v1 = store.get_ledger(ldg_v1)
    assert old_v1 is not None
    assert old_v1["confirmed_premises"]["superseded_by_ledger_id"] == res_v2["ledger_id"]

    # Step 4: SELF_RULE_REVISION routes old corporate rule to baseline_diff_docs instead of violation rule
    rev_draft = tmp_path / "hotwork_rule_2027_draft.txt"
    rev_draft.write_text("# 第一章 总则\n本制度对《A公司动火管理规定》进行2027年度换版修订。\n", encoding="utf-8")
    res_self = await svc.stage_ephemeral_doc(
        EphemeralStageRequest(
            session_id="sess-self-rev",
            file_path=str(rev_draft),
            review_mode=AuditReviewMode.SELF_RULE_REVISION,
            submission_kind=SubmissionKind.NEW_OR_FULL_REVISION,
            target_corp_doc_id="doc_corp_hotwork",
        )
    )
    prem_self = res_self["ledger"]["confirmed_premises"]
    assert prem_self["search_policy"]["exclude_corp_doc_id_to_diff"] == "doc_corp_hotwork"
    assert any(b["doc_id"] == "doc_corp_hotwork" and b["role"] == "DIFF_BASELINE" for b in prem_self["baseline_diff_docs"])
    assert res_self["ledger"]["verified_corp_docs"] == []
    store.close()
