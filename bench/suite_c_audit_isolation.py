# SPDX-License-Identifier: MIT
"""Benchmark Module C: Multi-enterprise tenant isolation + read-only MCP citation guard + partitioned backup/restore."""

from __future__ import annotations

import io
import pathlib
import tempfile
import time
import zipfile
from typing import Any

from fastapi.testclient import TestClient

from packages.integration_server import IntegrationSettings, create_app

from .client import BlackboxClient, kb_db_readonly_fingerprint
from .fixtures import write_enterprise_a_rules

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

        # Switch back to Enterprise A and snapshot kb_store.db fingerprint BEFORE read-only MCP calls
        cli.api("POST", "/enterprises/ent_wafer_a/activate")
        kb_fp_before = kb_db_readonly_fingerprint(cfg_a.kb_db_path)

        ctx_a = cli.tool("get_active_enterprise_context")
        assert ctx_a["enterprise_id"] == "ent_wafer_a"
        res_a_rules = cli.search("动火点周围可燃物清理半径 20m 一级动火 6h", top_k=8)
        corp_a_recalled = any(h["doc_id"] == hotwork_doc["doc_id"] for h in res_a_rules["domestic_hits"])
        hist_silenced = all(h["doc_role"] != "HISTORICAL_ARCHIVE" for h in res_a_rules["domestic_hits"])
        assert corp_a_recalled and hist_silenced
        corp_rule_hit = next(h for h in res_a_rules["domestic_hits"] if h["doc_id"] == hotwork_doc["doc_id"])
        # 4. CitationPostCheck: 100% blocks fabricated statute/URI, 0% false-kills missing-doc report
        cit_ok = cli.tool(
            "verify_output_citations",
            {
                "draft_output_markdown": (
                    f"1. 动火清理半径低于企业A家规要求[[1]]({corp_rule_hit['reader_deeplink_url']})，"
                    f"六级大风露天动火违反 GB 30871 规定[[2]]({gb_hit['reader_deeplink_url']})，"
                    f"危废露天堆放违反 GB 18597 规定[[3]]({gb_18597_hit['reader_deeplink_url']})。\n"
                    "2. 缺件支线汇报：待审方案提及的附件《动火作业票》及标准 GB/T 99999 本地库暂未上传（MISSING_REFERENCED_DOC）。\n"
                ),
                "allowed_anchor_uris": [corp_rule_hit["anchor_uri"], gb_hit["anchor_uri"], gb_18597_hit["anchor_uri"]],
                "allowed_clause_ids": [corp_rule_hit["clause_id"], gb_hit["clause_id"], gb_18597_hit["clause_id"]],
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
        "corp_active_rule_recalled": corp_a_recalled,
        "historical_archive_silenced": hist_silenced,
        "citation_blocks_fake_100pct": cit_blocks_fake,
        "citation_missing_doc_false_kill_0pct": cit_ok["passed"],
        "kb_store_zero_pollution": kb_zero_pollution,
        "personal_backup_zero_enterprise_leak": backup_zero_leak,
        "fresh_instance_backup_restore_ok": restore_ok,
    }
    return {
        "module": "C_tenant_isolation_citation_and_backup",
        "elapsed_s": round(time.perf_counter() - t0, 2),
        "allowed_missing_docs_verified": len(cit_ok["allowed_missing_doc_mentions"]),
        "fake_citations_blocked": len(cit_fake["unknown_basis_citations"]),
        "gates": gates,
        "passed": all(gates.values()),
    }
