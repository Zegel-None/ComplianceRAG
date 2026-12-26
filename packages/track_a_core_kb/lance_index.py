# SPDX-License-Identifier: MIT
"""LanceDB 1024-dim probe store (1:1 `RAG_CHUNKS_SCHEMA`), offline Jieba dual-field Tantivy BM25, & Qwen3 embedder.

REDLINE: Zero pseudo-hash vectors or hardcoded bilingual concept tables — strictly real 1024-dim Qwen3 embeddings.
Preserves exported symbol names (`LANCE_TABLE_NAME`, `LanceProbeIndex`, `UnifiedMultilingualEmbedder`,
`build_rag_chunks_schema`) for zero-breakage compatibility with `integration_server/readonly_kb.py`.
"""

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
from collections.abc import Generator, Sequence
from typing import Any, Protocol

import httpx
import jieba
import lancedb
import pyarrow as pa
from lancedb.index import FTS
from rag_retrieval.config import DEFAULT_QUERY_INSTRUCT
from rag_retrieval.lance_store import (
    BM25_COLUMNS,
    DEFAULT_BM25_BOOSTS,
    DEFAULT_EHS_TERMS,
    ensure_offline_lance_models,
)
from rag_retrieval.llama_runtime import EMBED_DIM, Qwen3EmbeddingClient

from contracts.py.models import SearchProbeChunk

from .chemical_aliases import all_chemical_jieba_terms
from .runtime_flags import (
    CREATE_NO_WINDOW_FLAG,
    bind_process_to_kill_on_close_job,
    close_job_handle,
    force_cpu_only,
    get_retrieval_profile_override,
    normalize_openai_base_url,
    probe_nvidia_cuda_available,
    require_real_engines,
)

LANCE_TABLE_NAME = "rag_chunks"
DEFAULT_EMBED_DIM = EMBED_DIM  # 1024

_DEFAULT_GPU_LLAMA_SERVER_EXE = pathlib.Path(r"C:\RAG-Bench\models\llama-gpu\llama-server.exe")
_DEFAULT_LLAMA_SERVER_EXE = pathlib.Path(r"C:\RAG-Bench\models\llama-cpu\llama-server.exe")
_DEFAULT_TORCH_CUDA_LIB_DIR = pathlib.Path(r"C:\RAG-Bench\.train-venv\Lib\site-packages\torch\lib")
_DEFAULT_QWEN3_EMBED_GGUF = pathlib.Path(r"C:\RAG-Bench\models\Qwen3-Embedding-0.6B-Q8_0.gguf")
_DEFAULT_VENDOR_LANCE_MODELS = pathlib.Path(r"C:\RAG-Bench\exp_b2_corpus_ws\vendor\lance_models")
_FORBIDDEN_HINDSIGHT_PORTS = frozenset({8888, 8082})
_FTS_STOP_WORDS = [" ", "\t", "\n", "\r", "|", "—"]

_JIEBA_INIT_LOCK = threading.Lock()
_JIEBA_READY = False
_LANCE_ENV_LOCK = threading.RLock()


def ensure_jieba_ready() -> None:
    """Initialize Python Jieba once with `DEFAULT_EHS_TERMS` and chemical colloquial terms."""
    global _JIEBA_READY
    if _JIEBA_READY:
        return
    with _JIEBA_INIT_LOCK:
        if not _JIEBA_READY:
            jieba.initialize()
            for entry in DEFAULT_EHS_TERMS:
                parts = entry.strip().split()
                if parts:
                    jieba.add_word(parts[0], freq=int(parts[1]) if len(parts) >= 2 and parts[1].isdigit() else 50000)
            for chem_word in all_chemical_jieba_terms():
                jieba.add_word(chem_word, freq=50000)
            _JIEBA_READY = True


def resolve_lance_models_home(fallback_workspace_dir: pathlib.Path | None = None) -> pathlib.Path:
    """Resolve offline LanceDB Jieba dictionary root, prioritizing `C:\\RAG-Bench\\exp_b2_corpus_ws\\vendor\\lance_models`."""
    env_home = os.environ.get("LANCE_LANGUAGE_MODEL_HOME", "").strip()
    if env_home:
        p_env = pathlib.Path(env_home)
        if (p_env / "jieba" / "default" / "config.json").is_file():
            return p_env.resolve()

    if (_DEFAULT_VENDOR_LANCE_MODELS / "jieba" / "default" / "config.json").is_file():
        with _LANCE_ENV_LOCK:
            os.environ["LANCE_LANGUAGE_MODEL_HOME"] = str(_DEFAULT_VENDOR_LANCE_MODELS)
        return _DEFAULT_VENDOR_LANCE_MODELS

    ws = (fallback_workspace_dir or pathlib.Path.cwd()).resolve()
    return ensure_offline_lance_models(ws)


@contextlib.contextmanager
def _scoped_lance_models_env(models_dir: pathlib.Path) -> Generator[None, None, None]:
    with _LANCE_ENV_LOCK:
        os.environ["LANCE_LANGUAGE_MODEL_HOME"] = str(models_dir)
        yield


def build_rag_chunks_schema(embed_dim: int = DEFAULT_EMBED_DIM) -> pa.Schema:
    """Exact 23-column LanceDB schema 1:1 aligned with `rag_retrieval.lance_store.RAG_CHUNKS_SCHEMA`."""
    return pa.schema(
        [
            pa.field("chunk_id", pa.utf8(), nullable=False),
            pa.field("clause_id", pa.utf8(), nullable=False),
            pa.field("parent_chunk_id", pa.utf8(), nullable=True),
            pa.field("chunk_kind", pa.utf8(), nullable=False),
            pa.field("doc_id", pa.utf8(), nullable=False),
            pa.field("corpus_layer", pa.utf8(), nullable=False),
            pa.field("norm_std_code", pa.utf8(), nullable=False),
            pa.field("std_family", pa.utf8(), nullable=False),
            pa.field("version_tag", pa.utf8(), nullable=False),
            pa.field("clause_path", pa.utf8(), nullable=False),
            pa.field("anchor_uri", pa.utf8(), nullable=False),
            pa.field("effective_from", pa.int64(), nullable=False),
            pa.field("effective_to", pa.int64(), nullable=False),
            pa.field("status", pa.utf8(), nullable=False),
            pa.field("is_mandatory_bold", pa.bool_(), nullable=False),
            pa.field("deontic_level", pa.int32(), nullable=False),
            pa.field("verification_state", pa.utf8(), nullable=False),
            pa.field("text_clean", pa.utf8(), nullable=False),
            pa.field("bm25_body", pa.utf8(), nullable=False),
            pa.field("bm25_crumb", pa.utf8(), nullable=False),
            pa.field("embedding_status", pa.utf8(), nullable=False),
            pa.field("embedding_model", pa.utf8(), nullable=True),
            pa.field("dense_vec", pa.list_(pa.float32(), embed_dim), nullable=True),
        ]
    )


def _pick_free_loopback_port() -> int:
    for _ in range(16):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
            port = int(sock.getsockname()[1])
        if port not in _FORBIDDEN_HINDSIGHT_PORTS:
            return port
    raise RuntimeError("Failed to allocate a free loopback port outside reserved ports")


class ManagedLocalLlamaEmbedServer:
    """Win32 Job Object (`KILL_ON_JOB_CLOSE` + `CREATE_NO_WINDOW`) + Idle-TTL managed local `llama-server.exe`."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._proc: subprocess.Popen[bytes] | None = None
        self._job_handle: int | None = None
        self._base_url: str | None = None
        self._use_gpu: bool = False
        self._last_used_mono: float = 0.0
        self._watchdog_started = False
        self._closed_permanently = False

    @property
    def is_gpu_mode(self) -> bool:
        with self._lock:
            return self._use_gpu

    @property
    def active_pid(self) -> int | None:
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                return int(self._proc.pid)
            return None

    @staticmethod
    def _resolve_assets() -> tuple[pathlib.Path, pathlib.Path, bool]:
        gguf = pathlib.Path(os.environ.get("COMPLIANCE_RAG_EMBED_GGUF_PATH", str(_DEFAULT_QWEN3_EMBED_GGUF))).resolve()
        if not gguf.is_file():
            raise FileNotFoundError(f"Local Qwen3-Embedding-0.6B GGUF model not found: {gguf}")

        has_cuda, _ = probe_nvidia_cuda_available()
        can_use_gpu = (not force_cpu_only()) and has_cuda
        explicit_exe = os.environ.get("COMPLIANCE_RAG_LLAMA_SERVER_EXE", "").strip()
        if explicit_exe:
            exe = pathlib.Path(explicit_exe).resolve()
            if not exe.is_file():
                raise FileNotFoundError(f"Local llama-server executable not found: {exe}")
            use_gpu = can_use_gpu and ("llama-cpu" not in str(exe).lower())
            return exe, gguf, use_gpu

        if can_use_gpu and _DEFAULT_GPU_LLAMA_SERVER_EXE.is_file():
            return _DEFAULT_GPU_LLAMA_SERVER_EXE.resolve(), gguf, True

        exe = _DEFAULT_LLAMA_SERVER_EXE.resolve()
        if not exe.is_file():
            raise FileNotFoundError(f"Local llama-server executable not found: {exe}")
        return exe, gguf, False

    @staticmethod
    def _idle_ttl_sec() -> float:
        raw = os.environ.get("COMPLIANCE_RAG_EMBED_IDLE_TTL_SEC", "60").strip()
        try:
            return max(5.0, float(raw))
        except ValueError:
            return 60.0

    def ensure_started(self) -> str:
        with self._lock:
            self._last_used_mono = time.monotonic()
            if self._proc is not None and self._proc.poll() is None and self._base_url:
                return self._base_url

            self._stop_locked()
            exe, gguf, use_gpu = self._resolve_assets()
            port = _pick_free_loopback_port()
            base_url = f"http://127.0.0.1:{port}"

            raw_threads = os.environ.get("COMPLIANCE_RAG_EMBED_THREADS", "").strip()
            if raw_threads.isdigit() and int(raw_threads) > 0:
                threads = int(raw_threads)
            else:
                cpu_cnt = os.cpu_count() or 8
                threads = min(20, max(4, (cpu_cnt * 3) // 4))

            cmd = [
                str(exe),
                "-m",
                str(gguf),
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
                "--embedding",
                "--pooling",
                "last",
                "-c",
                "8192",
                "-b",
                "8192",
                "-ub",
                "8192",
                "-t",
                str(threads),
            ]
            env = os.environ.copy()
            if use_gpu:
                cmd.extend(["-ngl", "99"])
                if _DEFAULT_TORCH_CUDA_LIB_DIR.is_dir():
                    env["PATH"] = f"{_DEFAULT_TORCH_CUDA_LIB_DIR}{os.pathsep}{env.get('PATH', '')}"

            creation_flags = CREATE_NO_WINDOW_FLAG | (0x00004000 if sys.platform == "win32" else 0)
            proc = subprocess.Popen(
                cmd,
                cwd=str(exe.parent),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=env,
                creationflags=creation_flags,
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
            deadline = time.monotonic() + 25.0
            with httpx.Client(timeout=0.8, trust_env=False) as client:
                while time.monotonic() < deadline:
                    if proc.poll() is not None:
                        break
                    try:
                        resp = client.get(f"{base_url}/health")
                        if resp.status_code == 200:
                            ready = True
                            break
                    except httpx.HTTPError:
                        pass
                    time.sleep(0.08)

            if not ready:
                try:
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait(timeout=3.0)
                finally:
                    close_job_handle(job_handle)
                raise RuntimeError(f"Local llama-server failed to become healthy on {base_url}")

            self._proc = proc
            self._job_handle = job_handle
            self._base_url = base_url
            self._use_gpu = use_gpu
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
        t = threading.Thread(target=self._watchdog_loop, name="compliancerag-llama-embed-ttl", daemon=True)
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


_MANAGED_EMBED_SERVER = ManagedLocalLlamaEmbedServer()


def get_embed_backend_device() -> str:
    """Return `'cuda'` when the managed CUDA `llama-server.exe` is active/configured, else `'cpu'`."""
    try:
        _, _, use_gpu = ManagedLocalLlamaEmbedServer._resolve_assets()
        return "cuda" if use_gpu else "cpu"
    except FileNotFoundError:
        return "cpu"


def shutdown_managed_embed_server() -> None:
    """Explicitly stop the managed local `llama-server.exe` child process if active."""
    _MANAGED_EMBED_SERVER.shutdown()


atexit.register(shutdown_managed_embed_server)


class EmbeddingRulerProtocol(Protocol):
    model_name: str
    embed_dim: int
    call_count: int

    def embed_texts(self, texts: list[str]) -> list[list[float]]: ...


class UnifiedMultilingualEmbedder:
    """Real 1024-dim `Qwen3-Embedding-0.6B` embedder delegating to `rag_retrieval.llama_runtime.Qwen3EmbeddingClient`."""

    def __init__(self, embed_dim: int = DEFAULT_EMBED_DIM, endpoint_url: str | None = None) -> None:
        self.embed_dim = int(embed_dim)
        profile_override = get_retrieval_profile_override()
        self.is_lexical_only = profile_override == "cpu_lexical"

        raw_url = endpoint_url or os.environ.get("COMPLIANCE_RAG_EMBED_URL") or os.environ.get("COMPLIANCE_RAG_LLAMA_SWAP_URL")
        self.base_url = normalize_openai_base_url(raw_url)
        if self.base_url:
            for forbidden_p in _FORBIDDEN_HINDSIGHT_PORTS:
                if f":{forbidden_p}" in self.base_url:
                    raise ValueError(
                        f"Forbidden port :{forbidden_p} in embedding URL {self.base_url!r} (Hindsight VRAM ban)"
                    )

        self.model_name = "cpu_lexical_only" if self.is_lexical_only else "qwen3-embedding-0.6b"
        self.call_count = 0
        self._http_client = httpx.Client(
            timeout=120.0,
            trust_env=False,
            limits=httpx.Limits(max_connections=8, max_keepalive_connections=8, keepalive_expiry=120.0),
        )
        ensure_jieba_ready()

    def _get_client(self) -> Qwen3EmbeddingClient:
        if self.base_url:
            eff_url = self.base_url
        else:
            eff_url = _MANAGED_EMBED_SERVER.ensure_started()
            _MANAGED_EMBED_SERVER.touch()
        return Qwen3EmbeddingClient(
            base_url=eff_url,
            model=self.model_name,
            embed_dim=self.embed_dim,
            timeout_sec=120.0,
            http_client=self._http_client,
        )

    @staticmethod
    def _prepare_embed_view(text: str, max_chars: int = 2400) -> str:
        """Bound dense-embedding input length to stay safely inside Qwen3/llama-server n_ubatch (8192 tokens)
        without altering persisted full-text `body_text` or Tantivy `bm25_body`."""
        cleaned = str(text or "").strip()
        if len(cleaned) <= max_chars:
            return cleaned
        return cleaned[:max_chars]

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        """Embed document probe texts into normalized 1024-dim `Qwen3-Embedding-0.6B` vectors (no query prefix)."""
        if not texts:
            return []
        if self.is_lexical_only:
            return []
        client = self._get_client()
        self.call_count += len(texts)

        prepared = [self._prepare_embed_view(t) for t in texts]
        batches: list[list[str]] = []
        cur_batch: list[str] = []
        cur_chars = 0
        gpu_active = (not self.base_url) and _MANAGED_EMBED_SERVER.is_gpu_mode
        max_batch_items = 16 if gpu_active else 24
        batch_char_budget = 6400

        for item in prepared:
            item_len = max(1, len(item))
            if cur_batch and (len(cur_batch) >= max_batch_items or cur_chars + item_len > batch_char_budget):
                batches.append(cur_batch)
                cur_batch = []
                cur_chars = 0
            cur_batch.append(item)
            cur_chars += item_len
        if cur_batch:
            batches.append(cur_batch)

        all_vecs: list[list[float]] = []
        for b_idx, batch in enumerate(batches):
            vecs, _ = client.embed_documents(batch, batch_size=len(batch))
            if gpu_active and b_idx + 1 < len(batches):
                time.sleep(0.005)
            if vecs is None or len(vecs) != len(batch):
                # Retry one-by-one with tighter token budget before raising (never falls back to hash/zero vectors)
                single_vecs: list[list[float]] = []
                for single in batch:
                    sv, _ = client.embed_documents([self._prepare_embed_view(single, max_chars=1200)], batch_size=1)
                    if sv is None or len(sv) != 1:
                        raise RuntimeError(
                            f"Qwen3EmbeddingClient failed to compute {self.embed_dim}-dim document embeddings "
                            f"(base_url={client.base_url!r}, item_len={len(single)})"
                        )
                    single_vecs.append(sv[0])
                vecs = single_vecs
            all_vecs.extend(vecs)
            if not self.base_url:
                _MANAGED_EMBED_SERVER.touch()

        return all_vecs

    def embed_queries(
        self,
        queries: Sequence[str],
        *,
        instruct: str = DEFAULT_QUERY_INSTRUCT,
    ) -> list[list[float]]:
        """Embed user queries with `DEFAULT_QUERY_INSTRUCT` prefix into normalized 1024-dim vectors."""
        q_list = [str(q) for q in queries]
        if not q_list:
            return []
        if self.is_lexical_only:
            return []
        client = self._get_client()
        self.call_count += len(q_list)
        vecs, _ = client.embed_queries(q_list, instruct=instruct)
        if not self.base_url:
            _MANAGED_EMBED_SERVER.touch()
        if vecs is None or len(vecs) != len(q_list):
            raise RuntimeError(
                f"Qwen3EmbeddingClient failed to compute {self.embed_dim}-dim query embeddings "
                f"(base_url={client.base_url!r})"
            )
        return vecs


def _embed_query_with_ruler(embedder: Any, query: str) -> list[float] | None:
    """Support both `UnifiedMultilingualEmbedder.embed_queries` and custom test `EmbeddingRulerProtocol.embed_texts`."""
    if getattr(embedder, "is_lexical_only", False):
        return None
    embed_q_fn = getattr(embedder, "embed_queries", None)
    if callable(embed_q_fn):
        res = embed_q_fn([query])
        return res[0] if res else None
    res = embedder.embed_texts([query])
    return res[0] if res else None


class LanceProbeIndex:
    """LanceDB 1024-dim probe vector + dual-field Tantivy Jieba BM25 index."""

    def __init__(
        self,
        lance_dir: pathlib.Path | str,
        embedder: EmbeddingRulerProtocol | None = None,
    ) -> None:
        self.lance_dir = pathlib.Path(lance_dir)
        self.lance_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._lance_models_dir = resolve_lance_models_home(self.lance_dir.parent)
        self.embedder = embedder or UnifiedMultilingualEmbedder()
        self.schema = build_rag_chunks_schema(self.embedder.embed_dim)
        with _scoped_lance_models_env(self._lance_models_dir):
            self.db = lancedb.connect(str(self.lance_dir))
            self.table = self._ensure_table()

    def _get_lock(self) -> threading.RLock:
        # Compatible with ReadOnlyLanceProbeIndex which bypasses super().__init__
        lck = getattr(self, "_lock", None)
        if lck is None:
            lck = threading.RLock()
            self._lock = lck
        return lck

    def _get_models_dir(self) -> pathlib.Path:
        mdir = getattr(self, "_lance_models_dir", None)
        if mdir is None:
            mdir = resolve_lance_models_home(self.lance_dir.parent)
            self._lance_models_dir = mdir
        return mdir

    def _ensure_table(self) -> Any:
        listed = self.db.list_tables()
        existing = set(listed.tables if hasattr(listed, "tables") else listed)
        if LANCE_TABLE_NAME in existing:
            tbl = self.db.open_table(LANCE_TABLE_NAME)
            try:
                vec_field = tbl.schema.field("dense_vec")
                if hasattr(vec_field.type, "list_size") and int(vec_field.type.list_size) != int(self.embedder.embed_dim):
                    self.db.drop_table(LANCE_TABLE_NAME)
                    return self.db.create_table(LANCE_TABLE_NAME, schema=self.schema)
            except KeyError:
                pass
            return tbl
        return self.db.create_table(LANCE_TABLE_NAME, schema=self.schema)

    @property
    def table_version(self) -> int:
        try:
            return int(self.table.version)
        except (AttributeError, OSError, RuntimeError, ValueError):
            return 0

    @staticmethod
    def _esc(val: str) -> str:
        return val.replace("'", "''")

    def _indexed_fts_columns(self) -> set[str]:
        indexed: set[str] = set()
        with contextlib.suppress(AttributeError, OSError, RuntimeError, ValueError):
            for idx in self.table.list_indices():
                idx_type = getattr(idx, "index_type", None) or (idx.get("index_type") if isinstance(idx, dict) else None)
                cols = getattr(idx, "columns", None) or (idx.get("columns") if isinstance(idx, dict) else [])
                if str(idx_type).upper() == "FTS":
                    indexed.update(str(c) for c in cols)
        return indexed

    def _ensure_fts_and_optimize_locked(self) -> None:
        if self.table.count_rows() == 0:
            return
        models_dir = self._get_models_dir()
        desired = ["text_clean", *BM25_COLUMNS]
        already = self._indexed_fts_columns()
        missing = [c for c in desired if c not in already]
        with _scoped_lance_models_env(models_dir):
            if missing:
                fts_cfg = FTS(
                    base_tokenizer="jieba/default",
                    with_position=True,
                    max_token_length=128,
                    remove_stop_words=True,
                    custom_stop_words=list(_FTS_STOP_WORDS),
                )
                for col in missing:
                    self.table.create_index(col, config=fts_cfg)
            self.table.optimize()

    def upsert_probes(self, probes: list[SearchProbeChunk], *, precomputed_only: bool = False) -> int:
        if not probes:
            return 0
        is_lex_only = bool(getattr(self.embedder, "is_lexical_only", False))
        need_idx = [i for i, p in enumerate(probes) if p.dense_vec is None and not precomputed_only and not is_lex_only]
        if need_idx:
            vecs = self.embedder.embed_texts([probes[i].text_clean for i in need_idx])
            if len(vecs) != len(need_idx):
                raise RuntimeError(f"Embedder returned {len(vecs)} vectors for {len(need_idx)} probes")
            for idx_pos, vec in zip(need_idx, vecs, strict=True):
                probes[idx_pos].dense_vec = vec
                probes[idx_pos].embedding_status = "READY"
                probes[idx_pos].embedding_model = self.embedder.model_name
        else:
            for p in probes:
                if p.dense_vec is None:
                    p.embedding_status = "PENDING"
                    p.embedding_model = None

        chunk_ids = ", ".join(f"'{self._esc(p.chunk_id)}'" for p in probes)
        rows = [
            {
                "chunk_id": p.chunk_id,
                "clause_id": p.clause_id,
                "parent_chunk_id": p.parent_chunk_id,
                "chunk_kind": p.chunk_kind,
                "doc_id": p.doc_id,
                "corpus_layer": p.corpus_layer,
                "norm_std_code": p.norm_std_code,
                "std_family": p.std_family,
                "version_tag": p.version_tag,
                "clause_path": p.clause_path,
                "anchor_uri": p.anchor_uri,
                "effective_from": int(p.effective_from),
                "effective_to": int(p.effective_to),
                "status": p.status,
                "is_mandatory_bold": bool(p.is_mandatory_bold),
                "deontic_level": int(p.deontic_level),
                "verification_state": p.verification_state,
                "text_clean": p.text_clean,
                "bm25_body": p.bm25_body or p.text_clean,
                "bm25_crumb": p.bm25_crumb,
                "embedding_status": p.embedding_status,
                "embedding_model": p.embedding_model,
                "dense_vec": p.dense_vec,
            }
            for p in probes
        ]
        with self._get_lock():
            self.table.delete(f"chunk_id IN ({chunk_ids})")
            self.table.add(pa.Table.from_pylist(rows, schema=self.schema), on_bad_vectors="null")
            self._ensure_fts_and_optimize_locked()
        return len(rows)

    def replace_clause_probes(self, clause_id: str, new_probes: list[SearchProbeChunk]) -> int:
        with self._get_lock():
            self.table.delete(f"clause_id = '{self._esc(clause_id)}'")
            return self.upsert_probes(new_probes)

    def update_clause_status_scalar_only(self, clause_id: str, new_status: str) -> None:
        """Update status scalar in LanceDB with ZERO embedding recomputation."""
        with self._get_lock():
            self.table.update(where=f"clause_id = '{self._esc(clause_id)}'", values={"status": new_status})

    def delete_doc_probes(self, doc_id: str) -> None:
        with self._get_lock():
            self.table.delete(f"doc_id = '{self._esc(doc_id)}'")
            if self.table.count_rows() > 0:
                with _scoped_lance_models_env(self._get_models_dir()):
                    self.table.optimize()

    def has_embedded_rows(self) -> bool:
        if self.table.count_rows() == 0:
            return False
        try:
            arrow_meta = self.table.to_lance().to_table(columns=["embedding_status"])
            statuses = set(arrow_meta.column("embedding_status").to_pylist())
            return bool(statuses & {"EMBEDDED", "READY"})
        except (AttributeError, OSError, RuntimeError, ValueError):
            return True

    def vector_search(
        self,
        query: str,
        *,
        limit: int = 30,
        include_superseded: bool = False,
    ) -> list[dict[str, Any]]:
        if self.table.count_rows() == 0 or getattr(self.embedder, "is_lexical_only", False):
            return []
        if not self.has_embedded_rows():
            return []
        qvec = _embed_query_with_ruler(self.embedder, query)
        if not qvec:
            return []
        q = self.table.search(qvec, vector_column_name="dense_vec").metric("cosine")
        where_parts = ["embedding_status IN ('READY', 'EMBEDDED')"]
        if not include_superseded:
            where_parts.append("status = 'ACTIVE'")
        q = q.where(" AND ".join(where_parts), prefilter=True)
        results: list[dict[str, Any]] = q.limit(max(1, int(limit))).to_list()
        for r in results:
            dist = float(r.get("_distance", 1.0))
            r["dense_score"] = max(0.0, 1.0 - dist)
        return results

    def bm25_search(
        self,
        query_terms: Sequence[str] | str,
        *,
        crumb_boost: float = 0.5,
        limit: int = 40,
        include_superseded: bool = False,
    ) -> list[dict[str, Any]]:
        """Dual-field LanceDB Tantivy Jieba BM25 search over `bm25_body` + `bm25_crumb` (`MultiMatchQuery`)."""
        if self.table.count_rows() == 0 or int(limit) <= 0:
            return []
        if isinstance(query_terms, str):
            terms = [t.strip() for t in query_terms.split() if t.strip()]
        else:
            terms = [str(t).strip() for t in query_terms if str(t).strip()]
        if not terms:
            return []

        query_str = " ".join(terms)
        where_expr = None if include_superseded else "status = 'ACTIVE'"
        models_dir = self._get_models_dir()
        indexed_cols = self._indexed_fts_columns()
        boosts = {
            "bm25_body": float(DEFAULT_BM25_BOOSTS.get("bm25_body", 1.0)),
            "bm25_crumb": float(crumb_boost),
        }

        if not set(BM25_COLUMNS).issubset(indexed_cols):
            # Read-only handle cannot build index; if writable, self-heal once
            if type(self) is LanceProbeIndex:
                with self._get_lock():
                    self._ensure_fts_and_optimize_locked()
                indexed_cols = self._indexed_fts_columns()
            if not set(BM25_COLUMNS).issubset(indexed_cols):
                if "text_clean" in indexed_cols:
                    with _scoped_lance_models_env(models_dir):
                        q = self.table.search(query_str, query_type="fts", fts_columns="text_clean")
                        if where_expr:
                            q = q.where(where_expr, prefilter=True)
                        return q.limit(int(limit)).to_list()
                if require_real_engines():
                    raise RuntimeError("LanceDB Tantivy FTS index missing on bm25_body/bm25_crumb")
                return []

        active_cols = [(c, boosts[c]) for c in BM25_COLUMNS if boosts.get(c, 0.0) > 0.0]
        try:
            from lancedb.query import FullTextOperator, MultiMatchQuery

            mmq = MultiMatchQuery(
                query_str,
                columns=[c for c, _ in active_cols],
                boosts=[w for _, w in active_cols],
                operator=FullTextOperator.OR,
            )
            with _scoped_lance_models_env(models_dir):
                q = self.table.search(mmq, query_type="fts")
                if where_expr:
                    q = q.where(where_expr, prefilter=True)
                return q.limit(int(limit)).to_list()
        except Exception:
            if require_real_engines():
                raise
            # Deterministic per-column FTS RRF fallback
            per_limit = max(int(limit) * 2, 40)
            rrf_scores: dict[str, float] = {}
            rows_by_id: dict[str, dict[str, Any]] = {}
            with _scoped_lance_models_env(models_dir):
                for col, weight in active_cols:
                    q = self.table.search(query_str, query_type="fts", fts_columns=col)
                    if where_expr:
                        q = q.where(where_expr, prefilter=True)
                    for rk, row in enumerate(q.limit(per_limit).to_list(), start=1):
                        cid = str(row.get("chunk_id") or "")
                        if not cid:
                            continue
                        rows_by_id.setdefault(cid, dict(row))
                        rrf_scores[cid] = rrf_scores.get(cid, 0.0) + weight / (60.0 + rk)
            ordered = sorted(rrf_scores, key=lambda cid: -rrf_scores[cid])[: int(limit)]
            out: list[dict[str, Any]] = []
            for cid in ordered:
                r = rows_by_id[cid]
                r["_score"] = rrf_scores[cid]
                out.append(r)
            return out
