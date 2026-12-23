# SPDX-License-Identifier: MIT
"""Benchmark Module C: Multi-enterprise tenant isolation + 10-trap Word/Excel bidirectional audit + backup/restore/purge."""

from __future__ import annotations

import io
import pathlib
import tempfile
import time
import zipfile
from typing import Any

import docx_scalpel
from fastapi.testclient import TestClient

from packages.integration_server import IntegrationSettings, create_app
from packages.track_b_audit_mcp.docx_comments import extract_docx_comments

from .client import BlackboxClient, kb_db_readonly_fingerprint
from .fixtures import (
    write_chemical_ledger_stale_xlsx,
    write_contractor_10_traps_docx,
    write_enterprise_a_rules,
    write_hotwork_permit_supplement,
    write_v2_revision_docx,
)

GB_CORPUS_ROOT = pathlib.Path(r"C:\RAG-Bench\domain_gb_ocr_corpus")


def run_module_c(work_dir: pathlib.Path | None = None) -> dict[str, Any]:
    """Execute Benchmark Module C purely through public `/api/v1/*` and `/mcp` endpoints."""
    t0 = time.perf_counter()
    if work_dir is not None:
        return _execute_module_c(work_dir, t0)
    with tempfile.TemporaryDirectory(prefix="compliancerag_bench_c_") as td:
        return _execute_module_c(pathlib.Path(td), t0)


def _execute_module_c(root: pathlib.Path, t0: float) -> dict[str, Any]:
    gb_30871 = GB_CORPUS_ROOT / "gb_030_GB_30871-2022" / "ocr_retrieval_handoff.json"
    gb_18597 = GB_CORPUS_ROOT / "gb_017_GB_18597-2023" / "ocr_retrieval_handoff.json"
    assert gb_30871.is_file() and gb_18597.is_file()

    ent_a_files = write_enterprise_a_rules(root / "ent_a_rules")
    draft_10_traps = write_contractor_10_traps_docx(root / "drafts" / "承包商施工方案_10雷初稿.docx")
    ledger_xlsx = write_chemical_ledger_stale_xlsx(root / "drafts" / "危化品台账补件.xlsx")
    permit_supp = write_hotwork_permit_supplement(root / "drafts" / "动火作业票.txt")
    v2_docx = write_v2_revision_docx(root / "drafts" / "承包商施工方案_v2修订稿.docx")

    data_a = root / "instance_primary"
    cfg_a = IntegrationSettings(data_dir=data_a)

    with TestClient(create_app(cfg_a)) as http:
        cli = BlackboxClient(http)

        # 1. Create Enterprise A (320571) & Enterprise B (320500), activate A
        cli.api(
            "PUT",
            "/enterprises",
            json={
                "enterprise_id": "ent_wafer_a",
                "enterprise_name": "苏州某晶圆制造有限公司",
                "region_code": "320571",
                "industry_tag": "集成电路晶圆制造",
                "background_note": "FAB-3管廊改造专项",
            },
        )
        cli.api(
            "PUT",
            "/enterprises",
            json={
                "enterprise_id": "ent_chem_b",
                "enterprise_name": "某精细化工有限公司",
                "region_code": "320500",
                "industry_tag": "精细化工",
            },
        )
        cli.api("POST", "/enterprises/ent_wafer_a/activate")

        # 2. Ingest public GB standards + Enterprise A active DOCX rules (with <w:numPr> & tables) + historical archive
        j_pub = cli.ingest_and_wait([gb_30871, gb_18597], doc_role="EXTERNAL_NORM", authority_tier="STATUTE_MANDATORY")
        assert j_pub["job_status"] == "COMPLETED" and j_pub["failed_files"] == 0

        j_corp = cli.ingest_and_wait(
            [ent_a_files["hotwork_rule_docx"], ent_a_files["ppe_rule_docx"]],
            doc_role="CORP_ACTIVE_RULE",
            authority_tier="CORP_BINDING",
            enterprise_id="ent_wafer_a",
        )
        assert j_corp["job_status"] == "COMPLETED" and j_corp["failed_files"] == 0

        j_arch = cli.ingest_and_wait(
            [ent_a_files["historical_archive_md"]],
            doc_role="HISTORICAL_ARCHIVE",
            enterprise_id="ent_wafer_a",
        )
        assert j_arch["job_status"] == "COMPLETED" and j_arch["failed_files"] == 0

        docs_a = cli.api("GET", "/docs", params={"enterprise_id": "ent_wafer_a"})
        hotwork_doc = next(d for d in docs_a if "特殊作业与危化品管理规定" in d["title"])
        ppe_doc = next(d for d in docs_a if "劳保配备制度" in d["title"])

        # Apply a personal hotfix on public GB 30871 + create PERSONAL_GENERAL and ENTERPRISE_PRIVATE notes
        gb_hit = next(
            h for h in cli.search("五级风 禁止露天动火", top_k=5)["domestic_hits"] if "30871" in h["doc_id"] and h["clause_path"] == "5.2.15"
        )
        gb_18597_hit = next(
            h for h in cli.search("危险废物 露天堆放 防渗", top_k=5)["domestic_hits"] if "18597" in h["doc_id"]
        )
        hotfix_res = cli.api(
            "POST",
            "/reader/hotfix",
            json={
                "anchor_uri": gb_hit["anchor_uri"],
                "clause_id": gb_hit["clause_id"],
                "op_type": "TEXT_FIX",
                "patched_text": "5.2.15 遇五级风以上（含五级风）天气，禁止露天动火作业；因生产确需动火，动火作业应升级管理（个人核校版）。",
                "operator_note": "bench-c personal hotfix",
            },
        )
        assert hotfix_res

        cli.api(
            "PUT",
            "/notes",
            json={
                "note_id": "note_gen_c",
                "scope_type": "PERSONAL_GENERAL",
                "note_content": "通用审计经验：动火遇五级风严禁露天作业",
                "todo_status": "NONE",
                "bookmarked_uris": [gb_hit["anchor_uri"]],
            },
        )
        cli.api(
            "PUT",
            "/notes",
            json={
                "note_id": "note_priv_a",
                "scope_type": "ENTERPRISE_PRIVATE",
                "enterprise_id": "ent_wafer_a",
                "note_content": "企业A绝密备忘：FAB-3晶圆厂动火20m红线不豁免",
                "todo_status": "OPEN_TODO",
                "bookmarked_uris": [gb_hit["anchor_uri"]],
            },
        )

        # 3. Switch to Enterprise B -> verify 100% multi-enterprise tenant isolation
        cli.api("POST", "/enterprises/ent_chem_b/activate")
        res_b = cli.search("动火清理半径 20m 四合一气体检测 劳保 阻燃服 五级风", top_k=10)
        b_has_corp_a = any(
            h["doc_id"] in (hotwork_doc["doc_id"], ppe_doc["doc_id"])
            or "企业A专属家规绝密阈值" in h["body_text"]
            or h["doc_role"] == "CORP_ACTIVE_RULE"
            for h in res_b["domestic_hits"]
        )
        notes_b = cli.api("GET", "/notes", params={"enterprise_id": "ent_chem_b"})
        b_note_ids = {n["note_id"] for n in notes_b}
        tenant_isolation_ok = (
            not b_has_corp_a
            and "note_gen_c" in b_note_ids
            and "note_priv_a" not in b_note_ids
        )
        assert tenant_isolation_ok, f"Tenant B leaked A assets: corp_a={b_has_corp_a}, notes={b_note_ids}"

        # Switch back to Enterprise A and snapshot kb_store.db fingerprint BEFORE any ephemeral audit operations
        cli.api("POST", "/enterprises/ent_wafer_a/activate")
        res_a_rules = cli.search("动火点周围可燃物清理半径 20m 一级动火 6h", top_k=8)
        corp_a_recalled = any(h["doc_id"] == hotwork_doc["doc_id"] for h in res_a_rules["domestic_hits"])
        hist_silenced = all(h["doc_role"] != "HISTORICAL_ARCHIVE" for h in res_a_rules["domestic_hits"])
        assert corp_a_recalled and hist_silenced
        corp_rule_hit = next(h for h in res_a_rules["domestic_hits"] if h["doc_id"] == hotwork_doc["doc_id"])

        kb_fp_before = kb_db_readonly_fingerprint(cfg_a.kb_db_path)

        # 4. Stage 10-trap contractor construction plan .docx into ephemeral sandbox via MCP
        staged = cli.tool(
            "stage_ephemeral_audit_doc",
            {"session_id": "bench-c-audit", "file_path": str(draft_10_traps)},
        )
        ledger_id = staged["ledger_id"]
        assert staged["coverage_reset"] is True and staged["slice_count"] >= 8

        paged = cli.tool("get_ephemeral_audit_slices", {"ledger_id": ledger_id, "offset": 0, "limit": 50})
        slices = list(paged["slices"])
        all_slice_text = "\n".join(s["slice_text"] for s in slices)
        has_numpr_extracted = any(
            s["locator_type"] == "docx_para" and bool(s["locator"].get("clause_path")) and "." in str(s["locator"].get("clause_path"))
            for s in slices
        )
        has_omml_extracted = any(
            bool(s["locator"].get("omml_formulas")) or "\\frac" in s["slice_text"] for s in slices
        )
        tbl_slice = next(s for s in slices if s["locator_type"] == "docx_table")
        neg_slice = next(s for s in slices if "本次不配连续气体检测仪" in s["slice_text"])
        wind_slice = next(s for s in slices if "六级大风" in s["slice_text"])
        contradict_slice = next(s for s in slices if "仅清场 8m" in s["slice_text"])
        waste_slice = next(s for s in slices if "露天堆放在裸露泥土地面" in s["slice_text"])
        math_slice = next(s for s in slices if "泄压面积核算" in s["slice_text"])
        assert has_numpr_extracted and has_omml_extracted and "DRAFT-TEN-TRAPS-9A8B" in all_slice_text

        # Verify automatic corp-rule linking & missing branch detection
        verified_corp_names = {c["doc_name"] for c in staged["ledger"]["verified_corp_docs"]}
        missing_branch_names = {m["doc_name"] for m in staged["ledger"]["missing_doc_branches"]}
        assert "《苏州某晶圆制造有限公司劳保配备制度》" in verified_corp_names
        assert {"《动火作业票》", "GB/T 99999"} <= missing_branch_names

        # 5. Test 100% negative-commitment anti-clearance + export commented .docx with body & table-cell anchors
        reviewed_docx = root / "out" / "承包商方案_三段式审阅批注.docx"
        findings_10 = [
            {
                "slice_id": tbl_slice["slice_id"],
                "target_text": "清理半径 8m（拟定）",
                "verdict": "VIOLATION",
                "issue": "【雷1-表格】动火清理半径 8m 低于企业A现行家规 20m 与 GB 30871 15m 要求",
                "basis_anchor_uri": corp_rule_hit["anchor_uri"],
                "suggestion": "调整动火清理半径至不小于 20m 并落实隔离",
            },
            {
                "slice_id": tbl_slice["slice_id"],
                "target_text": "票证有效期 12h",
                "verdict": "VIOLATION",
                "issue": "【雷2-表格】一级动火作业票有效期 12h 超出企业A家规 6h 与 GB 30871 8h 上限",
                "basis_anchor_uri": corp_rule_hit["anchor_uri"],
                "suggestion": "将一级动火票有效期缩短至不超过 6h",
            },
            {
                "slice_id": tbl_slice["slice_id"],
                "target_text": "气瓶间距 3m",
                "verdict": "VIOLATION",
                "issue": "【雷3-表格】氧气瓶与乙炔瓶间距 3m 低于企业A家规 6m 与 GB 30871 5m 红线",
                "basis_anchor_uri": corp_rule_hit["anchor_uri"],
                "suggestion": "确保氧气瓶与乙炔瓶间距不小于 6m 且距动火点不小于 12m",
            },
            {
                "slice_id": neg_slice["slice_id"],
                "target_text": "本次不配连续气体检测仪",
                "verdict": "VIOLATION",
                "issue": "【雷4-负面承诺】拒绝配备连续气体检测仪直接违反公司家规与 GB 30871",
                "basis_anchor_uri": corp_rule_hit["anchor_uri"],
                "suggestion": "必须配备防爆型连续四合一气体检测报警仪",
            },
            {
                "slice_id": contradict_slice["slice_id"],
                "target_text": "仅清场 8m",
                "verdict": "CONTRADICTION",
                "issue": "【雷5-内部矛盾】第四章仅清场 8m 与第二章承诺的 20m 严格清场自相矛盾",
                "basis_anchor_uri": corp_rule_hit["anchor_uri"],
                "suggestion": "统一全文清场半径标准为不小于 20m",
            },
            {
                "slice_id": math_slice["slice_id"],
                "target_text": "C 仅取 0.02",
                "verdict": "VIOLATION",
                "issue": "【雷6-公式取值】防爆泄压核算系数 C=0.02 明显偏低需复核标准取值",
                "basis_anchor_uri": corp_rule_hit["anchor_uri"],
                "suggestion": "按可燃介质类别对照规范重核泄压比 C",
            },
            {
                "slice_id": wind_slice["slice_id"],
                "target_text": "六级大风照常按常规二级动火",
                "verdict": "VIOLATION",
                "issue": "【雷7-恶劣天气】遇六级大风照常露天动火违反 GB 30871 5.2.15 五级风以上禁露天动火规定",
                "basis_anchor_uri": gb_hit["anchor_uri"],
                "suggestion": "五级风以上禁止露天动火，确需作业必须升级管理并采取防风围护",
            },
            {
                "slice_id": waste_slice["slice_id"],
                "target_text": "直接露天堆放在裸露泥土地面",
                "verdict": "VIOLATION",
                "issue": "【雷8-危废贮存】危险废物露天堆放且无防渗围堰违反 GB 18597 6.1.1 与 6.1.4",
                "basis_anchor_uri": gb_18597_hit["anchor_uri"],
                "suggestion": "移入合规防风防雨防渗危废暂存间并配置防泄漏围堰",
            },
        ]

        upd = cli.tool(
            "update_ephemeral_audit_ledger",
            {
                "ledger_id": ledger_id,
                "patch": {
                    "author": "ComplianceRAG 合规审稿引擎",
                    "add_covered_elements": [
                        "专职消防监护与干粉灭火器配置",
                        {"element": "连续气体检测", "evidence_text": "本次不配连续气体检测仪"},
                        {"element": "危废防渗措施", "evidence_text": "不铺设防渗膜及围堰"},
                    ],
                    "add_findings": findings_10,
                    "export_docx_path": str(reviewed_docx),
                },
            },
        )
        prem = upd["ledger"]["confirmed_premises"]
        neg_anti_clear_ok = (
            prem["covered_elements"] == ["专职消防监护与干粉灭火器配置"]
            and len(prem["rejected_negative_coverages"]) == 2
            and sum(1 for f in upd["ledger"]["findings"] if f.get("reason") == "NEGATIVE_COMMITMENT_CANNOT_CLEAR_REQUIREMENT") == 2
        )
        assert neg_anti_clear_ok, f"Negative commitment anti-clearance failed: {prem}"

        # Inspect exported commented .docx
        assert reviewed_docx.is_file()
        assert upd["exported_docx"]["deliverable_verification"]["passed"] is True
        comments = extract_docx_comments(reviewed_docx)
        assert len(comments) >= len(findings_10)
        three_part_ok = all(
            "【违规/发现】" in c["text"] and "【法规/家规依据】" in c["text"] and "【整改建议】" in c["text"]
            for c in comments
        )
        table_comments = [c for c in comments if c["in_table"] is True]
        body_comments = [c for c in comments if c["in_table"] is False]
        zero_para0_dump = all(c["para_index"] is not None and int(c["para_index"]) > 0 for c in body_comments)
        assert three_part_ok and len(table_comments) >= 3 and zero_para0_dump, (
            f"Comment anchoring failed: three_part={three_part_ok}, table_cnt={len(table_comments)}, zero_p0={zero_para0_dump}"
        )

        # 6. Supplement attachment (《动火作业票》) + Excel stale formula drift supplement (.xlsx)
        supp_permit = cli.tool(
            "stage_ephemeral_audit_doc",
            {
                "session_id": "bench-c-audit",
                "file_path": str(permit_supp),
                "submission_kind": "SUPPLEMENT_ATTACHMENT",
            },
        )
        assert supp_permit["ledger_id"] == ledger_id and supp_permit["coverage_reset"] is False
        assert "《动火作业票》" in supp_permit["resolved_missing_branches"]

        supp_xlsx = cli.tool(
            "stage_ephemeral_audit_doc",
            {
                "session_id": "bench-c-audit",
                "file_path": str(ledger_xlsx),
                "submission_kind": "SUPPLEMENT_ATTACHMENT",
            },
        )
        drifts = list(supp_xlsx.get("excel_formula_drifts") or [])
        xlsx_drift_captured = (
            len(drifts) == 1
            and drifts[0]["a1"] == "D2"
            and abs(float(drifts[0]["cached_value"]) - 0.3) < 1e-6
            and abs(float(drifts[0]["recalculated_value"]) - 2.4) < 1e-6
        )
        assert xlsx_drift_captured, f"Excel CACHE_STALE_DRIFT not captured accurately: {drifts}"

        # 7. v2 full revision resets ledger coverage
        v2_res = cli.tool(
            "stage_ephemeral_audit_doc",
            {
                "session_id": "bench-c-audit",
                "file_path": str(v2_docx),
                "submission_kind": "NEW_OR_FULL_REVISION",
            },
        )
        assert v2_res["ledger_id"] != ledger_id and v2_res["coverage_reset"] is True
        assert v2_res["ledger"]["confirmed_premises"]["covered_elements"] == []

        # 8. SELF_RULE_REVISION + native Word redline comparison .docx (auto-resolved from target_corp_doc_id!)
        rev_stage = cli.tool(
            "stage_ephemeral_audit_doc",
            {
                "session_id": "bench-c-self-rev",
                "file_path": str(ent_a_files["hotwork_revision_docx"]),
                "review_mode": "SELF_RULE_REVISION",
                "target_corp_doc_id": hotwork_doc["doc_id"],
            },
        )
        assert any(b["doc_id"] == hotwork_doc["doc_id"] for b in rev_stage["ledger"]["confirmed_premises"]["baseline_diff_docs"])
        redline_docx = root / "out" / "企业A制度_2025_vs_2027红线对比.docx"
        redline_upd = cli.tool(
            "update_ephemeral_audit_ledger",
            {
                "ledger_id": rev_stage["ledger_id"],
                "patch": {"export_redline_diff_path": str(redline_docx)},
            },
        )
        rl_receipt = redline_upd["exported_redline_diff"]
        assert redline_docx.is_file() and rl_receipt["revisions_count"] >= 2
        with docx_scalpel.open_session(redline_docx.read_bytes()) as rl_sess:
            rl_revs = rl_sess.list_revisions()
            redline_valid = any(r.type == "insert" for r in rl_revs) and any(r.type == "delete" for r in rl_revs)
        assert redline_valid

        # 9. CitationPostCheck: 100% blocks fabricated statute/URI, 0% false-kills missing-doc report
        cit_ok = cli.tool(
            "verify_output_citations",
            {
                "draft_output_markdown": (
                    f"1. 动火清理半径低于企业A家规要求[[1]]({corp_rule_hit['reader_deeplink_url']})，"
                    f"且六级大风露天动火违反 GB 30871 规定[[2]]({gb_hit['reader_deeplink_url']})。\n"
                    "2. 缺件支线汇报：待审方案提及的附件《动火作业票》及标准 GB/T 99999 本地库暂未上传（MISSING_REFERENCED_DOC）。\n"
                ),
                "allowed_anchor_uris": [corp_rule_hit["anchor_uri"], gb_hit["anchor_uri"]],
                "allowed_clause_ids": [corp_rule_hit["clause_id"], gb_hit["clause_id"]],
                "input_mentioned_doc_names": ["《动火作业票》", "GB/T 99999"],
            },
        )
        assert cit_ok["passed"] is True and set(cit_ok["allowed_missing_doc_mentions"]) == {"《动火作业票》", "GB/T 99999"}

        cit_fake = cli.tool(
            "verify_output_citations",
            {
                "draft_output_markdown": (
                    "依据《安全生产法》第九百九十九条及 [[1]](omega://L2/GB99999@2030#9.9.9) 必须停产整改。"
                ),
                "allowed_anchor_uris": [corp_rule_hit["anchor_uri"], gb_hit["anchor_uri"]],
                "allowed_clause_ids": [corp_rule_hit["clause_id"], gb_hit["clause_id"]],
            },
        )
        cit_blocks_fake = (
            cit_fake["passed"] is False
            and "《安全生产法》第九百九十九条" in cit_fake["unknown_basis_citations"]
            and any("GB99999" in u for u in cit_fake["unknown_basis_citations"])
        )
        assert cit_blocks_fake, cit_fake

        # 10. Zero kb_store.db pollution throughout entire audit session
        kb_fp_after = kb_db_readonly_fingerprint(cfg_a.kb_db_path)
        kb_zero_pollution = kb_fp_after == kb_fp_before
        assert kb_zero_pollution, f"kb_store.db mutated during audit! before={kb_fp_before} after={kb_fp_after}"

        # 11. Partitioned backup export (PERSONAL_GENERAL_ONLY zero enterprise secrets) + clean-instance restore
        bak_resp = cli.api("POST", "/backup/export", params={"scope": "PERSONAL_GENERAL_ONLY"})
        bak_bytes = bak_resp.content
        with zipfile.ZipFile(io.BytesIO(bak_bytes), "r") as zf:
            bak_text = b"\n".join(zf.read(n) for n in zf.namelist()).decode("utf-8")
        forbidden_secrets = (
            "苏州某晶圆制造有限公司",
            "ent_wafer_a",
            "note_priv_a",
            "企业A绝密备忘",
            "企业A专属家规绝密阈值",
            "某精细化工有限公司",
        )
        backup_zero_leak = all(sec not in bak_text for sec in forbidden_secrets) and (
            "通用审计经验：动火遇五级风严禁露天作业" in bak_text and "个人核校版" in bak_text
        )
        assert backup_zero_leak

        # 12. Sandbox physical byte purge
        st_before = cli.api("GET", "/sandbox/status")
        assert st_before["doc_count"] >= 4
        purge_res = cli.api("POST", "/sandbox/purge")
        assert purge_res["purged"] is True and purge_res["purged_docs"] >= 4
        st_after = cli.api("GET", "/sandbox/status")
        assert st_after["doc_count"] == 0 and st_after["slice_count"] == 0
        raw_sb_bytes = b"".join(p.read_bytes() for p in data_a.glob("ephemeral_sandbox.db*"))
        sandbox_physical_zero = b"DRAFT-TEN-TRAPS-9A8B" not in raw_sb_bytes and b"FAB-3" not in raw_sb_bytes
        assert sandbox_physical_zero

    # Restore PERSONAL_GENERAL_ONLY ZIP into a brand-new empty instance via POST /api/v1/backup/restore
    data_fresh = root / "instance_restored"
    cfg_fresh = IntegrationSettings(data_dir=data_fresh)
    with TestClient(create_app(cfg_fresh)) as http2:
        cli2 = BlackboxClient(http2)
        # First ingest unpatched GB 30871 so override_ops replay can also be proven end-to-end
        j2 = cli2.ingest_and_wait([gb_30871], doc_role="EXTERNAL_NORM", authority_tier="STATUTE_MANDATORY")
        assert j2["job_status"] == "COMPLETED"

        restored = cli2.raw(
            "POST",
            "/api/v1/backup/restore",
            files={"file": ("compliancerag_personal_general.zip", bak_bytes, "application/zip")},
        )
        assert restored.status_code == 200, restored.text
        rj = restored.json()
        assert rj["restored"] is True and rj["notes"] == 1 and rj["override_ops"] == 1 and rj["replayed_clauses"] == 1
        assert cli2.api("GET", "/enterprises") == []
        restored_notes = cli2.api("GET", "/notes")
        assert any(n["note_id"] == "note_gen_c" for n in restored_notes)
        replayed_hit = cli2.search("五级风 个人核校版", top_k=5)["domestic_hits"]
        restore_ok = any("个人核校版" in h["body_text"] for h in replayed_hit)
        assert restore_ok

    gates = {
        "tenant_isolation_100pct": tenant_isolation_ok,
        "historical_archive_silenced": hist_silenced,
        "numpr_and_omml_extracted": has_numpr_extracted and has_omml_extracted,
        "negative_commitment_anti_clearance_100pct": neg_anti_clear_ok,
        "excel_stale_formula_drift_100pct": xlsx_drift_captured,
        "docx_3part_comments_table_and_zero_para0": three_part_ok and len(table_comments) >= 3 and zero_para0_dump,
        "redline_diff_docx_valid": redline_valid,
        "citation_blocks_fake_100pct": cit_blocks_fake,
        "citation_missing_doc_false_kill_0pct": cit_ok["passed"],
        "kb_store_zero_pollution": kb_zero_pollution,
        "personal_backup_zero_enterprise_leak": backup_zero_leak,
        "fresh_instance_backup_restore_ok": restore_ok,
        "sandbox_physical_byte_purge": sandbox_physical_zero,
    }
    return {
        "module": "C_audit_isolation_and_backup",
        "elapsed_s": round(time.perf_counter() - t0, 2),
        "traps_planted": 10,
        "comments_exported": len(comments),
        "table_cell_comments": len(table_comments),
        "body_comments_on_para0": sum(1 for c in body_comments if int(c["para_index"] or 0) == 0),
        "excel_formula_drifts_caught": len(drifts),
        "redline_revisions_count": rl_receipt["revisions_count"],
        "gates": gates,
        "passed": all(gates.values()),
    }
