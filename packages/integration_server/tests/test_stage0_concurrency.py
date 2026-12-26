# SPDX-License-Identifier: MIT
"""Stage 0 bleedfix & concurrency stress tests:
1. Async background batch ingest (non-blocking RUNNING + incremental progress + wait_for_job).
2. Concurrent background ingest + 10 parallel read-only /mcp requests + job progress poller (0 OperationalError).
3. __CONTEXT_PING__ short-circuit (background_note, open_todos, isolated recent_notes) & hotfix sub-probe preservation.
4. Managed .runtime/data/vault/<doc_id>/ snapshot + FileResponse HTTP Range (206 Partial Content).
"""

from __future__ import annotations

import asyncio
import pathlib
import shutil
from typing import Any

import httpx
import pytest
from _support import ComplianceRagClient, make_fake_workbench_dist, make_gb50016_pdf

from contracts.py.enums import BackupExportScope
from packages.integration_server import IntegrationSettings, create_app
from packages.integration_server.app import build_runtime, close_runtime
from packages.track_a_core_kb.tests._pdf_helpers import write_multipage_vector_pdf


@pytest.mark.asyncio
async def test_concurrent_background_ingest_and_10_mcp_requests(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Force start_batch_ingest to return immediately after background submission so ingest runs concurrently with /mcp.
    monkeypatch.setenv("COMPLIANCE_RAG_INGEST_SYNC_WAIT_MS", "1")

    cfg = IntegrationSettings(
        data_dir=tmp_path / "data",
        workbench_dist=make_fake_workbench_dist(tmp_path / "web" / "dist"),
    )
    app = create_app(cfg)
    rt = build_runtime(cfg)
    app.state.compliancerag = rt

    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:18765") as ac:
            # Seed baseline enterprise + 1 seed norm so concurrent /mcp searches have live data from tick 0
            r_ent = await ac.put(
                "/api/v1/enterprises",
                json={
                    "enterprise_id": "ent_main",
                    "enterprise_name": "苏州并发压测半导体有限公司",
                    "region_code": "320571",
                    "industry_tag": "集成电路",
                    "background_note": "一厂区洁净室特气改造背景说明",
                },
            )
            assert r_ent.status_code == 200
            assert (await ac.post("/api/v1/enterprises/ent_main/activate")).status_code == 200

            seed_md = tmp_path / "seed" / "GB30871_seed.md"
            seed_md.parent.mkdir(parents=True, exist_ok=True)
            seed_md.write_text(
                "# GB 30871-2022 危险化学品企业特殊作业安全规范\n5.2.1 特级动火作业应连续检测可燃气体浓度。\n",
                encoding="utf-8",
            )
            r_seed = await ac.post("/api/v1/ingest/batch", json={"folder_or_file_paths": [str(seed_md)]})
            assert r_seed.status_code == 200
            await rt.kb.wait_for_job(r_seed.json()["job_id"], timeout=15.0)

            # Prepare a 16-file batch (including real multi-page PDFs + statutes + SDS) to keep background ingest busy
            batch_dir = tmp_path / "heavy_batch"
            batch_dir.mkdir(parents=True, exist_ok=True)
            for idx in range(1, 7):
                pdf_p = batch_dir / f"GB501{idx:02d}_2024.pdf"
                pages = [
                    f"GB 501{idx:02d}-2024 工业防火规范第{idx}部分\n"
                    f"3.{pg_no}.1 第{idx}部分第{pg_no}节甲类区域排风与防火间距不应小于 {20 + idx + pg_no}m。"
                    for pg_no in range(1, 6)
                ]
                write_multipage_vector_pdf(pdf_p, pages)
            for idx in range(1, 11):
                (batch_dir / f"norm_{idx:02d}.md").write_text(
                    f"# GB 500{idx:02d}-2024 工业安全技术规范第{idx}分册\n"
                    f"4.{idx}.1 危险作业区域排风联锁响应时间不应超过 {idx + 2} 秒。\n",
                    encoding="utf-8",
                )

            # Fire non-blocking batch ingest
            r_batch = await ac.post("/api/v1/ingest/batch", json={"folder_or_file_paths": [str(batch_dir)]})
            assert r_batch.status_code == 200
            batch_job = r_batch.json()
            job_id = batch_job["job_id"]
            assert batch_job["total_files"] == 16
            assert batch_job["job_status"] in ("RUNNING", "COMPLETED")

            async def _mcp_worker(worker_idx: int) -> dict[str, Any]:
                if worker_idx % 3 == 0:
                    payload = {
                        "jsonrpc": "2.0",
                        "id": 100 + worker_idx,
                        "method": "tools/call",
                        "params": {"name": "get_active_enterprise_context", "arguments": {}},
                    }
                elif worker_idx % 3 == 1:
                    payload = {
                        "jsonrpc": "2.0",
                        "id": 100 + worker_idx,
                        "method": "tools/call",
                        "params": {
                            "name": "search_compliance_kb",
                            "arguments": {"query": "特级动火 可燃气体 排风联锁", "top_k": 6},
                        },
                    }
                else:
                    seed_uri = 'omega://L2/GB308712022@2022#5.2.1?loc=pdf_bbox:{"page":1}'
                    payload = {
                        "jsonrpc": "2.0",
                        "id": 100 + worker_idx,
                        "method": "tools/call",
                        "params": {
                            "name": "verify_output_citations",
                            "arguments": {
                                "draft_output_markdown": f"依据 GB 30871-2022 [[1]]({seed_uri}) 特级动火应连续检测（批次 {worker_idx}）。",
                                "allowed_anchor_uris": [seed_uri],
                            },
                        },
                    }
                resp = await ac.post("/mcp", json=payload)
                assert resp.status_code == 200, resp.text
                body = resp.json()
                assert "result" in body, body
                assert body["result"]["isError"] is False, body["result"]["content"][0]["text"]
                return body["result"]["structuredContent"]

            async def _job_poller() -> list[dict[str, Any]]:
                snapshots: list[dict[str, Any]] = []
                for _ in range(4):
                    st = await ac.get(f"/api/v1/ingest/jobs/{job_id}")
                    assert st.status_code == 200
                    snapshots.append(st.json())
                    await asyncio.sleep(0.02)
                return snapshots

            # Launch 10 concurrent /mcp requests + concurrent job progress polling simultaneously!
            mcp_tasks = [_mcp_worker(i) for i in range(10)]
            results = await asyncio.gather(*mcp_tasks, _job_poller())
            assert len(results) == 11

            final_status = await rt.kb.wait_for_job(job_id, timeout=60.0)
            assert final_status.job_status == "COMPLETED"
            assert (
                final_status.auto_passed_files
                + final_status.low_conf_warn_files
                + final_status.failed_files
                == 16
            )
            assert final_status.failed_files == 0
    finally:
        close_runtime(rt)



def test_context_ping_short_circuit_and_hotfix_preserves_subprobes(
    compliancerag: ComplianceRagClient,
    tmp_path: pathlib.Path,
) -> None:
    # 1. Setup 2 enterprises + private/general notes + OPEN_TODOs
    compliancerag.api(
        "PUT",
        "/enterprises",
        json={
            "enterprise_id": "ent_1",
            "enterprise_name": "企业一（当前激活）",
            "region_code": "320571",
            "industry_tag": "半导体",
            "background_note": "企业一专属厂务背景备注",
        },
    )
    compliancerag.api(
        "PUT",
        "/enterprises",
        json={
            "enterprise_id": "ent_2",
            "enterprise_name": "企业二（隔离对象）",
            "region_code": "310000",
            "background_note": "企业二机密背景",
        },
    )
    compliancerag.api("POST", "/enterprises/ent_1/activate")

    compliancerag.api(
        "PUT",
        "/notes",
        json={
            "note_id": "todo_ent1",
            "scope_type": "ENTERPRISE_PRIVATE",
            "enterprise_id": "ent_1",
            "note_content": "企业一待复核特气柜压差",
            "todo_status": "OPEN_TODO",
        },
    )
    compliancerag.api(
        "PUT",
        "/notes",
        json={
            "note_id": "todo_gen",
            "scope_type": "PERSONAL_GENERAL",
            "note_content": "个人通用待办：核查GBZ 2.1限值",
            "todo_status": "OPEN_TODO",
        },
    )
    compliancerag.api(
        "PUT",
        "/notes",
        json={
            "note_id": "done_ent1",
            "scope_type": "ENTERPRISE_PRIVATE",
            "enterprise_id": "ent_1",
            "note_content": "企业一已闭环事项",
            "todo_status": "DONE",
        },
    )
    compliancerag.api(
        "PUT",
        "/notes",
        json={
            "note_id": "secret_ent2",
            "scope_type": "ENTERPRISE_PRIVATE",
            "enterprise_id": "ent_2",
            "note_content": "企业二绝密待办不得泄露",
            "todo_status": "OPEN_TODO",
        },
    )

    ro_embeds_before = compliancerag.runtime.ro_kb.lance.embedder.call_count
    ctx = compliancerag.tool("get_active_enterprise_context")
    assert compliancerag.runtime.ro_kb.lance.embedder.call_count == ro_embeds_before  # Short-circuited before LanceDB!
    assert ctx["enterprise_id"] == "ent_1"
    assert ctx["background_note"] == "企业一专属厂务背景备注"
    assert {n["note_id"] for n in ctx["open_todos"]} == {"todo_ent1", "todo_gen"}
    assert {n["note_id"] for n in ctx["recent_notes"]} == {"todo_ent1", "todo_gen", "done_ent1"}
    assert all(n["note_id"] != "secret_ent2" for n in ctx["recent_notes"])

    # 2. Ingest multi-paragraph statute + 16-sec SDS + markdown table standard -> verify sub-probes exist and survive hotfix!
    law_file = tmp_path / "安全生产法节选.txt"
    law_file.write_text(
        "中华人民共和国安全生产法\n中华人民共和国主席令 第八十八号\n"
        "第二章 生产经营单位的安全生产保障\n"
        "第二十四条 危险物品的生产、储存单位，应当设置安全生产管理机构。\n"
        "前款规定以外的其他生产经营单位，从业人员超过一百人的，应当配备专职安全生产管理人员。\n",
        encoding="utf-8",
    )
    sds_file = tmp_path / "硅烷_SDS.md"
    sds_file.write_text(
        "化学品安全技术说明书\n第1部分 化学品及企业标识\n化学品中文名：甲硅烷\nCAS号：7803-62-5\n"
        "第8部分 接触控制和个体防护\n工程控制：提供密闭负压特气柜排风系统。\n"
        "呼吸系统防护：紧急泄漏抢险时必须佩戴正压式空气呼吸器。\n",
        encoding="utf-8",
    )
    tbl_std = tmp_path / "GB50016_表测.md"
    tbl_std.write_text(
        "# GB 50016-2014 建筑设计防火规范\n3.4.1 厂房防火间距应符合下表规定。\n"
        "| 厂房类别 | 最小间距 |\n| --- | --- |\n| 甲类厂房特殊工段 | 50m |\n",
        encoding="utf-8",
    )
    compliancerag.api("POST", "/ingest/batch", json={"folder_or_file_paths": [str(law_file), str(sds_file), str(tbl_std)]})

    kb_conn = compliancerag.runtime.kb.kb.conn
    for clause_path, expected_sub_kind in (
        ("第24条", "statute_paragraph"),
        ("sec_08", "sds_section_prop"),
        ("3.4.1", "table_row"),
    ):
        row = kb_conn.execute(
            "SELECT clause_id, anchor_uri, body_text FROM clauses WHERE clause_path = ?", (clause_path,)
        ).fetchone()
        assert row is not None
        cid = str(row["clause_id"])
        sub_before = kb_conn.execute(
            "SELECT chunk_id, chunk_kind FROM search_probes WHERE clause_id = ? AND chunk_id != ?",
            (cid, f"{cid}::p0"),
        ).fetchall()
        assert any(r["chunk_kind"] == expected_sub_kind for r in sub_before)

        # Apply hotfix on parent clause
        patched = f"{row['body_text']}（热修校验标记-{clause_path}）"
        compliancerag.api(
            "POST",
            "/reader/hotfix",
            json={"clause_id": cid, "anchor_uri": str(row["anchor_uri"]), "op_type": "TEXT_FIX", "patched_text": patched},
        )
        sub_after = kb_conn.execute(
            "SELECT chunk_id, chunk_kind FROM search_probes WHERE clause_id = ? AND chunk_id != ?",
            (cid, f"{cid}::p0"),
        ).fetchall()
        assert [(r["chunk_id"], r["chunk_kind"]) for r in sub_after] == [
            (r["chunk_id"], r["chunk_kind"]) for r in sub_before
        ]
        # Verify LanceDB also kept sub-probes
        lance_rows = (
            compliancerag.runtime.kb.lance.table.search()
            .where(f"clause_id = '{cid}'", prefilter=True)
            .limit(20)
            .to_list()
        )
        assert {r["chunk_id"] for r in lance_rows} >= {f"{cid}::p0", *(r["chunk_id"] for r in sub_before)}

    # Also verify replay_existing_overrides refreshes clauses_fts_trigram & preserves sub-probes
    _, backup_zip = asyncio.run(compliancerag.runtime.kb.export_backup(BackupExportScope.PERSONAL_GENERAL_ONLY))
    from contracts.py.models import BatchIngestRequest
    from packages.track_a_core_kb import CoreKbService

    dst_kb = CoreKbService(tmp_path / "replay_ws")
    try:
        asyncio.run(dst_kb.start_batch_ingest(BatchIngestRequest(folder_or_file_paths=[str(law_file)])))
        counts = asyncio.run(dst_kb.restore_backup(backup_zip))
        assert counts["replayed_clauses"] >= 1
        fts_hits = dst_kb.kb.conn.execute(
            'SELECT clause_id FROM clauses_fts_trigram WHERE clauses_fts_trigram MATCH \'"热修校验标记"\''
        ).fetchall()
        assert len(fts_hits) >= 1
        sub_replayed = dst_kb.kb.conn.execute(
            "SELECT chunk_kind FROM search_probes WHERE chunk_kind = 'statute_paragraph'"
        ).fetchall()
        assert len(sub_replayed) >= 2
    finally:
        dst_kb.close()


def test_vault_snapshot_survives_external_delete_and_supports_pdf_range(
    compliancerag: ComplianceRagClient,
    tmp_path: pathlib.Path,
    settings: IntegrationSettings,
) -> None:
    ext_dir = tmp_path / "ephemeral_upload_folder"
    ext_dir.mkdir(parents=True, exist_ok=True)
    ext_pdf = ext_dir / "GB50016_2014.pdf"
    make_gb50016_pdf(ext_pdf)
    original_bytes = ext_pdf.read_bytes()

    job = compliancerag.api("POST", "/ingest/batch", json={"folder_or_file_paths": [str(ext_pdf)]})
    assert job["job_status"] == "COMPLETED"
    docs = compliancerag.api("GET", "/docs")
    doc_id = docs[0]["doc_id"]

    vault_files = [
        p for p in (settings.data_dir / "vault" / doc_id).glob("*.pdf") if p.name.lower() != "reconstructed_ocr.pdf"
    ]
    assert len(vault_files) == 1 and vault_files[0].is_file()

    # Physically remove external source folder to simulate user moving/deleting incoming downloads
    shutil.rmtree(ext_dir)
    assert not ext_pdf.exists()

    # Full GET still succeeds from managed vault
    full_resp = compliancerag.http.get(f"/api/v1/reader/raw-pdf/{doc_id}")
    assert full_resp.status_code == 200
    assert full_resp.headers["content-type"] == "application/pdf"
    assert full_resp.headers.get("accept-ranges") == "bytes"
    assert full_resp.content == original_bytes

    # HTTP Range request (used by pdf.js streaming chunk loader) returns 206 Partial Content
    range_resp = compliancerag.http.get(f"/api/v1/reader/raw-pdf/{doc_id}", headers={"Range": "bytes=0-31"})
    assert range_resp.status_code == 206
    assert range_resp.headers["content-range"] == f"bytes 0-31/{len(original_bytes)}"
    assert range_resp.content == original_bytes[:32]
