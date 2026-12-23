# SPDX-License-Identifier: MIT
"""Stage 5 Live Subprocess Verification: real `python -m packages.integration_server serve` + `mcp-stdio` + 0 residual procs/VRAM."""

from __future__ import annotations

import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import time
from typing import Any

import httpx

from .client import (
    CREATE_NO_WINDOW_FLAG,
    REPO_ROOT,
    pick_free_port,
    query_compliancerag_all_gpu_vram_residual_mb,
    wait_for_http_health,
)

EXPECTED_MCP_TOOLS = {
    "get_active_enterprise_context",
    "search_compliance_kb",
    "stage_ephemeral_audit_doc",
    "get_ephemeral_audit_slices",
    "update_ephemeral_audit_ledger",
    "verify_output_citations",
}


def _find_child_pids(parent_pid: int) -> list[int]:
    if os.name != "nt" or parent_pid <= 0:
        return []
    try:
        proc = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                f"(Get-CimInstance Win32_Process -Filter 'ParentProcessId={parent_pid}').ProcessId",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5.0,
            check=False,
            creationflags=CREATE_NO_WINDOW_FLAG,
        )
        return [int(x.strip()) for x in (proc.stdout or "").splitlines() if x.strip().isdigit()]
    except (OSError, subprocess.SubprocessError):
        return []


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name != "nt":
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    try:
        proc = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                f"if (Get-Process -Id {pid} -ErrorAction SilentlyContinue) {{ 'ALIVE' }}",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=4.0,
            check=False,
            creationflags=CREATE_NO_WINDOW_FLAG,
        )
        return "ALIVE" in (proc.stdout or "")
    except (OSError, subprocess.SubprocessError):
        return False


def run_module_d_live_process(work_dir: pathlib.Path | None = None) -> dict[str, Any]:
    """Launch a real `serve` subprocess on a free loopback port, verify HTTP/SPA/OpenAPI/MCP/stdio, then clean shutdown."""
    t0 = time.perf_counter()
    if work_dir is not None:
        return _execute_module_d(work_dir, t0)
    with tempfile.TemporaryDirectory(prefix="compliancerag_stage5_live_") as td:
        return _execute_module_d(pathlib.Path(td), t0)


def _execute_module_d(root: pathlib.Path, t0: float) -> dict[str, Any]:
    root.mkdir(parents=True, exist_ok=True)
    port = pick_free_port()
    base_url = f"http://127.0.0.1:{port}"
    data_dir = (root / "live_data").resolve()
    env = os.environ.copy()
    env["COMPLIANCE_RAG_REQUIRE_REAL_ENGINES"] = "1"
    env["PYTHONPATH"] = str(REPO_ROOT)

    sample_md = root / "GB50016_live_smoke.md"
    sample_md.write_text(
        "# GB 50016-2014 建筑设计防火规范\n"
        "3.4.1 严禁在甲类厂房内设置办公室和休息室。\n",
        encoding="utf-8",
    )

    log_path = root / "server_stderr.log"
    server_proc: subprocess.Popen[bytes] | None = None
    observed_child_pids: set[int] = set()

    with log_path.open("wb") as log_fh:
        server_proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "packages.integration_server",
                "serve",
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
                "--data-dir",
                str(data_dir),
            ],
            cwd=str(REPO_ROOT),
            stdin=subprocess.DEVNULL,
            stdout=log_fh,
            stderr=log_fh,
            env=env,
            creationflags=CREATE_NO_WINDOW_FLAG,
        )

        try:
            # 1. /healthz
            health = wait_for_http_health(base_url, timeout_s=35.0)
            assert health["status"] == "ok" and health["workbench_built"] is True

            with httpx.Client(base_url=base_url, timeout=60.0, trust_env=False) as client:
                # 2. 4 SPA routes + real JS/CSS/pdf.worker static assets
                spa_routes = ("/workbench/", "/workbench/reader", "/workbench/enterprise", "/workbench/backup")
                index_html = ""
                for route in spa_routes:
                    r_spa = client.get(route)
                    assert r_spa.status_code == 200, f"SPA {route} -> {r_spa.status_code}"
                    assert "text/html" in r_spa.headers.get("content-type", "")
                    if route == "/workbench/":
                        index_html = r_spa.text

                # Fetch every JS/CSS asset referenced by index.html + pdf.worker.min-*.mjs from dist/assets
                referenced_assets = re.findall(r'(?:src|href)="(/workbench/assets/[^"]+)"', index_html)
                dist_assets_dir = REPO_ROOT / "packages" / "track_c_web_workbench" / "dist" / "assets"
                pdf_workers = [p.name for p in dist_assets_dir.glob("pdf.worker*.mjs")]
                assert pdf_workers, f"No pdf.worker*.mjs found in {dist_assets_dir}"
                for pw in pdf_workers:
                    pw_url = f"/workbench/assets/{pw}"
                    if pw_url not in referenced_assets:
                        referenced_assets.append(pw_url)

                assert len(referenced_assets) >= 3, f"Expected JS/CSS/pdf.worker assets, found {referenced_assets}"
                asset_checks: dict[str, int] = {}
                for asset_url in referenced_assets:
                    ra = client.get(asset_url)
                    assert ra.status_code == 200 and len(ra.content) > 100, f"Static asset {asset_url} failed"
                    asset_checks[asset_url] = len(ra.content)

                # 3. OpenAPI 24 routes 1:1 matching contracts/ts/openapi.json
                contract_spec = json.loads(
                    (REPO_ROOT / "contracts" / "ts" / "openapi.json").read_text(encoding="utf-8")
                )
                contract_ops = {(m.upper(), p) for p, ms in contract_spec["paths"].items() for m in ms}
                live_spec = client.get("/api/openapi.json").json()
                live_ops = {(m.upper(), p) for p, ms in live_spec["paths"].items() if p.startswith("/api/v1/") for m in ms}
                assert len(contract_ops) == 24 and live_ops == contract_ops

                # 4. Ingest 1 doc via HTTP so live MCP search & mcp-stdio have real data
                ing = client.post(
                    "/api/v1/ingest/batch",
                    json={"folder_or_file_paths": [str(sample_md)], "doc_role": "EXTERNAL_NORM"},
                )
                assert ing.status_code == 200, ing.text
                job = ing.json()
                deadline = time.monotonic() + 120.0
                while job["job_status"] == "RUNNING" and time.monotonic() < deadline:
                    time.sleep(0.2)
                    job = client.get(f"/api/v1/ingest/jobs/{job['job_id']}").json()
                assert job["job_status"] == "COMPLETED"

                # Record any child PIDs spawned during live serving (e.g., managed llama-server.exe)
                observed_child_pids.update(_find_child_pids(server_proc.pid))

                # 5. Streamable HTTP POST /mcp: initialize + prompts/list + prompts/get + tools/list + tool calls
                def _rpc(rid: int, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
                    rr = client.post(
                        "/mcp",
                        json={"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}},
                    )
                    assert rr.status_code == 200, rr.text
                    return dict(rr.json())

                init_r = _rpc(1, "initialize", {"protocolVersion": "2025-06-18", "clientInfo": {"name": "bench-live"}})
                assert init_r["result"]["protocolVersion"] == "2025-06-18"
                assert "get_active_enterprise_context" in init_r["result"]["instructions"]

                prompts_r = _rpc(2, "prompts/list")
                assert {p["name"] for p in prompts_r["result"]["prompts"]} == {"compliance_qa", "audit_long_document"}

                pget_r = _rpc(3, "prompts/get", {"name": "compliance_qa", "arguments": {"question": "甲类厂房办公室"}})
                assert "get_active_enterprise_context" in pget_r["result"]["messages"][0]["content"]["text"]

                tools_r = _rpc(4, "tools/list")
                assert {t["name"] for t in tools_r["result"]["tools"]} == EXPECTED_MCP_TOOLS

                ctx_r = _rpc(5, "tools/call", {"name": "get_active_enterprise_context", "arguments": {}})
                assert ctx_r["result"]["isError"] is False

                search_r = _rpc(6, "tools/call", {"name": "search_compliance_kb", "arguments": {"query": "甲类厂房 办公室"}})
                assert search_r["result"]["isError"] is False
                live_hits = search_r["result"]["structuredContent"]["domestic_hits"]
                assert len(live_hits) >= 1 and live_hits[0]["clause_path"] == "3.4.1"
                assert f"127.0.0.1:{port}/workbench/reader" in live_hits[0]["reader_deeplink_url"]

                ver_r = _rpc(
                    7,
                    "tools/call",
                    {
                        "name": "verify_output_citations",
                        "arguments": {
                            "draft_output_markdown": f"甲类厂房严禁设办公室[[1]]({live_hits[0]['reader_deeplink_url']})。",
                            "allowed_anchor_uris": [live_hits[0]["anchor_uri"]],
                            "allowed_clause_ids": [live_hits[0]["clause_id"]],
                        },
                    },
                )
                assert ver_r["result"]["isError"] is False and ver_r["result"]["structuredContent"]["passed"] is True

                observed_child_pids.update(_find_child_pids(server_proc.pid))

                # 6. mcp-stdio independent subprocess against the same data_dir
                stdio_reqs = [
                    '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18"}}',
                    '{"jsonrpc":"2.0","method":"notifications/initialized"}',
                    '{"jsonrpc":"2.0","id":2,"method":"tools/list"}',
                    '{"jsonrpc":"2.0","id":3,"method":"prompts/list"}',
                    '{"jsonrpc":"2.0","id":4,"method":"tools/call","params":{"name":"search_compliance_kb","arguments":{"query":"甲类厂房 办公室"}}}',
                ]
                stdio_proc = subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "packages.integration_server",
                        "mcp-stdio",
                        "--data-dir",
                        str(data_dir),
                        "--port",
                        str(port),
                    ],
                    input=("\n".join(stdio_reqs) + "\n").encode("utf-8"),
                    capture_output=True,
                    cwd=str(REPO_ROOT),
                    env=env,
                    timeout=90.0,
                    check=False,
                    creationflags=CREATE_NO_WINDOW_FLAG,
                )
                assert stdio_proc.returncode == 0, stdio_proc.stderr.decode("utf-8", errors="replace")[-1200:]
                stdio_replies = [
                    json.loads(ln) for ln in stdio_proc.stdout.decode("utf-8").splitlines() if ln.strip()
                ]
                assert [r["id"] for r in stdio_replies] == [1, 2, 3, 4]
                assert {t["name"] for t in stdio_replies[1]["result"]["tools"]} == EXPECTED_MCP_TOOLS
                assert {p["name"] for p in stdio_replies[2]["result"]["prompts"]} == {"compliance_qa", "audit_long_document"}
                stdio_hits = stdio_replies[3]["result"]["structuredContent"]["domestic_hits"]
                assert len(stdio_hits) >= 1 and stdio_hits[0]["clause_path"] == "3.4.1"
        finally:
            if server_proc is not None and server_proc.poll() is None:
                server_proc.terminate()
                try:
                    server_proc.wait(timeout=10.0)
                except subprocess.TimeoutExpired:
                    server_proc.kill()
                    server_proc.wait(timeout=5.0)

    # Give OS/Win32 Job Object a brief settle window and verify 0 residual subprocesses & 0.0 MB GPU VRAM
    time.sleep(0.6)
    residual_pids = [pid for pid in (*observed_child_pids, server_proc.pid) if _pid_alive(pid)]
    post_vram_mb = query_compliancerag_all_gpu_vram_residual_mb()

    gates = {
        "healthz_ok": health["status"] == "ok" and health["workbench_built"] is True,
        "spa_4_routes_and_static_assets_ok": len(asset_checks) >= 3,
        "openapi_24_routes_exact_match": True,
        "mcp_http_6tools_2prompts_ok": True,
        "mcp_stdio_channel_ok": True,
        "zero_residual_subprocesses": len(residual_pids) == 0,
        "post_exit_gpu_vram_zero_mb": post_vram_mb == 0.0,
    }
    return {
        "module": "D_stage5_live_process_smoke",
        "elapsed_s": round(time.perf_counter() - t0, 2),
        "port": port,
        "static_assets_verified": asset_checks,
        "openapi_routes_count": 24,
        "residual_pids": residual_pids,
        "post_exit_gpu_vram_mb": post_vram_mb,
        "gates": gates,
        "passed": all(gates.values()),
    }
