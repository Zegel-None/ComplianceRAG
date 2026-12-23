# SPDX-License-Identifier: MIT
"""Physically read-only view of kb_store for the MCP side.

The MCP tool facade (Track B) only needs `search_kb`. Instead of handing it the writable
`CoreKbService`, the integration layer builds a separate search stack on top of:
  * a SQLite connection opened with `mode=ro` (any write raises `sqlite3.OperationalError`), and
  * a LanceDB handle that only *opens* the existing probe table (never creates/mutates it).
Every other `CoreKbProtocol` method raises `PermissionError`.
"""

from __future__ import annotations

import asyncio
import contextlib
import datetime
import pathlib
import sqlite3
import threading
from collections.abc import Generator
from typing import Any, NoReturn

import lancedb

from contracts.py.enums import BackupExportScope
from contracts.py.models import (
    BatchIngestRequest,
    IngestJobStatus,
    OcrAnomalyItem,
    SearchKbRequest,
    SearchKbResponse,
)
from packages.track_a_core_kb.bridges.gpu_rerank_bridge import (
    shutdown_managed_rerank_server,
)
from packages.track_a_core_kb.lance_index import (
    LANCE_TABLE_NAME,
    LanceProbeIndex,
    UnifiedMultilingualEmbedder,
    _scoped_lance_models_env,
    build_rag_chunks_schema,
    resolve_lance_models_home,
    shutdown_managed_embed_server,
)
from packages.track_a_core_kb.search import HybridKbSearchEngine
from packages.track_a_core_kb.sqlite_kb import SqliteKbStore


class KbNotInitializedError(RuntimeError):
    """kb_store.db / LanceDB table does not exist yet (start the server once to initialize)."""


class ReadOnlySqliteKbStore(SqliteKbStore):
    """SqliteKbStore opening short-lived independent `mode=ro` URI connections per search request."""

    def __init__(self, db_path: pathlib.Path | str) -> None:
        self.db_path = pathlib.Path(db_path)
        if not self.db_path.exists():
            raise KbNotInitializedError(f"kb_store not found: {self.db_path}")
        self._uri = f"{self.db_path.resolve().as_uri()}?mode=ro"
        self._base_lock = threading.RLock()
        self._local = threading.local()
        self._base_conn = self._open_ro_conn()

    def _open_ro_conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._uri, uri=True, timeout=15.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only = ON;")
        conn.execute("PRAGMA busy_timeout = 15000;")
        return conn

    @property
    def conn(self) -> sqlite3.Connection:  # type: ignore[override]
        ephemeral = getattr(self._local, "conn", None)
        return ephemeral if ephemeral is not None else self._base_conn

    @property
    def lock(self) -> threading.RLock:
        ephemeral_lock = getattr(self._local, "lock", None)
        return ephemeral_lock if ephemeral_lock is not None else self._base_lock

    @contextlib.contextmanager
    def ephemeral_connection(self) -> Generator[sqlite3.Connection]:
        conn = self._open_ro_conn()
        prev_conn = getattr(self._local, "conn", None)
        prev_lock = getattr(self._local, "lock", None)
        self._local.conn = conn
        self._local.lock = threading.RLock()
        try:
            yield conn
        finally:
            self._local.conn = prev_conn
            self._local.lock = prev_lock
            conn.close()

    def close(self) -> None:
        with self._base_lock:
            self._base_conn.close()


class ReadOnlyLanceProbeIndex(LanceProbeIndex):
    """Opens the existing 1024-dim `rag_chunks` table only; always reads the latest committed version."""

    def __init__(self, lance_dir: pathlib.Path | str) -> None:
        self.lance_dir = pathlib.Path(lance_dir)
        if not self.lance_dir.exists():
            raise KbNotInitializedError(f"LanceDB dir not found: {self.lance_dir}")
        self._lock = threading.RLock()
        self._lance_models_dir = resolve_lance_models_home(self.lance_dir.parent)
        self.embedder = UnifiedMultilingualEmbedder()
        self.schema = build_rag_chunks_schema(self.embedder.embed_dim)
        with _scoped_lance_models_env(self._lance_models_dir):
            self.db = lancedb.connect(str(self.lance_dir), read_consistency_interval=datetime.timedelta(0))
            self.table = self._ensure_table()

    def _ensure_table(self) -> Any:
        listed = self.db.list_tables()
        existing = set(listed.tables if hasattr(listed, "tables") else listed)
        if LANCE_TABLE_NAME not in existing:
            raise KbNotInitializedError(f"LanceDB table {LANCE_TABLE_NAME!r} not found in {self.lance_dir}")
        tbl = self.db.open_table(LANCE_TABLE_NAME)
        vec_field = tbl.schema.field("dense_vec")
        if hasattr(vec_field.type, "list_size") and int(vec_field.type.list_size) != int(self.embedder.embed_dim):
            raise KbNotInitializedError(
                f"LanceDB table {LANCE_TABLE_NAME!r} vector dim {vec_field.type.list_size} != expected {self.embedder.embed_dim}"
            )
        return tbl

    def upsert_probes(self, *_: Any, **__: Any) -> NoReturn:
        raise PermissionError("MCP read-only KB view cannot write LanceDB probes")

    def replace_clause_probes(self, *_: Any, **__: Any) -> NoReturn:
        raise PermissionError("MCP read-only KB view cannot replace LanceDB probes")

    def delete_doc_probes(self, *_: Any, **__: Any) -> NoReturn:
        raise PermissionError("MCP read-only KB view cannot delete LanceDB probes")

    def update_clause_status_scalar_only(self, *_: Any, **__: Any) -> NoReturn:
        raise PermissionError("MCP read-only KB view cannot flip LanceDB status")


_READ_ONLY_MSG = "MCP side is strictly read-only against kb_store.db (use the local workbench for {op})"


class ReadOnlyCoreKb:
    """CoreKbProtocol implementation that only serves `search_kb`; all mutations are refused."""

    def __init__(self, db_path: pathlib.Path | str, lance_dir: pathlib.Path | str, *, workbench_port: int = 18765) -> None:
        self.kb = ReadOnlySqliteKbStore(db_path)
        try:
            self.lance = ReadOnlyLanceProbeIndex(lance_dir)
        except Exception:
            self.kb.close()
            raise
        self.searcher = HybridKbSearchEngine(self.kb, self.lance, workbench_port=workbench_port)

    def close(self) -> None:
        shutdown_managed_embed_server()
        shutdown_managed_rerank_server()
        self.kb.close()

    def get_document_meta(self, doc_id: str) -> dict[str, Any] | None:
        """Read-only lookup of a document's metadata row (e.g., source_file_path for SELF_RULE_REVISION redline)."""
        with self.kb.ephemeral_connection() as conn:
            row = conn.execute("SELECT * FROM documents WHERE doc_id = ?", (doc_id,)).fetchone()
            return dict(row) if row is not None else None

    async def search_kb(self, req: SearchKbRequest) -> SearchKbResponse:
        def _run_ro_search() -> SearchKbResponse:
            with self.kb.ephemeral_connection():
                return self.searcher.search(req)

        return await asyncio.to_thread(_run_ro_search)

    async def start_batch_ingest(self, req: BatchIngestRequest) -> IngestJobStatus:
        raise PermissionError(_READ_ONLY_MSG.format(op="batch ingest"))

    async def get_ingest_job(self, job_id: str) -> IngestJobStatus:
        raise PermissionError(_READ_ONLY_MSG.format(op="ingest jobs"))

    async def list_ocr_anomalies(self, only_pending: bool = True) -> list[OcrAnomalyItem]:
        raise PermissionError(_READ_ONLY_MSG.format(op="OCR review"))

    async def apply_hotfix(
        self, clause_id_or_anchor_uri: str, op_type: str, patched_text: str, crop_bbox: list[float] | None = None
    ) -> dict[str, Any]:
        raise PermissionError(_READ_ONLY_MSG.format(op="hotfix"))

    async def export_backup(self, scope: BackupExportScope, enterprise_id: str | None) -> tuple[str, bytes]:
        raise PermissionError(_READ_ONLY_MSG.format(op="backup export"))
