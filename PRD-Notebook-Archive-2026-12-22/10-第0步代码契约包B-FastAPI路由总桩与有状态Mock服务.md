# 第 0 步全局只读代码契约包（Part B）：通用 Agent MCP 工具桩、本地工作台 FastAPI 路由总桩与 Mock 服务（v2.1 极简版）

> **落盘目标目录**：`D:\Agent-Studio\Web-MCP-Gemini-GoogleAIbuild\Gemini\RAG-8\contracts\api\`
> 彻底去除原 `/plugins/dsh-compliance/api` 宿主私有前缀与冗余接口，统一为标准本地路由 `/api/v1/*`（供本地 Web 工作台 4 大面板使用）与 6 个通用 MCP Tool 契约（供任意 Harness / Agent 挂载，物理无 `kb_store` 写入接口）。

---

## 1. `contracts/api/mcp_tools_stub.py`（任意 Agent 通用 MCP 6 工具契约桩）

```python
# contracts/api/mcp_tools_stub.py
"""
暴露给任意 Harness / Agent 宿主的通用 MCP 工具集契约。
安全不变量：本模块严禁包含任何向 kb_store 永久知识库写入文档的工具函数。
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
        """Tool 1: 获取当前激活受审企业的基础背景（省市区县级联、行业）与待办笔记摘要"""
        resp = await self._kb.search_kb(SearchKbRequest(query="__CONTEXT_PING__", top_k=1))
        return resp.active_enterprise_summary or {}

    async def search_compliance_kb(self, req: SearchKbRequest) -> SearchKbResponse:
        """Tool 2: 多路混合检索永久知识库（支持中外范围切换、按需调阅 SUPERSEDED 历史条款、返回本地原件深链）"""
        return await self._kb.search_kb(req)

    async def stage_ephemeral_audit_doc(self, req: EphemeralStageRequest) -> dict[str, Any]:
        """Tool 3: 将待审方案/制度草稿切片送入带 TTL 自动销毁的临时审稿沙盒（物理隔离永久库）"""
        return await self._audit.stage_ephemeral_doc(req)

    async def get_ephemeral_audit_slices(self, ledger_id: str, offset: int = 0, limit: int = 10) -> dict[str, Any]:
        """Tool 4: 分批读取临时审稿切片与当前进度账本（防长文档上下文压缩遗忘）"""
        return await self._audit.get_audit_slices(ledger_id, offset, limit)

    async def update_ephemeral_audit_ledger(self, ledger_id: str, patch: dict[str, Any]) -> dict[str, Any]:
        """Tool 5: 更新分章审稿发现项、跨文档家规核验记录或导出带批注 .docx"""
        return await self._audit.update_audit_ledger(ledger_id, patch)

    async def verify_output_citations(self, req: CitationVerifyRequest) -> CitationVerifyResult:
        """Tool 6: 校验合规依据深链真实性（放行标注未入库的缺件文件，拦截联网搜索敏感词外泄）"""
        return await self._audit.verify_citations(req)
```

---

## 2. `contracts/api/routes_stub.py`（本地 Web 工作台 4 面板 HTTP 路由总桩）

```python
# contracts/api/routes_stub.py
from __future__ import annotations
import argparse
import json
from pathlib import Path
from typing import Any, Literal, Protocol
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
    model_config = ConfigDict(extra="forbid")
    clause_uri: str
    op_type: Literal["TEXT_FIX", "IMAGE_TO_TEXT"]
    patched_text: str
    crop_bbox: list[float] = Field(default_factory=list)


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
    # 面板 1: 万级批量自动入库 + OCR 异常抽检 + 文档管理
    async def start_batch_ingest(self, req: BatchIngestRequest) -> IngestJobStatus: ...
    async def get_ingest_job(self, job_id: str) -> IngestJobStatus: ...
    async def list_ocr_anomalies(self, only_pending: bool) -> list[OcrAnomalyItem]: ...
    async def get_anomaly_reconstruct_preview(self, review_id: str) -> dict[str, Any]: ...
    async def resolve_ocr_anomaly(self, review_id: str, action: str) -> dict[str, Any]: ...
    async def list_kb_docs(self, enterprise_id: str | None) -> list[dict[str, Any]]: ...
    async def delete_kb_doc(self, doc_id: str) -> dict[str, Any]: ...

    # 面板 2: 跨宿主深链离线 PDF 阅读器与原地双模热修
    async def lookup_clause_for_reader(self, clause_uri: str) -> ReaderLookupResponse: ...
    async def stream_raw_pdf(self, doc_id: str) -> bytes: ...
    async def apply_hotfix(self, req: HotfixRequest) -> dict[str, Any]: ...

    # 面板 3: 极简企业背景档案与书签式笔记
    async def list_enterprises(self) -> list[dict[str, Any]]: ...
    async def upsert_enterprise(self, req: EnterpriseUpsertRequest) -> dict[str, Any]: ...
    async def activate_enterprise(self, enterprise_id: str) -> dict[str, Any]: ...
    async def list_notes(self, enterprise_id: str | None) -> list[dict[str, Any]]: ...
    async def upsert_note(self, req: BookmarkNoteUpsertRequest) -> dict[str, Any]: ...

    # 面板 4: 分包脱敏备份导出与临时沙盒清理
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

    @router.get("/ocr-review/{review_id}/reconstruct")
    async def ocr_review_reconstruct(review_id: str) -> dict[str, Any]:
        return await gw.get_anomaly_reconstruct_preview(review_id)

    @router.post("/ocr-review/{review_id}/resolve")
    async def ocr_review_resolve(review_id: str, action: Literal["FIXED", "IGNORED"] = Query(...)) -> dict[str, Any]:
        return await gw.resolve_ocr_anomaly(review_id, action)

    @router.get("/docs")
    async def docs_list(enterprise_id: str | None = Query(None)) -> list[dict[str, Any]]:
        return await gw.list_kb_docs(enterprise_id)

    @router.delete("/docs/{doc_id}")
    async def docs_delete(doc_id: str) -> dict[str, Any]:
        return await gw.delete_kb_doc(doc_id)

    @router.get("/reader/clause", response_model=ReaderLookupResponse)
    async def reader_clause(clause_uri: str = Query(...)) -> ReaderLookupResponse:
        return await gw.lookup_clause_for_reader(clause_uri)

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
        scope: BackupExportScope = Query(BackupExportScope.PERSONAL_GENERAL_ONLY),
        enterprise_id: str | None = Query(None),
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

    app = FastAPI(title="RAG-8 Compliance Workbench API", version="2.0.0")
    app.include_router(build_workbench_router(_Stub()))  # type: ignore[arg-type]
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(app.openapi(), ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--export-openapi", type=Path, required=True)
    export_openapi_schema(parser.parse_args().export_openapi)
```

---

## 3. `contracts/api/mock_server.py`（供轨道 C 前端独立联调的轻量有状态 Mock 服务）

```python
# contracts/api/mock_server.py
"""启动命令: uvicorn contracts.api.mock_server:app --host 127.0.0.1 --port 18765 --reload"""
from __future__ import annotations
import uuid
from typing import Any
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from contracts.api.routes_stub import (
    BookmarkNoteUpsertRequest,
    EnterpriseUpsertRequest,
    HotfixRequest,
    ReaderLookupResponse,
    build_workbench_router,
)
from contracts.py.enums import BackupExportScope, DocRole, GenreAdapterId, ValidityStatus
from contracts.py.models import (
    BatchIngestRequest,
    EvidenceClauseHit,
    IngestJobStatus,
    OcrAnomalyItem,
)

_DUMMY_PDF = b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n2 0 obj<</Type/Pages/Kids[]/Count 0>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF"


class MockWorkbenchGateway:
    def __init__(self) -> None:
        self.jobs: dict[str, IngestJobStatus] = {
            "job-demo-10k": IngestJobStatus(
                job_id="job-demo-10k",
                total_files=12500,
                auto_passed_files=12482,
                low_conf_warn_files=16,
                failed_files=2,
                job_status="COMPLETED",
            )
        }
        self.anomalies: dict[str, OcrAnomalyItem] = {
            "rev-01": OcrAnomalyItem(
                review_id="rev-01",
                doc_id="doc-gb50016",
                doc_title="建筑设计防火规范 GB 50016-2014(2018年版)",
                page_no=41,
                anomaly_type="SUSPECTED_TEXT_MISCUT_AS_IMAGE",
                severity_score=0.88,
                diagnostic_detail="第 41 页下部检测到高密度墨迹区被切为图片框，疑似漏识条文文字",
                review_status="PENDING",
            )
        }
        self.docs: dict[str, dict[str, Any]] = {
            "doc-gb50016": {
                "doc_id": "doc-gb50016",
                "doc_title": "建筑设计防火规范 GB 50016-2014(2018年版)",
                "doc_role": "EXTERNAL_NORM",
                "genre_adapter": "NAT_STANDARD",
                "enterprise_id": None,
            },
            "doc-corp-hotwork": {
                "doc_id": "doc-corp-hotwork",
                "doc_title": "《A公司动火安全管理规定》",
                "doc_role": "CORP_ACTIVE_RULE",
                "genre_adapter": "GENERIC_FALLBACK",
                "enterprise_id": "ent-a",
            },
        }
        self.removed_docs: set[str] = set()
        self.clauses: dict[str, EvidenceClauseHit] = {
            "GB50016-2014(2018)#3.4.1": EvidenceClauseHit(
                citation_index=1,
                clause_uri="GB50016-2014(2018)#3.4.1",
                doc_id="doc-gb50016",
                doc_title="建筑设计防火规范 GB 50016-2014(2018年版)",
                std_code="GB 50016-2014",
                doc_role=DocRole.EXTERNAL_NORM,
                genre_adapter=GenreAdapterId.NAT_STANDARD,
                validity_status=ValidityStatus.ACTIVE,
                display_text="3.4.1 甲类厂房与重要公共建筑的防火间距不应小于 50m，与明火或散发火花地点的防火间距不应小于 30m。",
                explanation_text="【条文说明】本条规定了甲类厂房的防火间距底线。",
                reader_deeplink_url="http://127.0.0.1:18765/workbench/reader?clause_uri=GB50016-2014(2018)%233.4.1",
                page_no=41,
                bbox=[0.1, 0.2, 0.88, 0.35],
            )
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
            job_id=jid, total_files=n, auto_passed_files=n, low_conf_warn_files=0, failed_files=0, job_status="COMPLETED"
        )
        self.jobs[jid] = status
        return status

    async def get_ingest_job(self, job_id: str) -> IngestJobStatus:
        if job_id not in self.jobs:
            raise HTTPException(status_code=404, detail="job not found")
        return self.jobs[job_id]

    async def list_ocr_anomalies(self, only_pending: bool) -> list[OcrAnomalyItem]:
        return [x for x in self.anomalies.values() if not only_pending or x.review_status == "PENDING"]

    async def get_anomaly_reconstruct_preview(self, review_id: str) -> dict[str, Any]:
        item = self.anomalies.get(review_id)
        if not item:
            raise HTTPException(status_code=404, detail="review_id not found")
        return {"item": item.model_dump(), "raw_pdf_url": f"/api/v1/reader/raw-pdf/{item.doc_id}", "overlays": []}

    async def resolve_ocr_anomaly(self, review_id: str, action: str) -> dict[str, Any]:
        if review_id not in self.anomalies:
            raise HTTPException(status_code=404, detail="review_id not found")
        self.anomalies[review_id].review_status = action  # type: ignore[assignment]
        return {"review_id": review_id, "review_status": action}

    async def list_kb_docs(self, enterprise_id: str | None) -> list[dict[str, Any]]:
        return [d for d in self.docs.values() if not enterprise_id or d["enterprise_id"] in (None, enterprise_id)]

    async def delete_kb_doc(self, doc_id: str) -> dict[str, Any]:
        if doc_id not in self.docs:
            raise HTTPException(status_code=404, detail="doc_id not found")
        self.docs.pop(doc_id)
        self.removed_docs.add(doc_id)
        return {"deleted_doc_id": doc_id}

    async def lookup_clause_for_reader(self, clause_uri: str) -> ReaderLookupResponse:
        hit = self.clauses.get(clause_uri)
        if not hit:
            raise HTTPException(status_code=404, detail="clause_uri not found")
        if hit.doc_id in self.removed_docs:
            return ReaderLookupResponse(status="SOURCE_REMOVED_BY_USER", friendly_message="该源文档已由用户移除。")
        return ReaderLookupResponse(status="OK", clause=hit, raw_pdf_url=f"/api/v1/reader/raw-pdf/{hit.doc_id}")

    async def stream_raw_pdf(self, doc_id: str) -> bytes:
        return _DUMMY_PDF

    async def apply_hotfix(self, req: HotfixRequest) -> dict[str, Any]:
        if req.clause_uri not in self.clauses:
            raise HTTPException(status_code=404, detail="clause_uri not found")
        self.clauses[req.clause_uri].display_text = req.patched_text
        return {"status": "SYNCED", "clause_uri": req.clause_uri}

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
        name = "rag8_personal_general.zip" if scope == BackupExportScope.PERSONAL_GENERAL_ONLY else f"rag8_full_{enterprise_id or 'all'}.zip"
        return name, b"PK\x03\x04MOCK_ZIP"

    async def purge_sandbox(self) -> dict[str, Any]:
        return {"purged": True}


app = FastAPI(title="RAG-8 Mock Workbench Server", version="2.0.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
app.include_router(build_workbench_router(MockWorkbenchGateway()))
```
