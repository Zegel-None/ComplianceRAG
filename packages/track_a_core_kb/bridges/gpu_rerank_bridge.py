# SPDX-License-Identifier: MIT
"""Win32 Job Object + Idle-TTL managed local CUDA `Qwen3-Reranker-0.6B` bridge (`0.0 MB` post-exit VRAM)."""

from __future__ import annotations

import atexit
import contextlib
import os
import pathlib
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Sequence
from typing import Any, Literal

import httpx
from rag_retrieval.llama_runtime import (
    DEFAULT_RERANK_MAX_DOC_CHARS,
    RerankResult,
    TieredQwen3Reranker,
)
from rag_retrieval.ranking.contracts import ScoreKind

from ..runtime_flags import (
    CREATE_NO_WINDOW_FLAG,
    bind_process_to_kill_on_close_job,
    close_job_handle,
    force_cpu_only,
    probe_nvidia_cuda_available,
)

_DEFAULT_GPU_PYTHON_EXE = pathlib.Path(r"C:\RAG-Bench\.train-venv\Scripts\python.exe")
_DEFAULT_QWEN3_RERANKER_DIR = pathlib.Path(r"C:\Users\Zegel\.hindsight\models\Qwen3-Reranker-0.6B")
_WORKER_SCRIPT_PATH = pathlib.Path(__file__).resolve().parent / "gpu_rerank_worker.py"
_FORBIDDEN_HINDSIGHT_PORTS = frozenset({8888, 8082})


def _pick_free_loopback_port() -> int:
    for _ in range(16):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
            port = int(sock.getsockname()[1])
        if port not in _FORBIDDEN_HINDSIGHT_PORTS:
            return port
    raise RuntimeError("Failed to allocate a free loopback port outside reserved ports")


def resolve_local_gpu_reranker_assets() -> tuple[pathlib.Path, pathlib.Path] | None:
    """Return `(gpu_python_exe, reranker_model_dir)` if local CUDA reranking is enabled and present on disk."""
    if force_cpu_only():
        return None
    has_gpu, _ = probe_nvidia_cuda_available()
    if not has_gpu:
        return None
    py_exe = pathlib.Path(os.environ.get("COMPLIANCE_RAG_GPU_PYTHON", str(_DEFAULT_GPU_PYTHON_EXE))).resolve()
    model_dir = pathlib.Path(os.environ.get("COMPLIANCE_RAG_RERANK_MODEL_DIR", str(_DEFAULT_QWEN3_RERANKER_DIR))).resolve()
    if not py_exe.is_file() or not (model_dir / "model.safetensors").is_file() or not _WORKER_SCRIPT_PATH.is_file():
        return None
    return py_exe, model_dir


def is_local_gpu_reranker_available() -> bool:
    """Return True when local CUDA `Qwen3-Reranker-0.6B` can run on this host."""
    return resolve_local_gpu_reranker_assets() is not None


class ManagedLocalGpuRerankServer:
    """Win32 Job Object (`KILL_ON_JOB_CLOSE` + `CREATE_NO_WINDOW`) + 60s Idle-TTL CUDA `Qwen3-Reranker-0.6B` worker."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._proc: subprocess.Popen[bytes] | None = None
        self._job_handle: int | None = None
        self._base_url: str | None = None
        self._last_used_mono: float = 0.0
        self._watchdog_started = False
        self._closed_permanently = False
        self._last_health: dict[str, Any] = {}

    @staticmethod
    def _idle_ttl_sec() -> float:
        raw = os.environ.get("COMPLIANCE_RAG_RERANK_IDLE_TTL_SEC", "60").strip()
        try:
            return max(5.0, float(raw))
        except ValueError:
            return 60.0

    @property
    def last_health(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._last_health)

    @property
    def active_pid(self) -> int | None:
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                wpid = self._last_health.get("worker_pid")
                return int(wpid) if isinstance(wpid, int) and wpid > 0 else int(self._proc.pid)
            return None

    def ensure_started(self) -> str:
        with self._lock:
            self._last_used_mono = time.monotonic()
            if self._proc is not None and self._proc.poll() is None and self._base_url:
                return self._base_url

            self._stop_locked()
            assets = resolve_local_gpu_reranker_assets()
            if assets is None:
                raise RuntimeError("Local CUDA Qwen3-Reranker-0.6B assets or GPU runtime are unavailable")
            py_exe, model_dir = assets
            port = _pick_free_loopback_port()
            base_url = f"http://127.0.0.1:{port}"

            env = os.environ.copy()
            env["HF_HUB_OFFLINE"] = "1"
            env["TRANSFORMERS_OFFLINE"] = "1"
            env["PYTHONUTF8"] = "1"

            proc = subprocess.Popen(
                [
                    str(py_exe),
                    str(_WORKER_SCRIPT_PATH),
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(port),
                    "--model-dir",
                    str(model_dir),
                ],
                cwd=str(_WORKER_SCRIPT_PATH.parent),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=env,
                creationflags=CREATE_NO_WINDOW_FLAG,
            )
            job_handle: int | None = None
            raw_handle = getattr(proc, "_handle", None)
            if sys.platform == "win32" and isinstance(raw_handle, int):
                try:
                    job_handle = bind_process_to_kill_on_close_job(raw_handle)
                except Exception:
                    proc.kill()
                    proc.wait(timeout=3.0)
                    raise

            ready = False
            health_data: dict[str, Any] = {}
            deadline = time.monotonic() + 45.0
            with httpx.Client(timeout=1.0, trust_env=False) as client:
                while time.monotonic() < deadline:
                    if proc.poll() is not None:
                        break
                    try:
                        resp = client.get(f"{base_url}/health")
                        if resp.status_code == 200:
                            health_data = dict(resp.json())
                            ready = True
                            break
                    except (httpx.HTTPError, ValueError):
                        pass
                    time.sleep(0.1)

            if not ready:
                try:
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait(timeout=3.0)
                finally:
                    close_job_handle(job_handle)
                raise RuntimeError(f"Local CUDA Qwen3-Reranker-0.6B worker failed to become healthy on {base_url}")

            self._proc = proc
            self._job_handle = job_handle
            self._base_url = base_url
            self._last_health = health_data
            self._last_used_mono = time.monotonic()
            self._ensure_watchdog_locked()
            return base_url

    def touch(self) -> None:
        with self._lock:
            self._last_used_mono = time.monotonic()

    def _ensure_watchdog_locked(self) -> None:
        if self._watchdog_started:
            return
        self._watchdog_started = True
        t = threading.Thread(target=self._watchdog_loop, name="compliancerag-gpu-rerank-ttl", daemon=True)
        t.start()

    def _watchdog_loop(self) -> None:
        while not self._closed_permanently:
            time.sleep(2.0)
            with self._lock:
                if self._proc is None:
                    continue
                if (time.monotonic() - self._last_used_mono) >= self._idle_ttl_sec():
                    self._stop_locked()

    def _stop_locked(self) -> None:
        proc = self._proc
        self._proc = None
        job_handle = self._job_handle
        self._job_handle = None
        self._base_url = None
        if proc is not None:
            with contextlib.suppress(OSError, subprocess.SubprocessError):
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=4.0)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=3.0)
        close_job_handle(job_handle)

    def shutdown(self) -> None:
        with self._lock:
            self._stop_locked()


_MANAGED_RERANK_SERVER = ManagedLocalGpuRerankServer()


def shutdown_managed_rerank_server() -> None:
    """Explicitly terminate the managed CUDA `Qwen3-Reranker-0.6B` child process (`0.0 MB` VRAM)."""
    _MANAGED_RERANK_SERVER.shutdown()


atexit.register(shutdown_managed_rerank_server)


class ManagedGpuTieredReranker(TieredQwen3Reranker):
    """`TieredQwen3Reranker` adapter lazily waking & touching `ManagedLocalGpuRerankServer` on CUDA."""

    def __init__(self, max_doc_chars: int = DEFAULT_RERANK_MAX_DOC_CHARS) -> None:
        self._shared_http = httpx.Client(
            timeout=60.0,
            trust_env=False,
            limits=httpx.Limits(max_connections=8, max_keepalive_connections=8, keepalive_expiry=120.0),
        )
        super().__init__(
            base_url="http://127.0.0.1:9",
            fast_model="qwen3-reranker-0.6b",
            strong_model="qwen3-reranker-0.6b",
            timeout_sec=60.0,
            max_doc_chars=max_doc_chars,
            http_client=self._shared_http,
            score_kind_http="logit",
        )

    def score(
        self,
        query: str,
        texts: Sequence[str],
        *,
        tier: Literal["fast", "strong"] = "fast",
    ) -> tuple[list[float], ScoreKind, str]:
        texts_list = [str(t) for t in texts]
        if not texts_list:
            return [], self.score_kind_http, self.fast_model
        self.base_url = _MANAGED_RERANK_SERVER.ensure_started()
        _MANAGED_RERANK_SERVER.touch()
        res = super().score(query, texts_list, tier=tier)
        _MANAGED_RERANK_SERVER.touch()
        return res

    def rerank(
        self,
        query: str,
        candidates: Sequence[dict[str, Any]],
        *,
        rerank_tier: str = "auto",
        conflict_sensitive: bool = False,
        cross_layer: bool = False,
        multi_version: bool = False,
    ) -> RerankResult:
        if not candidates or rerank_tier == "none":
            return super().rerank(
                query,
                candidates,
                rerank_tier=rerank_tier,
                conflict_sensitive=conflict_sensitive,
                cross_layer=cross_layer,
                multi_version=multi_version,
            )
        self.base_url = _MANAGED_RERANK_SERVER.ensure_started()
        _MANAGED_RERANK_SERVER.touch()
        res = super().rerank(
            query,
            candidates,
            rerank_tier=rerank_tier,
            conflict_sensitive=conflict_sensitive,
            cross_layer=cross_layer,
            multi_version=multi_version,
        )
        _MANAGED_RERANK_SERVER.touch()
        return res


_SHARED_MANAGED_RERANKER: ManagedGpuTieredReranker | None = None
_SHARED_RERANKER_LOCK = threading.Lock()


def get_managed_gpu_reranker() -> ManagedGpuTieredReranker:
    global _SHARED_MANAGED_RERANKER
    if _SHARED_MANAGED_RERANKER is None:
        with _SHARED_RERANKER_LOCK:
            if _SHARED_MANAGED_RERANKER is None:
                _SHARED_MANAGED_RERANKER = ManagedGpuTieredReranker()
    return _SHARED_MANAGED_RERANKER
