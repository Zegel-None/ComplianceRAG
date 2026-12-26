# SPDX-License-Identifier: MIT
"""Cross-process persistent hot GPU/CPU worker bridge to `RAG-OCR` (`rag_ocr.batch_worker`).

Zero AGPL PDF runtime dependency inside Track A: communicates exclusively over Win32 Job Object
(`KILL_ON_JOB_CLOSE`) + `CREATE_NO_WINDOW` stdio JSONL protocol and consumes `result.json` +
`alerts/*_raw.png` + `figures/*.png` via `omega_ir.blackbox_result_to_handoff`.
"""

from __future__ import annotations

import atexit
import contextlib
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import threading
import time
import weakref
from typing import Any

from omega_ir import IngestHandoffEnvelope, blackbox_result_to_handoff

from ..runtime_flags import (
    CREATE_NO_WINDOW_FLAG,
    HardwareProfileName,
    bind_process_to_kill_on_close_job,
    close_job_handle,
    get_hardware_profile,
    require_real_engines,
)

_REPO_ROOT = pathlib.Path(__file__).resolve().parents[3]
_DEFAULT_FIXED_OCR_REPO = pathlib.Path(r"D:\Agent-Studio\Web-MCP-Gemini-GoogleAIbuild\Gemini\RAG-OCR")
IMAGE_OCR_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp"})


def get_ocr_backend() -> str:
    """Return active OCR backend: `'paddleocr_vl_1_8'` (default) or `'legacy_rag_ocr'`."""
    raw = os.environ.get("COMPLIANCE_RAG_OCR_BACKEND", "paddleocr_vl_1_8").strip().lower()
    if raw in ("legacy", "legacy_rag_ocr", "rag_ocr", "ppocr_v6"):
        return "legacy_rag_ocr"
    return "paddleocr_vl_1_8"


def resolve_paddleocr_vl_python() -> tuple[pathlib.Path, pathlib.Path, pathlib.Path]:
    """Resolve `(vl_python_exe, worker_script, paddlex_cache_dir)` for native `PaddleOCR-VL-1.8`."""
    env_py = os.environ.get("COMPLIANCE_RAG_VL_OCR_PYTHON", "").strip()
    if env_py:
        py_exe = pathlib.Path(env_py).resolve()
    elif os.name == "nt":
        py_exe = (_REPO_ROOT / ".runtime" / "paddleocr_vl_env" / "Scripts" / "python.exe").resolve()
    else:
        py_exe = (_REPO_ROOT / ".runtime" / "paddleocr_vl_env" / "bin" / "python").resolve()

    if not py_exe.is_file():
        raise FileNotFoundError(
            f"PaddleOCR-VL-1.8 runtime Python not found: {py_exe}. "
            "Provision `.runtime/paddleocr_vl_env` or set COMPLIANCE_RAG_VL_OCR_PYTHON."
        )

    worker_script = (pathlib.Path(__file__).resolve().parent / "paddleocr_vl_worker.py").resolve()
    if not worker_script.is_file():
        raise FileNotFoundError(f"PaddleOCR-VL-1.8 worker script not found: {worker_script}")

    env_cache = os.environ.get("COMPLIANCE_RAG_PADDLEX_CACHE", "").strip()
    cache_dir = pathlib.Path(env_cache).resolve() if env_cache else (_REPO_ROOT / ".runtime" / "paddlex_cache").resolve()
    return py_exe, worker_script, cache_dir

_FILE_LEVEL_ERROR_HINTS = (
    "pdfium",
    "filedata",
    "format error",
    "unsupported format",
    "corrupt",
    "password",
    "encrypt",
    "zero-page",
    "0 pages",
    "empty pdf",
    "empty file",
    "cannot open",
    "failed to load",
    "invalid pdf",
    "damaged",
    "syntax error",
)

_CUDA_FATAL_ERROR_HINTS = (
    "cuda error",
    "cudaerror",
    "unspecified launch failure",
    "illegal memory access",
    "device-side assert",
    "cudnn",
    "cublas",
    "out of memory",
    "resource exhausted",
)


def resolve_rag_ocr_paths() -> tuple[pathlib.Path, pathlib.Path]:
    """Resolve `(ocr_repo_dir, ocr_python_exe)` following strict priority order:
    1. `COMPLIANCE_RAG_OCR_REPO` / `COMPLIANCE_RAG_OCR_PYTHON` environment variables
    2. Sibling `_REPO_ROOT.parent / "RAG-OCR"`
    3. Machine fixed path `D:\\Agent-Studio\\Web-MCP-Gemini-GoogleAIbuild\\Gemini\\RAG-OCR`
    """
    env_repo = os.environ.get("COMPLIANCE_RAG_OCR_REPO", "").strip()
    candidates: list[pathlib.Path] = []
    if env_repo:
        candidates.append(pathlib.Path(env_repo))
    candidates.append(_REPO_ROOT.parent / "RAG-OCR")
    candidates.append(_DEFAULT_FIXED_OCR_REPO)

    ocr_repo: pathlib.Path | None = None
    for cand in candidates:
        resolved = cand.resolve()
        if (resolved / "src" / "rag_ocr" / "batch_worker.py").is_file():
            ocr_repo = resolved
            break
    if ocr_repo is None:
        raise FileNotFoundError(
            "RAG-OCR repository not found via COMPLIANCE_RAG_OCR_REPO, sibling directory, or "
            f"{_DEFAULT_FIXED_OCR_REPO}"
        )

    env_py = os.environ.get("COMPLIANCE_RAG_OCR_PYTHON", "").strip()
    if env_py:
        py_exe = pathlib.Path(env_py).resolve()
    elif os.name == "nt":
        py_exe = (ocr_repo / ".venv" / "Scripts" / "python.exe").resolve()
    else:
        py_exe = (ocr_repo / ".venv" / "bin" / "python").resolve()

    if not py_exe.is_file():
        raise FileNotFoundError(f"RAG-OCR virtualenv Python executable not found: {py_exe}")

    models_dir = ocr_repo / "models" / "ppocr_v6"
    if not models_dir.is_dir():
        raise FileNotFoundError(f"RAG-OCR offline PP-OCRv6 model directory not found: {models_dir}")

    return ocr_repo, py_exe


def query_pid_gpu_memory_mb(pid: int) -> float:
    """Query live GPU memory (MB) held by `pid` via silent `nvidia-smi` (returns 0.0 when exited)."""
    if pid <= 0:
        return 0.0
    try:
        proc = subprocess.run(
            [
                "nvidia-smi",
                "--query-compute-apps=pid,used_gpu_memory",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=4.0,
            check=False,
            creationflags=CREATE_NO_WINDOW_FLAG,
        )
    except (FileNotFoundError, OSError, subprocess.SubprocessError):
        return 0.0
    if proc.returncode != 0 or not proc.stdout.strip():
        return 0.0
    total = 0.0
    for line in proc.stdout.strip().splitlines():
        parts = [c.strip() for c in line.split(",")]
        if len(parts) >= 2 and parts[0].isdigit() and int(parts[0]) == pid:
            try:
                total += max(0.0, float(parts[1]))
            except ValueError:
                pass
    return round(total, 2)


def _cleanup_bridge_resources(
    proc: subprocess.Popen[bytes] | None,
    job_handle: int | None,
    stderr_file: Any | None,
) -> None:
    if proc is not None:
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            if proc.poll() is None:
                if proc.stdin:
                    with contextlib.suppress(OSError):
                        proc.stdin.write((json.dumps({"cmd": "shutdown"}) + "\n").encode("utf-8"))
                        proc.stdin.flush()
                try:
                    proc.wait(timeout=4.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=3.0)
    close_job_handle(job_handle)
    if stderr_file is not None:
        try:
            stderr_name = getattr(stderr_file, "name", None)
            stderr_file.close()
            if stderr_name and os.path.exists(stderr_name):
                os.unlink(stderr_name)
        except OSError:
            pass


class OcrWorkerBridge:
    """Thread-safe persistent hot `rag_ocr.batch_worker` supervisor with verified 0.0 MB post-exit VRAM."""

    def __init__(self, hardware_profile: HardwareProfileName | None = None) -> None:
        self.hardware_profile: HardwareProfileName = hardware_profile or get_hardware_profile()
        self._lock = threading.RLock()
        self._proc: subprocess.Popen[bytes] | None = None
        self._job_handle: int | None = None
        self._stderr_file: Any | None = None
        self._finalizer: weakref.finalize[Any, Any] | None = None
        self.worker_pid: int = 0
        self.peak_gpu_memory_mb: float = 0.0
        self.last_post_exit_gpu_memory_mb: float = 0.0

    def start(self) -> None:
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                return
            self._close_locked()

            backend = get_ocr_backend()
            env = os.environ.copy()
            env["HF_HUB_OFFLINE"] = "1"
            env["TRANSFORMERS_OFFLINE"] = "1"
            env["NO_PROXY"] = "*"

            if backend == "paddleocr_vl_1_8":
                vl_python, worker_script, cache_dir = resolve_paddleocr_vl_python()
                env["PADDLE_PDX_CACHE_HOME"] = str(cache_dir)
                env["PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK"] = "True"
                env["PYTHONUTF8"] = "1"
                cmd = [str(vl_python), str(worker_script)]
                cwd_str = str(_REPO_ROOT)
                worker_label = "PaddleOCR-VL-1.8"
            else:
                ocr_repo, ocr_python = resolve_rag_ocr_paths()
                src_dir = str(ocr_repo / "src")
                env["PYTHONPATH"] = src_dir + os.pathsep + env.get("PYTHONPATH", "")
                cmd = [
                    str(ocr_python),
                    "-m",
                    "rag_ocr.batch_worker",
                    "--worker",
                    "--profile",
                    self.hardware_profile,
                ]
                cwd_str = str(ocr_repo)
                worker_label = "RAG-OCR"

            fd, stderr_path = tempfile.mkstemp(prefix="compliancerag_ocr_worker_", suffix=".log")
            stderr_tmp = os.fdopen(fd, "w+", encoding="utf-8")
            proc = subprocess.Popen(
                cmd,
                cwd=cwd_str,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=stderr_tmp,
                creationflags=CREATE_NO_WINDOW_FLAG,
                env=env,
            )
            job_handle: int | None = None
            raw_handle = getattr(proc, "_handle", None)
            if sys.platform == "win32" and isinstance(raw_handle, int):
                try:
                    job_handle = bind_process_to_kill_on_close_job(raw_handle)
                except Exception:
                    _cleanup_bridge_resources(proc, None, stderr_tmp)
                    with contextlib.suppress(OSError):
                        os.unlink(stderr_path)
                    raise

            assert proc.stdout is not None
            ready_line = proc.stdout.readline().decode("utf-8", errors="replace").strip()
            if not ready_line:
                stderr_tail = self._read_stderr_tail(stderr_tmp)
                _cleanup_bridge_resources(proc, job_handle, stderr_tmp)
                raise RuntimeError(f"{worker_label} hot worker exited before ready handshake: {stderr_tail}")

            try:
                ready = json.loads(ready_line)
            except json.JSONDecodeError as exc:
                stderr_tail = self._read_stderr_tail(stderr_tmp)
                _cleanup_bridge_resources(proc, job_handle, stderr_tmp)
                raise RuntimeError(
                    f"{worker_label} hot worker invalid handshake {ready_line!r}: {stderr_tail}"
                ) from exc

            if ready.get("event") != "ready":
                _cleanup_bridge_resources(proc, job_handle, stderr_tmp)
                raise RuntimeError(f"{worker_label} hot worker unexpected handshake: {ready!r}")

            self._proc = proc
            self._job_handle = job_handle
            self._stderr_file = stderr_tmp
            self.worker_pid = int(ready.get("pid") or proc.pid)
            self._finalizer = weakref.finalize(
                self, _cleanup_bridge_resources, proc, job_handle, stderr_tmp
            )

    @staticmethod
    def _read_stderr_tail(stderr_file: Any | None, max_chars: int = 1200) -> str:
        if stderr_file is None:
            return ""
        try:
            stderr_file.flush()
            stderr_file.seek(0)
            content = stderr_file.read()
            return str(content)[-max_chars:].strip()
        except OSError:
            return ""

    def process_pdf(
        self,
        pdf_path: pathlib.Path | str,
        *,
        doc_id: str,
        output_dir: pathlib.Path | str,
        corpus_layer: str = "L2",
        force_full_page_ocr: bool | None = None,
    ) -> tuple[IngestHandoffEnvelope, dict[str, Any], float]:
        """Parse one PDF on the persistent hot worker and convert its output to `IngestHandoffEnvelope`."""
        from ..extractors import DocumentParseFailure

        src_pdf = pathlib.Path(pdf_path).resolve()
        out_dir = pathlib.Path(output_dir).resolve()
        out_dir.mkdir(parents=True, exist_ok=True)

        # Fast magic-header pre-check before IPC roundtrip so garbage PDF files fail cleanly without killing worker
        is_image_input = src_pdf.suffix.lower() in IMAGE_OCR_EXTENSIONS
        if not is_image_input:
            with src_pdf.open("rb") as fh:
                head_chunk = fh.read(1024)
            if b"%PDF-" not in head_chunk:
                raise DocumentParseFailure(f"Corrupted PDF (missing %PDF- header): {src_pdf}")

        want_emit_recon = os.environ.get("COMPLIANCE_RAG_EMIT_RECON_PDF", "1").strip().lower() not in (
            "0",
            "false",
            "no",
            "off",
        )
        want_force_full = (
            force_full_page_ocr
            if force_full_page_ocr is not None
            else os.environ.get("COMPLIANCE_RAG_FORCE_FULL_OCR", "0").strip().lower() in ("1", "true", "yes", "on")
        )

        # Tier-0 CPU fast-lane: pure ungarbled vector prose PDFs bypass spawning the 6 GB GPU worker entirely (<15 ms)
        if not want_force_full and not is_image_input and get_ocr_backend() == "paddleocr_vl_1_8":
            from .ocr_postprocess import try_fast_native_text_pdf_result

            fast_res = try_fast_native_text_pdf_result(src_pdf, out_dir=out_dir, doc_id=doc_id)
            if fast_res is not None:
                if want_emit_recon:
                    _ensure_complete_reconstructed_pdf(
                        src_pdf, out_dir / "reconstructed_ocr.pdf", fast_res, asset_dir=out_dir
                    )
                fast_env = blackbox_result_to_handoff(
                    fast_res,
                    asset_root=out_dir,
                    corpus_layer=corpus_layer,
                    source_tier="LOCAL_CONTROLLED",
                )
                return fast_env, fast_res, 0.0

        def _build_req(emit_recon: bool) -> dict[str, Any]:
            return {
                "cmd": "process",
                "request": {
                    "pdf_path": str(src_pdf),
                    "output_dir": str(out_dir),
                    "doc_id": doc_id,
                    "hardware_profile": self.hardware_profile,
                    "options": {
                        "enable_seal_removal": True,
                        "enable_cross_page_table_stitch": True,
                        "enable_cell_figure_extract": True,
                        "enable_mandatory_bold_detect": True,
                        "export_canonical_ir": False,
                        "force_full_page_ocr": bool(want_force_full),
                        "emit_reconstructed_pdf": emit_recon,
                        "test_visual_mode": False,
                    },
                },
            }

        with self._lock:
            resp: dict[str, Any] = {}
            for attempt in range(2):
                self.start()
                assert self._proc is not None and self._proc.stdin is not None and self._proc.stdout is not None
                try:
                    self._proc.stdin.write(
                        (json.dumps(_build_req(want_emit_recon), ensure_ascii=False) + "\n").encode("utf-8")
                    )
                    self._proc.stdin.flush()
                    resp_line = self._proc.stdout.readline().decode("utf-8", errors="replace").strip()
                except OSError as exc:
                    stderr_tail = self._read_stderr_tail(self._stderr_file)
                    self._close_locked()
                    if attempt == 0:
                        continue
                    raise RuntimeError(f"RAG-OCR hot worker broken pipe on {src_pdf}: {exc} ({stderr_tail})") from exc

                if not resp_line:
                    stderr_tail = self._read_stderr_tail(self._stderr_file)
                    self._close_locked()
                    if attempt == 0:
                        continue
                    raise RuntimeError(f"RAG-OCR hot worker terminated unexpectedly on {src_pdf}: {stderr_tail}")

                resp = json.loads(resp_line)
                if (
                    not resp.get("ok")
                    and want_emit_recon
                    and "cannot save with zero pages" in str(resp.get("error") or "")
                    and self._proc is not None
                    and self._proc.poll() is None
                ):
                    self._proc.stdin.write((json.dumps(_build_req(False), ensure_ascii=False) + "\n").encode("utf-8"))
                    self._proc.stdin.flush()
                    retry_line = self._proc.stdout.readline().decode("utf-8", errors="replace").strip()
                    if retry_line:
                        resp = json.loads(retry_line)

                if not resp.get("ok"):
                    err_msg = str(resp.get("error") or "unknown RAG-OCR error")
                    low_err = err_msg.lower()
                    if any(h in low_err for h in _CUDA_FATAL_ERROR_HINTS):
                        # Sticky CUDA error poisons the worker context; terminate & respawn clean process
                        self._close_locked()
                        if attempt == 0:
                            continue
                        raise RuntimeError(f"RAG-OCR GPU context failure on {src_pdf}: {err_msg}")
                    worker_alive = self._proc is not None and self._proc.poll() is None
                    if not worker_alive:
                        self._close_locked()
                        if attempt == 0:
                            continue
                    if worker_alive and any(h in low_err for h in _FILE_LEVEL_ERROR_HINTS):
                        raise DocumentParseFailure(f"Corrupted or unreadable PDF {src_pdf}: {err_msg}")
                    if not require_real_engines() and worker_alive:
                        raise DocumentParseFailure(f"PDF parse failed {src_pdf}: {err_msg}")
                    raise RuntimeError(f"RAG-OCR engine failure on {src_pdf}: {err_msg}")
                break

            worker_peak = float(resp.get("peak_gpu_memory_mb") or 0.0)
            live_mb = query_pid_gpu_memory_mb(self.worker_pid)
            doc_peak = round(max(worker_peak, live_mb), 2)
            self.peak_gpu_memory_mb = max(self.peak_gpu_memory_mb, doc_peak)

            result_path = pathlib.Path(str(resp.get("result_path") or (out_dir / "result.json")))
            if not result_path.is_file():
                raise RuntimeError(f"RAG-OCR worker reported ok=True but result.json missing: {result_path}")

        raw_result = json.loads(result_path.read_text(encoding="utf-8"))
        if want_emit_recon:
            recon_pdf = out_dir / "reconstructed_ocr.pdf"
            recon_docx = out_dir / "reconstructed_ocr.docx"
            if get_ocr_backend() == "paddleocr_vl_1_8":
                from ..docx_reconstruct import (
                    build_reconstructed_docx_from_result,
                    render_docx_to_pdf_libreoffice,
                )

                pages_meta = raw_result.get("pages_meta") or []
                has_visual_ocr_pages = (
                    want_force_full
                    or is_image_input
                    or any(str(pm.get("parse_mode") or "") != "NATIVE_TEXT" for pm in pages_meta if isinstance(pm, dict))
                )
                if has_visual_ocr_pages:
                    expected_pages = max(1, len(pages_meta))
                    build_reconstructed_docx_from_result(raw_result, recon_docx, asset_dir=out_dir)
                    render_docx_to_pdf_libreoffice(
                        recon_docx,
                        recon_pdf,
                        expected_pages=expected_pages,
                        raw_result=raw_result,
                        asset_dir=out_dir,
                    )
                    if not is_image_input:
                        _ensure_complete_reconstructed_pdf(src_pdf, recon_pdf, raw_result, asset_dir=out_dir)
                elif not is_image_input:
                    _ensure_complete_reconstructed_pdf(src_pdf, recon_pdf, raw_result, asset_dir=out_dir)
            elif not is_image_input:
                _ensure_complete_reconstructed_pdf(src_pdf, recon_pdf, raw_result, asset_dir=out_dir)
        envelope = blackbox_result_to_handoff(
            raw_result,
            asset_root=out_dir,
            corpus_layer=corpus_layer,
            source_tier="LOCAL_CONTROLLED",
        )
        return envelope, raw_result, doc_peak

    def _close_locked(self) -> float:
        pid = self.worker_pid
        if self._finalizer is not None and self._finalizer.alive:
            self._finalizer.detach()
        self._finalizer = None

        proc = self._proc
        self._proc = None
        job_handle = self._job_handle
        self._job_handle = None
        stderr_file = self._stderr_file
        self._stderr_file = None

        _cleanup_bridge_resources(proc, job_handle, stderr_file)

        rem_mb = 0.0
        if pid > 0:
            for _ in range(30):
                rem_mb = query_pid_gpu_memory_mb(pid)
                if rem_mb == 0.0:
                    break
                time.sleep(0.05)
        self.last_post_exit_gpu_memory_mb = round(rem_mb, 2)
        self.worker_pid = 0
        return self.last_post_exit_gpu_memory_mb

    def refocus_crop(
        self,
        *,
        pdf_path: pathlib.Path | str | None = None,
        image_path: pathlib.Path | str | None = None,
        page_no: int = 1,
        bbox_norm: list[float] | None = None,
        body_rot: int = 0,
        dpi: float = 500.0,
        prompt_label: str = "ocr",
    ) -> str:
        """Invoke Tier-2 (450-600 DPI super-res) + Tier-3 (local VLM micro-focus) crop adjudication on the hot worker."""
        if get_ocr_backend() != "paddleocr_vl_1_8":
            return ""
        payload = {
            "cmd": "refocus_crop",
            "request": {
                "pdf_path": str(pathlib.Path(pdf_path).resolve()) if pdf_path else None,
                "image_path": str(pathlib.Path(image_path).resolve()) if image_path else None,
                "page_no": int(page_no),
                "bbox_norm": [float(v) for v in bbox_norm[:4]] if bbox_norm and len(bbox_norm) >= 4 else None,
                "body_rot": int(body_rot),
                "dpi": float(dpi),
                "prompt_label": str(prompt_label),
            },
        }
        with self._lock:
            self.start()
            assert self._proc is not None and self._proc.stdin is not None and self._proc.stdout is not None
            self._proc.stdin.write((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))
            self._proc.stdin.flush()
            resp_line = self._proc.stdout.readline().decode("utf-8", errors="replace").strip()
            if not resp_line:
                return ""
            resp = json.loads(resp_line)
            return str(resp.get("text") or "").strip() if resp.get("ok") else ""

    def close(self) -> float:
        """Gracefully shut down the hot worker and verify WDDM/GPU memory drops to `0.0 MB`."""
        with self._lock:
            return self._close_locked()


_ON_DEMAND_VL_RECONSTRUCT_SCRIPT = r"""
import json, pathlib, sys
from PIL import Image, ImageDraw
from paddleocr import PaddleOCRVL

payload = json.loads(sys.argv[1])
raw_page_png = pathlib.Path(payload["raw_page_png"])
doc_dir = pathlib.Path(payload["doc_dir"])
page_no = int(payload["page_no"])

doc_dir.mkdir(parents=True, exist_ok=True)
recon_png = doc_dir / f"reconstruct_p{page_no}.png"
boxes_json = doc_dir / f"reconstruct_p{page_no}_boxes.json"

pipe = PaddleOCRVL(pipeline_version="v1.8", use_layout_deform=True)
results = list(pipe.predict(str(raw_page_png)))
extra_boxes = []
if results:
    res = results[0].json.get("res", results[0].json)
    pw = max(1.0, float(res.get("width") or 1))
    ph = max(1.0, float(res.get("height") or 1))
    for blk in res.get("parsing_res_list") or []:
        txt = str(blk.get("block_content") or "").strip()
        bb = blk.get("block_bbox") or []
        if txt and len(bb) >= 4:
            extra_boxes.append({
                "bbox": [
                    round(max(0.0, min(1.0, float(bb[0]) / pw)), 4),
                    round(max(0.0, min(1.0, float(bb[1]) / ph)), 4),
                    round(max(0.0, min(1.0, float(bb[2]) / pw)), 4),
                    round(max(0.0, min(1.0, float(bb[3]) / ph)), 4),
                ],
                "text": txt,
                "confidence": 0.95,
            })
boxes_json.write_text(json.dumps(extra_boxes, ensure_ascii=False, indent=2), encoding="utf-8")
pil_img = Image.open(raw_page_png).convert("RGB")
draw = ImageDraw.Draw(pil_img)
w, h = pil_img.size
for b in extra_boxes:
    bx = b["bbox"]
    draw.rectangle([bx[0] * w, bx[1] * h, bx[2] * w, bx[3] * h], outline=(5, 150, 105), width=2)
pil_img.save(recon_png, format="PNG")
print(json.dumps({"ok": True, "recon_png": str(recon_png) if recon_png.is_file() else "", "extra_boxes_count": len(extra_boxes)}))
"""

_ON_DEMAND_RECONSTRUCT_SCRIPT = r"""
import json, pathlib, sys
import numpy as np
from PIL import Image, ImageDraw
from rag_ocr.stage1_purifier.purifier import purify_seals_and_watermarks
from rag_ocr.stage2_ocr_core.vision_core import VisionCore

payload = json.loads(sys.argv[1])
raw_page_png = pathlib.Path(payload["raw_page_png"])
doc_dir = pathlib.Path(payload["doc_dir"])
page_no = int(payload["page_no"])
profile = payload["hardware_profile"]

doc_dir.mkdir(parents=True, exist_ok=True)
recon_png = doc_dir / f"reconstruct_p{page_no}.png"
boxes_json = doc_dir / f"reconstruct_p{page_no}_boxes.json"

pil_src = Image.open(raw_page_png).convert("RGB")
rgb_raw = np.asarray(pil_src, dtype=np.uint8)
s_rep = purify_seals_and_watermarks(rgb_raw, force_enable=True)
vc = VisionCore(hardware_profile=profile)
ocr_boxes = vc.recognize_full_page(s_rep.purified_rgb)
extra_boxes = []
for ob in ocr_boxes:
    txt = (ob.text or "").strip()
    if txt:
        extra_boxes.append({
            "bbox": [round(float(ob.ux0), 4), round(float(ob.uy0), 4), round(float(ob.ux1), 4), round(float(ob.uy1), 4)],
            "text": txt,
            "confidence": round(float(ob.score), 4),
        })
boxes_json.write_text(json.dumps(extra_boxes, ensure_ascii=False, indent=2), encoding="utf-8")
pil_img = Image.fromarray(s_rep.purified_rgb)
draw = ImageDraw.Draw(pil_img)
w, h = pil_img.size
for b in extra_boxes:
    bx = b["bbox"]
    draw.rectangle([bx[0] * w, bx[1] * h, bx[2] * w, bx[3] * h], outline=(5, 150, 105), width=2)
pil_img.save(recon_png, format="PNG")
vc = None

print(json.dumps({"ok": True, "recon_png": str(recon_png) if recon_png.is_file() else "", "extra_boxes_count": len(extra_boxes)}))
"""


def _synthesize_blank_canvas_page_pil(
    raw_result: dict[str, Any],
    page_no: int,
    *,
    w_pt: float,
    h_pt: float,
    asset_dir: pathlib.Path | None,
) -> Any:
    """Synthesize a pure blank-white-canvas page ONLY from recognized `result.json` elements (never raw PDF bytes!)."""
    from PIL import Image, ImageDraw, ImageFont

    scale = 2.0
    pw = max(120, round(w_pt * scale))
    ph = max(120, round(h_pt * scale))
    canvas = Image.new("RGB", (pw, ph), (255, 255, 255))
    draw = ImageDraw.Draw(canvas)

    font_cache: dict[int, Any] = {}

    def _font(px: int) -> Any:
        sz = max(10, min(44, int(px)))
        if sz not in font_cache:
            for fp in ("C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/simsun.ttc"):
                if pathlib.Path(fp).is_file():
                    font_cache[sz] = ImageFont.truetype(fp, size=sz)
                    break
            else:
                font_cache[sz] = ImageFont.load_default()
        return font_cache[sz]

    def _draw_box_text(bx: list[float], text: str) -> None:
        txt = text.strip()
        if not txt or len(bx) < 4:
            return
        x0, y0 = int(bx[0] * pw), int(bx[1] * ph)
        x1, y1 = max(x0 + 8, int(bx[2] * pw)), max(y0 + 8, int(bx[3] * ph))
        lines = [ln.strip() for ln in txt.splitlines() if ln.strip()]
        if not lines:
            return
        est_h = max(11, min(26, int((y1 - y0) / max(1, len(lines)) * 0.78)))
        fnt = _font(est_h)
        cy = y0
        max_w = max(20, x1 - x0)
        for ln in lines:
            cur = ""
            for ch in ln:
                cand = cur + ch
                if draw.textlength(cand, font=fnt) > max_w and cur:
                    if cy + est_h <= y1 + est_h:
                        draw.text((x0, cy), cur, fill=(18, 18, 18), font=fnt)
                    cy += int(est_h * 1.22)
                    cur = ch
                else:
                    cur = cand
            if cur and cy + est_h <= y1 + est_h:
                draw.text((x0, cy), cur, fill=(18, 18, 18), font=fnt)
            cy += int(est_h * 1.22)

    # 1) Recognized cropped figures ONLY (never raw page background)
    for fg in raw_result.get("figures") or []:
        if int(fg.get("page_no") or 0) != page_no:
            continue
        bx = fg.get("bbox_norm") or []
        rel_p = str(fg.get("image_rel_path") or "").strip()
        if len(bx) >= 4 and rel_p and asset_dir is not None:
            fig_file = asset_dir / rel_p
            if fig_file.is_file():
                x0, y0 = max(0, int(bx[0] * pw)), max(0, int(bx[1] * ph))
                x1, y1 = min(pw, int(bx[2] * pw)), min(ph, int(bx[3] * ph))
                if x1 > x0 + 2 and y1 > y0 + 2:
                    with Image.open(fig_file) as fim:
                        resized = fim.convert("RGB").resize((x1 - x0, y1 - y0), Image.Resampling.LANCZOS)
                        canvas.paste(resized, (x0, y0))

    # 2) Recognized structured tables (cell borders + recognized cell texts)
    for tb in raw_result.get("tables") or []:
        if page_no not in (tb.get("spanned_pages") or []):
            continue
        for cell in tb.get("cells") or []:
            if int(cell.get("page_no") or 0) != page_no:
                continue
            cbx = cell.get("bbox_norm") or []
            if len(cbx) >= 4:
                cx0, cy0 = int(cbx[0] * pw), int(cbx[1] * ph)
                cx1, cy1 = int(cbx[2] * pw), int(cbx[3] * ph)
                draw.rectangle([cx0, cy0, cx1, cy1], outline=(40, 40, 40), width=1)
                _draw_box_text([cbx[0] + 0.003, cbx[1] + 0.002, cbx[2] - 0.003, cbx[3] - 0.002], str(cell.get("text") or ""))

    # 3) Recognized structured clauses
    for cl in raw_result.get("clauses") or []:
        full_txt = str(cl.get("plain_text") or "")
        for sp in cl.get("page_spans") or []:
            if int(sp.get("page_no") or 0) != page_no:
                continue
            bx = sp.get("bbox_norm") or []
            cr = sp.get("char_range") or [0, len(full_txt)]
            seg = full_txt[int(cr[0]) : int(cr[1])] if len(cr) >= 2 else full_txt
            _draw_box_text(bx, seg)

    return canvas


def _ensure_complete_reconstructed_pdf(
    src_pdf: pathlib.Path,
    recon_pdf: pathlib.Path,
    raw_result: dict[str, Any],
    *,
    asset_dir: pathlib.Path | None = None,
) -> None:
    """Ensure `reconstructed_ocr.pdf` has 1:1 page parity using ONLY recognized outputs (zero raw PDF passthrough!)."""
    import pypdfium2 as pdfium

    if not src_pdf.is_file():
        return
    try:
        src_doc = pdfium.PdfDocument(str(src_pdf))
    except (OSError, ValueError, RuntimeError, pdfium.PdfiumError):
        return
    try:
        n_total = len(src_doc)
        if n_total <= 0:
            return
        recon_doc = pdfium.PdfDocument(str(recon_pdf)) if recon_pdf.is_file() else None
        try:
            n_recon = len(recon_doc) if recon_doc is not None else 0
            if n_recon == n_total:
                return
            pages_meta = raw_result.get("pages_meta") or raw_result.get("page_diagnostics") or []
            full_ocr_pages = {
                int(pm.get("page_no") or 0)
                for pm in pages_meta
                if isinstance(pm, dict) and str(pm.get("parse_mode") or "") == "FULL_PAGE_OCR"
            }
            merged = pdfium.PdfDocument.new()
            try:
                ocr_idx = 0
                for pno in range(1, n_total + 1):
                    if recon_doc is not None and pno in full_ocr_pages and ocr_idx < n_recon:
                        merged.import_pages(recon_doc, pages=[ocr_idx])
                        ocr_idx += 1
                    else:
                        src_pg = src_doc[pno - 1]
                        try:
                            w_pt, h_pt = src_pg.get_size()
                        finally:
                            src_pg.close()
                        pil_clean = _synthesize_blank_canvas_page_pil(
                            raw_result,
                            pno,
                            w_pt=w_pt,
                            h_pt=h_pt,
                            asset_dir=asset_dir,
                        )
                        new_pg = merged.new_page(w_pt, h_pt)
                        pdf_im = pdfium.PdfImage.new(merged)
                        pdf_im.set_bitmap(pdfium.PdfBitmap.from_pil(pil_clean))
                        pdf_im.set_matrix(pdfium.PdfMatrix(w_pt, 0, 0, h_pt, 0, 0))
                        new_pg.insert_obj(pdf_im)
                        new_pg.gen_content()
                        new_pg.close()
                tmp_out = recon_pdf.with_suffix(".merged.pdf")
                merged.save(str(tmp_out))
            finally:
                merged.close()
        finally:
            if recon_doc is not None:
                recon_doc.close()
        if tmp_out.is_file():
            tmp_out.replace(recon_pdf)
    except (OSError, ValueError, RuntimeError, pdfium.PdfiumError):
        pass
    finally:
        src_doc.close()


def extract_overlays_from_result_json(
    result_json_path: pathlib.Path,
    page_no: int,
    *,
    doc_id: str,
    qa_entries: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Extract 8-kind semantic `OverlayBox` items + QA state on `page_no` from `result.json`."""
    from ..twin_manifest import extract_semantic_overlays_for_page

    if not result_json_path.is_file():
        return []
    try:
        res = json.loads(result_json_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return extract_semantic_overlays_for_page(res, page_no, doc_id=doc_id, qa_entries=qa_entries)


def extract_or_reconstruct_page_preview(
    *,
    doc_id: str,
    doc_vault_dir: pathlib.Path,
    pdf_path: pathlib.Path | None,
    page_no: int,
    run_on_demand_ocr: bool = True,
) -> tuple[list[dict[str, Any]], pathlib.Path | None]:
    """Return `(overlays, reconstructed_png_path)` from `result.json` and/or on-demand single-page `RAG-OCR`."""
    result_json = doc_vault_dir / "result.json"
    overlays = extract_overlays_from_result_json(result_json, page_no, doc_id=doc_id)

    recon_png = doc_vault_dir / f"reconstruct_p{page_no}.png"
    boxes_json = doc_vault_dir / f"reconstruct_p{page_no}_boxes.json"

    if boxes_json.is_file():
        try:
            cached_boxes = json.loads(boxes_json.read_text(encoding="utf-8"))
            existing_texts = {(tuple(o["bbox"]), o["text"]) for o in overlays}
            for b in cached_boxes:
                key = (tuple(b.get("bbox") or ()), str(b.get("text") or ""))
                if key[1] and len(key[0]) == 4 and key not in existing_texts:
                    existing_texts.add(key)
                    overlays.append(
                        {
                            "clause_id": None,
                            "clause_path": "",
                            "text": key[1],
                            "body_text": key[1],
                            "bbox": list(key[0]),
                            "confidence": b.get("confidence"),
                            "locator": {"page": page_no, "bbox": list(key[0]), "rot": 0},
                        }
                    )
        except (OSError, ValueError):
            pass

    if pdf_path is not None and pdf_path.is_file() and (not overlays or not recon_png.is_file()):
        raw_page_png = doc_vault_dir / f"raw_p{page_no}.png"
        try:
            doc_vault_dir.mkdir(parents=True, exist_ok=True)
            if not raw_page_png.is_file():
                import pypdfium2 as pdfium

                pdf_doc = pdfium.PdfDocument(str(pdf_path))
                try:
                    if len(pdf_doc) > 0:
                        idx = min(max(0, page_no - 1), len(pdf_doc) - 1)
                        pg = pdf_doc[idx]
                        try:
                            bmp = pg.render(scale=2.2)
                            pil_raw = bmp.to_pil()
                            pil_raw.save(raw_page_png, format="PNG")
                        finally:
                            pg.close()
                finally:
                    pdf_doc.close()

            if run_on_demand_ocr and not overlays and raw_page_png.is_file():
                backend = get_ocr_backend()
                env = os.environ.copy()
                env["HF_HUB_OFFLINE"] = "1"
                env["TRANSFORMERS_OFFLINE"] = "1"
                arg_json = json.dumps(
                    {
                        "raw_page_png": str(raw_page_png.resolve()),
                        "doc_dir": str(doc_vault_dir.resolve()),
                        "page_no": page_no,
                        "hardware_profile": get_hardware_profile(),
                    },
                    ensure_ascii=False,
                )
                if backend == "paddleocr_vl_1_8":
                    vl_python, _, cache_dir = resolve_paddleocr_vl_python()
                    env["PADDLE_PDX_CACHE_HOME"] = str(cache_dir)
                    env["PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK"] = "True"
                    env["PYTHONUTF8"] = "1"
                    sub_cmd = [str(vl_python), "-c", _ON_DEMAND_VL_RECONSTRUCT_SCRIPT, arg_json]
                    sub_cwd = str(_REPO_ROOT)
                    sub_timeout = 120.0
                else:
                    ocr_repo, ocr_python = resolve_rag_ocr_paths()
                    env["PYTHONPATH"] = str(ocr_repo / "src") + os.pathsep + env.get("PYTHONPATH", "")
                    sub_cmd = [str(ocr_python), "-c", _ON_DEMAND_RECONSTRUCT_SCRIPT, arg_json]
                    sub_cwd = str(ocr_repo)
                    sub_timeout = 45.0
                proc = subprocess.Popen(
                    sub_cmd,
                    cwd=sub_cwd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    creationflags=CREATE_NO_WINDOW_FLAG,
                    env=env,
                )
                j_handle: int | None = None
                sub_handle = getattr(proc, "_handle", None)
                if sys.platform == "win32" and isinstance(sub_handle, int):
                    j_handle = bind_process_to_kill_on_close_job(sub_handle)
                try:
                    proc.communicate(timeout=sub_timeout)
                finally:
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait(timeout=3.0)
                    close_job_handle(j_handle)

                if boxes_json.is_file():
                    cached_boxes = json.loads(boxes_json.read_text(encoding="utf-8"))
                    existing_texts = {(tuple(o["bbox"]), o["text"]) for o in overlays}
                    for b in cached_boxes:
                        bx = [round(float(x), 4) for x in (b.get("bbox") or [])[:4]]
                        txt = str(b.get("text") or "").strip()
                        if len(bx) == 4 and txt and (tuple(bx), txt) not in existing_texts:
                            existing_texts.add((tuple(bx), txt))
                            overlays.append(
                                {
                                    "clause_id": None,
                                    "clause_path": "",
                                    "text": txt,
                                    "body_text": txt,
                                    "bbox": bx,
                                    "confidence": b.get("confidence"),
                                    "locator": {"page": page_no, "bbox": bx, "rot": 0},
                                }
                            )

            if not recon_png.is_file() and raw_page_png.is_file() and overlays:
                from PIL import Image, ImageDraw

                with Image.open(raw_page_png) as base_im:
                    canvas = base_im.convert("RGB")
                draw = ImageDraw.Draw(canvas)
                w, h = canvas.size
                for ov in overlays:
                    bx = ov.get("bbox") or [0.0, 0.0, 1.0, 1.0]
                    conf = ov.get("confidence")
                    color = (220, 38, 38) if (conf is not None and float(conf) < 0.75) else (5, 150, 105)
                    draw.rectangle(
                        [
                            max(0.0, float(bx[0])) * w,
                            max(0.0, float(bx[1])) * h,
                            min(1.0, float(bx[2])) * w,
                            min(1.0, float(bx[3])) * h,
                        ],
                        outline=color,
                        width=2,
                    )
                canvas.save(recon_png, format="PNG")
        except Exception:
            if require_real_engines() and not overlays and not result_json.is_file():
                raise

    return overlays, (recon_png if recon_png.is_file() else None)


_ACTIVE_BRIDGES: weakref.WeakSet[OcrWorkerBridge] = weakref.WeakSet()


def register_bridge_for_atexit(bridge: OcrWorkerBridge) -> None:
    _ACTIVE_BRIDGES.add(bridge)


@atexit.register
def _shutdown_all_ocr_bridges() -> None:
    for br in list(_ACTIVE_BRIDGES):
        with contextlib.suppress(OSError, RuntimeError):
            br.close()
