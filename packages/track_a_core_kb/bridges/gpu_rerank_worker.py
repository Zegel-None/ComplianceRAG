# SPDX-License-Identifier: MIT
"""Standalone local loopback CUDA worker for `Qwen3-Reranker-0.6B` (executed by `.train-venv`).

Strictly offline (`HF_HUB_OFFLINE=1`, `TRANSFORMERS_OFFLINE=1`, `local_files_only=True`), binds only
`127.0.0.1`, never touches Hindsight ports (`:8888`, `:8082`), and serves `/health`, `/v1/rerank`, `/rerank`.
"""

from __future__ import annotations

import argparse
import contextlib
import ctypes
import http.server
import json
import os
import pathlib
import threading
import time
from typing import Any

os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["TRANSFORMERS_OFFLINE"] = "1"
os.environ["TOKENIZERS_PARALLELISM"] = "false"

if os.name == "nt":
    with contextlib.suppress(OSError, AttributeError):
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.SetPriorityClass(k32.GetCurrentProcess(), 0x00004000)

import torch
from sentence_transformers import CrossEncoder


class _RerankState:
    def __init__(self, model_dir: pathlib.Path, batch_size: int = 8) -> None:
        if not torch.cuda.is_available():
            raise RuntimeError("CUDA is not available inside gpu_rerank_worker subprocess")
        with contextlib.suppress(RuntimeError, AttributeError):
            torch.cuda.set_per_process_memory_fraction(0.25, 0)
        self.lock = threading.Lock()
        self.batch_size = max(1, min(8, int(batch_size)))
        self.gpu_name = str(torch.cuda.get_device_name(0))
        self.model = CrossEncoder(
            str(model_dir),
            device="cuda",
            local_files_only=True,
            model_kwargs={"dtype": torch.bfloat16},
        )
        self.rerank_calls = 0
        self.pairs_scored = 0

    def score_pairs(self, query: str, documents: list[str]) -> list[float]:
        if not documents:
            return []
        pairs = [(query, d) for d in documents]
        with self.lock, torch.inference_mode():
            out_scores: list[float] = []
            for start in range(0, len(pairs), self.batch_size):
                sub = pairs[start : start + self.batch_size]
                preds = self.model.predict(
                    sub,
                    batch_size=len(sub),
                    show_progress_bar=False,
                    convert_to_numpy=True,
                )
                out_scores.extend(float(x) for x in preds)
                if start + self.batch_size < len(pairs):
                    time.sleep(0.005)
            self.rerank_calls += 1
            self.pairs_scored += len(pairs)
        return out_scores

    def health_payload(self) -> dict[str, Any]:
        return {
            "status": "ok",
            "worker_pid": os.getpid(),
            "model": "qwen3-reranker-0.6b",
            "device": str(self.model.model.device),
            "gpu_name": self.gpu_name,
            "vram_allocated_mb": round(float(torch.cuda.memory_allocated(0)) / 1048576.0, 2),
            "vram_reserved_mb": round(float(torch.cuda.memory_reserved(0)) / 1048576.0, 2),
            "rerank_calls": self.rerank_calls,
            "pairs_scored": self.pairs_scored,
        }


def _make_handler(state: _RerankState) -> type[http.server.BaseHTTPRequestHandler]:
    class _Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: object) -> None:
            return

        def _send_json(self, status: int, body: dict[str, Any]) -> None:
            raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            if self.path.split("?", 1)[0] in ("/health", "/healthz"):
                self._send_json(200, state.health_payload())
                return
            self._send_json(404, {"error": "not_found"})

        def do_POST(self) -> None:
            route = self.path.split("?", 1)[0]
            if route not in ("/v1/rerank", "/rerank"):
                self._send_json(404, {"error": "not_found"})
                return
            length = int(self.headers.get("Content-Length") or "0")
            raw_body = self.rfile.read(length) if length > 0 else b"{}"
            try:
                payload = json.loads(raw_body.decode("utf-8"))
                query = str(payload.get("query") or "")
                docs_raw = payload.get("documents") or []
                if not isinstance(docs_raw, list):
                    raise TypeError("'documents' must be a list")
                docs = [str(d) for d in docs_raw]
                scores = state.score_pairs(query, docs)
                results = [{"index": idx, "relevance_score": sc} for idx, sc in enumerate(scores)]
                self._send_json(
                    200,
                    {
                        "model": str(payload.get("model") or "qwen3-reranker-0.6b"),
                        "device": "cuda:0",
                        "results": results,
                    },
                )
            except (ValueError, TypeError, KeyError, UnicodeDecodeError, RuntimeError) as exc:
                self._send_json(400, {"error": str(exc)})

    return _Handler


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Local loopback CUDA Qwen3-Reranker-0.6B worker")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--model-dir", type=pathlib.Path, required=True)
    parser.add_argument("--batch-size", type=int, default=32)
    args = parser.parse_args(argv)

    if args.host not in ("127.0.0.1", "localhost"):
        raise ValueError(f"gpu_rerank_worker must bind loopback only, got {args.host!r}")
    if args.port in (8888, 8082):
        raise ValueError(f"Forbidden Hindsight port: {args.port}")

    state = _RerankState(args.model_dir.resolve(), batch_size=args.batch_size)
    server = http.server.ThreadingHTTPServer((args.host, args.port), _make_handler(state))
    try:
        server.serve_forever(poll_interval=0.2)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
