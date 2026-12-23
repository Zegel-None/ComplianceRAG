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

_FILE_LEVEL_ERROR_HINTS = (
    "pdfium",
    "filedata",
    "format",
    "corrupt",
    "password",
    "encrypt",
    "zero-page",
    "0 pages",
    "empty",
    "cannot open",
    "failed to load",
    "invalid pdf",
    "damaged",
    "syntax error",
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

            ocr_repo, ocr_python = resolve_rag_ocr_paths()
            env = os.environ.copy()
            src_dir = str(ocr_repo / "src")
            env["PYTHONPATH"] = src_dir + os.pathsep + env.get("PYTHONPATH", "")
            env["HF_HUB_OFFLINE"] = "1"
            env["TRANSFORMERS_OFFLINE"] = "1"
            env["NO_PROXY"] = "*"

            fd, stderr_path = tempfile.mkstemp(prefix="compliancerag_ocr_worker_", suffix=".log")
            stderr_tmp = os.fdopen(fd, "w+", encoding="utf-8")
            proc = subprocess.Popen(
                [
                    str(ocr_python),
                    "-m",
                    "rag_ocr.batch_worker",
                    "--worker",
                    "--profile",
                    self.hardware_profile,
                ],
                cwd=str(ocr_repo),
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
                raise RuntimeError(f"RAG-OCR hot worker exited before ready handshake: {stderr_tail}")

            try:
                ready = json.loads(ready_line)
            except json.JSONDecodeError as exc:
                stderr_tail = self._read_stderr_tail(stderr_tmp)
                _cleanup_bridge_resources(proc, job_handle, stderr_tmp)
                raise RuntimeError(
                    f"RAG-OCR hot worker invalid handshake {ready_line!r}: {stderr_tail}"
                ) from exc

            if ready.get("event") != "ready":
                _cleanup_bridge_resources(proc, job_handle, stderr_tmp)
                raise RuntimeError(f"RAG-OCR hot worker unexpected handshake: {ready!r}")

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
    ) -> tuple[IngestHandoffEnvelope, dict[str, Any], float]:
        """Parse one PDF on the persistent hot worker and convert its output to `IngestHandoffEnvelope`."""
        from ..extractors import DocumentParseFailure

        src_pdf = pathlib.Path(pdf_path).resolve()
        out_dir = pathlib.Path(output_dir).resolve()
        out_dir.mkdir(parents=True, exist_ok=True)

        # Fast magic-header pre-check before IPC roundtrip so garbage files fail cleanly without killing worker
        with src_pdf.open("rb") as fh:
            head_chunk = fh.read(1024)
        if b"%PDF-" not in head_chunk:
            raise DocumentParseFailure(f"Corrupted PDF (missing %PDF- header): {src_pdf}")

        req_payload = {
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
                    "force_full_page_ocr": False,
                    "emit_reconstructed_pdf": False,
                    "test_visual_mode": False,
                },
            },
        }

        with self._lock:
            self.start()
            assert self._proc is not None and self._proc.stdin is not None and self._proc.stdout is not None
            try:
                self._proc.stdin.write((json.dumps(req_payload, ensure_ascii=False) + "\n").encode("utf-8"))
                self._proc.stdin.flush()
                resp_line = self._proc.stdout.readline().decode("utf-8", errors="replace").strip()
            except OSError as exc:
                stderr_tail = self._read_stderr_tail(self._stderr_file)
                self._close_locked()
                raise RuntimeError(f"RAG-OCR hot worker broken pipe on {src_pdf}: {exc} ({stderr_tail})") from exc

            if not resp_line:
                stderr_tail = self._read_stderr_tail(self._stderr_file)
                self._close_locked()
                raise RuntimeError(f"RAG-OCR hot worker terminated unexpectedly on {src_pdf}: {stderr_tail}")

            resp = json.loads(resp_line)
            if not resp.get("ok"):
                err_msg = str(resp.get("error") or "unknown RAG-OCR error")
                low_err = err_msg.lower()
                worker_alive = self._proc is not None and self._proc.poll() is None
                if worker_alive and any(h in low_err for h in _FILE_LEVEL_ERROR_HINTS):
                    raise DocumentParseFailure(f"Corrupted or unreadable PDF {src_pdf}: {err_msg}")
                if not require_real_engines() and worker_alive:
                    raise DocumentParseFailure(f"PDF parse failed {src_pdf}: {err_msg}")
                raise RuntimeError(f"RAG-OCR engine failure on {src_pdf}: {err_msg}")

            worker_peak = float(resp.get("peak_gpu_memory_mb") or 0.0)
            live_mb = query_pid_gpu_memory_mb(self.worker_pid)
            doc_peak = round(max(worker_peak, live_mb), 2)
            self.peak_gpu_memory_mb = max(self.peak_gpu_memory_mb, doc_peak)

            result_path = pathlib.Path(str(resp.get("result_path") or (out_dir / "result.json")))
            if not result_path.is_file():
                raise RuntimeError(f"RAG-OCR worker reported ok=True but result.json missing: {result_path}")

        raw_result = json.loads(result_path.read_text(encoding="utf-8"))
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

    def close(self) -> float:
        """Gracefully shut down the hot worker and verify WDDM/GPU memory drops to `0.0 MB`."""
        with self._lock:
            return self._close_locked()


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


def extract_overlays_from_result_json(
    result_json_path: pathlib.Path,
    page_no: int,
    *,
    doc_id: str,
) -> list[dict[str, Any]]:
    """Extract all recognized clause spans, table cells, and low-confidence alert boxes on `page_no`."""
    if not result_json_path.is_file():
        return []
    try:
        res = json.loads(result_json_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []

    overlays: list[dict[str, Any]] = []
    seen_keys: set[tuple[tuple[float, ...], str]] = set()

    def _add_box(
        bbox_raw: Any,
        text: str,
        conf: float | None,
        clause_id: str | None = None,
        clause_path: str = "",
    ) -> None:
        clean_txt = text.strip()
        if not clean_txt or not isinstance(bbox_raw, list) or len(bbox_raw) < 4:
            return
        bx = [round(float(v), 4) for v in bbox_raw[:4]]
        dedup = (tuple(bx), clean_txt)
        if dedup in seen_keys:
            return
        seen_keys.add(dedup)
        overlays.append(
            {
                "clause_id": clause_id,
                "clause_path": clause_path,
                "text": clean_txt,
                "body_text": clean_txt,
                "bbox": bx,
                "confidence": round(float(conf), 4) if conf is not None else None,
                "locator": {"page": page_no, "bbox": bx, "rot": 0},
            }
        )

    for cl in res.get("clauses") or []:
        cnum = str(cl.get("clause_number") or "")
        local_cid = str(cl.get("clause_id") or "")
        scoped_cid = f"{doc_id}::{cnum}" if cnum else (f"{doc_id}::{local_cid}" if local_cid else None)
        full_txt = str(cl.get("plain_text") or "")
        is_clean = str(cl.get("confidence_status") or "VERIFIED_CLEAN") == "VERIFIED_CLEAN"
        base_conf = 0.98 if is_clean else 0.56
        for sp in cl.get("page_spans") or []:
            if int(sp.get("page_no") or 0) != page_no:
                continue
            cr = sp.get("char_range") or [0, len(full_txt)]
            seg = full_txt[int(cr[0]) : int(cr[1])] if len(cr) >= 2 else full_txt
            _add_box(sp.get("bbox_norm"), seg, base_conf, scoped_cid, cnum)

    for tb in res.get("tables") or []:
        if page_no not in (tb.get("spanned_pages") or []):
            continue
        t_label = f"table/{tb.get('table_number') or tb.get('table_id') or ''}".rstrip("/")
        for cell in tb.get("cells") or []:
            if int(cell.get("page_no") or 0) != page_no:
                continue
            is_clean = str(cell.get("confidence_status") or "VERIFIED_CLEAN") == "VERIFIED_CLEAN"
            _add_box(cell.get("bbox_norm"), str(cell.get("text") or ""), 0.97 if is_clean else 0.54, None, t_label)

    for al in res.get("low_confidence_alerts") or []:
        if int(al.get("page_no") or 0) != page_no:
            continue
        _add_box(
            al.get("bbox_norm"),
            str(al.get("suspect_text") or al.get("reason") or ""),
            float(al.get("confidence_score") or 0.45),
            None,
            str(al.get("reason") or ""),
        )

    return overlays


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
                ocr_repo, ocr_python = resolve_rag_ocr_paths()
                env = os.environ.copy()
                env["PYTHONPATH"] = str(ocr_repo / "src") + os.pathsep + env.get("PYTHONPATH", "")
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
                proc = subprocess.Popen(
                    [str(ocr_python), "-c", _ON_DEMAND_RECONSTRUCT_SCRIPT, arg_json],
                    cwd=str(ocr_repo),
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
                    proc.communicate(timeout=45.0)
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
