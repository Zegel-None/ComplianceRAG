# SPDX-License-Identifier: MIT
"""Local Web Workbench (/api/v1/*) FastAPI router contract v2.2 & OpenAPI schema exporter."""

from __future__ import annotations

import argparse
import email.parser
import email.policy
import json
from pathlib import Path
from typing import Annotated, Any, Literal, Protocol, cast

from fastapi import APIRouter, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, ConfigDict, Field

from contracts.py.enums import BackupExportScope
from contracts.py.models import (
    BackupRestoreResponse,
    BatchIngestRequest,
    ClauseMuteRequest,
    ClauseMuteResponse,
    DeleteDocResponse,
    DocPatchRequest,
    DocumentListItem,
    EnterpriseRecord,
    EvidenceClauseHit,
    HostPickPathsRequest,
    HostPickPathsResponse,
    HotfixResponse,
    IngestJobStatus,
    NoteRecord,
    OcrAnomalyItem,
    OverlayBox,
    PurgeSandboxResponse,
    ReconstructPreviewResponse,
    ResolveAlertResponse,
    SandboxStatusResponse,
)

__all__ = [
    "BackupRestoreResponse",
    "BookmarkNoteUpsertRequest",
    "ClauseMuteRequest",
    "ClauseMuteResponse",
    "DeleteDocResponse",
    "DocPatchRequest",
    "DocumentListItem",
    "EnterpriseRecord",
    "EnterpriseUpsertRequest",
    "HostPickPathsRequest",
    "HostPickPathsResponse",
    "HotfixRequest",
    "HotfixResponse",
    "NoteRecord",
    "OverlayBox",
    "PurgeSandboxResponse",
    "ReaderLookupResponse",
    "ReconstructPreviewResponse",
    "ResolveAlertResponse",
    "SandboxStatusResponse",
    "WorkbenchApiProtocol",
    "build_workbench_router",
    "export_openapi_schema",
]


class HotfixRequest(BaseModel):
    """Compatible with omega-ir / RAG-Retrieval `override_ops` record_override payload."""

    model_config = ConfigDict(extra="forbid")
    clause_id: str | None = None
    anchor_uri: str
    op_type: Literal["TEXT_FIX", "IMAGE_TO_TEXT"] = "TEXT_FIX"
    patched_text: str
    crop_bbox: list[float] = Field(default_factory=list)
    operator_note: str = ""


class EnterpriseUpsertRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enterprise_id: str | None = None
    enterprise_name: str
    region_code: str
    industry_tag: str = ""
    background_note: str = ""


class BookmarkNoteUpsertRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note_id: str | None = None
    scope_type: Literal["ENTERPRISE_PRIVATE", "PERSONAL_GENERAL"] = "ENTERPRISE_PRIVATE"
    enterprise_id: str | None = None
    note_content: str
    todo_status: Literal["NONE", "OPEN_TODO", "DONE"] = "NONE"
    bookmarked_uris: list[str] = Field(default_factory=list)
    ack_change_alert: bool = False


class ReaderLookupResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["OK", "SOURCE_REMOVED_BY_USER"]
    friendly_message: str = ""
    clause: EvidenceClauseHit | None = None
    raw_pdf_url: str | None = None


def _extract_backup_zip_bytes(content_type: str, raw_body: bytes) -> bytes:
    """Extract ZIP archive bytes from either raw `application/zip` body or `multipart/form-data` `file` field."""
    if "multipart/form-data" in content_type.lower():
        header_bytes = f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode()
        msg = email.parser.BytesParser(policy=email.policy.default).parsebytes(header_bytes + raw_body)
        for part in msg.iter_parts():
            if part.get_param("name", header="content-disposition") == "file" or part.get_filename():
                payload = part.get_payload(decode=True)
                if isinstance(payload, bytes) and payload:
                    return payload
        raise HTTPException(status_code=400, detail="Multipart backup restore requires a non-empty 'file' field")
    if not raw_body:
        raise HTTPException(status_code=400, detail="Empty backup archive body")
    return raw_body


class WorkbenchApiProtocol(Protocol):
    async def start_batch_ingest(self, req: BatchIngestRequest) -> IngestJobStatus: ...
    async def get_ingest_job(self, job_id: str) -> IngestJobStatus: ...
    async def list_ocr_anomalies(self, only_pending: bool) -> list[OcrAnomalyItem]: ...
    async def get_anomaly_reconstruct_preview(self, alert_id: str) -> ReconstructPreviewResponse: ...
    async def resolve_ocr_anomaly(self, alert_id: str, action: Literal["FIXED", "IGNORED"]) -> ResolveAlertResponse: ...
    async def stream_ocr_crop_png(self, alert_id: str) -> bytes | Path: ...
    async def list_kb_docs(self, enterprise_id: str | None) -> list[DocumentListItem]: ...
    async def patch_kb_doc(self, doc_id: str, req: DocPatchRequest) -> DocumentListItem: ...
    async def delete_kb_doc(self, doc_id: str) -> DeleteDocResponse: ...
    async def set_clause_mute(self, clause_id: str, req: ClauseMuteRequest) -> ClauseMuteResponse: ...
    async def lookup_clause_for_reader(self, anchor_uri_or_clause_id: str) -> ReaderLookupResponse: ...
    async def stream_raw_pdf(self, doc_id: str) -> bytes | Path: ...
    async def stream_reader_artifact(self, artifact_id: str) -> tuple[bytes | Path, str]: ...
    async def apply_hotfix(self, req: HotfixRequest) -> HotfixResponse: ...
    async def list_enterprises(self) -> list[EnterpriseRecord]: ...
    async def upsert_enterprise(self, req: EnterpriseUpsertRequest) -> EnterpriseRecord: ...
    async def activate_enterprise(self, enterprise_id: str) -> EnterpriseRecord: ...
    async def list_notes(self, enterprise_id: str | None) -> list[NoteRecord]: ...
    async def upsert_note(self, req: BookmarkNoteUpsertRequest) -> NoteRecord: ...
    async def export_backup(self, scope: BackupExportScope, enterprise_id: str | None) -> tuple[str, bytes]: ...
    async def restore_backup(self, zip_bytes: bytes) -> BackupRestoreResponse: ...
    async def get_sandbox_status(self) -> SandboxStatusResponse: ...
    async def purge_sandbox(self) -> PurgeSandboxResponse: ...
    async def pick_host_paths(self, req: HostPickPathsRequest) -> HostPickPathsResponse: ...


def build_workbench_router(gw: WorkbenchApiProtocol) -> APIRouter:
    router = APIRouter(prefix="/api/v1", tags=["ComplianceRAG-Workbench"])

    @router.post("/ingest/batch", response_model=IngestJobStatus)
    async def ingest_batch(req: BatchIngestRequest) -> IngestJobStatus:
        return await gw.start_batch_ingest(req)

    @router.get("/ingest/jobs/{job_id}", response_model=IngestJobStatus)
    async def ingest_job_status(job_id: str) -> IngestJobStatus:
        return await gw.get_ingest_job(job_id)

    @router.post("/host/pick-paths", response_model=HostPickPathsResponse)
    async def host_pick_paths(req: HostPickPathsRequest) -> HostPickPathsResponse:
        return await gw.pick_host_paths(req)

    @router.get("/ocr-review/queue", response_model=list[OcrAnomalyItem])
    async def ocr_review_list(only_pending: bool = Query(True)) -> list[OcrAnomalyItem]:
        return await gw.list_ocr_anomalies(only_pending)

    @router.get("/ocr-review/{alert_id}/reconstruct", response_model=ReconstructPreviewResponse)
    async def ocr_review_reconstruct(alert_id: str) -> ReconstructPreviewResponse:
        return await gw.get_anomaly_reconstruct_preview(alert_id)

    @router.get(
        "/ocr-review/{alert_id}/crop.png",
        responses={200: {"content": {"image/png": {"schema": {"type": "string", "format": "binary"}}}}},
    )
    async def ocr_review_crop_png(alert_id: str) -> Response:
        src = await gw.stream_ocr_crop_png(alert_id)
        if isinstance(src, Path):
            return FileResponse(src, media_type="image/png")
        return Response(content=src, media_type="image/png")

    @router.post("/ocr-review/{alert_id}/resolve", response_model=ResolveAlertResponse)
    async def ocr_review_resolve(
        alert_id: str,
        action: Literal["FIXED", "IGNORED"] = Query(...),
    ) -> ResolveAlertResponse:
        return await gw.resolve_ocr_anomaly(alert_id, action)

    @router.get("/docs", response_model=list[DocumentListItem])
    async def docs_list(enterprise_id: str | None = Query(None)) -> list[DocumentListItem]:
        return await gw.list_kb_docs(enterprise_id)

    @router.patch("/docs/{doc_id}", response_model=DocumentListItem)
    async def docs_patch(doc_id: str, req: DocPatchRequest) -> DocumentListItem:
        return await gw.patch_kb_doc(doc_id, req)

    @router.delete("/docs/{doc_id}", response_model=DeleteDocResponse)
    async def docs_delete(doc_id: str) -> DeleteDocResponse:
        return await gw.delete_kb_doc(doc_id)

    @router.patch("/clauses/{clause_id}/mute", response_model=ClauseMuteResponse)
    async def clauses_mute(clause_id: str, req: ClauseMuteRequest) -> ClauseMuteResponse:
        return await gw.set_clause_mute(clause_id, req)

    @router.get("/reader/clause", response_model=ReaderLookupResponse)
    async def reader_clause(
        anchor_uri: str | None = Query(None),
        clause_id: str | None = Query(None),
    ) -> ReaderLookupResponse:
        key = anchor_uri or clause_id
        if not key:
            raise HTTPException(status_code=400, detail="Either anchor_uri or clause_id is required")
        return await gw.lookup_clause_for_reader(key)

    @router.get(
        "/reader/raw-pdf/{doc_id}",
        responses={200: {"content": {"application/pdf": {"schema": {"type": "string", "format": "binary"}}}}},
    )
    async def reader_raw_pdf(doc_id: str) -> Response:
        src = await gw.stream_raw_pdf(doc_id)
        if isinstance(src, Path):
            return FileResponse(src, media_type="application/pdf")
        return Response(content=src, media_type="application/pdf")

    @router.get(
        "/reader/artifacts/{artifact_id}",
        responses={
            200: {
                "content": {
                    "image/png": {"schema": {"type": "string", "format": "binary"}},
                    "text/html": {"schema": {"type": "string"}},
                }
            }
        },
    )
    async def reader_artifact(artifact_id: str) -> Response:
        src, media_type = await gw.stream_reader_artifact(artifact_id)
        if isinstance(src, Path):
            return FileResponse(src, media_type=media_type)
        return Response(content=src, media_type=media_type)

    @router.post("/reader/hotfix", response_model=HotfixResponse)
    async def reader_hotfix(req: HotfixRequest) -> HotfixResponse:
        return await gw.apply_hotfix(req)

    @router.get("/enterprises", response_model=list[EnterpriseRecord])
    async def enterprises_list() -> list[EnterpriseRecord]:
        return await gw.list_enterprises()

    @router.put("/enterprises", response_model=EnterpriseRecord)
    async def enterprises_upsert(req: EnterpriseUpsertRequest) -> EnterpriseRecord:
        return await gw.upsert_enterprise(req)

    @router.post("/enterprises/{enterprise_id}/activate", response_model=EnterpriseRecord)
    async def enterprises_activate(enterprise_id: str) -> EnterpriseRecord:
        return await gw.activate_enterprise(enterprise_id)

    @router.get("/notes", response_model=list[NoteRecord])
    async def notes_list(enterprise_id: str | None = Query(None)) -> list[NoteRecord]:
        return await gw.list_notes(enterprise_id)

    @router.put("/notes", response_model=NoteRecord)
    async def notes_upsert(req: BookmarkNoteUpsertRequest) -> NoteRecord:
        return await gw.upsert_note(req)

    @router.post(
        "/backup/export",
        responses={200: {"content": {"application/zip": {"schema": {"type": "string", "format": "binary"}}}}},
    )
    async def backup_export(
        scope: Annotated[BackupExportScope, Query()] = BackupExportScope.PERSONAL_GENERAL_ONLY,
        enterprise_id: Annotated[str | None, Query()] = None,
    ) -> Response:
        filename, data = await gw.export_backup(scope, enterprise_id)
        return Response(
            content=data,
            media_type="application/zip",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    @router.post(
        "/backup/restore",
        response_model=BackupRestoreResponse,
        openapi_extra={
            "requestBody": {
                "required": True,
                "content": {
                    "application/zip": {"schema": {"type": "string", "format": "binary"}},
                    "multipart/form-data": {
                        "schema": {
                            "type": "object",
                            "required": ["file"],
                            "properties": {"file": {"type": "string", "format": "binary"}},
                        }
                    },
                },
            }
        },
    )
    async def backup_restore(request: Request) -> BackupRestoreResponse:
        ctype = request.headers.get("content-type", "")
        raw = await request.body()
        zip_bytes = _extract_backup_zip_bytes(ctype, raw)
        return await gw.restore_backup(zip_bytes)

    @router.get("/sandbox/status", response_model=SandboxStatusResponse)
    async def sandbox_status() -> SandboxStatusResponse:
        return await gw.get_sandbox_status()

    @router.post("/sandbox/purge", response_model=PurgeSandboxResponse)
    async def sandbox_purge() -> PurgeSandboxResponse:
        return await gw.purge_sandbox()

    return router


def export_openapi_schema(output_path: Path) -> None:
    class _Stub:
        def __getattr__(self, _: str) -> Any:
            async def _noop(*args: Any, **kwargs: Any) -> Any:
                raise HTTPException(status_code=501, detail="Stub")

            return _noop

    app = FastAPI(title="ComplianceRAG Compliance Workbench API", version="2.2.0")
    app.include_router(build_workbench_router(cast(WorkbenchApiProtocol, _Stub())))
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(app.openapi(), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--export-openapi", type=Path, required=True)
    export_openapi_schema(parser.parse_args().export_openapi)
