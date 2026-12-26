# SPDX-License-Identifier: MIT
"""CoreKbService: complete `CoreKbProtocol` implementation & Workbench KB lifecycle gateway (zero `pymupdf`)."""

from __future__ import annotations

import asyncio
import concurrent.futures
import json
import mimetypes
import os
import pathlib
import re
import shutil
import threading
import time
import zipfile
from typing import Any, Literal

from contracts.api.routes_stub import (
    BookmarkNoteUpsertRequest,
    EnterpriseUpsertRequest,
    HotfixRequest,
    ReaderLookupResponse,
)
from contracts.py.enums import BackupExportScope, ValidityStatus
from contracts.py.models import (
    BatchIngestRequest,
    IngestJobStatus,
    OcrAnomalyItem,
    SearchKbRequest,
    SearchKbResponse,
)

from .adapters import AdapterRegistry, build_default_adapter_registry
from .backup import export_kb_backup_zip, restore_kb_backup_zip
from .bridges.gpu_rerank_bridge import shutdown_managed_rerank_server
from .bridges.ocr_worker_bridge import extract_or_reconstruct_page_preview
from .hotfix import InPlaceHotfixEngine
from .ingest import BatchIngestEngine, render_pdf_bbox_png_pdfium
from .lance_index import (
    EmbeddingRulerProtocol,
    LanceProbeIndex,
    shutdown_managed_embed_server,
)
from .search import HybridKbSearchEngine
from .sqlite_kb import SqliteKbStore
from .twin_manifest import build_doc_twin_manifest, sync_twin_manifest_box_state

_FALLBACK_PDF_BYTES = (
    b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
    b"2 0 obj<</Type/Pages/Kids[]/Count 0>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF"
)
_FALLBACK_PNG_BYTES = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
    b"\x00\x00\x03\x01\x01\x00\xc9\xfe\x92\xef\x00\x00\x00\x00IEND\xaeB`\x82"
)


class CoreKbService:
    """Track A full `CoreKbProtocol` + Workbench KB lifecycle implementation."""

    def __init__(
        self,
        workspace_dir: pathlib.Path | str,
        *,
        db_filename: str = "kb_store.db",
        lance_dirname: str = "lance_store",
        embedder: EmbeddingRulerProtocol | None = None,
        registry: AdapterRegistry | None = None,
        workbench_port: int = 18765,
    ) -> None:
        self.workspace_dir = pathlib.Path(workspace_dir)
        self.workspace_dir.mkdir(parents=True, exist_ok=True)
        self.kb = SqliteKbStore(self.workspace_dir / db_filename)
        self.lance = LanceProbeIndex(self.workspace_dir / lance_dirname, embedder=embedder)
        self.registry = registry or build_default_adapter_registry()
        self.ingestor = BatchIngestEngine(
            self.kb, self.lance, self.registry, vault_dir=self.workspace_dir / "vault"
        )
        self.searcher = HybridKbSearchEngine(self.kb, self.lance, workbench_port=workbench_port)
        self.hotfixer = InPlaceHotfixEngine(self.kb, self.lance)
        self._ingest_executor = concurrent.futures.ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="compliancerag-ingest"
        )
        self._job_events: dict[str, threading.Event] = {}
        self._job_events_lock = threading.Lock()

    def close(self) -> None:
        self._ingest_executor.shutdown(wait=True, cancel_futures=False)
        self.ingestor.close()
        shutdown_managed_embed_server()
        shutdown_managed_rerank_server()
        self.kb.close()

    # --- CoreKbProtocol primary contract methods ---

    async def start_batch_ingest(self, req: BatchIngestRequest) -> IngestJobStatus:
        job_id, files = self.ingestor.create_job(req)
        done_evt = threading.Event()
        with self._job_events_lock:
            self._job_events[job_id] = done_evt

        def _worker() -> IngestJobStatus:
            try:
                return self.ingestor.execute_job(job_id, files, req)
            finally:
                done_evt.set()

        loop = asyncio.get_running_loop()
        fut = loop.run_in_executor(self._ingest_executor, _worker)
        fut.add_done_callback(lambda f: f.exception() if not f.cancelled() else None)

        from .bridges.ocr_worker_bridge import get_ocr_backend

        default_wait = "180000" if get_ocr_backend() == "paddleocr_vl_1_8" else "25000"
        raw_ms = os.environ.get("COMPLIANCE_RAG_INGEST_SYNC_WAIT_MS", default_wait).strip()
        wait_ms = int(raw_ms) if raw_ms else int(default_wait)
        grace_sec = max(0.0, wait_ms / 1000.0)
        if grace_sec > 0.0:
            try:
                return await asyncio.wait_for(asyncio.shield(fut), timeout=grace_sec)
            except TimeoutError:
                return await self.get_ingest_job(job_id)
        return await self.get_ingest_job(job_id)

    async def wait_for_job(self, job_id: str, timeout: float | None = None) -> IngestJobStatus:
        with self._job_events_lock:
            evt = self._job_events.get(job_id)
        if evt is not None and not evt.is_set():
            finished = await asyncio.to_thread(evt.wait, timeout)
            if not finished:
                raise TimeoutError(f"Timed out waiting for ingest job {job_id}")
        return await self.get_ingest_job(job_id)

    async def get_ingest_job(self, job_id: str) -> IngestJobStatus:
        return self.ingestor.get_job_status(job_id)

    async def list_ocr_anomalies(self, only_pending: bool = True) -> list[OcrAnomalyItem]:
        sql = (
            "SELECT q.*, COALESCE(d.title, '') AS doc_title "
            "FROM quality_alerts q LEFT JOIN documents d ON q.doc_id = d.doc_id "
        )
        if only_pending:
            sql += "WHERE q.review_status = 'PENDING' "
        sql += "ORDER BY q.severity_score DESC, q.page_no ASC, q.alert_id ASC"
        with self.kb.lock:
            rows = self.kb.conn.execute(sql).fetchall()
        out: list[OcrAnomalyItem] = []
        for r in rows:
            try:
                ext = json.loads(str(r["extensions_json"] or "{}"))
            except ValueError:
                ext = {}
            if not isinstance(ext, dict):
                ext = {}
            out.append(
                OcrAnomalyItem(
                    alert_id=str(r["alert_id"]),
                    doc_id=str(r["doc_id"]),
                    doc_title=str(r["doc_title"]),
                    owner_clause_id=r["owner_clause_id"],
                    owner_table_id=r["owner_table_id"],
                    page_no=max(1, int(r["page_no"] or 1)),
                    reason=str(r["reason"]),
                    suspect_text=str(r["suspect_text"] or ""),
                    confidence_score=float(r["confidence_score"] or 0.0),
                    severity_score=float(r["severity_score"] or 0.5),
                    diagnostic_detail=str(r["diagnostic_detail"] or ""),
                    bbox=json.loads(str(r["bbox_json"] or "[]")),
                    raw_crop_image_rel_path=str(r["raw_crop_image_rel_path"] or ""),
                    review_status=r["review_status"],
                    extensions=ext,
                    alt_candidates=ext.get("alt_candidates") or {},
                    qa_state=ext.get("qa_state") or (
                        "DOUBT_PENDING" if r["review_status"] == "PENDING" else "HUMAN_VERIFIED"
                    ),
                )
            )
        return out

    async def search_kb(self, req: SearchKbRequest) -> SearchKbResponse:
        return self.searcher.search(req)

    async def apply_hotfix(
        self,
        clause_id_or_anchor_uri: str | HotfixRequest,
        op_type: str = "TEXT_FIX",
        patched_text: str = "",
        crop_bbox: list[float] | None = None,
    ) -> dict[str, Any]:
        if isinstance(clause_id_or_anchor_uri, HotfixRequest):
            key = clause_id_or_anchor_uri.clause_id or clause_id_or_anchor_uri.anchor_uri
            return self.hotfixer.apply(
                key,
                op_type=clause_id_or_anchor_uri.op_type,
                patched_text=clause_id_or_anchor_uri.patched_text,
                crop_bbox=clause_id_or_anchor_uri.crop_bbox,
                operator_note=clause_id_or_anchor_uri.operator_note,
            )
        return self.hotfixer.apply(
            clause_id_or_anchor_uri,
            op_type=op_type,
            patched_text=patched_text,
            crop_bbox=crop_bbox,
        )

    async def export_backup(
        self,
        scope: BackupExportScope,
        enterprise_id: str | None = None,
    ) -> tuple[str, bytes]:
        with self.kb.lock:
            return export_kb_backup_zip(self.kb.conn, scope, enterprise_id)

    # --- Lifecycle, Restore, & Workbench integration methods ---

    async def restore_backup(self, zip_bytes: bytes) -> dict[str, int]:
        try:
            with self.kb.lock:
                counts = restore_kb_backup_zip(self.kb.conn, zip_bytes)
        except (zipfile.BadZipFile, ValueError, KeyError, UnicodeDecodeError) as exc:
            raise ValueError(f"Invalid backup ZIP archive: {exc}") from exc
        counts["replayed_clauses"] = self.hotfixer.replay_existing_overrides()
        return counts

    async def supersede_clause(
        self,
        clause_id: str,
        *,
        replaced_by_anchor_uri: str | None = None,
        status_note: str = "",
    ) -> dict[str, str]:
        norm_digest, new_meta = self.kb.update_clause_validity_metadata_only(
            clause_id,
            validity_status=ValidityStatus.SUPERSEDED,
            replaced_by_anchor_uri=replaced_by_anchor_uri,
            status_note=status_note,
        )
        self.lance.update_clause_status_scalar_only(clause_id, ValidityStatus.SUPERSEDED.value)
        return {"clause_id": clause_id, "normative_digest": norm_digest, "meta_hash": new_meta}

    async def get_anomaly_reconstruct_preview(self, alert_id: str) -> dict[str, Any]:
        items = [x for x in await self.list_ocr_anomalies(only_pending=False) if x.alert_id == alert_id]
        if not items:
            raise KeyError(f"alert_id not found: {alert_id}")
        it = items[0]

        doc_vault_dir = self.workspace_dir / "vault" / it.doc_id
        pdf_path = self.resolve_raw_pdf_path(it.doc_id)

        ocr_overlays, recon_png = await asyncio.to_thread(
            extract_or_reconstruct_page_preview,
            doc_id=it.doc_id,
            doc_vault_dir=doc_vault_dir,
            pdf_path=pdf_path,
            page_no=it.page_no,
        )

        if recon_png is not None and recon_png.is_file():
            recon_art_id = f"{it.doc_id}::recon_p{it.page_no}"
            with self.kb.lock, self.kb.conn:
                self.kb.conn.execute(
                    "INSERT OR REPLACE INTO artifacts (artifact_id, doc_id, owner_clause_id, artifact_kind, "
                    "rel_path, media_type, sha256, page_no, locator_json, metadata_json, created_at) "
                    "VALUES (?, ?, ?, 'reconstructed_page', ?, 'image/png', '', ?, ?, '{}', ?)",
                    (
                        recon_art_id,
                        it.doc_id,
                        it.owner_clause_id,
                        recon_png.name,
                        it.page_no,
                        json.dumps({"page": it.page_no}),
                        int(time.time()),
                    ),
                )

        with self.kb.lock:
            clause_rows = self.kb.conn.execute(
                "SELECT clause_id, clause_path, body_text, locator_json FROM clauses WHERE doc_id = ?",
                (it.doc_id,),
            ).fetchall()
            recon_art = self.kb.conn.execute(
                "SELECT artifact_id FROM artifacts WHERE doc_id = ? AND page_no = ? "
                "AND artifact_kind IN ('reconstructed_page', 'purified_page', 'purified_page_image', 'page_image', 'sheet_preview_png') "
                "ORDER BY CASE WHEN artifact_kind = 'reconstructed_page' THEN 0 ELSE 1 END LIMIT 1",
                (it.doc_id, it.page_no),
            ).fetchone()

        manifest_boxes: list[dict[str, Any]] = []
        manifest_file = doc_vault_dir / "ocr_twin_manifest.json"
        if manifest_file.is_file():
            try:
                m_data = json.loads(manifest_file.read_text(encoding="utf-8"))
                for pg in m_data.get("pages") or []:
                    if int(pg.get("page_no") or 1) == it.page_no:
                        manifest_boxes = list(pg.get("boxes") or [])
                        break
            except (OSError, ValueError):
                manifest_boxes = []

        overlays: list[dict[str, Any]] = manifest_boxes if manifest_boxes else list(ocr_overlays)
        if not overlays:
            for r in clause_rows:
                loc = json.loads(str(r["locator_json"] or "{}"))
                if int(loc.get("page", 1)) != it.page_no:
                    continue
                bbox = loc.get("bbox") if isinstance(loc.get("bbox"), list) else []
                conf_raw = loc.get("confidence")
                overlays.append(
                    {
                        "clause_id": str(r["clause_id"]),
                        "clause_path": str(r["clause_path"]),
                        "text": str(r["body_text"]),
                        "body_text": str(r["body_text"]),
                        "bbox": [float(v) for v in bbox[:4]],
                        "confidence": float(conf_raw) if isinstance(conf_raw, (int, float)) else None,
                        "locator": loc,
                    }
                )

        recon_url = f"/api/v1/reader/artifacts/{recon_art['artifact_id']}" if recon_art else None
        return {
            "item": it.model_dump(),
            "raw_pdf_url": f"/api/v1/reader/raw-pdf/{it.doc_id}" if pdf_path is not None else None,
            "crop_image_url": f"/api/v1/ocr-review/{it.alert_id}/crop.png",
            "reconstructed_image_url": recon_url,
            "overlays": overlays,
        }

    def _safe_workspace_file(self, rel_or_abs: str, *, doc_id: str | None = None) -> pathlib.Path | None:
        if not rel_or_abs:
            return None
        ws_root = self.workspace_dir.resolve()
        raw_p = pathlib.Path(rel_or_abs)
        candidates: list[pathlib.Path] = []
        if raw_p.is_absolute():
            candidates.append(raw_p)
        else:
            if doc_id:
                candidates.append(self.workspace_dir / "vault" / doc_id / raw_p)
            candidates.append(self.workspace_dir / raw_p)
        for cand in candidates:
            resolved = cand.resolve()
            if resolved.is_relative_to(ws_root) and resolved.is_file():
                return resolved
        return None

    async def stream_ocr_crop_png(self, alert_id: str) -> pathlib.Path | bytes:
        with self.kb.lock:
            row = self.kb.conn.execute(
                "SELECT doc_id, page_no, bbox_json, raw_crop_image_rel_path FROM quality_alerts WHERE alert_id = ?",
                (alert_id,),
            ).fetchone()
        if not row:
            raise KeyError(f"alert_id not found: {alert_id}")
        doc_id = str(row["doc_id"])
        existing = self._safe_workspace_file(str(row["raw_crop_image_rel_path"] or ""), doc_id=doc_id)
        if existing is not None:
            return existing
        pdf_path = self.resolve_raw_pdf_path(doc_id)
        if pdf_path is not None:
            bbox = [float(x) for x in json.loads(str(row["bbox_json"] or "[]"))[:4]]
            safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", alert_id)
            cache_dest = self.workspace_dir / "vault" / doc_id / "crops" / f"{safe_name}.png"
            rendered = await asyncio.to_thread(
                render_pdf_bbox_png_pdfium,
                pdf_path,
                max(1, int(row["page_no"] or 1)),
                bbox,
                cache_dest,
            )
            if rendered is not None:
                return rendered
        return _FALLBACK_PNG_BYTES

    def _ensure_doc_twin_manifest_on_disk(self, doc_id: str) -> pathlib.Path | None:
        with self.kb.lock:
            doc_row = self.kb.conn.execute(
                "SELECT doc_id, title FROM documents WHERE doc_id = ?", (doc_id,)
            ).fetchone()
            if not doc_row:
                return None
            clause_rows = [
                dict(r)
                for r in self.kb.conn.execute(
                    "SELECT clause_id, clause_path, title, body_text, is_mandatory_bold, verification_state, locator_json "
                    "FROM clauses WHERE doc_id = ? ORDER BY rowid ASC",
                    (doc_id,),
                ).fetchall()
            ]
            alert_rows = [
                dict(r)
                for r in self.kb.conn.execute(
                    "SELECT * FROM quality_alerts WHERE doc_id = ?", (doc_id,)
                ).fetchall()
            ]

        vault_doc_dir = self.workspace_dir / "vault" / doc_id
        vault_doc_dir.mkdir(parents=True, exist_ok=True)
        manifest_p = vault_doc_dir / "ocr_twin_manifest.json"
        if not manifest_p.is_file():
            res_p = vault_doc_dir / "result.json"
            res_dict: dict[str, Any] | None = None
            if res_p.is_file():
                try:
                    res_dict = json.loads(res_p.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    res_dict = None
            qa_entries: list[dict[str, Any]] = []
            for ar in alert_rows:
                try:
                    ext = json.loads(str(ar.get("extensions_json") or "{}"))
                except ValueError:
                    ext = {}
                rev = str(ar.get("review_status") or "PENDING")
                qa_entries.append(
                    {
                        "alert_id": str(ar["alert_id"]),
                        "page_no": max(1, int(ar.get("page_no") or 1)),
                        "reason": str(ar.get("reason") or ""),
                        "suspect_text": str(ar.get("suspect_text") or ""),
                        "confidence_score": float(ar.get("confidence_score") or 0.45),
                        "bbox": json.loads(str(ar.get("bbox_json") or "[]")),
                        "owner_clause_id": ar.get("owner_clause_id"),
                        "owner_table_id": ar.get("owner_table_id"),
                        "qa_state": "DOUBT_PENDING" if rev == "PENDING" else "HUMAN_VERIFIED",
                        "alt_candidates": dict((ext if isinstance(ext, dict) else {}).get("alt_candidates") or {}),
                    }
                )
            recon_pdf_p = vault_doc_dir / "reconstructed_ocr.pdf"
            has_recon = recon_pdf_p.is_file()
            manifest_payload = build_doc_twin_manifest(
                doc_id=doc_id,
                doc_title=str(doc_row["title"] or ""),
                result_data=res_dict,
                qa_entries=qa_entries,
                fallback_clauses=clause_rows,
                has_reconstructed_pdf=has_recon,
                recon_pdf_path=recon_pdf_p if has_recon else None,
            )
            manifest_p.write_text(json.dumps(manifest_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        art_id = f"{doc_id}::ocr_twin_manifest"
        with self.kb.lock, self.kb.conn:
            self.kb.conn.execute(
                "INSERT OR REPLACE INTO artifacts (artifact_id, doc_id, owner_clause_id, artifact_kind, "
                "rel_path, media_type, sha256, page_no, locator_json, metadata_json, created_at) "
                "VALUES (?, ?, NULL, 'ocr_twin_manifest', 'ocr_twin_manifest.json', 'application/json', '', 1, '{}', '{}', ?)",
                (art_id, doc_id, int(time.time())),
            )
        return manifest_p

    async def stream_reader_artifact(self, artifact_id: str) -> tuple[pathlib.Path | bytes, str]:
        with self.kb.lock:
            row = self.kb.conn.execute("SELECT * FROM artifacts WHERE artifact_id = ?", (artifact_id,)).fetchone()
        if not row:
            if artifact_id.endswith("::ocr_twin_manifest"):
                doc_prefix = artifact_id.split("::", 1)[0]
                lazy_m = await asyncio.to_thread(self._ensure_doc_twin_manifest_on_disk, doc_prefix)
                if lazy_m is not None:
                    return lazy_m, "application/json"
            elif artifact_id.endswith("::reconstructed_pdf"):
                doc_prefix = artifact_id.split("::", 1)[0]
                recon_f = self._safe_workspace_file("reconstructed_ocr.pdf", doc_id=doc_prefix)
                if recon_f is not None:
                    return recon_f, "application/pdf"
            raise KeyError(f"Artifact not found: {artifact_id}")
        doc_id = str(row["doc_id"])
        rel_path = str(row["rel_path"] or "")
        declared_mt = str(row["media_type"] or "").strip()
        disk_file = self._safe_workspace_file(rel_path, doc_id=doc_id)
        if disk_file is not None:
            mt = declared_mt or mimetypes.guess_type(disk_file.name)[0] or "application/octet-stream"
            if mt == "text/html":
                mt = "text/html; charset=utf-8"
            return disk_file, mt
        if not rel_path and str(row["artifact_kind"] or "") in ("figure", "figure_crop"):
            pdf_path = self.resolve_raw_pdf_path(doc_id)
            if pdf_path is not None:
                loc = json.loads(str(row["locator_json"] or "{}"))
                raw_bbox = loc.get("bbox") if isinstance(loc.get("bbox"), list) else []
                bbox = [float(x) for x in raw_bbox[:4]]
                page_no = max(1, int(row["page_no"] or loc.get("page", 1) or 1))
                safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", artifact_id)
                cache_dest = self.workspace_dir / "vault" / doc_id / "artifacts" / f"{safe_name}.png"
                rendered = await asyncio.to_thread(
                    render_pdf_bbox_png_pdfium, pdf_path, page_no, bbox, cache_dest
                )
                if rendered is not None:
                    return rendered, "image/png"
        raise KeyError(f"Artifact not found on disk: {artifact_id}")

    async def resolve_ocr_anomaly(self, alert_id: str, action: Literal["FIXED", "IGNORED"]) -> dict[str, Any]:
        with self.kb.lock:
            cur = self.kb.conn.execute(
                "SELECT alert_id, doc_id, page_no FROM quality_alerts WHERE alert_id = ?", (alert_id,)
            ).fetchone()
            if not cur:
                raise KeyError(f"alert_id not found: {alert_id}")
            with self.kb.conn:
                self.kb.conn.execute(
                    "UPDATE quality_alerts SET review_status = ? WHERE alert_id = ?", (action, alert_id)
                )
        sync_twin_manifest_box_state(
            self.workspace_dir / "vault" / str(cur["doc_id"]) / "ocr_twin_manifest.json",
            alert_id=alert_id,
            page_no=max(1, int(cur["page_no"] or 1)),
            qa_state="HUMAN_VERIFIED",
        )
        return {"alert_id": alert_id, "review_status": action}

    async def list_kb_docs(self, enterprise_id: str | None = None) -> list[dict[str, Any]]:
        with self.kb.lock:
            if enterprise_id:
                rows = self.kb.conn.execute(
                    "SELECT * FROM documents WHERE enterprise_id IS NULL OR enterprise_id = ? ORDER BY updated_at DESC",
                    (enterprise_id,),
                ).fetchall()
            else:
                rows = self.kb.conn.execute("SELECT * FROM documents ORDER BY updated_at DESC").fetchall()
            return [{**dict(r), "is_enabled": bool(r["is_enabled"])} for r in rows]

    async def patch_kb_doc(self, doc_id: str, *, is_enabled: bool) -> dict[str, Any]:
        return self.kb.set_document_enabled(doc_id, is_enabled=is_enabled)

    async def set_clause_mute(self, clause_id: str, *, is_muted: bool) -> dict[str, Any]:
        return self.kb.set_clause_muted(clause_id, is_muted=is_muted)

    async def delete_kb_doc(self, doc_id: str) -> dict[str, Any]:
        res = self.kb.delete_document_with_tombstone(doc_id)
        self.lance.delete_doc_probes(doc_id)
        self.kb.record_outbox_and_watermark(
            op_type="DELETE_DOC",
            payload={"doc_id": doc_id},
            lance_version=self.lance.table_version,
            status="COMMITTED",
        )
        shutil.rmtree(self.workspace_dir / "vault" / doc_id, ignore_errors=True)
        return res

    async def lookup_clause_for_reader(self, anchor_uri_or_clause_id: str) -> ReaderLookupResponse:
        with self.kb.lock:
            row = self.kb.conn.execute(
                "SELECT c.*, d.title AS doc_title, d.std_code_raw, d.norm_std_code, d.version_tag, "
                "d.corpus_layer, d.doc_role, d.enterprise_id, d.genre_adapter, d.language, d.region_code, "
                "d.authority_tier "
                "FROM clauses c JOIN documents d ON c.doc_id = d.doc_id "
                "WHERE c.clause_id = ? OR c.anchor_uri = ? LIMIT 1",
                (anchor_uri_or_clause_id, anchor_uri_or_clause_id),
            ).fetchone()
        if row:
            rec = dict(row)
            hit = self.searcher.assemble_single_clause_hit(rec, enterprise_id=rec.get("enterprise_id"))
            return ReaderLookupResponse(
                status="OK", clause=hit, raw_pdf_url=f"/api/v1/reader/raw-pdf/{hit.doc_id}"
            )

        doc_prefix = anchor_uri_or_clause_id.split("::", 1)[0]
        with self.kb.lock:
            tomb = self.kb.conn.execute(
                "SELECT doc_id, title, norm_std_code FROM tombstone_docs WHERE doc_id = ?", (doc_prefix,)
            ).fetchone()
            if not tomb and anchor_uri_or_clause_id.startswith("omega://"):
                for tr in self.kb.conn.execute("SELECT doc_id, title, norm_std_code FROM tombstone_docs").fetchall():
                    nc = str(tr["norm_std_code"] or "")
                    if nc and f"/{nc}@" in anchor_uri_or_clause_id:
                        tomb = tr
                        break
        if tomb:
            return ReaderLookupResponse(
                status="SOURCE_REMOVED_BY_USER",
                friendly_message=f"该源文档《{tomb['title']}》已由用户移除。",
            )
        raise KeyError(f"Clause not found: {anchor_uri_or_clause_id}")

    def resolve_raw_pdf_path(self, doc_id: str) -> pathlib.Path | None:
        with self.kb.lock:
            row = self.kb.conn.execute(
                "SELECT source_file_path FROM documents WHERE doc_id = ?", (doc_id,)
            ).fetchone()
        if row and row["source_file_path"]:
            p = pathlib.Path(str(row["source_file_path"]))
            if p.is_file() and p.suffix.lower() == ".pdf":
                return p
        vault_doc_dir = self.workspace_dir / "vault" / doc_id
        if vault_doc_dir.is_dir():
            for cand in sorted(vault_doc_dir.glob("*.pdf")):
                if cand.is_file() and cand.name.lower() != "reconstructed_ocr.pdf":
                    return cand
        return None

    async def stream_raw_pdf(self, doc_id: str) -> pathlib.Path | bytes:
        pdf_path = self.resolve_raw_pdf_path(doc_id)
        if pdf_path is not None:
            return pdf_path
        return _FALLBACK_PDF_BYTES

    async def list_enterprises(self) -> list[dict[str, Any]]:
        with self.kb.lock:
            rows = self.kb.conn.execute("SELECT * FROM enterprises ORDER BY enterprise_id").fetchall()
            return [{**dict(r), "is_active": bool(r["is_active"])} for r in rows]

    async def upsert_enterprise(self, req: EnterpriseUpsertRequest) -> dict[str, Any]:
        res = self.kb.upsert_enterprise(
            enterprise_id=req.enterprise_id,
            enterprise_name=req.enterprise_name,
            region_code=req.region_code,
            industry_tag=req.industry_tag,
            background_note=req.background_note,
        )
        res["is_active"] = bool(res.get("is_active", 0))
        return res

    async def activate_enterprise(self, enterprise_id: str) -> dict[str, Any]:
        res = self.kb.activate_enterprise(enterprise_id)
        res["is_active"] = bool(res.get("is_active", 0))
        return res

    async def list_notes(self, enterprise_id: str | None = None) -> list[dict[str, Any]]:
        eff_id = enterprise_id
        if eff_id is None:
            act = self.kb.get_active_enterprise()
            eff_id = str(act["enterprise_id"]) if act else None
        return self.kb.list_bookmark_notes(eff_id)

    async def upsert_note(self, req: BookmarkNoteUpsertRequest) -> dict[str, Any]:
        return self.kb.upsert_bookmark_note(
            note_id=req.note_id,
            scope_type=req.scope_type,
            enterprise_id=req.enterprise_id,
            note_content=req.note_content,
            todo_status=req.todo_status,
            bookmarked_uris=req.bookmarked_uris,
            ack_change_alert=req.ack_change_alert,
        )
