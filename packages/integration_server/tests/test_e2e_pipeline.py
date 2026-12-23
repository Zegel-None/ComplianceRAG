# SPDX-License-Identifier: MIT
"""End-to-end A+B+C smoke: real CoreKbService + Track B MCP/sandbox behind one FastAPI app.

Every BM path goes through the public surfaces only: `/api/v1/*` (workbench) and `/mcp` (agents).
Synthetic fixtures only — retrieval/parsing quality tuning is out of scope (pipeline connectivity smoke).
"""

from __future__ import annotations

import io
import pathlib
import sqlite3
import subprocess
import sys
import time
import zipfile
from urllib.parse import parse_qs, urlparse

import docx
from _support import ComplianceRagClient, build_bm01_corpus, kb_fingerprint
from fastapi.testclient import TestClient

from packages.integration_server import IntegrationSettings, create_app

REPO_ROOT = pathlib.Path(__file__).resolve().parents[3]


def _write(p: pathlib.Path, text: str) -> pathlib.Path:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


def _ingest(compliancerag: ComplianceRagClient, paths: list[pathlib.Path], **extra: object) -> dict:
    job = compliancerag.api("POST", "/ingest/batch", json={"folder_or_file_paths": [str(p) for p in paths], **extra})
    deadline = time.monotonic() + 120.0
    while job["job_status"] == "RUNNING" and time.monotonic() < deadline:
        time.sleep(0.1)
        job = compliancerag.api("GET", f"/ingest/jobs/{job['job_id']}")
    return job


def _search(compliancerag: ComplianceRagClient, query: str, **extra: object) -> dict:
    return compliancerag.tool("search_compliance_kb", {"query": query, **extra})


# --------------------------------------------------------------------------------------------- BM-01
def test_bm01_batch_ingest_alerts_deeplink_and_hotfix_closed_loop(compliancerag: ComplianceRagClient, tmp_path: pathlib.Path) -> None:
    corpus = build_bm01_corpus(tmp_path / "incoming")
    job = _ingest(compliancerag, [corpus], doc_role="EXTERNAL_NORM", adapter_hint="AUTO")
    assert job["job_status"] == "COMPLETED"
    assert (job["total_files"], job["failed_files"], job["low_conf_warn_files"]) == (5, 1, 1)
    assert compliancerag.api("GET", f"/ingest/jobs/{job['job_id']}")["job_id"] == job["job_id"]

    docs = compliancerag.api("GET", "/docs")
    assert {d["genre_adapter"] for d in docs} == {"NAT_STANDARD", "STATUTE_LAW", "SDS_16SEC", "GENERIC_FALLBACK"}

    # OCR anomaly (page 12 miscut/garble) queued without blocking the batch; reconstruct preview uses C's overlay shape.
    queue = compliancerag.api("GET", "/ocr-review/queue")
    alert = next(a for a in queue if a["page_no"] == 12)
    assert alert["review_status"] == "PENDING"
    preview = compliancerag.api("GET", f"/ocr-review/{alert['alert_id']}/reconstruct")
    assert preview["raw_pdf_url"] == f"/api/v1/reader/raw-pdf/{alert['doc_id']}"
    for ov in preview["overlays"]:
        assert "text" in ov and ("bbox" in ov or "bbox" not in ov.get("locator", {}))

    # Agent search (MCP, read-only view) -> contract deep link -> workbench reader -> raw PDF original.
    res = _search(compliancerag, "甲类厂房 办公室 防爆墙")
    hit = next(h for h in res["domestic_hits"] if h["clause_path"] == "3.4.1")
    assert "强制性条文" in hit["explanation_text"]
    link = urlparse(hit["reader_deeplink_url"])
    assert (link.scheme, link.netloc, link.path) == ("http", "127.0.0.1:18765", "/workbench/reader")
    anchor = parse_qs(link.query)["anchor_uri"][0]
    assert anchor == hit["anchor_uri"]
    assert compliancerag.http.get(link.path + "?" + link.query).status_code == 200  # SPA route served by integration server
    reader = compliancerag.api("GET", "/reader/clause", params={"anchor_uri": anchor})
    assert reader["status"] == "OK" and reader["clause"]["clause_id"] == hit["clause_id"]
    pdf = compliancerag.api("GET", f"/reader/raw-pdf/{hit['doc_id']}")
    assert pdf.headers["content-type"] == "application/pdf" and pdf.content.startswith(b"%PDF") and len(pdf.content) > 2000

    # Track B citation post-check accepts Track A deep links (cross-track contract).
    verdict = compliancerag.tool(
        "verify_output_citations",
        {
            "draft_output_markdown": f"甲类厂房严禁设置办公室[[1]]({hit['reader_deeplink_url']})。",
            "allowed_anchor_uris": [hit["anchor_uri"]],
            "allowed_clause_ids": [hit["clause_id"]],
        },
    )
    assert verdict["passed"] is True and verdict["unknown_basis_citations"] == []

    # Workbench hotfix (IMAGE_TO_TEXT) -> MCP read-only view sees the new text immediately.
    fixed_text = "3.4.12 防爆泄压面积应按泄压比计算确定（人工补录）。"
    p12 = next(h for h in _search(compliancerag, "3.4.12 防爆泄压面积")["domestic_hits"] if h["clause_path"] == "3.4.12")
    fix = compliancerag.api(
        "POST",
        "/reader/hotfix",
        json={"anchor_uri": p12["anchor_uri"], "clause_id": p12["clause_id"], "op_type": "IMAGE_TO_TEXT",
              "patched_text": fixed_text, "crop_bbox": [0.08, 0.35, 0.81, 0.5], "operator_note": "e2e"},
    )
    assert fix
    after = _search(compliancerag, "泄压比 人工补录")
    assert any(h["clause_id"] == p12["clause_id"] and "人工补录" in h["body_text"] for h in after["domestic_hits"])
    assert compliancerag.api("GET", "/reader/clause", params={"clause_id": p12["clause_id"]})["clause"]["body_text"] == fixed_text
    # Remaining alerts can still be dispositioned from the workbench.
    for a in compliancerag.api("GET", "/ocr-review/queue"):
        assert compliancerag.api("POST", f"/ocr-review/{a['alert_id']}/resolve", params={"action": "IGNORED"})["review_status"] == "IGNORED"
    assert compliancerag.api("GET", "/ocr-review/queue") == []
    compliancerag.api("GET", "/ocr-review/nope/reconstruct", expect=404)


# ------------------------------------------------------------------------------------------ BM-02/03
def test_bm02_bm03_validity_switch_and_dual_track(compliancerag: ComplianceRagClient, tmp_path: pathlib.Path) -> None:
    base = _write(tmp_path / "GB50160_2018.md", "# GB 50160-2018 石油化工企业设计防火标准\n"
                  "5.2.1 液化烃罐组与全厂性重要设施的防火间距不应小于 60m。\n条文说明\n5.2.1 液化烃泄漏扩散距离远。\n")
    _ingest(compliancerag, [base])
    amd = _write(tmp_path / "GB50160_2018_第1号修改单.md", "# GB 50160-2018 石油化工企业设计防火标准 第1号修改单\n"
                 "5.2.1 液化烃罐组与全厂性重要设施的防火间距不应小于 70m，并应设置可燃气体激光在线监测系统。\n"
                 "条文说明\n5.2.1 本次修改单将防火间距由60m提高至70m。\n")
    _ingest(compliancerag, [amd])
    active = _search(compliancerag, "液化烃罐组 防火间距")
    assert active["domestic_hits"] and all(h["validity_status"] == "ACTIVE" for h in active["domestic_hits"])
    assert "70m" in active["domestic_hits"][0]["body_text"]
    hist = _search(compliancerag, "液化烃罐组 防火间距", include_superseded=True)
    old = [h for h in hist["domestic_hits"] if h["validity_status"] == "SUPERSEDED"]
    assert len(old) == 1 and "60m" in old[0]["body_text"] and old[0]["replaced_by_anchor_uri"]

    cn = _write(tmp_path / "GB50727.md", "# GB 50727-2011 电子工业洁净厂房安全排风规范\n"
                "6.2.1 湿法清洗设备的局部排风系统应设置负压联锁报警装置，确保有害气体不外溢。\n")
    en = _write(tmp_path / "SEMI_S2_0724.md", "# SEMI S2-0724 Environmental, Health, and Safety Guideline for Semiconductor Manufacturing Equipment\n"
                "14.3.2 Wet cleaning bench exhaust ventilation system shall maintain minimum airflow of 100 cfm "
                "and safety interlock trip below 25% LFL (ELV) within 10 ft clearance.\n")
    _ingest(compliancerag, [cn, en])
    cn_only = _search(compliancerag, "湿法清洗设备排风与安全要求", track_scope="CN_ONLY")
    assert cn_only["has_intl_stds_in_kb"] is True and cn_only["intl_hits"] == [] and cn_only["domestic_hits"]
    dual = _search(compliancerag, "湿法清洗设备排风与安全要求", track_scope="DUAL_COMPARE")
    assert dual["intl_hits"] and "SEMI" in dual["intl_hits"][0]["norm_std_code"]


# --------------------------------------------------------------------------------------------- BM-04
def test_bm04_region_cascade_context_and_sanitized_online_query(compliancerag: ComplianceRagClient, tmp_path: pathlib.Path) -> None:
    ent = compliancerag.api("PUT", "/enterprises", json={"enterprise_id": "ent_sz", "enterprise_name": "阿斯麦半导体（苏州）有限公司",
                                                 "region_code": "320571", "industry_tag": "集成电路制造"})
    assert ent["enterprise_id"] == "ent_sz"
    assert compliancerag.api("POST", "/enterprises/ent_sz/activate")["is_active"] is True
    for fname, reg, title, body in [
        ("cn_nat.md", "CN", "GB 30871-2022 危险化学品企业特殊作业安全规范", "5.1.1 特级动火作业应采集全过程作业影像。"),
        ("js_prov.md", "320000", "江苏省工业企业动火作业安全管理规定", "4.2.1 江苏省内工业企业动火作业实行电子票证管理。"),
        ("sz_city.md", "320500", "苏州市危险作业现场监护细则", "3.1.1 苏州市企业动火监护人须持证在岗。"),
        ("shenzhen.md", "440300", "深圳市工贸企业动火安全指引", "3.1.1 深圳市特区专项动火备案要求。"),
    ]:
        _ingest(compliancerag, [_write(tmp_path / fname, f"# {title}\n{body}\n")], region_code=reg)

    ctx = compliancerag.tool("get_active_enterprise_context")
    assert ctx["enterprise_id"] == "ent_sz"
    assert ctx["region_ancestor_chain"] == ["CN", "320000", "320500", "320571"]
    titles = {h["doc_title"] for h in _search(compliancerag, "企业动火作业安全监护规定")["domestic_hits"]}
    assert {"GB 30871-2022 危险化学品企业特殊作业安全规范", "江苏省工业企业动火作业安全管理规定", "苏州市危险作业现场监护细则"} <= titles
    assert "深圳市工贸企业动火安全指引" not in titles

    miss = _search(compliancerag, "阿斯麦半导体（苏州）有限公司 FAB-2二车间 1500 m3/h 园区蓝藻专项补贴申报办法 Q/ASML-09")
    assert miss["domestic_hits"] == [] and miss["extra_meta"]["local_not_found_notice"]
    sq = miss["extra_meta"]["sanitized_online_search_query"]
    assert all(s not in sq for s in ("阿斯麦", "FAB-2", "二车间", "1500", "Q/ASML-09"))
    leak = compliancerag.tool("verify_output_citations", {
        "draft_output_markdown": "本地知识库暂未收录该园区专项细则。", "allowed_anchor_uris": [],
        "proposed_online_search_query": "阿斯麦半导体（苏州）有限公司 二车间 蓝藻补贴",
        "forbidden_sensitive_terms": [ent["enterprise_name"]],
    })
    assert leak["passed"] is False and leak["online_query_sanitized"] is False
    clean = compliancerag.tool("verify_output_citations", {
        "draft_output_markdown": "本地知识库暂未收录该园区专项细则。", "allowed_anchor_uris": [],
        "proposed_online_search_query": sq, "forbidden_sensitive_terms": [ent["enterprise_name"]],
    })
    assert clean["online_query_sanitized"] is True


# ------------------------------------------------------------------------------------- BM-05/06 + isolation
def _seed_enterprise_a(compliancerag: ComplianceRagClient, tmp_path: pathlib.Path) -> dict[str, str]:
    compliancerag.api("PUT", "/enterprises", json={"enterprise_id": "ent_a", "enterprise_name": "A精细化工有限公司", "region_code": "320500"})
    compliancerag.api("PUT", "/enterprises", json={"enterprise_id": "ent_b", "enterprise_name": "B医药有限公司", "region_code": "320500"})
    compliancerag.api("POST", "/enterprises/ent_a/activate")
    _ingest(compliancerag, [_write(tmp_path / "GB30871.md", "# GB 30871-2022 危险化学品企业特殊作业安全规范\n"
                          "5.3.1 动火作业前应进行气体分析，动火期间应连续检测可燃气体浓度。\n")])
    hot = _write(tmp_path / "A公司动火安全管理规定.md", "# A公司动火安全管理规定\n"
                 "4.1 动火点周围清理半径不得小于 15m，必须配备连续气体检测仪（A厂家规绝密参数）。\n")
    ppe = _write(tmp_path / "A公司劳保制度.md", "# A公司劳保制度\n2.1 动火作业人员必须穿戴阻燃服与防护面屏。\n")
    _ingest(
        compliancerag,
        [hot, ppe],
        doc_role="CORP_ACTIVE_RULE",
        authority_tier="CORP_BINDING",
        enterprise_id="ent_a",
    )
    old = _write(tmp_path / "旧车间改造施工方案.md", "# 旧车间改造施工方案（2024 历史存档）\n1.1 动火清理半径 5m 即可。\n")
    _ingest(compliancerag, [old], doc_role="HISTORICAL_ARCHIVE", enterprise_id="ent_a")
    docs = {d["title"]: d["doc_id"] for d in compliancerag.api("GET", "/docs")}
    return {"hotwork": docs["A公司动火安全管理规定"], "ppe": docs["A公司劳保制度"]}


def test_corp_rule_requires_enterprise_and_errors_map_to_http(compliancerag: ComplianceRagClient, tmp_path: pathlib.Path) -> None:
    p = _write(tmp_path / "x.md", "# X\n1.1 y\n")
    err = compliancerag.api("POST", "/ingest/batch", expect=400, json={"folder_or_file_paths": [str(p)], "doc_role": "CORP_ACTIVE_RULE"})
    assert "enterprise_id" in err["detail"]
    compliancerag.api("GET", "/ingest/jobs/nope", expect=404)
    compliancerag.api("POST", "/enterprises/nope/activate", expect=404)
    compliancerag.api("GET", "/reader/clause", expect=400)
    compliancerag.api("GET", "/reader/clause", params={"clause_id": "nope::cl"}, expect=404)
    compliancerag.api("PUT", "/notes", expect=400, json={"note_content": "x", "scope_type": "ENTERPRISE_PRIVATE"})


def test_bm05_bm06_audit_sandbox_via_mcp_with_kb_untouched(compliancerag: ComplianceRagClient, tmp_path: pathlib.Path, settings: IntegrationSettings) -> None:
    ids = _seed_enterprise_a(compliancerag, tmp_path)
    kb_before = kb_fingerprint(settings.kb_db_path)

    plan = tmp_path / "drafts" / "新动火施工方案初稿.docx"
    plan.parent.mkdir(parents=True)
    d = docx.Document()
    d.add_heading("第一章 动火措施", level=1)
    d.add_paragraph("1.1 清理半径 8m，本次不配连续气体检测仪。DRAFT-MARKER-7F3A")
    d.add_paragraph("1.2 劳保按《A公司劳保制度》执行；详见附件《动火作业票》，执行标准 GB/T 99999。")
    d.add_heading("第二章 消防监护", level=1)
    d.add_paragraph("2.1 现场安排专职监护人持灭火器监护。")
    d.save(str(plan))

    staged = compliancerag.tool("stage_ephemeral_audit_doc", {"session_id": "bm05", "file_path": str(plan)})
    ledger = staged["ledger"]
    assert staged["coverage_reset"] is True and staged["slice_count"] >= 2
    assert [c["doc_name"] for c in ledger["verified_corp_docs"]] == ["《A公司劳保制度》"]
    assert ledger["verified_corp_docs"][0]["doc_id"] == ids["ppe"]
    assert {m["doc_name"] for m in ledger["missing_doc_branches"]} == {"《动火作业票》", "GB/T 99999"}

    slices = compliancerag.tool("get_ephemeral_audit_slices", {"ledger_id": staged["ledger_id"], "offset": 0, "limit": 50})
    assert slices["total_slices"] == staged["slice_count"] and any("DRAFT-MARKER-7F3A" in s["slice_text"] for s in slices["slices"])

    # Corp rule (家规) recall for the reviewer; historical archive stays silent.
    corp = _search(compliancerag, "动火 清理半径 气体检测仪")
    roles = {h["doc_role"] for h in corp["domestic_hits"]}
    assert "CORP_ACTIVE_RULE" in roles and "HISTORICAL_ARCHIVE" not in roles
    hot_hit = next(h for h in corp["domestic_hits"] if h["doc_id"] == ids["hotwork"])

    upd = compliancerag.tool("update_ephemeral_audit_ledger", {"ledger_id": staged["ledger_id"], "patch": {
        "add_covered_elements": ["专职消防监护", {"element": "连续气体检测", "evidence_text": "本次不配连续气体检测仪"}],
        "add_findings": [{"issue": "清理半径 8m 低于 A 公司家规 15m", "anchor_uri": hot_hit["anchor_uri"]}],
        "export_docx_path": str(tmp_path / "out" / "审稿批注.docx"),
    }})
    prem = upd["ledger"]["confirmed_premises"]
    assert prem["covered_elements"] == ["专职消防监护"]  # negative mention can NOT clear the requirement
    assert any(f.get("reason") == "NEGATIVE_COMMITMENT_CANNOT_CLEAR_REQUIREMENT" for f in upd["ledger"]["findings"])
    assert (tmp_path / "out" / "审稿批注.docx").is_file()

    ok = compliancerag.tool("verify_output_citations", {
        "draft_output_markdown": f"1. 清理半径不足违反家规[[1]]({hot_hit['reader_deeplink_url']})。\n2. 待补传缺件：附件《动火作业票》及 GB/T 99999 本地库未上传。",
        "allowed_anchor_uris": [hot_hit["anchor_uri"]],
        "input_mentioned_doc_names": ["《动火作业票》", "GB/T 99999"],
    })
    assert ok["passed"] is True and set(ok["allowed_missing_doc_mentions"]) == {"《动火作业票》", "GB/T 99999"}
    fake = compliancerag.tool("verify_output_citations", {
        "draft_output_markdown": "依据[[1]](omega://L2/GB99999@2030#9.9.9) 必须整改。", "allowed_anchor_uris": [hot_hit["anchor_uri"]],
    })
    assert fake["passed"] is False and fake["unknown_basis_citations"]

    # BM-06: supplement continues the same ledger; v2 full revision resets coverage; self-rule revision -> diff baseline.
    supp = _write(tmp_path / "drafts" / "动火作业票.txt", "特级动火作业票编号 HW-2026-01\n")
    s_res = compliancerag.tool("stage_ephemeral_audit_doc", {"session_id": "bm05", "file_path": str(supp), "submission_kind": "SUPPLEMENT_ATTACHMENT"})
    assert s_res["ledger_id"] == staged["ledger_id"] and s_res["coverage_reset"] is False
    assert "《动火作业票》" in s_res["resolved_missing_branches"]
    v2 = _write(tmp_path / "drafts" / "方案v2.txt", "# 第一章 动火措施\n1.1 清理半径提升至 15m，已删去消防监护章节。\n")
    v2_res = compliancerag.tool("stage_ephemeral_audit_doc", {"session_id": "bm05", "file_path": str(v2), "submission_kind": "NEW_OR_FULL_REVISION"})
    assert v2_res["ledger_id"] != staged["ledger_id"] and v2_res["ledger"]["confirmed_premises"]["covered_elements"] == []
    rev = _write(tmp_path / "drafts" / "A公司动火安全管理规定_2027修订草案.txt", "# 总则\n《A公司动火安全管理规定》2027换版草案。\n")
    rev_res = compliancerag.tool("stage_ephemeral_audit_doc", {"session_id": "bm06-self", "file_path": str(rev),
                                                      "review_mode": "SELF_RULE_REVISION", "target_corp_doc_id": ids["hotwork"]})
    assert any(b["doc_id"] == ids["hotwork"] for b in rev_res["ledger"]["confirmed_premises"]["baseline_diff_docs"])

    # Dual-DB physical isolation: kb_store byte-for-byte row counts unchanged, drafts only in ephemeral_sandbox.db.
    assert kb_fingerprint(settings.kb_db_path) == kb_before
    kb_conn = sqlite3.connect(f"{settings.kb_db_path.resolve().as_uri()}?mode=ro", uri=True)
    assert kb_conn.execute("SELECT COUNT(*) FROM clauses WHERE body_text LIKE '%DRAFT-MARKER-7F3A%'").fetchone()[0] == 0
    kb_conn.close()
    sb = sqlite3.connect(settings.sandbox_db_path)
    assert sb.execute("SELECT COUNT(*) FROM ephemeral_slices WHERE slice_text LIKE '%DRAFT-MARKER-7F3A%'").fetchone()[0] >= 1
    sb.close()


# --------------------------------------------------------------------------------------------- BM-07
def test_bm07_bookmark_notes_survive_deletion_with_tombstone(compliancerag: ComplianceRagClient, tmp_path: pathlib.Path) -> None:
    ids = _seed_enterprise_a(compliancerag, tmp_path)
    hot_hit = next(h for h in _search(compliancerag, "动火 清理半径 气体检测仪")["domestic_hits"] if h["doc_id"] == ids["hotwork"])
    note = compliancerag.api("PUT", "/notes", json={"note_id": "note-a-1", "scope_type": "ENTERPRISE_PRIVATE", "enterprise_id": "ent_a",
                                           "note_content": "二期动火审批流待修订", "todo_status": "OPEN_TODO",
                                           "bookmarked_uris": [hot_hit["anchor_uri"]]})
    assert note["note_id"] == "note-a-1"
    deleted = compliancerag.api("DELETE", f"/docs/{ids['hotwork']}")
    assert deleted["deleted_doc_id"] == ids["hotwork"]
    notes = compliancerag.api("GET", "/notes", params={"enterprise_id": "ent_a"})
    kept = next(n for n in notes if n["note_id"] == "note-a-1")
    assert kept["note_content"] == "二期动火审批流待修订" and kept["has_doc_change_alert"] == 1
    removed = compliancerag.api("GET", "/reader/clause", params={"anchor_uri": hot_hit["anchor_uri"]})
    assert removed["status"] == "SOURCE_REMOVED_BY_USER" and "已由用户移除" in removed["friendly_message"]
    assert all(h["doc_id"] != ids["hotwork"] for h in _search(compliancerag, "动火 清理半径 气体检测仪")["domestic_hits"])
    compliancerag.api("DELETE", f"/docs/{ids['hotwork']}", expect=404)


# --------------------------------------------------------------------------------------------- BM-08
def test_bm08_enterprise_isolation_partitioned_backup_and_sandbox_purge(
    compliancerag: ComplianceRagClient, tmp_path: pathlib.Path, settings: IntegrationSettings
) -> None:
    ids = _seed_enterprise_a(compliancerag, tmp_path)
    gb = next(h for h in _search(compliancerag, "动火 气体分析 连续检测")["domestic_hits"] if h["doc_role"] == "EXTERNAL_NORM")
    compliancerag.api("POST", "/reader/hotfix", json={"anchor_uri": gb["anchor_uri"], "clause_id": gb["clause_id"], "op_type": "TEXT_FIX",
                                              "patched_text": "5.3.1 动火作业前应进行气体分析，动火期间应连续检测可燃气体浓度（勘误）。"})
    compliancerag.api("PUT", "/notes", json={"note_id": "n-gen", "scope_type": "PERSONAL_GENERAL", "note_content": "通用经验：气体检测要连续",
                                    "bookmarked_uris": [gb["anchor_uri"]]})
    compliancerag.api("PUT", "/notes", json={"note_id": "n-sec-a", "scope_type": "ENTERPRISE_PRIVATE", "enterprise_id": "ent_a",
                                    "note_content": "A厂绝密备注", "bookmarked_uris": [gb["anchor_uri"]]})

    compliancerag.api("POST", "/enterprises/ent_b/activate")
    ctx_b = compliancerag.tool("get_active_enterprise_context")
    assert ctx_b["enterprise_id"] == "ent_b"
    res_b = _search(compliancerag, "动火 清理半径 气体检测仪 阻燃服")
    assert all(h["doc_id"] not in ids.values() and h["doc_role"] != "CORP_ACTIVE_RULE" for h in res_b["domestic_hits"])
    gb_b = next(h for h in res_b["domestic_hits"] if h["clause_id"] == gb["clause_id"])
    attached = {n["note_id"] for n in gb_b["attached_notes"]}
    assert "n-gen" in attached and "n-sec-a" not in attached
    notes_b = {n["note_id"] for n in compliancerag.api("GET", "/notes", params={"enterprise_id": "ent_b"})}
    assert "n-gen" in notes_b and "n-sec-a" not in notes_b

    personal = compliancerag.api("POST", "/backup/export", params={"scope": "PERSONAL_GENERAL_ONLY"})
    assert personal.headers["content-type"] == "application/zip" and "attachment" in personal.headers["content-disposition"]
    with zipfile.ZipFile(io.BytesIO(personal.content)) as zf:
        blob = b"\n".join(zf.read(n) for n in zf.namelist()).decode("utf-8")
    for secret in ("A精细化工有限公司", "A厂绝密备注", "A厂家规绝密参数", "n-sec-a", "ent_a"):
        assert secret not in blob
    assert "通用经验：气体检测要连续" in blob and "勘误" in blob
    full = compliancerag.api("POST", "/backup/export", params={"scope": "WITH_ENTERPRISE_PRIVATE", "enterprise_id": "ent_a"})
    with zipfile.ZipFile(io.BytesIO(full.content)) as zf:
        full_blob = b"\n".join(zf.read(n) for n in zf.namelist()).decode("utf-8")
    assert "A厂绝密备注" in full_blob

    # Sandbox purge from the workbench physically erases staged drafts (MCP ledger gone).
    draft = _write(tmp_path / "drafts" / "临时草稿.txt", "# 第一章\n1.1 SANDBOX-ERASE-MARKER-91 临时审稿内容。\n")
    staged = compliancerag.tool("stage_ephemeral_audit_doc", {"session_id": "bm08", "file_path": str(draft)})
    purge = compliancerag.api("POST", "/sandbox/purge")
    assert purge["purged"] is True and purge["purged_docs"] >= 1
    assert "not found" in compliancerag.tool("get_ephemeral_audit_slices", {"ledger_id": staged["ledger_id"]}, expect_error=True)
    sb = sqlite3.connect(settings.sandbox_db_path)
    assert sb.execute("SELECT COUNT(*) FROM ephemeral_slices").fetchone()[0] == 0
    sb.close()
    raw = b"".join(p.read_bytes() for p in settings.data_dir.glob("ephemeral_sandbox.db*"))
    assert b"SANDBOX-ERASE-MARKER-91" not in raw


# ------------------------------------------------------------------------------------- MCP stdio entry
def test_mcp_stdio_entry_serves_read_only_kb(settings: IntegrationSettings, tmp_path: pathlib.Path) -> None:
    with TestClient(create_app(settings)) as client:
        compliancerag = ComplianceRagClient(client)
        _ingest(compliancerag, [_write(tmp_path / "GB50016.md", "# GB 50016-2014 建筑设计防火规范\n3.4.1 严禁在甲类厂房内设置办公室。\n")])
    before = kb_fingerprint(settings.kb_db_path)
    reqs = [
        '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-03-26"}}',
        '{"jsonrpc":"2.0","method":"notifications/initialized"}',
        '{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"search_compliance_kb","arguments":{"query":"甲类厂房 办公室"}}}',
    ]
    proc = subprocess.run(
        [sys.executable, "-m", "packages.integration_server", "mcp-stdio", "--data-dir", str(settings.data_dir)],
        input=("\n".join(reqs) + "\n").encode(), capture_output=True, cwd=REPO_ROOT, timeout=120, check=False,
    )
    assert proc.returncode == 0, proc.stderr.decode(errors="replace")[-2000:]
    lines = [ln for ln in proc.stdout.decode("utf-8").splitlines() if ln.strip()]
    import json as _json

    replies = [_json.loads(ln) for ln in lines]
    assert [r["id"] for r in replies] == [1, 2]
    assert replies[0]["result"]["protocolVersion"] == "2025-03-26"
    hits = replies[1]["result"]["structuredContent"]["domestic_hits"]
    assert hits and hits[0]["clause_path"] == "3.4.1"
    assert kb_fingerprint(settings.kb_db_path) == before

    empty = subprocess.run(
        [sys.executable, "-m", "packages.integration_server", "mcp-stdio", "--data-dir", str(tmp_path / "fresh")],
        input=b"", capture_output=True, cwd=REPO_ROOT, timeout=60, check=False,
    )
    assert empty.returncode == 2 and b"init" in empty.stderr
    assert not (tmp_path / "fresh" / "kb_store.db").exists()  # MCP side never creates/writes kb_store
