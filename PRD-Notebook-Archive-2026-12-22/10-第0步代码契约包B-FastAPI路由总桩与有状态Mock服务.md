# 第 0 步全局只读代码契约包（Part B）：通用 Agent MCP 工具桩、本地工作台 FastAPI 路由总桩与 Mock 服务（v2.1 兼容 omega-ir v1.2 & RAG-Retrieval 定稿版）

> **落盘目标目录**：`D:\Agent-Studio\Web-MCP-Gemini-GoogleAIbuild\Gemini\ComplianceRAG\contractspi\`
> 本契约包已与已落盘并通过 FastAPI `TestClient` 全路由冒烟验证及 `stage-gate (ruff+ty+biome+gitleaks)` 静态门禁的 `contracts/api/*` 100% 字节级同步：统一本地工作台路由 `/api/v1/*`（已自动导出 `contracts/ts/openapi.json` 与 `contracts/ts/api_types.d.ts`）与 6 个不挑宿主的通用 MCP Tool 契约（对永久库 `kb_store` 严格只读）。

---

## 1. `contracts/api/mcp_tools_stub.py`（任意 Agent 通用 MCP 6 工具契约桩）

```python
# SPDX-License-Identifier: MIT
"""
Host-agnostic MCP 6-tool contract exposed to any Harness / Agent.
Security invariant: ZERO tools in this module can write documents into permanent `kb_store`.
"""

from __future__ import annotations

from typing import Any

from contracts.py.models import (
    CitationVerifyRequest,
    CitationVerifyResult,
    EphemeralStageRequest,
    SearchKbRequest,
    SearchKbResponse,
)
from contracts.py.protocols import CoreKbProtocol, EphemeralAuditProtocol


class UniversalComplianceMcpTools:
    def __init__(self, kb: CoreKbProtocol, audit: EphemeralAuditProtocol) -> None:
        self._kb = kb
        self._audit = audit

    async def get_active_enterprise_context(self) -> dict[str, Any]:
        """Tool 1: Fetch active enterprise region cascade, industry tag, and open todo summary."""
        resp = await self._kb.search_kb(SearchKbRequest(query="__CONTEXT_PING__", top_k=1))
        return resp.active_enterprise_summary or {}

    async def search_compliance_kb(self, req: SearchKbRequest) -> SearchKbResponse:
        """Tool 2: Hybrid search permanent `kb_store` returning AnchorURI v1 & offline PDF deep-links."""
        return await self._kb.search_kb(req)

    async def stage_ephemeral_audit_doc(self, req: EphemeralStageRequest) -> dict[str, Any]:
        """Tool 3: Slice draft plan/rule into TTL-expiring `ephemeral_sandbox` (never touches `kb_store`)."""
        return await self._audit.stage_ephemeral_doc(req)

    async def get_ephemeral_audit_slices(self, ledger_id: str, offset: int = 0, limit: int = 10) -> dict[str, Any]:
        """Tool 4: Paginate draft slices + `AuditHandoffLedger` state across long review turns."""
        return await self._audit.get_audit_slices(ledger_id, offset, limit)

    async def update_ephemeral_audit_ledger(self, ledger_id: str, patch: dict[str, Any]) -> dict[str, Any]:
        """Tool 5: Record chapter review findings, cross-doc rule checks, or trigger commented .docx export."""
        return await self._audit.update_audit_ledger(ledger_id, patch)

    async def verify_output_citations(self, req: CitationVerifyRequest) -> CitationVerifyResult:
        """Tool 6: Verify citation AnchorURIs/clause_ids, allow unuploaded missing-doc notices, block sensitive leaks."""
        return await self._audit.verify_citations(req)
```

---

## 2. `contracts/api/routes_stub.py`（本地 Web 工作台 `/api/v1/*` 路由总桩与 OpenAPI 导出器）

```python
# SPDX-License-Identifier: MIT
"""Local Web Workbench (/api/v1/*) FastAPI router contract & OpenAPI schema exporter."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Annotated, Any, Literal, Protocol, cast

from fastapi import APIRouter, FastAPI, HTTPException, Query
from fastapi.responses import Response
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
    async def stream_raw_pdf(self, doc_id: str) -> bytes: ...
    async def apply_hotfix(self, req: HotfixRequest) -> dict[str, Any]: ...
    async def list_enterprises(self) -> list[dict[str, Any]]: ...
    async def upsert_enterprise(self, req: EnterpriseUpsertRequest) -> dict[str, Any]: ...
    async def activate_enterprise(self, enterprise_id: str) -> dict[str, Any]: ...
    async def list_notes(self, enterprise_id: str | None) -> list[dict[str, Any]]: ...
    async def upsert_note(self, req: BookmarkNoteUpsertRequest) -> dict[str, Any]: ...
    async def export_backup(self, scope: BackupExportScope, enterprise_id: str | None) -> tuple[str, bytes]: ...
    async def purge_sandbox(self) -> dict[str, Any]: ...


def build_workbench_router(gw: WorkbenchApiProtocol) -> APIRouter:
    router = APIRouter(prefix="/api/v1", tags=["ComplianceRAG-Workbench"])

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
        return Response(content=await gw.stream_raw_pdf(doc_id), media_type="application/pdf")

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

    app = FastAPI(title="ComplianceRAG Compliance Workbench API", version="2.1.0")
    app.include_router(build_workbench_router(cast(WorkbenchApiProtocol, _Stub())))
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(app.openapi(), ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--export-openapi", type=Path, required=True)
    export_openapi_schema(parser.parse_args().export_openapi)
```

---

## 3. `contracts/api/mock_server.py`（供 Track C 独立并行联调的有状态 Mock 服务）

```python
# SPDX-License-Identifier: MIT
"""Stateful Track-C mock server (`uvicorn contracts.api.mock_server:app --host 127.0.0.1 --port 18765`)."""

from __future__ import annotations

import uuid
from typing import Any, Literal

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware

from contracts.api.routes_stub import (
    BookmarkNoteUpsertRequest,
    EnterpriseUpsertRequest,
    HotfixRequest,
    ReaderLookupResponse,
    build_workbench_router,
)
from contracts.py.enums import (
    BackupExportScope,
    DocRole,
    GenreAdapterId,
    ValidityStatus,
)
from contracts.py.models import (
    BatchIngestRequest,
    EvidenceClauseHit,
    IngestJobStatus,
    OcrAnomalyItem,
)

_DUMMY_PDF = (
    b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
    b"2 0 obj<</Type/Pages/Kids[]/Count 0>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF"
)
_SAMPLE_URI = (
    'omega://L2/GB500162014@2018#3.4.1'
    '?loc=pdf_bbox:{"bbox":[0.1,0.2,0.88,0.35],"page":41,"rot":0}'
)


class MockWorkbenchGateway:
    def __init__(self) -> None:
        self.jobs: dict[str, IngestJobStatus] = {
            "job-demo-10k": IngestJobStatus(
                job_id="job-demo-10k",
                total_files=12500,
                auto_passed_files=12482,
                low_conf_warn_files=16,
                failed_files=2,
                peak_gpu_memory_mb=4210.5,
                total_elapsed_ms=184000,
                job_status="COMPLETED",
            )
        }
        self.anomalies: dict[str, OcrAnomalyItem] = {
            "alert-01": OcrAnomalyItem(
                alert_id="alert-01",
                doc_id="doc_gb50016_2014",
                doc_title="建筑设计防火规范 GB 50016-2014(2018年版)",
                owner_clause_id="doc_gb50016_2014::cl_3_4_1",
                page_no=41,
                reason="SUSPECTED_TEXT_MISCUT_AS_IMAGE",
                confidence_score=0.34,
                severity_score=0.88,
                diagnostic_detail="第 41 页下部高密度墨迹连通域被误切为图片框，疑似漏识条文文字",
                bbox=[0.1, 0.55, 0.88, 0.72],
                raw_crop_image_rel_path="alerts/alert-01_raw.png",
                review_status="PENDING",
            )
        }
        self.docs: dict[str, dict[str, Any]] = {
            "doc_gb50016_2014": {
                "doc_id": "doc_gb50016_2014",
                "norm_std_code": "GB500162014",
                "std_code_raw": "GB 50016-2014",
                "title": "建筑设计防火规范 GB 50016-2014(2018年版)",
                "corpus_layer": "L2",
                "doc_role": "EXTERNAL_NORM",
                "genre_adapter": "NAT_STANDARD",
                "enterprise_id": None,
            },
            "doc_corp_hotwork": {
                "doc_id": "doc_corp_hotwork",
                "norm_std_code": "CORP_HOTWORK_2026",
                "std_code_raw": "Q/ENT-A-EHS-01",
                "title": "《A公司动火安全管理规定》",
                "corpus_layer": "L4",
                "doc_role": "CORP_ACTIVE_RULE",
                "genre_adapter": "GENERIC_FALLBACK",
                "enterprise_id": "ent-a",
            },
        }
        self.removed_docs: set[str] = set()
        sample_hit = EvidenceClauseHit(
            citation_index=1,
            clause_id="doc_gb50016_2014::cl_3_4_1",
            anchor_uri=_SAMPLE_URI,
            doc_id="doc_gb50016_2014",
            doc_title="建筑设计防火规范 GB 50016-2014(2018年版)",
            norm_std_code="GB500162014",
            std_code_raw="GB 50016-2014",
            clause_path="3.4.1",
            doc_role=DocRole.EXTERNAL_NORM,
            genre_adapter=GenreAdapterId.NAT_STANDARD,
            validity_status=ValidityStatus.ACTIVE,
            deontic_level=4,
            is_mandatory_bold=True,
            body_text="3.4.1 甲类厂房与重要公共建筑的防火间距不应小于 50m，与明火或散发火花地点的防火间距不应小于 30m。",
            explanation_text="【条文说明】本条规定了甲类厂房的防火间距强制性底线。",
            locator_type="pdf_bbox",
            locator={"page": 41, "bbox": [0.1, 0.2, 0.88, 0.35], "rot": 0, "coord_origin": "TOPLEFT"},
            normative_digest="4f8c9b2e1a7d3056c2b1e9087a654321",
            reader_deeplink_url="http://127.0.0.1:18765/workbench/reader?clause_id=doc_gb50016_2014%3A%3Acl_3_4_1",
        )
        self.clauses: dict[str, EvidenceClauseHit] = {
            sample_hit.anchor_uri: sample_hit,
            sample_hit.clause_id: sample_hit,
        }
        self.enterprises: dict[str, dict[str, Any]] = {
            "ent-a": {
                "enterprise_id": "ent-a",
                "enterprise_name": "某半导体制造（苏州）有限公司",
                "region_code": "320571",
                "industry_tag": "半导体制造",
                "background_note": "",
                "is_active": True,
            }
        }
        self.notes: dict[str, dict[str, Any]] = {}

    async def start_batch_ingest(self, req: BatchIngestRequest) -> IngestJobStatus:
        if req.doc_role == DocRole.CORP_ACTIVE_RULE and not req.enterprise_id:
            raise HTTPException(status_code=400, detail="CORP_ACTIVE_RULE 必须指定归属 enterprise_id")
        jid = f"job-{uuid.uuid4().hex[:6]}"
        n = len(req.folder_or_file_paths)
        status = IngestJobStatus(
            job_id=jid,
            total_files=n,
            auto_passed_files=n,
            low_conf_warn_files=0,
            failed_files=0,
            job_status="COMPLETED",
        )
        self.jobs[jid] = status
        return status

    async def get_ingest_job(self, job_id: str) -> IngestJobStatus:
        if job_id not in self.jobs:
            raise HTTPException(status_code=404, detail="job not found")
        return self.jobs[job_id]

    async def list_ocr_anomalies(self, only_pending: bool) -> list[OcrAnomalyItem]:
        return [x for x in self.anomalies.values() if not only_pending or x.review_status == "PENDING"]

    async def get_anomaly_reconstruct_preview(self, alert_id: str) -> dict[str, Any]:
        item = self.anomalies.get(alert_id)
        if not item:
            raise HTTPException(status_code=404, detail="alert_id not found")
        return {"item": item.model_dump(), "raw_pdf_url": f"/api/v1/reader/raw-pdf/{item.doc_id}", "overlays": []}

    async def resolve_ocr_anomaly(self, alert_id: str, action: Literal["FIXED", "IGNORED"]) -> dict[str, Any]:
        if alert_id not in self.anomalies:
            raise HTTPException(status_code=404, detail="alert_id not found")
        self.anomalies[alert_id].review_status = action
        return {"alert_id": alert_id, "review_status": action}

    async def list_kb_docs(self, enterprise_id: str | None) -> list[dict[str, Any]]:
        return [d for d in self.docs.values() if not enterprise_id or d["enterprise_id"] in (None, enterprise_id)]

    async def delete_kb_doc(self, doc_id: str) -> dict[str, Any]:
        if doc_id not in self.docs:
            raise HTTPException(status_code=404, detail="doc_id not found")
        self.docs.pop(doc_id)
        self.removed_docs.add(doc_id)
        return {"deleted_doc_id": doc_id}

    async def lookup_clause_for_reader(self, anchor_uri_or_clause_id: str) -> ReaderLookupResponse:
        hit = self.clauses.get(anchor_uri_or_clause_id)
        if not hit:
            raise HTTPException(status_code=404, detail="clause not found")
        if hit.doc_id in self.removed_docs:
            return ReaderLookupResponse(status="SOURCE_REMOVED_BY_USER", friendly_message="该源文档已由用户移除。")
        return ReaderLookupResponse(status="OK", clause=hit, raw_pdf_url=f"/api/v1/reader/raw-pdf/{hit.doc_id}")

    async def stream_raw_pdf(self, doc_id: str) -> bytes:
        return _DUMMY_PDF

    async def apply_hotfix(self, req: HotfixRequest) -> dict[str, Any]:
        key = req.anchor_uri if req.anchor_uri in self.clauses else (req.clause_id or "")
        if key not in self.clauses:
            raise HTTPException(status_code=404, detail="clause not found")
        hit = self.clauses[key]
        hit.body_text = req.patched_text
        hit.verification_state = "HUMAN_VERIFIED"
        return {"status": "SYNCED", "clause_id": hit.clause_id, "anchor_uri": hit.anchor_uri}

    async def list_enterprises(self) -> list[dict[str, Any]]:
        return list(self.enterprises.values())

    async def upsert_enterprise(self, req: EnterpriseUpsertRequest) -> dict[str, Any]:
        eid = req.enterprise_id or f"ent-{uuid.uuid4().hex[:6]}"
        self.enterprises[eid] = {"enterprise_id": eid, "is_active": False, **req.model_dump(exclude={"enterprise_id"})}
        return self.enterprises[eid]

    async def activate_enterprise(self, enterprise_id: str) -> dict[str, Any]:
        if enterprise_id not in self.enterprises:
            raise HTTPException(status_code=404, detail="enterprise not found")
        for k, v in self.enterprises.items():
            v["is_active"] = k == enterprise_id
        return self.enterprises[enterprise_id]

    async def list_notes(self, enterprise_id: str | None) -> list[dict[str, Any]]:
        return [
            n for n in self.notes.values()
            if n["scope_type"] == "PERSONAL_GENERAL" or n["enterprise_id"] == enterprise_id
        ]

    async def upsert_note(self, req: BookmarkNoteUpsertRequest) -> dict[str, Any]:
        if req.scope_type == "ENTERPRISE_PRIVATE" and not req.enterprise_id:
            raise HTTPException(status_code=400, detail="企业私有笔记必须绑定 enterprise_id")
        nid = req.note_id or f"note-{uuid.uuid4().hex[:6]}"
        self.notes[nid] = {"note_id": nid, **req.model_dump(exclude={"note_id"})}
        return self.notes[nid]

    async def export_backup(self, scope: BackupExportScope, enterprise_id: str | None) -> tuple[str, bytes]:
        name = (
            "compliancerag_personal_general.zip"
            if scope == BackupExportScope.PERSONAL_GENERAL_ONLY
            else f"compliancerag_full_{enterprise_id or 'all'}.zip"
        )
        return name, b"PK\x03\x04MOCK_ZIP"

    async def purge_sandbox(self) -> dict[str, Any]:
        return {"purged": True}


app = FastAPI(title="ComplianceRAG Mock Workbench Server", version="2.1.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
app.include_router(build_workbench_router(MockWorkbenchGateway()))
```
