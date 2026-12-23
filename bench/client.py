# SPDX-License-Identifier: MIT
"""Black-box HTTP + MCP client wrapper and external read-only isolation / VRAM observers."""

from __future__ import annotations

import json
import os
import pathlib
import socket
import sqlite3
import subprocess
import time
from collections.abc import Sequence
from typing import Any

import httpx

CREATE_NO_WINDOW_FLAG = 0x08000000 if os.name == "nt" else 0
REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]


def pick_free_port() -> int:
    """Allocate a free loopback TCP port outside reserved Hindsight ports (:8888, :8082)."""
    for _ in range(32):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
            port = int(sock.getsockname()[1])
        if port not in (8888, 8082):
            return port
    raise RuntimeError("Could not allocate a free loopback port")


class BlackboxClient:
    """Strictly black-box client talking only to `/api/v1/*`, `/mcp`, `/healthz`, and `/workbench/*`."""

    def __init__(self, http_client: Any, *, api_prefix: str = "/api/v1") -> None:
        self.http = http_client
        self.api_prefix = api_prefix.rstrip("/")
        self._rpc_id = 0

    def api(self, method: str, path: str, *, expect: int = 200, **kwargs: Any) -> Any:
        url = f"{self.api_prefix}{path}"
        resp = self.http.request(method, url, **kwargs)
        assert resp.status_code == expect, (
            f"{method} {url} expected {expect}, got {resp.status_code}: {resp.text[:600]}"
        )
        ctype = resp.headers.get("content-type", "")
        return resp.json() if "json" in ctype else resp

    def raw(self, method: str, path: str, **kwargs: Any) -> Any:
        return self.http.request(method, path, **kwargs)

    def rpc(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self._rpc_id += 1
        resp = self.http.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": self._rpc_id, "method": method, "params": params or {}},
        )
        assert resp.status_code == 200, f"POST /mcp failed ({resp.status_code}): {resp.text[:600]}"
        return dict(resp.json())

    def tool(self, name: str, arguments: dict[str, Any] | None = None, *, expect_error: bool = False) -> Any:
        res = self.rpc("tools/call", {"name": name, "arguments": arguments or {}})
        assert "result" in res, f"MCP tool {name} returned non-result payload: {res}"
        is_err = bool(res["result"].get("isError", False))
        assert is_err is expect_error, (
            f"MCP tool {name} isError={is_err} (expected {expect_error}): "
            f"{res['result'].get('content', [{}])[0].get('text', '')[:800]}"
        )
        if expect_error:
            return str(res["result"]["content"][0]["text"])
        payload = res["result"].get("structuredContent")
        return payload if payload is not None else json.loads(res["result"]["content"][0]["text"])

    def ingest_and_wait(
        self,
        paths: Sequence[pathlib.Path | str],
        *,
        timeout_s: float = 300.0,
        **extra: Any,
    ) -> dict[str, Any]:
        payload = {"folder_or_file_paths": [str(p) for p in paths], **extra}
        job = self.api("POST", "/ingest/batch", json=payload)
        deadline = time.monotonic() + timeout_s
        while job.get("job_status") == "RUNNING" and time.monotonic() < deadline:
            time.sleep(0.25)
            job = self.api("GET", f"/ingest/jobs/{job['job_id']}")
        assert job.get("job_status") != "RUNNING", f"Ingest job {job.get('job_id')} timed out after {timeout_s}s"
        return dict(job)

    def search(self, query: str, **extra: Any) -> dict[str, Any]:
        return dict(self.tool("search_compliance_kb", {"query": query, **extra}))


_STATIC_KB_COUNT_QUERIES: tuple[tuple[str, str], ...] = (
    ("artifacts", "SELECT COUNT(*) FROM artifacts"),
    ("bookmark_notes", "SELECT COUNT(*) FROM bookmark_notes"),
    ("citations", "SELECT COUNT(*) FROM citations"),
    ("clauses", "SELECT COUNT(*) FROM clauses"),
    ("document_families", "SELECT COUNT(*) FROM document_families"),
    ("documents", "SELECT COUNT(*) FROM documents"),
    ("enterprises", "SELECT COUNT(*) FROM enterprises"),
    ("handoff_manifests", "SELECT COUNT(*) FROM handoff_manifests"),
    ("index_outbox", "SELECT COUNT(*) FROM index_outbox"),
    ("ingest_jobs", "SELECT COUNT(*) FROM ingest_jobs"),
    ("jtms_rev_adj", "SELECT COUNT(*) FROM jtms_rev_adj"),
    ("metrics", "SELECT COUNT(*) FROM metrics"),
    ("override_ops", "SELECT COUNT(*) FROM override_ops"),
    ("page_manifests", "SELECT COUNT(*) FROM page_manifests"),
    ("patch_review_queue", "SELECT COUNT(*) FROM patch_review_queue"),
    ("quality_alerts", "SELECT COUNT(*) FROM quality_alerts"),
    ("search_probes", "SELECT COUNT(*) FROM search_probes"),
    ("sync_watermark", "SELECT COUNT(*) FROM sync_watermark"),
    ("table_assets", "SELECT COUNT(*) FROM table_assets"),
    ("table_cells", "SELECT COUNT(*) FROM table_cells"),
    ("tombstone_docs", "SELECT COUNT(*) FROM tombstone_docs"),
)


def kb_db_readonly_fingerprint(db_path: pathlib.Path) -> dict[str, int]:
    """External read-only SQLite table row-count snapshot for zero-pollution audit assertions."""
    conn = sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        existing = {
            str(r[0])
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
        }
        fp: dict[str, int] = {"__schema_table_count__": len(existing)}
        for tbl_name, static_sql in _STATIC_KB_COUNT_QUERIES:
            if tbl_name in existing:
                fp[tbl_name] = int(conn.execute(static_sql).fetchone()[0])
        return fp
    finally:
        conn.close()


def query_gpu_compute_apps() -> list[dict[str, Any]]:
    """Query active CUDA/WDDM compute apps via `nvidia-smi` (returns [] if no NVIDIA GPU or none active)."""
    try:
        proc = subprocess.run(
            [
                "nvidia-smi",
                "--query-compute-apps=pid,process_name,used_gpu_memory",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5.0,
            check=False,
            creationflags=CREATE_NO_WINDOW_FLAG,
        )
    except (FileNotFoundError, OSError, subprocess.SubprocessError):
        return []
    if proc.returncode != 0 or not proc.stdout.strip():
        return []
    apps: list[dict[str, Any]] = []
    for line in proc.stdout.strip().splitlines():
        parts = [c.strip() for c in line.split(",")]
        if len(parts) >= 3 and parts[0].isdigit():
            try:
                mb = max(0.0, float(parts[2]))
            except ValueError:
                mb = 0.0
            apps.append({"pid": int(parts[0]), "process_name": parts[1], "used_gpu_memory_mb": round(mb, 2)})
    return apps


def query_wddm_dedicated_gpu_mb(pids: list[int]) -> float:
    """Read Windows WDDM PDH `\\GPU Process Memory(pid_<PID>*)\\Dedicated Usage` in MB for target PIDs."""
    if os.name != "nt" or not pids:
        return 0.0
    pid_patterns = "|".join(f"pid_{int(p)}_" for p in pids if int(p) > 0)
    if not pid_patterns:
        return 0.0
    ps_script = (
        "$ErrorActionPreference='SilentlyContinue'; "
        "$samples = (Get-Counter '\\GPU Process Memory(*)\\Dedicated Usage').CounterSamples | "
        f"Where-Object {{ $_.InstanceName -match '{pid_patterns}' }}; "
        "if ($samples) { ($samples | Measure-Object -Property CookedValue -Sum).Sum / 1MB } else { 0 }"
    )
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_script],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=6.0,
            check=False,
            creationflags=CREATE_NO_WINDOW_FLAG,
        )
        raw = (proc.stdout or "").strip().splitlines()
        val = float(raw[-1].strip()) if raw else 0.0
        return round(max(0.0, val), 2)
    except (OSError, subprocess.SubprocessError, ValueError):
        return 0.0


def query_rag_ocr_vram_residual_mb() -> float:
    """Measure live GPU VRAM (MB) still held by any `RAG-OCR` python worker process (`nvidia-smi` + WDDM PDH)."""
    apps = query_gpu_compute_apps()
    if not apps:
        return 0.0
    ocr_pids: list[int] = []
    total_mb = 0.0
    for app in apps:
        pname = str(app["process_name"]).lower()
        if "python" not in pname and "rag_ocr" not in pname:
            continue
        pid = int(app["pid"])
        cmdline = _read_process_cmdline(pid).lower()
        if "rag_ocr" in cmdline or "batch_worker" in cmdline:
            ocr_pids.append(pid)
            total_mb += float(app["used_gpu_memory_mb"])
    if not ocr_pids:
        return 0.0
    wddm_mb = query_wddm_dedicated_gpu_mb(ocr_pids)
    return round(max(total_mb, wddm_mb, 0.01), 2)


def query_compliancerag_all_gpu_vram_residual_mb() -> float:
    """Measure total live GPU VRAM (MB) held by ANY ComplianceRAG managed GPU worker (`RAG-OCR`, `llama-gpu`, `gpu_rerank_worker`)."""
    apps = query_gpu_compute_apps()
    if not apps:
        return 0.0
    matched_pids: list[int] = []
    total_mb = 0.0
    for app in apps:
        pname = str(app["process_name"]).lower()
        pid = int(app["pid"])
        if "llama-gpu" in pname or "llama-server" in pname:
            matched_pids.append(pid)
            total_mb += float(app["used_gpu_memory_mb"])
            continue
        if "python" in pname or "rag_ocr" in pname:
            cmdline = _read_process_cmdline(pid).lower()
            if any(k in cmdline for k in ("rag_ocr", "batch_worker", "gpu_rerank_worker")):
                matched_pids.append(pid)
                total_mb += float(app["used_gpu_memory_mb"])
    if not matched_pids:
        return 0.0
    wddm_mb = query_wddm_dedicated_gpu_mb(matched_pids)
    return round(max(total_mb, wddm_mb, 0.01), 2)


def _read_process_cmdline(pid: int) -> str:
    if os.name != "nt":
        proc_cmd = pathlib.Path(f"/proc/{pid}/cmdline")
        if proc_cmd.is_file():
            return proc_cmd.read_bytes().replace(b"\x00", b" ").decode("utf-8", errors="replace")
        return ""
    try:
        proc = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                f"(Get-CimInstance Win32_Process -Filter 'ProcessId={pid}').CommandLine",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=4.0,
            check=False,
            creationflags=CREATE_NO_WINDOW_FLAG,
        )
        return (proc.stdout or "").strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def wait_for_http_health(base_url: str, *, timeout_s: float = 30.0) -> dict[str, Any]:
    """Poll `GET /healthz` on a live subprocess server until 200 OK."""
    deadline = time.monotonic() + timeout_s
    last_err = ""
    with httpx.Client(base_url=base_url, timeout=2.0, trust_env=False) as client:
        while time.monotonic() < deadline:
            try:
                r = client.get("/healthz")
                if r.status_code == 200:
                    return dict(r.json())
                last_err = f"status={r.status_code} body={r.text[:200]}"
            except httpx.HTTPError as exc:
                last_err = str(exc)
            time.sleep(0.2)
    raise TimeoutError(f"Server at {base_url}/healthz did not become healthy within {timeout_s}s: {last_err}")
