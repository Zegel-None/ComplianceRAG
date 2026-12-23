# SPDX-License-Identifier: MIT
"""WorkbenchApiProtocol gateway: Track A CoreKbService + Track B sandbox purge, with HTTP error mapping."""

from __future__ import annotations

import functools
import pathlib
from collections.abc import Awaitable, Callable
from typing import Any, Literal

from fastapi import HTTPException

from contracts.api.routes_stub import (
    BookmarkNoteUpsertRequest,
    EnterpriseUpsertRequest,
    HotfixRequest,
    ReaderLookupResponse,
)
from contracts.py.enums import BackupExportScope
from contracts.py.models import BatchIngestRequest, IngestJobStatus, OcrAnomalyItem
from packages.track_a_core_kb import CoreKbService
from packages.track_b_audit_mcp import TrackBAuditEngine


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


def _normalize_overlay(ov: dict[str, Any]) -> dict[str, Any]:
    """Cross-track glue: Track A overlays carry `locator.bbox`/`body_text`; Track C renders `bbox`/`text`."""
    out = dict(ov)
    raw_loc = ov.get("locator")
    loc: dict[str, Any] = raw_loc if isinstance(raw_loc, dict) else {}
    bbox = loc.get("bbox")
    if "bbox" not in out and isinstance(bbox, list):
        out["bbox"] = bbox
    if "text" not in out and isinstance(ov.get("body_text"), str):
        out["text"] = ov["body_text"]
    return out


class WorkbenchGateway:
    """Implements `contracts.api.routes_stub.WorkbenchApiProtocol` for the /api/v1 router."""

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
    async def list_ocr_anomalies(self, only_pending: bool) -> list[OcrAnomalyItem]:
        return await self._kb.list_ocr_anomalies(only_pending)

    @_http_errors
    async def get_anomaly_reconstruct_preview(self, alert_id: str) -> dict[str, Any]:
        preview = await self._kb.get_anomaly_reconstruct_preview(alert_id)
        preview["overlays"] = [_normalize_overlay(o) for o in preview.get("overlays") or []]
        return preview

    @_http_errors
    async def resolve_ocr_anomaly(self, alert_id: str, action: Literal["FIXED", "IGNORED"]) -> dict[str, Any]:
        return await self._kb.resolve_ocr_anomaly(alert_id, action)

    @_http_errors
    async def list_kb_docs(self, enterprise_id: str | None) -> list[dict[str, Any]]:
        return await self._kb.list_kb_docs(enterprise_id)

    @_http_errors
    async def delete_kb_doc(self, doc_id: str) -> dict[str, Any]:
        res = await self._kb.delete_kb_doc(doc_id)
        return {"deleted_doc_id": doc_id, **res}

    @_http_errors
    async def lookup_clause_for_reader(self, anchor_uri_or_clause_id: str) -> ReaderLookupResponse:
        return await self._kb.lookup_clause_for_reader(anchor_uri_or_clause_id)

    @_http_errors
    async def stream_raw_pdf(self, doc_id: str) -> bytes | pathlib.Path:
        return await self._kb.stream_raw_pdf(doc_id)

    @_http_errors
    async def apply_hotfix(self, req: HotfixRequest) -> dict[str, Any]:
        return await self._kb.apply_hotfix(req)

    @_http_errors
    async def list_enterprises(self) -> list[dict[str, Any]]:
        return await self._kb.list_enterprises()

    @_http_errors
    async def upsert_enterprise(self, req: EnterpriseUpsertRequest) -> dict[str, Any]:
        return await self._kb.upsert_enterprise(req)

    @_http_errors
    async def activate_enterprise(self, enterprise_id: str) -> dict[str, Any]:
        return await self._kb.activate_enterprise(enterprise_id)

    @_http_errors
    async def list_notes(self, enterprise_id: str | None) -> list[dict[str, Any]]:
        return await self._kb.list_notes(enterprise_id)

    @_http_errors
    async def upsert_note(self, req: BookmarkNoteUpsertRequest) -> dict[str, Any]:
        return await self._kb.upsert_note(req)

    @_http_errors
    async def export_backup(self, scope: BackupExportScope, enterprise_id: str | None) -> tuple[str, bytes]:
        return await self._kb.export_backup(scope, enterprise_id)

    @_http_errors
    async def purge_sandbox(self) -> dict[str, Any]:
        removed = await self._audit.purge_expired_or_all(force_all=True)
        return {"purged": True, "purged_docs": removed}
