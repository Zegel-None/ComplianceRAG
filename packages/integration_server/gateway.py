# SPDX-License-Identifier: MIT
"""WorkbenchApiProtocol v2.2 gateway: Track A CoreKbService + Track B sandbox status/purge, with HTTP error mapping."""

from __future__ import annotations

import asyncio
import functools
import os
import pathlib
import sys
from collections.abc import Awaitable, Callable
from typing import Any, Literal

from fastapi import HTTPException

from contracts.api.routes_stub import (
    BackupRestoreResponse,
    BookmarkNoteUpsertRequest,
    ClauseMuteRequest,
    ClauseMuteResponse,
    DeleteDocResponse,
    DocPatchRequest,
    DocumentListItem,
    EnterpriseRecord,
    EnterpriseUpsertRequest,
    HostPickPathsRequest,
    HostPickPathsResponse,
    HotfixRequest,
    HotfixResponse,
    NoteRecord,
    OverlayBox,
    PurgeSandboxResponse,
    ReaderLookupResponse,
    ReconstructPreviewResponse,
    ResolveAlertResponse,
    SandboxStatusResponse,
)
from contracts.py.enums import BackupExportScope
from contracts.py.models import BatchIngestRequest, IngestJobStatus, OcrAnomalyItem
from packages.track_a_core_kb import CoreKbService
from packages.track_b_audit_mcp import TrackBAuditEngine

_DOC_ITEM_FIELDS = tuple(DocumentListItem.model_fields.keys())
_ENTERPRISE_FIELDS = tuple(EnterpriseRecord.model_fields.keys())
_NOTE_FIELDS = tuple(NoteRecord.model_fields.keys())


def _http_errors[**P, T](fn: Callable[P, Awaitable[T]]) -> Callable[P, Awaitable[T]]:
    """Translate domain exceptions raised by Track A/B into contract-friendly HTTP status codes."""

    @functools.wraps(fn)
    async def wrapper(*args: P.args, **kwargs: P.kwargs) -> T:
        try:
            return await fn(*args, **kwargs)
        except HTTPException:
            raise
        except KeyError as exc:
            msg = str(exc.args[0]) if exc.args else ""
            if "not found" not in msg.lower():
                raise  # a bare KeyError('field') is a bug, not a missing resource: surface it as 500
            raise HTTPException(status_code=404, detail=msg) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    return wrapper


def _normalize_overlay(ov: dict[str, Any]) -> OverlayBox:
    """Cross-track glue: normalize Track A overlay dict into v2.2 contract `OverlayBox`."""
    raw_loc = ov.get("locator")
    loc: dict[str, Any] = raw_loc if isinstance(raw_loc, dict) else {}
    raw_bbox = ov.get("bbox") if isinstance(ov.get("bbox"), list) else loc.get("bbox")
    bbox = [float(v) for v in raw_bbox[:4]] if isinstance(raw_bbox, list) else []
    raw_text = ov.get("text")
    text_val = raw_text if isinstance(raw_text, str) else str(ov.get("body_text") or "")
    conf = ov.get("confidence", loc.get("confidence"))
    return OverlayBox(
        bbox=bbox,
        text=text_val,
        confidence=float(conf) if isinstance(conf, (int, float)) else None,
        clause_id=str(ov["clause_id"]) if ov.get("clause_id") is not None else None,
        clause_path=str(ov.get("clause_path") or ""),
    )


def _to_doc_item(raw: dict[str, Any]) -> DocumentListItem:
    picked = {k: raw[k] for k in _DOC_ITEM_FIELDS if k in raw}
    if "is_enabled" in picked:
        picked["is_enabled"] = bool(picked["is_enabled"])
    return DocumentListItem.model_validate(picked)


def _to_enterprise_record(raw: dict[str, Any]) -> EnterpriseRecord:
    picked = {k: raw[k] for k in _ENTERPRISE_FIELDS if k in raw}
    if "is_active" in picked:
        picked["is_active"] = bool(picked["is_active"])
    return EnterpriseRecord.model_validate(picked)


def _to_note_record(raw: dict[str, Any]) -> NoteRecord:
    picked = {k: raw[k] for k in _NOTE_FIELDS if k in raw}
    if "has_doc_change_alert" in picked:
        picked["has_doc_change_alert"] = bool(picked["has_doc_change_alert"])
    return NoteRecord.model_validate(picked)


def _open_native_picker_sync(mode: Literal["files", "folder"]) -> HostPickPathsResponse:
    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        try:
            if mode == "folder":
                chosen = filedialog.askdirectory(title="选择待批量入库的文件夹")
                paths = [str(pathlib.Path(chosen))] if chosen else []
            else:
                selected = filedialog.askopenfilenames(title="选择待入库的合规文档")
                paths = [str(pathlib.Path(p)) for p in selected if p]
        finally:
            root.destroy()
        return HostPickPathsResponse(supported=True, paths=paths, reason="")
    except Exception as exc:  # noqa: BLE001
        return HostPickPathsResponse(supported=False, paths=[], reason=f"Native GUI picker unavailable: {exc}")


class WorkbenchGateway:
    """Implements `contracts.api.routes_stub.WorkbenchApiProtocol` v2.2 for the /api/v1 router."""

    def __init__(self, kb: CoreKbService, audit: TrackBAuditEngine) -> None:
        self._kb = kb
        self._audit = audit

    @_http_errors
    async def start_batch_ingest(self, req: BatchIngestRequest) -> IngestJobStatus:
        return await self._kb.start_batch_ingest(req)

    @_http_errors
    async def get_ingest_job(self, job_id: str) -> IngestJobStatus:
        return await self._kb.get_ingest_job(job_id)

    @_http_errors
    async def pick_host_paths(self, req: HostPickPathsRequest) -> HostPickPathsResponse:
        gui_opt_in = os.environ.get("RAG8_ENABLE_GUI_PICKER", "0").strip().lower() in ("1", "true", "yes")
        in_test_or_ci = (
            "pytest" in sys.modules
            or bool(os.environ.get("PYTEST_CURRENT_TEST"))
            or bool(os.environ.get("CI"))
        )
        if in_test_or_ci or not gui_opt_in:
            return HostPickPathsResponse(
                supported=False,
                paths=[],
                reason="Native file dialog disabled in headless/test mode (set RAG8_ENABLE_GUI_PICKER=1 for desktop GUI)",
            )
        return await asyncio.to_thread(_open_native_picker_sync, req.mode)

    @_http_errors
    async def list_ocr_anomalies(self, only_pending: bool) -> list[OcrAnomalyItem]:
        return await self._kb.list_ocr_anomalies(only_pending)

    @_http_errors
    async def get_anomaly_reconstruct_preview(self, alert_id: str) -> ReconstructPreviewResponse:
        preview = await self._kb.get_anomaly_reconstruct_preview(alert_id)
        item = OcrAnomalyItem.model_validate(preview["item"])
        return ReconstructPreviewResponse(
            item=item,
            raw_pdf_url=preview.get("raw_pdf_url"),
            crop_image_url=preview.get("crop_image_url") or f"/api/v1/ocr-review/{alert_id}/crop.png",
            reconstructed_image_url=preview.get("reconstructed_image_url"),
            overlays=[_normalize_overlay(o) for o in preview.get("overlays") or []],
        )

    @_http_errors
    async def stream_ocr_crop_png(self, alert_id: str) -> bytes | pathlib.Path:
        return await self._kb.stream_ocr_crop_png(alert_id)

    @_http_errors
    async def resolve_ocr_anomaly(self, alert_id: str, action: Literal["FIXED", "IGNORED"]) -> ResolveAlertResponse:
        res = await self._kb.resolve_ocr_anomaly(alert_id, action)
        return ResolveAlertResponse.model_validate(res)

    @_http_errors
    async def list_kb_docs(self, enterprise_id: str | None) -> list[DocumentListItem]:
        rows = await self._kb.list_kb_docs(enterprise_id)
        return [_to_doc_item(r) for r in rows]

    @_http_errors
    async def patch_kb_doc(self, doc_id: str, req: DocPatchRequest) -> DocumentListItem:
        updated = await self._kb.patch_kb_doc(doc_id, is_enabled=req.is_enabled)
        return _to_doc_item(updated)

    @_http_errors
    async def delete_kb_doc(self, doc_id: str) -> DeleteDocResponse:
        res = await self._kb.delete_kb_doc(doc_id)
        return DeleteDocResponse(
            deleted=bool(res.get("deleted", True)),
            deleted_doc_id=str(res.get("deleted_doc_id") or doc_id),
            tombstone_recorded=bool(res.get("tombstone_recorded", True)),
        )

    @_http_errors
    async def set_clause_mute(self, clause_id: str, req: ClauseMuteRequest) -> ClauseMuteResponse:
        res = await self._kb.set_clause_mute(clause_id, is_muted=req.is_muted)
        return ClauseMuteResponse.model_validate(res)

    @_http_errors
    async def lookup_clause_for_reader(self, anchor_uri_or_clause_id: str) -> ReaderLookupResponse:
        return await self._kb.lookup_clause_for_reader(anchor_uri_or_clause_id)

    @_http_errors
    async def stream_raw_pdf(self, doc_id: str) -> bytes | pathlib.Path:
        return await self._kb.stream_raw_pdf(doc_id)

    @_http_errors
    async def stream_reader_artifact(self, artifact_id: str) -> tuple[bytes | pathlib.Path, str]:
        return await self._kb.stream_reader_artifact(artifact_id)

    @_http_errors
    async def apply_hotfix(self, req: HotfixRequest) -> HotfixResponse:
        res = await self._kb.apply_hotfix(req)
        return HotfixResponse.model_validate(res)

    @_http_errors
    async def list_enterprises(self) -> list[EnterpriseRecord]:
        rows = await self._kb.list_enterprises()
        return [_to_enterprise_record(r) for r in rows]

    @_http_errors
    async def upsert_enterprise(self, req: EnterpriseUpsertRequest) -> EnterpriseRecord:
        res = await self._kb.upsert_enterprise(req)
        return _to_enterprise_record(res)

    @_http_errors
    async def activate_enterprise(self, enterprise_id: str) -> EnterpriseRecord:
        res = await self._kb.activate_enterprise(enterprise_id)
        return _to_enterprise_record(res)

    @_http_errors
    async def list_notes(self, enterprise_id: str | None) -> list[NoteRecord]:
        rows = await self._kb.list_notes(enterprise_id)
        return [_to_note_record(r) for r in rows]

    @_http_errors
    async def upsert_note(self, req: BookmarkNoteUpsertRequest) -> NoteRecord:
        res = await self._kb.upsert_note(req)
        return _to_note_record(res)

    @_http_errors
    async def export_backup(self, scope: BackupExportScope, enterprise_id: str | None) -> tuple[str, bytes]:
        return await self._kb.export_backup(scope, enterprise_id)

    @_http_errors
    async def restore_backup(self, zip_bytes: bytes) -> BackupRestoreResponse:
        counts = await self._kb.restore_backup(zip_bytes)
        return BackupRestoreResponse(
            restored=True,
            enterprises=int(counts.get("enterprises", 0)),
            notes=int(counts.get("notes", 0)),
            override_ops=int(counts.get("override_ops", 0)),
            replayed_clauses=int(counts.get("replayed_clauses", 0)),
        )

    @_http_errors
    async def get_sandbox_status(self) -> SandboxStatusResponse:
        st = await self._audit.get_sandbox_status()
        return SandboxStatusResponse.model_validate(st)

    @_http_errors
    async def purge_sandbox(self) -> PurgeSandboxResponse:
        removed = await self._audit.purge_expired_or_all(force_all=True)
        return PurgeSandboxResponse(purged=True, purged_docs=removed)
