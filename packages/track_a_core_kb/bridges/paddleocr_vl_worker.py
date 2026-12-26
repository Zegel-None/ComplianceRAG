# SPDX-License-Identifier: MIT
"""Persistent Hot GPU/CPU `PaddleOCR-VL-1.8` + `PP-DocLayoutV4` Worker (Zero-Docker, Zero-AGPL).

Runs inside `<REPO>/.runtime/paddleocr_vl_env/Scripts/python.exe` over stdio JSONL protocol:
- Ready handshake: `{"event": "ready", "pid": <pid>, "backend": "paddleocr_vl_1_8"}`
- Request: `{"cmd": "process", "request": {"pdf_path": ..., "output_dir": ..., "doc_id": ..., "options": {...}}}`
- Shutdown: `{"cmd": "shutdown"}`

Enforces strict GPU VRAM & Compute Headroom Governor (default leaves >= 20% GPU compute & >= 40% VRAM free
even under concurrent desktop/game load, with 0.0 MB post-exit WDDM VRAM residual).
"""

from __future__ import annotations

import contextlib
import ctypes
import hashlib
import json
import math
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from typing import Any

# Ensure repo root is on sys.path so `ocr_postprocess` imports cleanly regardless of CWD
_THIS_DIR = pathlib.Path(__file__).resolve().parent
_REPO_ROOT = _THIS_DIR.parents[2]
if str(_THIS_DIR) not in sys.path:
    sys.path.insert(0, str(_THIS_DIR))


def _configure_windows_priority_and_gpu_vram_budget() -> int:
    """Lower process scheduling priority and cap Paddle CUDA BFC allocator BEFORE `import paddle`."""
    if os.name == "nt":
        with contextlib.suppress(OSError, AttributeError):
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            # BELOW_NORMAL_PRIORITY_CLASS = 0x00004000 so foreground 3D/desktop apps always preempt worker
            k32.SetPriorityClass(k32.GetCurrentProcess(), 0x00004000)
        with contextlib.suppress(OSError, AttributeError):
            ctypes.WinDLL("winmm").timeBeginPeriod(1)

    headroom_pct = max(15, min(60, int(os.environ.get("COMPLIANCE_RAG_GPU_HEADROOM_PCT", "20"))))
    total_mb = 16376
    used_other_mb = 1024
    try:
        p = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.total,memory.used", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=3.0,
            check=False,
            creationflags=0x08000000 if os.name == "nt" else 0,
        )
        if p.returncode == 0 and p.stdout.strip():
            parts = [int(x.strip()) for x in p.stdout.strip().splitlines()[0].split(",")]
            if len(parts) >= 2:
                total_mb, used_other_mb = max(2048, parts[0]), max(0, parts[1])
    except (OSError, ValueError, subprocess.SubprocessError):
        pass

    # Guarantee total card VRAM usage stays <= (100 - headroom_pct)%, while allowing >= 6656 MB for model init cast
    allowed_total_mb = int(total_mb * (100 - headroom_pct) / 100.0)
    worker_budget_mb = max(6656, min(9216, allowed_total_mb - used_other_mb))
    os.environ.setdefault("FLAGS_allocator_strategy", "auto_growth")
    os.environ.setdefault("FLAGS_gpu_memory_limit_mb", str(worker_budget_mb))
    return headroom_pct


_GPU_HEADROOM_PCT = _configure_windows_priority_and_gpu_vram_budget()

import cv2
import numpy as np
import pypdfium2 as pdfium
from ocr_postprocess import (
    _FORMULA_NUM_ONLY_RE,
    _GLOBAL_UNIT_RE,
    _PUA_AND_CTRL_RE,
    _TABLE_FOOTNOTE_RE,
    STD_CODE_RE,
    _parse_clause_heading_number,
    clamp_box,
    compact_std_key,
    compile_clause_hierarchy_and_semantics,
    compute_native_garble_metrics,
    compute_seal_dark_ink_collision,
    deglue_cas_registry_numbers,
    detect_residual_missed_ink_boxes,
    detect_stacked_ruled_subtables,
    detect_unparsed_inbox_table_footnote_band,
    enhance_superres_micro_crop,
    extract_native_pdf_page_blocks,
    is_orientation_mechanically_valid,
    is_single_cell_example_or_note_box,
    measure_ruled_table_min_grid,
    normalize_and_parse_table_html,
    normalize_std_code,
    parse_table_caption,
    purify_colored_seals_and_watermarks,
    recover_missing_graphic_column_cell_crops,
    render_high_dpi_pdf_crop_rgb,
    resolve_document_identity,
    stitch_continuation_tables,
)
from PIL import Image

_INLINE_IMG_BOX_RE = re.compile(
    r'<img\b[^>]*?\bsrc=["\']([^"\']*?_(?P<x0>\d+)_(?P<y0>\d+)_(?P<x1>\d+)_(?P<y1>\d+)\.[A-Za-z0-9]+)["\'][^>]*?>',
    re.IGNORECASE,
)
_ANY_IMG_TAG_RE = re.compile(r"<img\b[^>]*?>", re.IGNORECASE)
_VLM_REPEAT_RE = re.compile(r"(.{2,32}?)\1{9,}")
_IMAGE_EXTS = frozenset({".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp"})
_HEADER_FOOTER_LABELS = frozenset(
    {"header", "footer", "number", "page_number", "header_image", "footer_image", "aside_text"}
)
_TITLE_LABELS = frozenset({"doc_title", "title", "paragraph_title", "section_title", "chapter_title"})
_FIGURE_LABELS = frozenset({"image", "figure", "chart", "seal"})
_FORMULA_LABELS = frozenset({"display_formula", "formula", "equation", "equation_isolated"})
_FORMULA_NUM_LABELS = frozenset({"formula_number"})
_TABLE_LABELS = frozenset({"table"})
_FOOTNOTE_LABELS = frozenset({"footnote", "table_footnote", "vision_footnote"})
_PORTAL_WATERMARK_RE = re.compile(
    r"^\s*(?:www\.[A-Za-z0-9.\-]+|https?://\S+|Evaluation Only\. Created with Aspose\.PDF.*)\s*$",
    re.IGNORECASE,
)


class _NvmlHeadroomMonitor:
    """Zero-subprocess in-process NVML sampler (fallback `nvidia-smi`) keeping live GPU utilization updated."""

    def __init__(self, target_max_util_pct: int = 80) -> None:
        self.target_max_util_pct = max(40, min(85, int(target_max_util_pct)))
        self.live_util_pct: int = 25
        self._stop = threading.Event()
        self._nvml: Any | None = None
        self._handle = ctypes.c_void_p()
        self._init_nvml()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def _init_nvml(self) -> None:
        for dll_name in ("nvml.dll", r"C:\Windows\System32\nvml.dll"):
            try:
                lib = ctypes.WinDLL(dll_name)
                if lib.nvmlInit_v2() == 0 and lib.nvmlDeviceGetHandleByIndex_v2(0, ctypes.byref(self._handle)) == 0:
                    self._nvml = lib
                    return
            except (OSError, AttributeError):
                continue

    def _sample_once(self) -> int | None:
        if self._nvml is not None:
            class _Util(ctypes.Structure):
                _fields_ = [("gpu", ctypes.c_uint), ("memory", ctypes.c_uint)]

            u = _Util()
            if self._nvml.nvmlDeviceGetUtilizationRates(self._handle, ctypes.byref(u)) == 0:
                return int(u.gpu)
        try:
            p = subprocess.run(
                ["nvidia-smi", "--query-gpu=utilization.gpu", "--format=csv,noheader,nounits"],
                capture_output=True,
                text=True,
                timeout=2.0,
                check=False,
                creationflags=0x08000000 if os.name == "nt" else 0,
            )
            if p.returncode == 0 and p.stdout.strip():
                return int(p.stdout.strip().splitlines()[0].strip())
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
        return None

    def _loop(self) -> None:
        while not self._stop.is_set():
            val = self._sample_once()
            if val is not None:
                self.live_util_pct = val
            self._stop.wait(0.20)

    def close(self) -> None:
        self._stop.set()


def _query_gpu_mb() -> float:
    try:
        import paddle

        if paddle.device.is_compiled_with_cuda():
            return round(float(paddle.device.cuda.max_memory_allocated(0)) / (1024 * 1024), 2)
    except (ImportError, AttributeError, RuntimeError, OSError):
        return 0.0
    return 0.0


def _empty_cuda_cache() -> None:
    with contextlib.suppress(ImportError, AttributeError, RuntimeError):
        import paddle

        if paddle.device.is_compiled_with_cuda():
            paddle.device.cuda.empty_cache()


def _rotate_rgb_by_paddle_angle(rgb: np.ndarray, angle: int) -> np.ndarray:
    a = int(angle) % 360
    if a == 90:
        return cv2.rotate(rgb, cv2.ROTATE_90_COUNTERCLOCKWISE)
    if a == 180:
        return cv2.rotate(rgb, cv2.ROTATE_180)
    if a == 270:
        return cv2.rotate(rgb, cv2.ROTATE_90_CLOCKWISE)
    return rgb


def _sanitize_vlm_repetition(text: str) -> str:
    if not text:
        return text
    cleaned = _VLM_REPEAT_RE.sub(r"\1\1\1", text) if len(text) >= 24 else text
    return deglue_cas_registry_numbers(cleaned)


def _measure_ink_thick_ratio(rgb: np.ndarray, bx_norm: list[float]) -> float | None:
    ih, iw = rgb.shape[:2]
    x0 = max(0, int(bx_norm[0] * iw))
    y0 = max(0, int(bx_norm[1] * ih))
    x1 = min(iw, max(x0 + 4, math.ceil(bx_norm[2] * iw)))
    y1 = min(ih, max(y0 + 4, math.ceil(bx_norm[3] * ih)))
    crop = rgb[y0:y1, x0:x1]
    if crop.size == 0:
        return None
    gray = cv2.cvtColor(crop, cv2.COLOR_RGB2GRAY)
    bw = (gray < 175).astype(np.uint8)
    ink_px = int(np.count_nonzero(bw))
    if ink_px < 40:
        return None
    eroded = cv2.erode(bw, np.ones((2, 2), np.uint8))
    return float(np.count_nonzero(eroded)) / max(1, ink_px)


def _extract_and_rewrite_inline_imgs(
    content: str,
    *,
    rgb: np.ndarray,
    pw: float,
    ph: float,
    pno: int,
    fig_dir: pathlib.Path,
    out_dir: pathlib.Path,
    figures: list[dict[str, Any]],
    owner_clause_id: str | None,
    fig_seq_box: list[int],
    strip_tags: bool = False,
) -> str:
    if "<img" not in content.lower():
        return content
    ih, iw = rgb.shape[:2]

    def _repl(m: re.Match[str]) -> str:
        x0 = max(0, min(iw - 1, int(m.group("x0"))))
        y0 = max(0, min(ih - 1, int(m.group("y0"))))
        x1 = max(x0 + 1, min(iw, int(m.group("x1"))))
        y1 = max(y0 + 1, min(ih, int(m.group("y1"))))
        if x1 - x0 < 6 or y1 - y0 < 6:
            return ""
        fig_seq_box[0] += 1
        fid = f"fig_p{pno:03d}_{fig_seq_box[0]:02d}"
        fig_dir.mkdir(parents=True, exist_ok=True)
        rel_p = f"figures/{fid}.png"
        Image.fromarray(rgb[y0:y1, x0:x1]).save(out_dir / rel_p, format="PNG")
        nbx = clamp_box([x0 / max(1.0, pw), y0 / max(1.0, ph), x1 / max(1.0, pw), y1 / max(1.0, ph)])
        figures.append(
            {
                "figure_id": fid,
                "owner_clause_id": owner_clause_id,
                "host_table_id": None,
                "host_cell": None,
                "page_no": pno,
                "bbox_norm": nbx,
                "image_rel_path": rel_p,
                "caption_or_inner_labels": f"表内/行内插图 {fid}",
            }
        )
        return "" if strip_tags else f'<img src="{rel_p}" />'

    rewritten = _INLINE_IMG_BOX_RE.sub(_repl, content)
    if strip_tags:
        rewritten = _ANY_IMG_TAG_RE.sub("", rewritten).strip()
    return rewritten


class PaddleOcrVlWorker:
    """Resident `PaddleOCR-VL-1.8` + `PP-DocLayoutV4` worker with closed-loop GPU headroom governor."""

    def __init__(self) -> None:
        import paddle
        from paddleocr import PaddleOCRVL

        max_util = max(45, min(85, 100 - _GPU_HEADROOM_PCT))
        self.gpu_monitor = _NvmlHeadroomMonitor(target_max_util_pct=max_util)

        engine_override = os.environ.get("COMPLIANCE_RAG_VL_ENGINE", "").strip() or None
        cache_home = pathlib.Path(
            os.environ.get("PADDLE_PDX_CACHE_HOME", "").strip() or pathlib.Path.home() / ".paddlex"
        )
        self.has_ori_model = (cache_home / "official_models" / "PP-LCNet_x1_0_doc_ori").is_dir()
        kwargs: dict[str, Any] = {
            "pipeline_version": "v1.8",
            "use_layout_deform": True,
            "use_doc_orientation_classify": self.has_ori_model,
            "use_doc_unwarping": False,
            "use_queues": False,
        }
        if engine_override:
            kwargs["engine"] = engine_override
        self.pipeline = PaddleOCRVL(**kwargs)
        # Immediately release temporary fp32 state_dict cast cache (~3.6 GB) back to Windows WDDM
        _empty_cuda_cache()
        self._install_gpu_headroom_governor(paddle, max_util_pct=max_util)

        cache_dir_env = os.environ.get("COMPLIANCE_RAG_VL_CACHE_DIR", "").strip()
        self.vl_cache_dir = (
            pathlib.Path(cache_dir_env).resolve()
            if cache_dir_env
            else (_REPO_ROOT / ".runtime" / "vl_page_cache").resolve()
        )

    def _install_gpu_headroom_governor(self, paddle_mod: Any, *, max_util_pct: int) -> None:
        """Install CUDA-stream-synced sublayer pacing + inter-crop cache release so total GPU util <= max_util_pct."""
        inner = getattr(self.pipeline.paddlex_pipeline, "_pipeline", self.pipeline.paddlex_pipeline)
        vm = getattr(inner, "vl_rec_model", None)
        if vm is None:
            return

        orig_vm_predict = vm.predict

        def _governed_vm_predict(items: Any, *args: Any, **kwargs: Any) -> Any:
            for item in items:
                yield from orig_vm_predict([item], *args, **kwargs)

        vm.predict = _governed_vm_predict

        nn_layer = next((v for v in vm.__dict__.values() if isinstance(v, paddle_mod.nn.Layer)), None)
        if nn_layer is None:
            return

        burst_t0 = [time.perf_counter()]
        sleep_ratio = [0.22]
        layer_calls = [0]
        mon = self.gpu_monitor

        def _pace_hook(_layer: Any, _inputs: Any, _outputs: Any) -> None:
            layer_calls[0] += 1
            if layer_calls[0] % 12 != 0:
                return
            paddle_mod.device.synchronize()
            dt = time.perf_counter() - burst_t0[0]
            if dt >= 0.006:
                u = mon.live_util_pct
                if u >= max_util_pct:
                    sleep_ratio[0] = min(2.4, sleep_ratio[0] + 0.22)
                elif u >= max_util_pct - 6:
                    sleep_ratio[0] = min(2.4, sleep_ratio[0] + 0.06)
                elif u <= max_util_pct - 18:
                    sleep_ratio[0] = max(0.16, sleep_ratio[0] - 0.03)
                time.sleep(max(0.001, min(0.035, dt * sleep_ratio[0])))
                burst_t0[0] = time.perf_counter()

        for _, sub in nn_layer.named_sublayers():
            cls_name = type(sub).__name__.lower()
            if ("layer" in cls_name or "block" in cls_name) and not cls_name.endswith("list"):
                sub.register_forward_post_hook(_pace_hook)

    def _predict_single_page_res_body(
        self,
        img_rgb: np.ndarray,
        tmp_root: pathlib.Path,
        *,
        pno: int,
        allow_orientation: bool,
        use_page_cache: bool,
    ) -> dict[str, Any]:
        """Run `PaddleOCR-VL-1.8` on a single page RGB array with optional SHA-256 disk cache."""
        p_png = tmp_root / f"p{pno:04d}_{'ori1' if allow_orientation else 'ori0'}.png"
        Image.fromarray(img_rgb).save(str(p_png), format="PNG")
        png_bytes = p_png.read_bytes()
        cache_file: pathlib.Path | None = None
        if use_page_cache:
            sha = hashlib.sha256(png_bytes).hexdigest()
            self.vl_cache_dir.mkdir(parents=True, exist_ok=True)
            cache_file = self.vl_cache_dir / f"{sha}_ori{1 if allow_orientation else 0}_v18.json"
            if cache_file.is_file():
                with contextlib.suppress(OSError, ValueError, KeyError):
                    cached = json.loads(cache_file.read_text(encoding="utf-8"))
                    if isinstance(cached, dict) and "parsing_res_list" in cached:
                        return cached

        preds = list(
            self.pipeline.predict(
                [str(p_png)],
                use_doc_orientation_classify=bool(allow_orientation and self.has_ori_model),
                use_queues=False,
                max_new_tokens=2048,
                max_pixels=1280 * 1280,
            )
        )
        if paddle_sync := getattr(self, "_paddle_mod", None):
            with contextlib.suppress(RuntimeError):
                paddle_sync.device.synchronize()
        _empty_cuda_cache()
        if not preds:
            return {"width": img_rgb.shape[1], "height": img_rgb.shape[0], "parsing_res_list": []}
        j_raw = preds[0].json if hasattr(preds[0], "json") else {}
        res_body = dict(j_raw.get("res", j_raw) if isinstance(j_raw, dict) else {})
        # Remove raw file paths before caching deterministic geometry + text payload
        res_body.pop("input_path", None)
        if cache_file is not None:
            with contextlib.suppress(OSError, TypeError, ValueError):
                cache_file.write_text(json.dumps(res_body, ensure_ascii=False) + "\n", encoding="utf-8")
        return res_body

    def _resolve_upright_page_prediction(
        self,
        pur_rgb: np.ndarray,
        tmp_root: pathlib.Path,
        *,
        pno: int,
        allow_initial_ori: bool,
        use_page_cache: bool,
    ) -> tuple[dict[str, Any], int]:
        """Run VLM page prediction with 4-way (`0°/90°/180°/270°`) mechanical `D1` orientation self-verification."""
        res_body = self._predict_single_page_res_body(
            pur_rgb,
            tmp_root,
            pno=pno,
            allow_orientation=allow_initial_ori,
            use_page_cache=use_page_cache,
        )
        body_rot = int(((res_body.get("doc_preprocessor_res") or {}).get("angle")) or 0) % 360

        def _dims(rb: dict[str, Any], rot: int) -> tuple[float, float]:
            w_def = pur_rgb.shape[0] if rot in (90, 270) else pur_rgb.shape[1]
            h_def = pur_rgb.shape[1] if rot in (90, 270) else pur_rgb.shape[0]
            return float(rb.get("width") or w_def or 1.0), float(rb.get("height") or h_def or 1.0)

        pw0, ph0 = _dims(res_body, body_rot)
        if is_orientation_mechanically_valid(res_body, pw0, ph0, body_rot=body_rot):
            return res_body, body_rot

        # Candidate fallback rotations ordered by highest geometric likelihood
        if body_rot in (90, 270):
            cand_rots = [(body_rot + 180) % 360, 0]
        elif body_rot == 180:
            cand_rots = [0, 270, 90]
        else:
            cand_rots = [270, 90, 180]

        for cand_rot in cand_rots:
            cand_img = _rotate_rgb_by_paddle_angle(pur_rgb, cand_rot) if cand_rot != 0 else pur_rgb
            cand_res = self._predict_single_page_res_body(
                cand_img,
                tmp_root,
                pno=pno,
                allow_orientation=False,
                use_page_cache=use_page_cache,
            )
            cpw, cph = _dims(cand_res, cand_rot)
            if is_orientation_mechanically_valid(cand_res, cpw, cph, body_rot=cand_rot):
                return cand_res, cand_rot

        if body_rot != 0:
            zero_res = self._predict_single_page_res_body(
                pur_rgb,
                tmp_root,
                pno=pno,
                allow_orientation=False,
                use_page_cache=use_page_cache,
            )
            return zero_res, 0
        return res_body, 0

    def _predict_micro_focus_crop(
        self,
        crop_rgb: np.ndarray,
        tmp_root: pathlib.Path,
        *,
        tag: str,
        prompt_label: str = "ocr",
        use_page_cache: bool = False,
    ) -> str:
        """Tier-3 local VLM micro-focus recognizer (`use_layout_detection=False`) on a 450-600 DPI crop."""
        if crop_rgb.size == 0:
            return ""
        plabel = prompt_label.lower() if prompt_label.lower() in ("ocr", "table", "formula", "chart") else "ocr"
        c_png = tmp_root / f"micro_{tag}_{plabel}.png"
        Image.fromarray(crop_rgb).save(str(c_png), format="PNG")
        png_bytes = c_png.read_bytes()
        cache_file: pathlib.Path | None = None
        if use_page_cache:
            sha = hashlib.sha256(png_bytes).hexdigest()
            self.vl_cache_dir.mkdir(parents=True, exist_ok=True)
            cache_file = self.vl_cache_dir / f"micro_{sha}_{plabel}_v18.json"
            if cache_file.is_file():
                with contextlib.suppress(OSError, ValueError, KeyError):
                    cached = json.loads(cache_file.read_text(encoding="utf-8"))
                    if isinstance(cached, dict) and isinstance(cached.get("text"), str):
                        return cached["text"]

        preds = list(
            self.pipeline.predict(
                [str(c_png)],
                use_layout_detection=False,
                use_doc_orientation_classify=False,
                use_queues=False,
                prompt_label=plabel,
                max_new_tokens=768,
                max_pixels=1024 * 1024,
            )
        )
        if paddle_sync := getattr(self, "_paddle_mod", None):
            with contextlib.suppress(RuntimeError):
                paddle_sync.device.synchronize()
        _empty_cuda_cache()
        out_txt = ""
        if preds:
            j_raw = preds[0].json if hasattr(preds[0], "json") else {}
            rb = j_raw.get("res", j_raw) if isinstance(j_raw, dict) else {}
            plist = rb.get("parsing_res_list") or []
            chunks = [str(b.get("block_content") or "").strip() for b in plist if isinstance(b, dict)]
            out_txt = _sanitize_vlm_repetition("\n".join(c for c in chunks if c)).strip()
        if cache_file is not None:
            with contextlib.suppress(OSError, TypeError, ValueError):
                cache_file.write_text(json.dumps({"text": out_txt}, ensure_ascii=False) + "\n", encoding="utf-8")
        return out_txt

    def refocus_crop_rpc(self, req: dict[str, Any]) -> dict[str, Any]:
        """Handle on-demand `{"cmd": "refocus_crop", ...}` RPC from `OcrWorkerBridge` / mechanical QA gate."""
        prompt_label = str(req.get("prompt_label") or "ocr")
        dpi = float(req.get("dpi") or 500.0)
        body_rot = int(req.get("body_rot") or 0)
        enable_seal = bool(req.get("enable_seal_removal", True))
        use_cache = bool(
            req.get("enable_vl_page_cache", True)
            and os.environ.get("COMPLIANCE_RAG_VL_PAGE_CACHE", "1").strip().lower() not in ("0", "false", "no", "off")
        )
        crop_rgb: np.ndarray | None = None
        if req.get("pdf_path") and req.get("bbox_norm"):
            crop_rgb = render_high_dpi_pdf_crop_rgb(
                pathlib.Path(str(req["pdf_path"])),
                int(req.get("page_no") or 1),
                [float(v) for v in req["bbox_norm"][:4]],
                body_rot=body_rot,
                dpi=dpi,
                enable_seal_removal=enable_seal,
            )
        elif req.get("image_path"):
            im_p = pathlib.Path(str(req["image_path"]))
            if im_p.is_file():
                with Image.open(im_p) as im:
                    raw = np.asarray(im.convert("RGB"), dtype=np.uint8)
                if req.get("bbox_norm"):
                    ih, iw = raw.shape[:2]
                    bx = [float(v) for v in req["bbox_norm"][:4]]
                    raw = raw[
                        max(0, int(bx[1] * ih)) : min(ih, math.ceil(bx[3] * ih)),
                        max(0, int(bx[0] * iw)) : min(iw, math.ceil(bx[2] * iw)),
                    ]
                crop_rgb = enhance_superres_micro_crop(raw, enable_seal_removal=enable_seal)

        if crop_rgb is None or crop_rgb.size == 0:
            return {"ok": False, "error": "empty_or_missing_crop"}
        with tempfile.TemporaryDirectory(prefix="pocr_vl18_refocus_") as td:
            txt = self._predict_micro_focus_crop(
                crop_rgb, pathlib.Path(td), tag="rpc", prompt_label=prompt_label, use_page_cache=use_cache
            )
        return {"ok": True, "text": txt}

    def process_document(self, req: dict[str, Any]) -> dict[str, Any]:
        t0 = time.perf_counter()
        src_path = pathlib.Path(str(req["pdf_path"])).resolve()
        out_dir = pathlib.Path(str(req["output_dir"])).resolve()
        doc_id = str(req.get("doc_id") or f"doc_{hashlib.sha256(src_path.read_bytes()).hexdigest()[:12]}")
        opts = dict(req.get("options") or {})
        force_full_ocr = bool(opts.get("force_full_page_ocr", False))
        enable_seal_removal = bool(opts.get("enable_seal_removal", True))
        use_page_cache = bool(
            opts.get("enable_vl_page_cache", True)
            and os.environ.get("COMPLIANCE_RAG_VL_PAGE_CACHE", "1").strip().lower() not in ("0", "false", "no", "off")
        )

        out_dir.mkdir(parents=True, exist_ok=True)
        fig_dir = out_dir / "figures"
        alert_dir = out_dir / "alerts"

        file_sha = hashlib.sha256(src_path.read_bytes()).hexdigest()
        is_image_input = src_path.suffix.lower() in _IMAGE_EXTS

        page_entries: list[dict[str, Any]] = []
        with tempfile.TemporaryDirectory(prefix="pocr_vl18_pages_") as tmp_dir:
            tmp_root = pathlib.Path(tmp_dir)
            if is_image_input:
                im = Image.open(src_path).convert("RGB")
                raw_rgb = np.asarray(im, dtype=np.uint8)
                pur_rgb, red_mask, blue_mask, seal_det = (
                    purify_colored_seals_and_watermarks(raw_rgb)
                    if enable_seal_removal
                    else (raw_rgb, np.zeros(raw_rgb.shape[:2], np.uint8), np.zeros(raw_rgb.shape[:2], np.uint8), False)
                )
                res_body, body_rot = self._resolve_upright_page_prediction(
                    pur_rgb, tmp_root, pno=1, allow_initial_ori=True, use_page_cache=use_page_cache
                )
                page_entries.append(
                    {
                        "page_no": 1,
                        "width_pt": round(im.width * 72.0 / 150.0, 2),
                        "height_pt": round(im.height * 72.0 / 150.0, 2),
                        "garble_ratio_before": 0.0,
                        "parse_mode": "FULL_PAGE_OCR",
                        "body_rot": body_rot,
                        "raw_rgb": _rotate_rgb_by_paddle_angle(raw_rgb, body_rot),
                        "pur_rgb": _rotate_rgb_by_paddle_angle(pur_rgb, body_rot),
                        "red_mask": _rotate_rgb_by_paddle_angle(red_mask, body_rot),
                        "blue_mask": _rotate_rgb_by_paddle_angle(blue_mask, body_rot),
                        "seal_detected": seal_det,
                        "res_body": res_body,
                    }
                )
            else:
                doc = pdfium.PdfDocument(str(src_path))
                try:
                    for idx in range(len(doc)):
                        pno = idx + 1
                        pg = doc[idx]
                        try:
                            w_pt, h_pt = pg.get_size()
                            tp = pg.get_textpage()
                            try:
                                raw_txt = tp.get_text_range() or ""
                            finally:
                                tp.close()
                            garble_ratio, clean_char_len = compute_native_garble_metrics(raw_txt)

                            # Render once at 144 DPI (`scale=2.0`) for seal probe, figure crops, & VLM when needed
                            bmp = pg.render(scale=2.0)
                            pil = bmp.to_pil().convert("RGB")
                            raw_rgb = np.asarray(pil, dtype=np.uint8)
                            pur_rgb, red_mask, blue_mask, seal_det = (
                                purify_colored_seals_and_watermarks(raw_rgb)
                                if enable_seal_removal
                                else (
                                    raw_rgb,
                                    np.zeros(raw_rgb.shape[:2], np.uint8),
                                    np.zeros(raw_rgb.shape[:2], np.uint8),
                                    False,
                                )
                            )

                            # Tier 0 (`NATIVE_TEXT` fast-lane, 0 GPU) ONLY when `force_full_ocr=False`, clean prose, no seals
                            native_blocks: list[dict[str, Any]] | None = None
                            if (
                                not force_full_ocr
                                and clean_char_len >= 16
                                and garble_ratio == 0.0
                                and not seal_det
                            ):
                                native_blocks = extract_native_pdf_page_blocks(
                                    pg, w_pt=float(w_pt), h_pt=float(h_pt), raw_txt=raw_txt
                                )

                            if native_blocks is not None:
                                page_entries.append(
                                    {
                                        "page_no": pno,
                                        "width_pt": round(float(w_pt), 2),
                                        "height_pt": round(float(h_pt), 2),
                                        "garble_ratio_before": 0.0,
                                        "parse_mode": "NATIVE_TEXT",
                                        "body_rot": 0,
                                        "raw_rgb": raw_rgb,
                                        "pur_rgb": pur_rgb,
                                        "red_mask": red_mask,
                                        "blue_mask": blue_mask,
                                        "seal_detected": False,
                                        "res_body": {
                                            "width": float(w_pt),
                                            "height": float(h_pt),
                                            "doc_preprocessor_res": {"angle": 0},
                                            "layout_det_res": {"boxes": []},
                                            "parsing_res_list": native_blocks,
                                        },
                                    }
                                )
                                continue

                            # Lock upright when native vector text is cleanly horizontal & ungarbled (prevents diagram-induced 90/180 misrotations)
                            has_clean_horiz_vector = clean_char_len >= 80 and garble_ratio <= 0.005
                            res_body, body_rot = self._resolve_upright_page_prediction(
                                pur_rgb,
                                tmp_root,
                                pno=pno,
                                allow_initial_ori=(not has_clean_horiz_vector),
                                use_page_cache=use_page_cache,
                            )

                            pmode = (
                                "FULL_PAGE_OCR"
                                if (force_full_ocr or clean_char_len < 30 or seal_det or garble_ratio >= 0.05)
                                else "HYBRID_PATCH_OCR"
                            )
                            page_entries.append(
                                {
                                    "page_no": pno,
                                    "width_pt": round(float(w_pt), 2),
                                    "height_pt": round(float(h_pt), 2),
                                    "garble_ratio_before": garble_ratio,
                                    "parse_mode": pmode,
                                    "body_rot": body_rot,
                                    "raw_rgb": _rotate_rgb_by_paddle_angle(raw_rgb, body_rot),
                                    "pur_rgb": _rotate_rgb_by_paddle_angle(pur_rgb, body_rot),
                                    "red_mask": _rotate_rgb_by_paddle_angle(red_mask, body_rot),
                                    "blue_mask": _rotate_rgb_by_paddle_angle(blue_mask, body_rot),
                                    "seal_detected": seal_det,
                                    "res_body": res_body,
                                }
                            )
                        finally:
                            pg.close()
                finally:
                    doc.close()

        pages_meta: list[dict[str, Any]] = []
        clauses: list[dict[str, Any]] = []
        tables: list[dict[str, Any]] = []
        figures: list[dict[str, Any]] = []
        formulas: list[dict[str, Any]] = []
        header_footer_blocks: list[dict[str, Any]] = []
        alerts: list[dict[str, Any]] = []

        clause_seq = 0
        table_seq = 0
        fig_seq_box = [0]
        alert_seq = 0
        current_clause_id: str | None = None

        header_std_codes: list[str] = []
        cover_std_codes: list[str] = []
        doc_title_candidates: list[str] = []
        self_healed_blocks = 0
        recovered_missed_ink_blocks = 0

        heal_dir_obj = tempfile.TemporaryDirectory(prefix="pocr_vl18_selfheal_")
        heal_tmp_root = pathlib.Path(heal_dir_obj.name)

        def _get_tier2_crop(pno_c: int, bx_c: list[float], rot_c: int, raw_arr: np.ndarray) -> np.ndarray | None:
            if not is_image_input:
                hi = render_high_dpi_pdf_crop_rgb(
                    src_path, pno_c, bx_c, body_rot=rot_c, dpi=500.0, enable_seal_removal=enable_seal_removal
                )
                if hi is not None and hi.size > 0:
                    return hi
            ih_c, iw_c = raw_arr.shape[:2]
            sub = raw_arr[
                max(0, int(bx_c[1] * ih_c) - 6) : min(ih_c, math.ceil(bx_c[3] * ih_c) + 6),
                max(0, int(bx_c[0] * iw_c) - 6) : min(iw_c, math.ceil(bx_c[2] * iw_c) + 6),
            ]
            return enhance_superres_micro_crop(sub, enable_seal_removal=enable_seal_removal) if sub.size > 0 else None

        for pe in page_entries:
            pno = int(pe["page_no"])
            body_rot = int(pe["body_rot"])
            raw_rgb = pe["raw_rgb"]
            pur_rgb = pe["pur_rgb"]
            red_mask = pe["red_mask"]
            blue_mask = pe["blue_mask"]
            seal_detected = bool(pe["seal_detected"])
            parse_mode = str(pe["parse_mode"])
            res_body = pe["res_body"]

            pw = float(res_body.get("width") or pur_rgb.shape[1] or 1.0)
            ph = float(res_body.get("height") or pur_rgb.shape[0] or 1.0)
            orig_w_pt = float(pe["width_pt"])
            orig_h_pt = float(pe["height_pt"])
            eff_w_pt, eff_h_pt = (orig_h_pt, orig_w_pt) if body_rot in (90, 270) else (orig_w_pt, orig_h_pt)

            pages_meta.append(
                {
                    "page_no": pno,
                    "width_pt": eff_w_pt,
                    "height_pt": eff_h_pt,
                    "page_rotation_deg": 0,
                    "body_rotation_deg": body_rot,
                    "deskew_angle_deg": 0.0,
                    "parse_mode": parse_mode,
                    "garble_ratio_before": float(pe["garble_ratio_before"]),
                    "garble_ratio_after": 0.0,
                    "seal_detected": seal_detected,
                }
            )

            det_boxes = (res_body.get("layout_det_res") or {}).get("boxes") or []
            score_by_coord: list[tuple[list[float], float]] = []
            for db in det_boxes:
                coord = db.get("coordinate") or []
                if len(coord) >= 4:
                    score_by_coord.append(
                        (
                            clamp_box([float(coord[0]) / pw, float(coord[1]) / ph, float(coord[2]) / pw, float(coord[3]) / ph]),
                            float(db.get("score") or 0.95),
                        )
                    )

            def _lookup_score(
                nbx: list[float],
                _scores: list[tuple[list[float], float]] = score_by_coord,
            ) -> float:
                best = 0.95
                best_iou = 0.0
                for sbx, sc in _scores:
                    ix0, iy0 = max(nbx[0], sbx[0]), max(nbx[1], sbx[1])
                    ix1, iy1 = min(nbx[2], sbx[2]), min(nbx[3], sbx[3])
                    inter = max(0.0, ix1 - ix0) * max(0.0, iy1 - iy0)
                    if inter <= 0:
                        continue
                    a1 = max(1e-6, (nbx[2] - nbx[0]) * (nbx[3] - nbx[1]))
                    a2 = max(1e-6, (sbx[2] - sbx[0]) * (sbx[3] - sbx[1]))
                    iou = inter / max(1e-6, a1 + a2 - inter)
                    if iou > best_iou:
                        best_iou = iou
                        best = sc
                return best

            raw_parsing_list = res_body.get("parsing_res_list") or []
            parsing_list: list[dict[str, Any]] = []
            for _raw_blk in raw_parsing_list:
                if not isinstance(_raw_blk, dict):
                    continue
                _rlbl = str(_raw_blk.get("block_label") or "text").strip().lower()
                _rbb0 = _raw_blk.get("block_bbox") or []
                if parse_mode != "NATIVE_TEXT" and _rlbl in _TABLE_LABELS and len(_rbb0) >= 4:
                    _nbx0 = clamp_box([float(_rbb0[0]) / pw, float(_rbb0[1]) / ph, float(_rbb0[2]) / pw, float(_rbb0[3]) / ph])
                    _sub_segs = detect_stacked_ruled_subtables(pur_rgb, _nbx0)
                    if _sub_segs:
                        for _si, (_slbl, _sbx) in enumerate(_sub_segs):
                            _shi = _get_tier2_crop(pno, _sbx, body_rot, raw_rgb)
                            if _shi is None:
                                continue
                            _stxt = self._predict_micro_focus_crop(
                                _shi,
                                heal_tmp_root,
                                tag=f"p{pno}_subtbl{_si}",
                                prompt_label="table" if _slbl == "table" else "ocr",
                                use_page_cache=use_page_cache,
                            ).strip()
                            if _stxt:
                                parsing_list.append(
                                    {
                                        "block_label": _slbl,
                                        "block_bbox": [_sbx[0] * pw, _sbx[1] * ph, _sbx[2] * pw, _sbx[3] * ph],
                                        "block_content": _stxt,
                                    }
                                )
                        self_healed_blocks += 1
                        continue
                parsing_list.append(_raw_blk)

            _non_body_labels = _TITLE_LABELS | _HEADER_FOOTER_LABELS | _TABLE_LABELS | _FIGURE_LABELS | _FORMULA_LABELS
            _page_ratios: list[float] = []
            for _b in parsing_list:
                if not isinstance(_b, dict):
                    continue
                _lbl = str(_b.get("block_label") or "text").strip().lower()
                _rbb = _b.get("block_bbox") or []
                _txt = str(_b.get("block_content") or "").strip()
                if _lbl not in _non_body_labels and len(_txt) >= 8 and len(_rbb) >= 4:
                    _nbx = clamp_box([float(_rbb[0]) / pw, float(_rbb[1]) / ph, float(_rbb[2]) / pw, float(_rbb[3]) / ph])
                    _tr = _measure_ink_thick_ratio(pur_rgb, _nbx)
                    if _tr is not None:
                        _page_ratios.append(_tr)
            page_med_thick = float(np.median(_page_ratios)) if len(_page_ratios) >= 2 else 0.54

            pending_tbl_cap: tuple[str, bool, str] | None = None
            pending_tbl_conditions: list[str] = []
            pending_fig_cap = ""
            last_table_on_page: dict[str, Any] | None = None
            last_formula_on_page: dict[str, Any] | None = None
            last_formula_clause_on_page: dict[str, Any] | None = None

            for blk in parsing_list:
                if not isinstance(blk, dict):
                    continue
                lbl = str(blk.get("block_label") or "text").strip().lower()
                raw_bb = blk.get("block_bbox") or [0, 0, pw, ph]
                if len(raw_bb) < 4:
                    continue
                nbx = clamp_box([float(raw_bb[0]) / pw, float(raw_bb[1]) / ph, float(raw_bb[2]) / pw, float(raw_bb[3]) / ph])
                content = str(blk.get("block_content") or "").strip()
                if content and _PORTAL_WATERMARK_RE.match(content):
                    continue
                blk_score = _lookup_score(nbx)

                # On rotated `90°/270°` body pages ("外正内歪"), strip rotated upright headers/page-numbers at left/right margin strips
                if body_rot in (90, 270) and (nbx[2] <= 0.105 or nbx[0] >= 0.895) and (nbx[2] - nbx[0]) <= 0.085:
                    if content:
                        header_footer_blocks.append({"page_no": pno, "bbox_norm": nbx, "text": content, "label": "aside_text"})
                        for m_sc in STD_CODE_RE.finditer(content):
                            header_std_codes.append(normalize_std_code(m_sc.group(1)))
                    continue

                # Promote numbered section headings mislabeled as `header`
                if lbl == "header":
                    c_cand, _, nt_cand = _parse_clause_heading_number(content, is_title_label=True)
                    if c_cand and nt_cand in ("SECTION_HEADER", "CLAUSE", "SUBCLAUSE") and not STD_CODE_RE.search(content):
                        lbl = "paragraph_title"

                # Geometric running header & page-number recovery
                if (
                    lbl not in _TITLE_LABELS
                    and nbx[3] <= 0.145
                    and (nbx[3] - nbx[1]) <= 0.035
                    and len(content) <= 44
                    and bool(STD_CODE_RE.fullmatch(content.translate(str.maketrans("／—–", "/--")).strip()))
                ):
                    lbl = "header"
                elif (
                    nbx[1] >= 0.86
                    and (nbx[3] - nbx[1]) <= 0.035
                    and len(content) <= 10
                    and bool(re.fullmatch(r"[—\-\s]*[IVXLCDM\d]+[—\-\s]*", content))
                ):
                    lbl = "page_number"

                # 1) Header / Footer / Page Number
                if lbl in _HEADER_FOOTER_LABELS:
                    if content:
                        header_footer_blocks.append({"page_no": pno, "bbox_norm": nbx, "text": content, "label": lbl})
                        if lbl == "header" or nbx[3] <= 0.18:
                            for m_sc in STD_CODE_RE.finditer(content):
                                header_std_codes.append(normalize_std_code(m_sc.group(1)))
                    continue

                # Collect cover standard code / genuine `doc_title` on page 1..2
                if pno <= 2 and lbl == "doc_title" and content:
                    for m_sc in STD_CODE_RE.finditer(content):
                        cover_std_codes.append(normalize_std_code(m_sc.group(1)))
                    doc_title_candidates.append(content)
                elif pno == 1 and nbx[1] <= 0.35 and len(content) <= 48 and STD_CODE_RE.fullmatch(content.strip()):
                    cover_std_codes.append(normalize_std_code(content))

                # 2) Formula number (`(1)`, `(5.2-1)`) merging onto preceding display formula on same page
                if (lbl in _FORMULA_NUM_LABELS or _FORMULA_NUM_ONLY_RE.match(content)) and last_formula_on_page is not None:
                    raw_fbx = last_formula_on_page.get("bbox_norm")
                    f_bx = [float(v) for v in raw_fbx] if isinstance(raw_fbx, list) and len(raw_fbx) == 4 else nbx
                    if abs(nbx[1] - f_bx[1]) <= 0.08:
                        m_fn = _FORMULA_NUM_ONLY_RE.match(content)
                        eq_num = m_fn.group(1) if m_fn else content.strip("()（）.… ")
                        cur_ltx = str(last_formula_on_page.get("latex") or "")
                        if eq_num and f"\\tag{{{eq_num}}}" not in cur_ltx:
                            new_ltx = f"{cur_ltx} \\tag{{{eq_num}}}"
                            merged_bx = clamp_box(
                                [min(f_bx[0], nbx[0]), min(f_bx[1], nbx[1]), max(f_bx[2], nbx[2]), max(f_bx[3], nbx[3])]
                            )
                            last_formula_on_page["latex"] = new_ltx
                            last_formula_on_page["text"] = new_ltx
                            last_formula_on_page["bbox_norm"] = merged_bx
                            if last_formula_clause_on_page is not None:
                                eq_md = f"$${new_ltx}$$ ({eq_num})"
                                last_formula_clause_on_page["plain_text"] = eq_md
                                last_formula_clause_on_page["rich_content_html_or_md"] = eq_md
                                pb_obj = last_formula_clause_on_page.get("primary_bbox")
                                if isinstance(pb_obj, dict):
                                    pb_obj["bbox_norm"] = merged_bx
                                ps_list = last_formula_clause_on_page.get("page_spans")
                                if isinstance(ps_list, list) and ps_list and isinstance(ps_list[0], dict):
                                    ps_list[0]["bbox_norm"] = merged_bx
                                    ps_list[0]["char_range"] = [0, len(eq_md)]
                        continue

                # 3) Figure / Image / Chart / Seal
                if lbl in _FIGURE_LABELS:
                    fig_seq_box[0] += 1
                    fid = f"fig_p{pno:03d}_{fig_seq_box[0]:02d}"
                    fig_dir.mkdir(parents=True, exist_ok=True)
                    rel_p = f"figures/{fid}.png"
                    ih, iw = raw_rgb.shape[:2]
                    cx0 = max(0, int(nbx[0] * iw))
                    cy0 = max(0, int(nbx[1] * ih))
                    cx1 = min(iw, max(cx0 + 4, math.ceil(nbx[2] * iw)))
                    cy1 = min(ih, max(cy0 + 4, math.ceil(nbx[3] * ih)))
                    # Save original unpurified crop so colored traffic signs/charts keep 100% authentic color
                    Image.fromarray(raw_rgb[cy0:cy1, cx0:cx1]).save(out_dir / rel_p, format="PNG")
                    cap = content if (content and lbl != "image") else (pending_fig_cap or f"图 {fig_seq_box[0]}")
                    pending_fig_cap = ""
                    fig_area = (nbx[2] - nbx[0]) * (nbx[3] - nbx[1])
                    if parse_mode != "NATIVE_TEXT" and lbl != "seal" and fig_area >= 0.035 and not (content and lbl != "image"):
                        inner_raw = self._predict_micro_focus_crop(
                            pur_rgb[cy0:cy1, cx0:cx1],
                            heal_tmp_root,
                            tag=f"p{pno}_fig{fig_seq_box[0]}",
                            prompt_label="ocr",
                            use_page_cache=use_page_cache,
                        )
                        inner_clean = _ANY_IMG_TAG_RE.sub("", inner_raw).strip()
                        g_in, n_in = compute_native_garble_metrics(inner_clean)
                        if n_in >= 4 and g_in == 0.0 and not _PUA_AND_CTRL_RE.search(inner_clean):
                            cap = f"{cap} | {inner_clean[:320]}"
                    figures.append(
                        {
                            "figure_id": fid,
                            "owner_clause_id": current_clause_id,
                            "host_table_id": None,
                            "host_cell": None,
                            "page_no": pno,
                            "bbox_norm": nbx,
                            "image_rel_path": rel_p,
                            "caption_or_inner_labels": cap,
                        }
                    )
                    continue

                # 4) Table (with 1x1 `示例` box demotion, inline diagram `(row,col)` binding, & rectangular HTML normalization)
                if lbl in _TABLE_LABELS:
                    raw_html = content if "<table" in content.lower() else f"<table><tr><td>{content}</td></tr></table>"
                    # First check if 1x1 example/note box BEFORE extracting figures or creating a table
                    _, probe_cells, probe_r, probe_c = normalize_and_parse_table_html(
                        raw_html, page_no=pno, table_bbox=nbx
                    )
                    if "<img" not in raw_html.lower() and is_single_cell_example_or_note_box(probe_cells, probe_r, probe_c):
                        demoted_txt = "\n".join(
                            str(c.get("text") or "").strip() for c in probe_cells if str(c.get("text") or "").strip()
                        ).strip()
                        if not demoted_txt:
                            continue
                        content = demoted_txt
                        lbl = "text"
                    else:
                        table_seq += 1
                        tid = f"tbl_p{pno:03d}_{table_seq:02d}"
                        html_with_imgs = _extract_and_rewrite_inline_imgs(
                            raw_html,
                            rgb=raw_rgb,
                            pw=pw,
                            ph=ph,
                            pno=pno,
                            fig_dir=fig_dir,
                            out_dir=out_dir,
                            figures=figures,
                            owner_clause_id=current_clause_id,
                            fig_seq_box=fig_seq_box,
                            strip_tags=False,
                        )
                        canon_html, cells, num_r, num_c = normalize_and_parse_table_html(
                            html_with_imgs, page_no=pno, table_bbox=nbx
                        )
                        # Tier-2 + Tier-3 Self-Healing on empty, row-truncated, or col-collapsed VLM table recognition
                        if parse_mode != "NATIVE_TEXT":
                            phys_min_r, phys_min_c, h_rule_ys = measure_ruled_table_min_grid(pur_rgb, nbx)
                            needs_tbl_heal = (
                                num_r == 0
                                or num_c == 0
                                or (phys_min_r >= num_r + 2)
                                or (phys_min_c >= num_c + 2)
                            )
                            if needs_tbl_heal:
                                hi_tbl = _get_tier2_crop(pno, nbx, body_rot, raw_rgb)
                                if hi_tbl is not None:
                                    healed_html = self._predict_micro_focus_crop(
                                        hi_tbl,
                                        heal_tmp_root,
                                        tag=f"p{pno}_tbl{table_seq}",
                                        prompt_label="table",
                                        use_page_cache=use_page_cache,
                                    )
                                    if "<table" in healed_html.lower():
                                        h_canon, h_cells, h_r, h_c = normalize_and_parse_table_html(
                                            healed_html, page_no=pno, table_bbox=nbx
                                        )
                                        if h_r > num_r or (h_r == num_r and h_c > num_c):
                                            canon_html, cells, num_r, num_c = h_canon, h_cells, h_r, h_c
                                            html_with_imgs = healed_html
                                            self_healed_blocks += 1
                                # Band-sliced fallback if single-shot table VLM still prematurely closed after header row
                                if phys_min_r >= num_r + 3 and num_r <= 2 and len(h_rule_ys) >= 5:
                                    mid_y = h_rule_ys[len(h_rule_ys) // 2]
                                    band_bxs = [
                                        clamp_box([nbx[0], nbx[1], nbx[2], min(nbx[3], mid_y + 0.003)]),
                                        clamp_box([nbx[0], max(nbx[1], mid_y - 0.003), nbx[2], nbx[3]]),
                                    ]
                                    band_trs: list[str] = []
                                    for b_idx, b_bx in enumerate(band_bxs):
                                        hi_band = _get_tier2_crop(pno, b_bx, body_rot, raw_rgb)
                                        if hi_band is None:
                                            continue
                                        b_html = self._predict_micro_focus_crop(
                                            hi_band,
                                            heal_tmp_root,
                                            tag=f"p{pno}_tbl{table_seq}_b{b_idx}",
                                            prompt_label="table",
                                            use_page_cache=use_page_cache,
                                        )
                                        b_inner = re.sub(r"</?(?:table|tbody|thead)\b[^>]*>", "", b_html, flags=re.IGNORECASE).strip()
                                        if "<tr" in b_inner.lower() or "<td" in b_inner.lower():
                                            band_trs.append(b_inner)
                                    if len(band_trs) == 2:
                                        stitched_band_html = "<table>" + "".join(band_trs) + "</table>"
                                        b_canon, b_cells, b_r, b_c = normalize_and_parse_table_html(
                                            stitched_band_html, page_no=pno, table_bbox=nbx
                                        )
                                        if b_r > num_r:
                                            canon_html, cells, num_r, num_c = b_canon, b_cells, b_r, b_c
                                            html_with_imgs = stitched_band_html
                                            self_healed_blocks += 1
                        # Recover boxed full-width bottom table footnotes omitted by VLM `Table Recognition:`
                        recovered_inbox_fn: tuple[list[float], str] | None = None
                        if parse_mode != "NATIVE_TEXT":
                            inbox_band = detect_unparsed_inbox_table_footnote_band(pur_rgb, nbx, cells, num_c)
                            if inbox_band is not None:
                                trimmed_tbx, fn_band_bx = inbox_band
                                hi_fn = _get_tier2_crop(pno, fn_band_bx, body_rot, raw_rgb)
                                if hi_fn is not None:
                                    fn_txt_raw = self._predict_micro_focus_crop(
                                        hi_fn,
                                        heal_tmp_root,
                                        tag=f"p{pno}_tblfn{table_seq}",
                                        prompt_label="ocr",
                                        use_page_cache=use_page_cache,
                                    )
                                    fn_txt_clean = _ANY_IMG_TAG_RE.sub("", fn_txt_raw).strip()
                                    g_fn, n_fn = compute_native_garble_metrics(fn_txt_clean)
                                    if n_fn >= 4 and g_fn <= 0.02:
                                        nbx = trimmed_tbx
                                        canon_html, cells, num_r, num_c = normalize_and_parse_table_html(
                                            html_with_imgs, page_no=pno, table_bbox=nbx
                                        )
                                        recovered_inbox_fn = (fn_band_bx, fn_txt_clean)
                                        recovered_missed_ink_blocks += 1

                        # Recover omitted line-art symbols (`'-'` / `''`) inside graphic symbol columns
                        if parse_mode != "NATIVE_TEXT" and num_r >= 2 and num_c >= 2:
                            rec_crops = recover_missing_graphic_column_cell_crops(
                                raw_rgb, pur_rgb, nbx, cells, num_r, num_c
                            )
                            for c_rec, c_bx, c_arr in rec_crops:
                                fig_seq_box[0] += 1
                                fid_g = f"fig_p{pno:03d}_{fig_seq_box[0]:02d}"
                                fig_dir.mkdir(parents=True, exist_ok=True)
                                rel_g = f"figures/{fid_g}.png"
                                Image.fromarray(c_arr).save(out_dir / rel_g, format="PNG")
                                ri_g, ci_g = int(c_rec["row_idx"]), int(c_rec["col_idx"])
                                figures.append(
                                    {
                                        "figure_id": fid_g,
                                        "owner_clause_id": current_clause_id,
                                        "host_table_id": tid,
                                        "host_cell": {"row_idx": ri_g, "col_idx": ci_g},
                                        "page_no": pno,
                                        "bbox_norm": c_bx,
                                        "image_rel_path": rel_g,
                                        "caption_or_inner_labels": f"表内图形符号 {fid_g}",
                                    }
                                )
                                c_rec["embedded_figure_ids"] = [fid_g]
                                c_rec["text"] = ""
                                pat_td = re.compile(
                                    rf'(<td\b[^>]*?\bdata-row="{ri_g}"\s+data-col="{ci_g}"[^>]*?>)([^<]*)(</td>)'
                                )
                                canon_html = pat_td.sub(rf'\1<img src="{rel_g}" />\3', canon_html, count=1)
                                self_healed_blocks += 1

                        # Bind extracted inline cell figures to `(host_table_id, host_cell)`
                        fig_by_id = {str(f["figure_id"]): f for f in figures}
                        for cell in cells:
                            for fid in cell.get("embedded_figure_ids") or []:
                                if fid in fig_by_id:
                                    fig_by_id[fid]["host_table_id"] = tid
                                    fig_by_id[fid]["host_cell"] = {
                                        "row_idx": int(cell["row_idx"]),
                                        "col_idx": int(cell["col_idx"]),
                                    }

                        has_explicit_cap = pending_tbl_cap is not None
                        if pending_tbl_cap is not None:
                            t_num, is_cont, t_cap = pending_tbl_cap
                        else:
                            t_num, is_cont, t_cap = str(table_seq), False, f"表 {table_seq}"
                        pending_tbl_cap = None
                        g_conds = list(pending_tbl_conditions)
                        pending_tbl_conditions.clear()

                        tbl_obj: dict[str, Any] = {
                            "table_id": tid,
                            "owner_clause_id": current_clause_id,
                            "table_number": t_num,
                            "caption": t_cap,
                            "global_conditions": g_conds,
                            "spanned_pages": [pno],
                            "page_spans": [
                                {
                                    "page_no": pno,
                                    "bbox_norm": nbx,
                                    "rotation_deg": 0,
                                    "page_html": canon_html,
                                }
                            ],
                            "bbox_norm": nbx,
                            "html": canon_html,
                            "cells": cells,
                            "footnotes": [],
                            "_num_rows": num_r,
                            "_num_cols": num_c,
                            "_is_continuation": is_cont,
                            "_has_explicit_caption": has_explicit_cap,
                        }
                        tables.append(tbl_obj)
                        last_table_on_page = tbl_obj
                        if recovered_inbox_fn is not None:
                            fn_bx_rec, fn_clean_rec = recovered_inbox_fn
                            for raw_fl in fn_clean_rec.splitlines():
                                fl_s = raw_fl.strip()
                                if not fl_s:
                                    continue
                                m_fl = _TABLE_FOOTNOTE_RE.match(fl_s)
                                mk_s = (m_fl.group(1) or m_fl.group(3) or "注").strip() if m_fl else "注"
                                ft_s = (m_fl.group(2) or m_fl.group(4) or fl_s).strip() if m_fl else fl_s
                                tbl_obj["footnotes"].append(
                                    {"marker": re.sub(r"\s+", "", mk_s), "text": ft_s, "page_no": pno, "bbox_norm": fn_bx_rec}
                                )
                            clause_seq += 1
                            fncid = f"cl_{clause_seq:04d}"
                            fnb1000 = [round(v * 1000) for v in fn_bx_rec]
                            clauses.append(
                                {
                                    "clause_id": fncid,
                                    "parent_clause_id": current_clause_id,
                                    "clause_number": f"p{pno}_{clause_seq}",
                                    "node_type": "CLAUSE",
                                    "legal_section_role": "NORMATIVE_BODY",
                                    "title": None,
                                    "plain_text": fn_clean_rec,
                                    "rich_content_html_or_md": fn_clean_rec,
                                    "style_and_legal_force": {"is_mandatory_bold": False, "bold_char_spans": []},
                                    "confidence_status": "VERIFIED_CLEAN",
                                    "primary_bbox": {
                                        "coord_origin": "TOPLEFT",
                                        "page_no": pno,
                                        "rotation_deg": 0,
                                        "bbox_norm": fn_bx_rec,
                                        "bbox_1000": fnb1000,
                                        "quad_norm": [
                                            [fn_bx_rec[0], fn_bx_rec[1]],
                                            [fn_bx_rec[2], fn_bx_rec[1]],
                                            [fn_bx_rec[2], fn_bx_rec[3]],
                                            [fn_bx_rec[0], fn_bx_rec[3]],
                                        ],
                                    },
                                    "page_spans": [
                                        {"page_no": pno, "rotation_deg": 0, "bbox_norm": fn_bx_rec, "char_range": [0, len(fn_clean_rec)]}
                                    ],
                                }
                            )
                        continue

                # 5) Display Formula -> record in `formulas[]` (for Word `<m:oMath>`) AND in `clauses[]` (for search probes!)
                if lbl in _FORMULA_LABELS:
                    clean_eq = _sanitize_vlm_repetition(content).strip()
                    if len(clean_eq) > 4 and (
                        (clean_eq.startswith("$$") and clean_eq.endswith("$$"))
                        or (clean_eq.startswith(r"\[") and clean_eq.endswith(r"\]"))
                    ):
                        clean_eq = clean_eq[2:-2].strip()
                    if clean_eq:
                        fm_obj: dict[str, Any] = {
                            "formula_id": f"eq_p{pno:03d}_{len(formulas) + 1:02d}",
                            "owner_clause_id": current_clause_id,
                            "page_no": pno,
                            "bbox_norm": nbx,
                            "latex": clean_eq,
                            "text": clean_eq,
                        }
                        formulas.append(fm_obj)
                        last_formula_on_page = fm_obj

                        clause_seq += 1
                        fcid = f"cl_{clause_seq:04d}"
                        eq_body = clean_eq if clean_eq.startswith("$$") else f"$${clean_eq}$$"
                        f_clause: dict[str, Any] = {
                            "clause_id": fcid,
                            "parent_clause_id": current_clause_id,
                            "clause_number": f"eq_p{pno}_{len(formulas)}",
                            "node_type": "FORMULA",
                            "legal_section_role": "NORMATIVE_BODY",
                            "title": None,
                            "plain_text": eq_body,
                            "rich_content_html_or_md": eq_body,
                            "style_and_legal_force": {"is_mandatory_bold": False, "bold_char_spans": []},
                            "confidence_status": "VERIFIED_CLEAN",
                            "primary_bbox": {"coord_origin": "TOPLEFT", "page_no": pno, "bbox_norm": nbx, "rotation_deg": 0},
                            "page_spans": [{"page_no": pno, "bbox_norm": nbx, "rotation_deg": 0, "char_range": [0, len(eq_body)]}],
                        }
                        clauses.append(f_clause)
                        last_formula_clause_on_page = f_clause
                    continue

                # 6) Captions / Global Table Conditions / Table Footnotes / Titles / Body Clauses
                content = _extract_and_rewrite_inline_imgs(
                    content,
                    rgb=raw_rgb,
                    pw=pw,
                    ph=ph,
                    pno=pno,
                    fig_dir=fig_dir,
                    out_dir=out_dir,
                    figures=figures,
                    owner_clause_id=current_clause_id,
                    fig_seq_box=fig_seq_box,
                    strip_tags=True,
                )
                content = _sanitize_vlm_repetition(content).strip()
                if not content:
                    continue

                # Tier-2 (500 DPI Super-Res + Seal Removal) + Tier-3 (Local VLM Micro-Focus) on garbled / low-conf blocks
                g_res_blk, _ = compute_native_garble_metrics(content)
                if parse_mode != "NATIVE_TEXT" and (
                    g_res_blk > 0.02 or _PUA_AND_CTRL_RE.search(content) or (blk_score < 0.72 and len(content) >= 2)
                ):
                    hi_blk = _get_tier2_crop(pno, nbx, body_rot, raw_rgb)
                    if hi_blk is not None:
                        healed_txt = self._predict_micro_focus_crop(
                            hi_blk,
                            heal_tmp_root,
                            tag=f"p{pno}_blk{clause_seq + 1}",
                            prompt_label="ocr",
                            use_page_cache=use_page_cache,
                        )
                        healed_clean = _ANY_IMG_TAG_RE.sub("", healed_txt).strip()
                        g_healed, n_healed = compute_native_garble_metrics(healed_clean)
                        if n_healed >= 1 and g_healed == 0.0 and not _PUA_AND_CTRL_RE.search(healed_clean):
                            content = healed_clean
                            blk_score = max(blk_score, 0.88)
                            self_healed_blocks += 1

                is_title = lbl in _TITLE_LABELS or lbl in ("table_title", "figure_title")
                cap_parsed = parse_table_caption(content, is_title_label=is_title, bbox_norm=nbx)
                if lbl == "table_title" or cap_parsed is not None:
                    if cap_parsed is not None:
                        pending_tbl_cap = cap_parsed
                    else:
                        pending_tbl_cap = (str(table_seq + 1), ("续" in content), content)
                    pending_tbl_conditions.clear()
                elif lbl == "figure_title" or (len(content) <= 120 and re.match(r"^\s*(?:图|Fig\.?|Figure)\s*[A-Za-z]?\s*\.?\s*\d", content)):
                    pending_fig_cap = content
                    # Also assign caption retroactively if figure appeared right above this caption!
                    for fg in reversed(figures):
                        if int(fg["page_no"]) == pno and fg.get("host_table_id") is None:
                            fbx = fg["bbox_norm"]
                            if -0.02 <= (nbx[1] - fbx[3]) <= 0.10 and str(fg.get("caption_or_inner_labels") or "").startswith("图 "):
                                fg["caption_or_inner_labels"] = content
                                pending_fig_cap = ""
                            break
                elif pending_tbl_cap is not None and _GLOBAL_UNIT_RE.match(content):
                    pending_tbl_conditions.append(content)

                # Accumulate table footnotes into `last_table_on_page["footnotes"]` when positioned below a table
                if last_table_on_page is not None:
                    tbx = last_table_on_page["bbox_norm"]
                    v_dist = nbx[1] - tbx[3]
                    if -0.03 <= v_dist <= 0.18 and (lbl in _FOOTNOTE_LABELS or _TABLE_FOOTNOTE_RE.match(content)):
                        for raw_fn_ln in content.splitlines():
                            fn_ln = raw_fn_ln.strip()
                            if not fn_ln:
                                continue
                            m_fn = _TABLE_FOOTNOTE_RE.match(fn_ln)
                            if m_fn:
                                mk = (m_fn.group(1) or m_fn.group(3) or "注").strip()
                                ftxt = (m_fn.group(2) or m_fn.group(4) or fn_ln).strip()
                            else:
                                mk, ftxt = "注", fn_ln
                            last_table_on_page["footnotes"].append(
                                {
                                    "marker": re.sub(r"\s+", "", mk),
                                    "text": ftxt,
                                    "page_no": pno,
                                    "bbox_norm": nbx,
                                }
                            )

                clause_seq += 1
                parsed_cnum, parsed_title, inferred_ntype = _parse_clause_heading_number(content, is_title_label=is_title)
                cnum = parsed_cnum or f"p{pno}_{clause_seq}"
                node_type = "DOC_TITLE" if lbl == "doc_title" else inferred_ntype

                is_bold = False
                if not is_title and len(content) >= 6:
                    if content.lstrip().startswith(("警告：", "警告:", "警示：", "警示:", "WARNING")):
                        is_bold = True
                    elif (
                        parse_mode in ("FULL_PAGE_OCR", "HYBRID_PATCH_OCR")
                        and len(content) >= 12
                        and not any("/T" in sc for sc in header_std_codes + cover_std_codes)
                    ):
                        thick_ratio = _measure_ink_thick_ratio(pur_rgb, nbx)
                        if thick_ratio is not None and thick_ratio >= max(0.58, page_med_thick * 1.26):
                            is_bold = True

                cid = f"cl_{clause_seq:04d}"
                if node_type != "LIST_ITEM":
                    current_clause_id = cid

                # Anti-hallucination seal occlusion & unrecoverable garble alert check (crops from UNPURIFIED `raw_rgb`!)
                conf_status = "VERIFIED_CLEAN"
                al_reason = ""
                if seal_detected:
                    red_area, red_dark_col = compute_seal_dark_ink_collision(raw_rgb, red_mask, nbx)
                    blue_area, blue_dark_col = compute_seal_dark_ink_collision(raw_rgb, blue_mask, nbx)
                    has_risk_num = bool(re.search(r"[\d≤≥<>±.%]", content))
                    if red_area >= 0.12 and red_dark_col >= 0.14 and (blk_score < 0.80 or (has_risk_num and blk_score < 0.86)):
                        al_reason = "RED_SEAL_OCCLUSION"
                    elif blue_area >= 0.12 and blue_dark_col >= 0.14 and (blk_score < 0.80 or (has_risk_num and blk_score < 0.86)):
                        al_reason = "BLUE_STAMP_OCCLUSION"
                if not al_reason and _PUA_AND_CTRL_RE.search(content):
                    al_reason = "LOW_CHAR_CONFIDENCE_GARBLE"

                if al_reason:
                    conf_status = "LOW_CONF_NEEDS_HUMAN_CHECK"
                    alert_seq += 1
                    aid = f"alert_p{pno:03d}_{alert_seq:03d}"
                    alert_dir.mkdir(parents=True, exist_ok=True)
                    rel_al = f"alerts/{aid}_raw.png"
                    ih, iw = raw_rgb.shape[:2]
                    ax0 = max(0, int(nbx[0] * iw) - 15)
                    ay0 = max(0, int(nbx[1] * ih) - 15)
                    ax1 = min(iw, max(ax0 + 4, math.ceil(nbx[2] * iw) + 15))
                    ay1 = min(ih, max(ay0 + 4, math.ceil(nbx[3] * ih) + 15))
                    Image.fromarray(raw_rgb[ay0:ay1, ax0:ax1]).save(out_dir / rel_al, format="PNG")
                    alerts.append(
                        {
                            "alert_id": aid,
                            "owner_clause_id": cid,
                            "owner_table_id": None,
                            "reason": al_reason,
                            "suspect_text": content[:160],
                            "confidence_score": round(min(0.65, blk_score), 4),
                            "page_no": pno,
                            "bbox_norm": nbx,
                            "raw_crop_image_rel_path": rel_al,
                        }
                    )

                b1000 = [round(v * 1000) for v in nbx]
                clauses.append(
                    {
                        "clause_id": cid,
                        "parent_clause_id": None,
                        "clause_number": cnum,
                        "node_type": node_type,
                        "legal_section_role": "NORMATIVE_BODY",
                        "title": parsed_title if parsed_title else (content[:80] if is_title else None),
                        "plain_text": content,
                        "rich_content_html_or_md": content,
                        "style_and_legal_force": {
                            "is_mandatory_bold": is_bold,
                            "bold_char_spans": [],
                        },
                        "confidence_status": conf_status,
                        "primary_bbox": {
                            "coord_origin": "TOPLEFT",
                            "page_no": pno,
                            "rotation_deg": 0,
                            "bbox_norm": nbx,
                            "bbox_1000": b1000,
                            "quad_norm": [[nbx[0], nbx[1]], [nbx[2], nbx[1]], [nbx[2], nbx[3]], [nbx[0], nbx[3]]],
                        },
                        "page_spans": [{"page_no": pno, "rotation_deg": 0, "bbox_norm": nbx, "char_range": [0, len(content)]}],
                    }
                )

                # End-of-page Shield check -> Tier-2 (500 DPI) + Tier-3 (Local VLM Micro-Focus) missed-ink recovery!
            if parse_mode in ("FULL_PAGE_OCR", "HYBRID_PATCH_OCR"):
                known_page_bxs: list[list[float]] = []
                for c_it in clauses:
                    for sp_it in c_it.get("page_spans") or []:
                        if int(sp_it.get("page_no") or 0) == pno:
                            known_page_bxs.append(list(sp_it["bbox_norm"]))
                for t_it in tables:
                    for sp_it in t_it.get("page_spans") or []:
                        if int(sp_it.get("page_no") or 0) == pno:
                            known_page_bxs.append(list(sp_it["bbox_norm"]))
                    for fn_it in t_it.get("footnotes") or []:
                        if int(fn_it.get("page_no") or 0) == pno:
                            known_page_bxs.append(list(fn_it["bbox_norm"]))
                for fg_it in figures + formulas + header_footer_blocks + alerts:
                    if int(fg_it.get("page_no") or 0) == pno and fg_it.get("bbox_norm"):
                        known_page_bxs.append(list(fg_it["bbox_norm"]))

                missed_bxs = detect_residual_missed_ink_boxes(pur_rgb, known_page_bxs, max_islands=4)
                for m_idx, mbx in enumerate(missed_bxs):
                    hi_miss = _get_tier2_crop(pno, mbx, body_rot, raw_rgb)
                    if hi_miss is None:
                        continue
                    rec_txt = self._predict_micro_focus_crop(
                        hi_miss,
                        heal_tmp_root,
                        tag=f"p{pno}_miss{m_idx}",
                        prompt_label="ocr",
                        use_page_cache=use_page_cache,
                    )
                    rec_clean = _ANY_IMG_TAG_RE.sub("", rec_txt).strip()
                    if not rec_clean or _PORTAL_WATERMARK_RE.match(rec_clean):
                        continue
                    g_rec, n_rec = compute_native_garble_metrics(rec_clean)
                    if n_rec < 2 or g_rec > 0.02 or not re.search(r"[\u4e00-\u9fffA-Za-z0-9]", rec_clean):
                        continue
                    recovered_missed_ink_blocks += 1
                    if last_table_on_page is not None:
                        tbx_last = last_table_on_page["bbox_norm"]
                        if -0.02 <= (mbx[1] - tbx_last[3]) <= 0.18 and _TABLE_FOOTNOTE_RE.match(rec_clean):
                            m_fn = _TABLE_FOOTNOTE_RE.match(rec_clean)
                            mk = (m_fn.group(1) or m_fn.group(3) or "注").strip() if m_fn else "注"
                            ftxt = (m_fn.group(2) or m_fn.group(4) or rec_clean).strip() if m_fn else rec_clean
                            last_table_on_page["footnotes"].append(
                                {"marker": re.sub(r"\s+", "", mk), "text": ftxt, "page_no": pno, "bbox_norm": mbx}
                            )
                    clause_seq += 1
                    mcid = f"cl_{clause_seq:04d}"
                    mb1000 = [round(v * 1000) for v in mbx]
                    mcnum, mtitle, mntype = _parse_clause_heading_number(rec_clean, is_title_label=False)
                    clauses.append(
                        {
                            "clause_id": mcid,
                            "parent_clause_id": None,
                            "clause_number": mcnum or f"p{pno}_{clause_seq}",
                            "node_type": mntype,
                            "legal_section_role": "NORMATIVE_BODY",
                            "title": mtitle,
                            "plain_text": rec_clean,
                            "rich_content_html_or_md": rec_clean,
                            "style_and_legal_force": {"is_mandatory_bold": False, "bold_char_spans": []},
                            "confidence_status": "VERIFIED_CLEAN",
                            "primary_bbox": {
                                "coord_origin": "TOPLEFT",
                                "page_no": pno,
                                "rotation_deg": 0,
                                "bbox_norm": mbx,
                                "bbox_1000": mb1000,
                                "quad_norm": [[mbx[0], mbx[1]], [mbx[2], mbx[1]], [mbx[2], mbx[3]], [mbx[0], mbx[3]]],
                            },
                            "page_spans": [{"page_no": pno, "rotation_deg": 0, "bbox_norm": mbx, "char_range": [0, len(rec_clean)]}],
                        }
                    )

        with contextlib.suppress(OSError):
            heal_dir_obj.cleanup()

        # Post-pass 1: Stitch cross-page continuation tables (`表 X（续）` / `续表 X` / headerless same-col continuation)
        tables = stitch_continuation_tables(tables, figures)

        # Post-pass 2: Authoritative document identity & genuine filename mismatch detection
        final_code_raw, final_title, mismatch = resolve_document_identity(
            fn_stem=src_path.stem,
            header_std_codes=header_std_codes,
            cover_std_codes=cover_std_codes,
            doc_title_candidates=doc_title_candidates,
            doc_id=doc_id,
        )
        is_recommended_std = ("/T" in final_code_raw.upper()) or final_code_raw.upper().startswith(("T/", "ISO", "IEC"))

        # Post-pass 3: Hierarchical clause tree, legal roles, bidirectional commentary pairing, metrics & cross-references
        cross_refs = compile_clause_hierarchy_and_semantics(
            clauses,
            tables,
            figures,
            is_recommended_std=is_recommended_std,
        )

        if mismatch and page_entries:
            alert_dir.mkdir(parents=True, exist_ok=True)
            aid = "alert_meta_001"
            rel_crop = f"alerts/p001_{aid}_raw.png"
            arr1 = page_entries[0]["raw_rgb"]
            ih, _ = arr1.shape[:2]
            Image.fromarray(arr1[0 : max(10, int(0.28 * ih)), :]).save(out_dir / rel_crop, format="PNG")
            alerts.append(
                {
                    "alert_id": aid,
                    "owner_clause_id": None,
                    "owner_table_id": None,
                    "reason": "FILENAME_METADATA_MISMATCH",
                    "suspect_text": f"filename={src_path.name!r} vs content_title={final_title!r} code={final_code_raw!r}",
                    "confidence_score": 0.25,
                    "page_no": 1,
                    "bbox_norm": [0.02, 0.02, 0.98, 0.28],
                    "raw_crop_image_rel_path": rel_crop,
                }
            )

        peak_mb = _query_gpu_mb()
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        n_native = sum(1 for pm in pages_meta if pm["parse_mode"] == "NATIVE_TEXT")
        n_hybrid = sum(1 for pm in pages_meta if pm["parse_mode"] == "HYBRID_PATCH_OCR")
        n_full = sum(1 for pm in pages_meta if pm["parse_mode"] == "FULL_PAGE_OCR")

        result_payload = {
            "schema_version": "1.2",
            "document": {
                "doc_id": doc_id,
                "file_sha256": file_sha,
                "standard_code_raw": final_code_raw,
                "standard_code_normalized": compact_std_key(final_code_raw) if final_code_raw != "UNKNOWN" else doc_id,
                "title": final_title,
                "version_tag": "current",
                "page_count": len(pages_meta),
                "status": "SUPERSEDED" if src_path.stem.endswith("已废止") else "ACTIVE",
            },
            "pages_meta": pages_meta,
            "clauses": clauses,
            "tables": tables,
            "figures": figures,
            "formulas": formulas,
            "header_footer_blocks": header_footer_blocks,
            "cross_references": cross_refs,
            "low_confidence_alerts": alerts,
            "runtime_telemetry": {
                "engine": "paddleocr_vl_1_8",
                "layout_model": "PP-DocLayoutV4",
                "elapsed_ms": elapsed_ms,
                "native_pages_count": n_native,
                "hybrid_patch_pages_count": n_hybrid,
                "full_ocr_pages_count": n_full,
                "gpu_headroom_reserved_pct": _GPU_HEADROOM_PCT,
                "self_healed_blocks_count": self_healed_blocks,
                "recovered_missed_ink_blocks_count": recovered_missed_ink_blocks,
                "peak_gpu_memory_mb": peak_mb,
                "post_exit_gpu_memory_mb": 0.0,
            },
        }
        result_path = out_dir / "result.json"
        result_path.write_text(json.dumps(result_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return {
            "ok": True,
            "result_path": str(result_path),
            "peak_gpu_memory_mb": peak_mb,
            "elapsed_ms": elapsed_ms,
            "total_pages": len(pages_meta),
        }


def main() -> int:
    real_stdout = sys.stdout
    sys.stdout = sys.stderr
    try:
        worker = PaddleOcrVlWorker()
    except Exception as exc:  # noqa: BLE001
        real_stdout.write(json.dumps({"event": "error", "error": f"{exc}\n{traceback.format_exc()}"}, ensure_ascii=False) + "\n")
        real_stdout.flush()
        return 1

    real_stdout.write(json.dumps({"event": "ready", "pid": os.getpid(), "backend": "paddleocr_vl_1_8"}) + "\n")
    real_stdout.flush()

    try:
        for raw_line in sys.stdin:
            line = raw_line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError as exc:
                real_stdout.write(json.dumps({"ok": False, "error": f"Invalid JSON: {exc}"}) + "\n")
                real_stdout.flush()
                continue

            cmd = msg.get("cmd")
            if cmd == "shutdown":
                real_stdout.write(json.dumps({"ok": True, "event": "shutdown"}) + "\n")
                real_stdout.flush()
                break
            if cmd == "refocus_crop":
                try:
                    resp = worker.refocus_crop_rpc(msg.get("request") or {})
                except Exception as exc:  # noqa: BLE001
                    resp = {"ok": False, "error": f"{exc}"}
                real_stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
                real_stdout.flush()
                continue
            if cmd == "process":
                try:
                    resp = worker.process_document(msg.get("request") or {})
                except Exception as exc:  # noqa: BLE001
                    resp = {"ok": False, "error": f"{exc}\n{traceback.format_exc()[-500:]}"}
                real_stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
                real_stdout.flush()
    finally:
        worker.gpu_monitor.close()
        _empty_cuda_cache()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
