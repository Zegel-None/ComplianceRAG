# SPDX-License-Identifier: MIT
"""SQLite ephemeral_sandbox.db store with strict kb_store physical isolation and TTL physical erasure."""

from __future__ import annotations

import json
import pathlib
import sqlite3
import threading
import time
import uuid
from collections.abc import Callable
from typing import Any

from contracts.py.enums import AuditReviewMode, SubmissionKind

from .slicer import ParsedDraftSlice

_REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
_SCHEMA_PATH = _REPO_ROOT / "contracts" / "sql" / "schema_ephemeral.sql"


def _assert_not_kb_store(db_path: str | pathlib.Path) -> None:
    raw = str(db_path).strip()
    if raw == ":memory:":
        return
    name = pathlib.Path(raw).name.lower()
    if "kb_store" in name:
        raise PermissionError(
            f"PHYSICAL_ISOLATION_VIOLATION: Track B sandbox is forbidden from opening permanent {name!r}"
        )


class EphemeralSandboxStore:
    """Isolated session sandbox store backed strictly by schema_ephemeral.sql."""

    def __init__(
        self,
        db_path: str | pathlib.Path = ":memory:",
        *,
        default_ttl_seconds: int = 86400,
        clock: Callable[[], int] | None = None,
    ) -> None:
        _assert_not_kb_store(db_path)
        self._db_path = str(db_path)
        self.default_ttl_seconds = max(1, int(default_ttl_seconds))
        self._clock: Callable[[], int] = clock or (lambda: int(time.time()))
        if self._db_path != ":memory:":
            pathlib.Path(self._db_path).parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self._conn = sqlite3.connect(self._db_path, timeout=15.0, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self.lock:
            ddl = _SCHEMA_PATH.read_text(encoding="utf-8")
            self._conn.executescript(ddl)
            self._conn.execute("PRAGMA busy_timeout = 15000;")
            self._conn.execute("PRAGMA foreign_keys = ON;")
            self._conn.execute("PRAGMA secure_delete = ON;")
            self._conn.commit()

    def now(self) -> int:
        return int(self._clock())

    def close(self) -> None:
        with self.lock:
            self._conn.close()

    def get_status(self) -> dict[str, Any]:
        """Read-only active sandbox session/doc/slice counters & nearest expiry timestamp (zero VACUUM)."""
        now_ts = self.now()
        with self.lock:
            doc_agg = self._conn.execute(
                "SELECT COUNT(DISTINCT session_id) AS session_count, "
                "COUNT(*) AS doc_count, "
                "MIN(expires_at) AS nearest_expire_ts "
                "FROM ephemeral_docs WHERE expires_at > ?",
                (now_ts,),
            ).fetchone()
            slice_row = self._conn.execute(
                "SELECT COUNT(*) AS slice_count FROM ephemeral_slices s "
                "JOIN ephemeral_docs d ON s.ephemeral_doc_id = d.ephemeral_doc_id "
                "WHERE d.expires_at > ?",
                (now_ts,),
            ).fetchone()
        doc_count = int(doc_agg["doc_count"] or 0) if doc_agg else 0
        return {
            "session_count": int(doc_agg["session_count"] or 0) if doc_agg else 0,
            "doc_count": doc_count,
            "slice_count": int(slice_row["slice_count"] or 0) if slice_row else 0,
            "nearest_expire_ts": int(doc_agg["nearest_expire_ts"]) if (doc_agg and doc_count > 0 and doc_agg["nearest_expire_ts"] is not None) else None,
            "ttl_seconds": self.default_ttl_seconds,
        }

    def purge_expired_or_all(self, force_all: bool = False) -> int:
        """Physically erase expired (or all) draft docs, slices, and cascaded ledgers."""
        with self.lock:
            if self._conn.in_transaction:
                self._conn.commit()
            self._conn.execute("PRAGMA foreign_keys = ON;")
            self._conn.execute("PRAGMA secure_delete = ON;")
            if force_all:
                cur = self._conn.execute("DELETE FROM ephemeral_docs")
            else:
                cur = self._conn.execute("DELETE FROM ephemeral_docs WHERE expires_at <= ?", (self.now(),))
            deleted = cur.rowcount if cur.rowcount and cur.rowcount > 0 else 0
            self._conn.commit()
            if deleted > 0 and self._db_path != ":memory:":
                if self._conn.in_transaction:
                    self._conn.commit()
                self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
                self._conn.execute("VACUUM;")
            return deleted

    def extend_doc_expiry(self, ephemeral_doc_id: str, min_expires_at: int) -> int:
        """Extend an ephemeral document's expires_at so it is at least min_expires_at."""
        target_exp = int(min_expires_at)
        with self.lock:
            self._conn.execute(
                "UPDATE ephemeral_docs SET expires_at = CASE WHEN expires_at < ? THEN ? ELSE expires_at END "
                "WHERE ephemeral_doc_id = ?",
                (target_exp, target_exp, ephemeral_doc_id),
            )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT expires_at FROM ephemeral_docs WHERE ephemeral_doc_id = ?",
                (ephemeral_doc_id,),
            ).fetchone()
            return int(row["expires_at"]) if row else target_exp

    def insert_doc_and_slices(
        self,
        *,
        session_id: str,
        filename: str,
        file_sha256: str,
        review_mode: AuditReviewMode,
        submission_kind: SubmissionKind,
        target_corp_doc_id: str | None,
        slices: list[ParsedDraftSlice],
        ttl_seconds: int | None = None,
    ) -> dict[str, Any]:
        ts = self.now()
        exp = ts + (self.default_ttl_seconds if ttl_seconds is None else max(1, int(ttl_seconds)))
        doc_id = f"edoc_{uuid.uuid4().hex[:12]}"
        with self.lock:
            self._conn.execute(
                "INSERT INTO ephemeral_docs (ephemeral_doc_id, session_id, filename, file_sha256, "
                "review_mode, submission_kind, target_corp_doc_id, created_at, expires_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    doc_id,
                    session_id,
                    filename,
                    file_sha256,
                    review_mode.value,
                    submission_kind.value,
                    target_corp_doc_id,
                    ts,
                    exp,
                ),
            )
            for sl in slices:
                slice_id = f"{doc_id}::s{sl.seq_no:04d}"
                self._conn.execute(
                    "INSERT INTO ephemeral_slices (slice_id, ephemeral_doc_id, seq_no, chapter_label, "
                    "locator_type, locator_json, slice_text, mentioned_docs_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        slice_id,
                        doc_id,
                        sl.seq_no,
                        sl.chapter_label,
                        sl.locator_type,
                        json.dumps(sl.locator, ensure_ascii=False),
                        sl.slice_text,
                        json.dumps(sl.mentioned_docs, ensure_ascii=False),
                    ),
                )
            self._conn.commit()
        return {"ephemeral_doc_id": doc_id, "created_at": ts, "expires_at": exp, "slice_count": len(slices)}

    def get_doc(self, ephemeral_doc_id: str) -> dict[str, Any] | None:
        now_ts = self.now()
        with self.lock:
            row = self._conn.execute(
                "SELECT * FROM ephemeral_docs WHERE ephemeral_doc_id = ? AND expires_at > ?",
                (ephemeral_doc_id, now_ts),
            ).fetchone()
        return dict(row) if row else None

    def list_slices_for_docs(self, doc_ids: list[str]) -> list[dict[str, Any]]:
        if not doc_ids:
            return []
        now_ts = self.now()
        out: list[dict[str, Any]] = []
        with self.lock:
            for did in doc_ids:
                rows = self._conn.execute(
                    "SELECT s.* FROM ephemeral_slices s "
                    "JOIN ephemeral_docs d ON s.ephemeral_doc_id = d.ephemeral_doc_id "
                    "WHERE s.ephemeral_doc_id = ? AND d.expires_at > ? "
                    "ORDER BY s.seq_no ASC",
                    (did, now_ts),
                ).fetchall()
                for r in rows:
                    out.append(
                        {
                            "slice_id": r["slice_id"],
                            "ephemeral_doc_id": r["ephemeral_doc_id"],
                            "seq_no": r["seq_no"],
                            "chapter_label": r["chapter_label"],
                            "locator_type": r["locator_type"],
                            "locator": json.loads(r["locator_json"]),
                            "slice_text": r["slice_text"],
                            "mentioned_docs": json.loads(r["mentioned_docs_json"]),
                        }
                    )
        return out

    def _decode_ledger_row(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "ledger_id": row["ledger_id"],
            "session_id": row["session_id"],
            "root_ephemeral_doc_id": row["root_ephemeral_doc_id"],
            "confirmed_premises": json.loads(row["confirmed_premises_json"]),
            "findings": json.loads(row["findings_json"]),
            "verified_corp_docs": json.loads(row["verified_corp_docs_json"]),
            "missing_doc_branches": json.loads(row["missing_doc_branches_json"]),
            "updated_at": row["updated_at"],
        }

    def insert_ledger(
        self,
        *,
        ledger_id: str,
        session_id: str,
        root_ephemeral_doc_id: str,
        confirmed_premises: dict[str, Any],
        findings: list[dict[str, Any]],
        verified_corp_docs: list[dict[str, Any]],
        missing_doc_branches: list[dict[str, Any]],
    ) -> dict[str, Any]:
        ts = self.now()
        with self.lock:
            self._conn.execute(
                "INSERT INTO audit_handoff_ledger (ledger_id, session_id, root_ephemeral_doc_id, "
                "confirmed_premises_json, findings_json, verified_corp_docs_json, missing_doc_branches_json, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    ledger_id,
                    session_id,
                    root_ephemeral_doc_id,
                    json.dumps(confirmed_premises, ensure_ascii=False),
                    json.dumps(findings, ensure_ascii=False),
                    json.dumps(verified_corp_docs, ensure_ascii=False),
                    json.dumps(missing_doc_branches, ensure_ascii=False),
                    ts,
                ),
            )
            self._conn.commit()
            out = self.get_ledger(ledger_id)
        if out is None:
            raise RuntimeError(f"Ledger missing after insert: {ledger_id!r}")
        return out

    def get_ledger(self, ledger_id: str) -> dict[str, Any] | None:
        now_ts = self.now()
        with self.lock:
            row = self._conn.execute(
                "SELECT l.* FROM audit_handoff_ledger l "
                "JOIN ephemeral_docs d ON l.root_ephemeral_doc_id = d.ephemeral_doc_id "
                "WHERE l.ledger_id = ? AND d.expires_at > ?",
                (ledger_id, now_ts),
            ).fetchone()
        return self._decode_ledger_row(row) if row else None

    def list_session_ledgers(self, session_id: str) -> list[dict[str, Any]]:
        now_ts = self.now()
        with self.lock:
            rows = self._conn.execute(
                "SELECT l.* FROM audit_handoff_ledger l "
                "JOIN ephemeral_docs d ON l.root_ephemeral_doc_id = d.ephemeral_doc_id "
                "WHERE l.session_id = ? AND d.expires_at > ? "
                "ORDER BY l.updated_at DESC, l.rowid DESC",
                (session_id, now_ts),
            ).fetchall()
        return [self._decode_ledger_row(r) for r in rows]

    def save_ledger(
        self,
        ledger_id: str,
        *,
        confirmed_premises: dict[str, Any],
        findings: list[dict[str, Any]],
        verified_corp_docs: list[dict[str, Any]],
        missing_doc_branches: list[dict[str, Any]],
    ) -> dict[str, Any]:
        ts = self.now()
        with self.lock:
            cur = self._conn.execute(
                "UPDATE audit_handoff_ledger SET confirmed_premises_json = ?, findings_json = ?, "
                "verified_corp_docs_json = ?, missing_doc_branches_json = ?, updated_at = ? "
                "WHERE ledger_id = ? AND EXISTS ("
                "SELECT 1 FROM ephemeral_docs d "
                "WHERE d.ephemeral_doc_id = audit_handoff_ledger.root_ephemeral_doc_id AND d.expires_at > ?"
                ")",
                (
                    json.dumps(confirmed_premises, ensure_ascii=False),
                    json.dumps(findings, ensure_ascii=False),
                    json.dumps(verified_corp_docs, ensure_ascii=False),
                    json.dumps(missing_doc_branches, ensure_ascii=False),
                    ts,
                    ledger_id,
                    ts,
                ),
            )
            if cur.rowcount == 0:
                raise KeyError(f"Ledger not found or expired: {ledger_id!r}")
            self._conn.commit()
            out = self.get_ledger(ledger_id)
        if out is None:
            raise RuntimeError(f"Ledger missing after update: {ledger_id!r}")
        return out
