# SPDX-License-Identifier: MIT
"""Local Web Workbench (/api/v1/*) FastAPI router contract & OpenAPI schema exporter."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Annotated, Any, Literal, Protocol, cast

from fastapi import APIRouter, FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, ConfigDict, Field

from contracts.py.enums import BackupExportScope
from contracts.py.models import (
    BatchIngestRequest,
    EvidenceClauseHit,
    IngestJobStatus,
    OcrAnomalyItem,
)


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


class ReaderLookupResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["OK", "SOURCE_REMOVED_BY_USER"]
    friendly_message: str = ""
    clause: EvidenceClauseHit | None = None
    raw_pdf_url: str | None = None


class WorkbenchApiProtocol(Protocol):
    async def start_batch_ingest(self, req: BatchIngestRequest) -> IngestJobStatus: ...
    async def get_ingest_job(self, job_id: str) -> IngestJobStatus: ...
    async def list_ocr_anomalies(self, only_pending: bool) -> list[OcrAnomalyItem]: ...
    async def get_anomaly_reconstruct_preview(self, alert_id: str) -> dict[str, Any]: ...
    async def resolve_ocr_anomaly(self, alert_id: str, action: Literal["FIXED", "IGNORED"]) -> dict[str, Any]: ...
    async def list_kb_docs(self, enterprise_id: str | None) -> list[dict[str, Any]]: ...
    async def delete_kb_doc(self, doc_id: str) -> dict[str, Any]: ...
    async def lookup_clause_for_reader(self, anchor_uri_or_clause_id: str) -> ReaderLookupResponse: ...
    async def stream_raw_pdf(self, doc_id: str) -> bytes | Path: ...
    async def apply_hotfix(self, req: HotfixRequest) -> dict[str, Any]: ...
    async def list_enterprises(self) -> list[dict[str, Any]]: ...
    async def upsert_enterprise(self, req: EnterpriseUpsertRequest) -> dict[str, Any]: ...
    async def activate_enterprise(self, enterprise_id: str) -> dict[str, Any]: ...
    async def list_notes(self, enterprise_id: str | None) -> list[dict[str, Any]]: ...
    async def upsert_note(self, req: BookmarkNoteUpsertRequest) -> dict[str, Any]: ...
    async def export_backup(self, scope: BackupExportScope, enterprise_id: str | None) -> tuple[str, bytes]: ...
    async def purge_sandbox(self) -> dict[str, Any]: ...


def build_workbench_router(gw: WorkbenchApiProtocol) -> APIRouter:
    router = APIRouter(prefix="/api/v1", tags=["RAG-8-Workbench"])

    @router.post("/ingest/batch", response_model=IngestJobStatus)
    async def ingest_batch(req: BatchIngestRequest) -> IngestJobStatus:
        return await gw.start_batch_ingest(req)

    @router.get("/ingest/jobs/{job_id}", response_model=IngestJobStatus)
    async def ingest_job_status(job_id: str) -> IngestJobStatus:
        return await gw.get_ingest_job(job_id)

    @router.get("/ocr-review/queue", response_model=list[OcrAnomalyItem])
    async def ocr_review_list(only_pending: bool = Query(True)) -> list[OcrAnomalyItem]:
        return await gw.list_ocr_anomalies(only_pending)

    @router.get("/ocr-review/{alert_id}/reconstruct")
    async def ocr_review_reconstruct(alert_id: str) -> dict[str, Any]:
        return await gw.get_anomaly_reconstruct_preview(alert_id)

    @router.post("/ocr-review/{alert_id}/resolve")
    async def ocr_review_resolve(alert_id: str, action: Literal["FIXED", "IGNORED"] = Query(...)) -> dict[str, Any]:
        return await gw.resolve_ocr_anomaly(alert_id, action)

    @router.get("/docs")
    async def docs_list(enterprise_id: str | None = Query(None)) -> list[dict[str, Any]]:
        return await gw.list_kb_docs(enterprise_id)

    @router.delete("/docs/{doc_id}")
    async def docs_delete(doc_id: str) -> dict[str, Any]:
        return await gw.delete_kb_doc(doc_id)

    @router.get("/reader/clause", response_model=ReaderLookupResponse)
    async def reader_clause(
        anchor_uri: str | None = Query(None),
        clause_id: str | None = Query(None),
    ) -> ReaderLookupResponse:
        key = anchor_uri or clause_id
        if not key:
            raise HTTPException(status_code=400, detail="Either anchor_uri or clause_id is required")
        return await gw.lookup_clause_for_reader(key)

    @router.get("/reader/raw-pdf/{doc_id}")
    async def reader_raw_pdf(doc_id: str) -> Response:
        src = await gw.stream_raw_pdf(doc_id)
        if isinstance(src, Path):
            return FileResponse(src, media_type="application/pdf")
        return Response(content=src, media_type="application/pdf")

    @router.post("/reader/hotfix")
    async def reader_hotfix(req: HotfixRequest) -> dict[str, Any]:
        return await gw.apply_hotfix(req)

    @router.get("/enterprises")
    async def enterprises_list() -> list[dict[str, Any]]:
        return await gw.list_enterprises()

    @router.put("/enterprises")
    async def enterprises_upsert(req: EnterpriseUpsertRequest) -> dict[str, Any]:
        return await gw.upsert_enterprise(req)

    @router.post("/enterprises/{enterprise_id}/activate")
    async def enterprises_activate(enterprise_id: str) -> dict[str, Any]:
        return await gw.activate_enterprise(enterprise_id)

    @router.get("/notes")
    async def notes_list(enterprise_id: str | None = Query(None)) -> list[dict[str, Any]]:
        return await gw.list_notes(enterprise_id)

    @router.put("/notes")
    async def notes_upsert(req: BookmarkNoteUpsertRequest) -> dict[str, Any]:
        return await gw.upsert_note(req)

    @router.post("/backup/export")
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

    @router.post("/sandbox/purge")
    async def sandbox_purge() -> dict[str, Any]:
        return await gw.purge_sandbox()

    return router


def export_openapi_schema(output_path: Path) -> None:
    class _Stub:
        def __getattr__(self, _: str) -> Any:
            async def _noop(*args: Any, **kwargs: Any) -> Any:
                raise HTTPException(status_code=501, detail="Stub")
            return _noop

    app = FastAPI(title="RAG-8 Compliance Workbench API", version="2.1.0")
    app.include_router(build_workbench_router(cast(WorkbenchApiProtocol, _Stub())))
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(app.openapi(), ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--export-openapi", type=Path, required=True)
    export_openapi_schema(parser.parse_args().export_openapi)
