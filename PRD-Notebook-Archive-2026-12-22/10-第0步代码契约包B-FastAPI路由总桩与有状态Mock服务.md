第 0 步全局只读代码契约包（Part B）：FastAPI 路由总桩与轨道 C 有状态 Mock 联调服务

文档用途

：直接落盘至 

D:\Agent-Studio\dsh-compliance-engine\contracts\api\

 目录下的 

routes_stub.py

 与 

mock_server.py

。支撑一键导出 TypeScript 接口类型 

api_types.d.ts

，并提供内置完整内存状态联动（双入口物理隔离、删库墓碑与反向指针保护、原地双模热修、多企业切换隔离）的本地联调沙盒。


--------------------------------------------------------------------------------


1. 

contracts/api/routes_stub.py

（前后端 HTTP 路由总桩与 OpenAPI 导出器）

# contracts/api/routes_stub.py
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Literal, Protocol

from fastapi import APIRouter, FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field

from contracts.py.enums import AuditReviewMode, BehaviorSignal, OverrideOpType
from contracts.py.models_reasoning import (
    AuditTurnResponse,
    EnterpriseProfileDraft,
    TreeTurnRequest,
    TreeTurnResponse,
)
from contracts.py.models_retrieval import WeldedClauseClosure


# ==================== 工作台六大面板补充 HTTP DTO ====================

class EphemeralUploadResponse(BaseModel):
    """通道 1：聊天框拖入临时待审稿/补充作业票响应（物理禁入 private_overlay，拷问 59）"""
    model_config = ConfigDict(extra="forbid")

    ephemeral_doc_id: str
    session_id: str
    filename: str
    upload_purpose: Literal["AUDIT_DRAFT", "SUPPLEMENT_ATTACHMENT", "TEMP_MIXTURE_SDS"]
    detected_review_mode: AuditReviewMode
    frame_count: int
    persisted_to_permanent_kb: Literal[False] = False


class AuditTurnRequest(BaseModel):
    """长文档挑刺推进请求（支持开审预扫描、回复阻塞前提、按章推进、补传附件续审）"""
    model_config = ConfigDict(extra="forbid")

    session_id: str
    enterprise_id: str
    ephemeral_doc_id: str
    action: Literal["PRE_SCAN", "CONFIRM_PREMISES_AND_RUN", "RESUME_BROKEN_BRANCH"]
    confirmed_premises: dict[str, Any] = Field(default_factory=dict)
    supplement_ephemeral_doc_id: str | None = None


# --- 面板 1：入库、1:1 回拼确认台与资产/缺件台账 ---

class StagingItemSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    staging_id: str
    source_channel: Literal["WORKBENCH_UPLOAD", "CRAWLER_PDF_REVIEW"]
    doc_category: str
    ocr_branch: Literal["GB_SEMANTIC", "GENERIC_LAYOUT"]
    doc_title: str
    page_count: int
    review_status: Literal["PENDING", "APPROVED", "DISCARDED"]
    created_at: str


class ReconstructBoxOverlay(BaseModel):
    """1:1 原样版式回拼单框叠层（支撑左原件、右回拼同屏核对与顺手热修，拷问 63B）"""
    model_config = ConfigDict(extra="forbid")

    box_id: str
    clause_uri_preview: str
    block_kind: Literal["TEXT", "MANDATORY_BOLD_TEXT", "MULTI_HEADER_TABLE", "FIGURE_CROP"]
    bbox: list[float]                   # [x0, y0, x1, y1] 归一化坐标
    reconstructed_html_or_text: str
    is_mandatory_black_bold: bool = False


class ReconstructPagePreview(BaseModel):
    model_config = ConfigDict(extra="forbid")

    staging_id: str
    doc_title: str
    ocr_branch: Literal["GB_SEMANTIC", "GENERIC_LAYOUT"]
    page_no: int
    total_pages: int
    raw_page_image_url: str
    overlays: list[ReconstructBoxOverlay]
    toc_tree: list[dict[str, Any]] = Field(default_factory=list)


class StageCommitRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enterprise_id: str | None = None
    replace_existing_doc_id: str | None = None  # 换版替换旧家规/旧标准时传入，触发反向指针保留 (拷问 67)
    version_tag: str = "v1"
    inline_box_fixes: dict[str, str] = Field(default_factory=dict)


class PrivateDocLedgerView(BaseModel):
    """面板 1 私有文档与缺件断链台账聚合视图"""
    model_config = ConfigDict(extra="forbid")

    docs: list[dict[str, Any]]
    broken_branch_missing_docs: list[dict[str, Any]]
    tombstones: list[dict[str, Any]]


class DeletePrivateDocResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    deleted_doc_id: str
    tombstone_recorded: bool
    affected_profile_node_ids: list[str]  # 已自动追加“关联家规/标准已移除，请复核”的企业现状节点


# --- 面板 2：结构化企业 / 项目基本情况表编辑器 ---

class EnterpriseProfileCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enterprise_name: str
    region_code: str
    industry_code: str
    enable_intl_dual_track: bool = False
    privacy_mode: Literal["MINIMAL", "STRUCTURED_FULL"] = "MINIMAL"


class FacilityNodeUpsertRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    node_id: str | None = None
    parent_node_id: str | None = None
    node_type: Literal["PHASE_FAB", "WORKSHOP", "WAREHOUSE", "GAS_STATION", "PROCESS_TOOL", "ENV_FACILITY"]
    node_name: str
    built_year: int | None = None
    last_expansion_year: int | None = None
    has_expansion: bool = False
    bound_oem_doc_id: str | None = None


class EnterpriseFullTreeView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enterprise: dict[str, Any]
    nodes: list[dict[str, Any]]
    chemical_inventory: list[dict[str, Any]]


# --- 面板 3：论文角标离线原件阅读器与双模 OCR 热修 ---

class ReaderClauseLookupResponse(BaseModel):
    """点击论文角标 [n] 拉起右侧抽屉的响应（兼容删库优雅降级状态码，拷问 38.2 / 39.1B / 71）"""
    model_config = ConfigDict(extra="forbid")

    status: Literal["OK", "PRIVATE_SOURCE_REMOVED_BY_USER"]
    removed_doc_title: str | None = None
    friendly_message: str = ""
    closure: WeldedClauseClosure | None = None
    offline_pdf_stream_url: str | None = None


class OverrideHotfixRequest(BaseModel):
    """双模原地 OCR 热修请求（错字替换 + 误切图片框补录文字，拷问 29 / 38.2 / 纠偏 14）"""
    model_config = ConfigDict(extra="forbid")

    target_clause_uri: str
    target_store: Literal["PUBLIC_BASE", "PRIVATE_OVERLAY"]
    op_type: OverrideOpType
    patched_display_text: str
    miscut_crop_bbox: list[float] = Field(default_factory=list)


class OverrideHotfixResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    op_id: str
    target_clause_uri: str
    fts_and_vec_synced: bool
    persisted_in_overlay: Literal[True] = True


# --- 面板 4：双层实战批注、书签标签、熔断复核与负样本调教 ---

class DualLayerNoteCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enterprise_id: str
    linked_clause_uris: list[str]
    note_content: str
    preferred_node_id: str | None = None
    is_bookmarked: bool = False
    tags: list[str] = Field(default_factory=list)
    rectification_status: Literal["NONE", "TODO_UNFINISHED", "COMPLETED"] = "NONE"
    manual_layer_override: Literal["AUTO_LLM", "LAYER1_ENTERPRISE_NODE", "LAYER2_REGIONAL_PUBLIC"] = "AUTO_LLM"


class DualLayerNotePatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    triage_layer: Literal["LAYER1_ENTERPRISE_NODE", "LAYER2_REGIONAL_PUBLIC"] | None = None
    target_node_id: str | None = None
    rectification_status: Literal["NONE", "TODO_UNFINISHED", "COMPLETED"] | None = None
    clear_exemption_freeze_after_review: bool = False


class NegativeFeedbackCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query_text: str
    industry_code: str = ""
    rejected_clause_uri: str
    positive_clause_uris: list[str] = Field(default_factory=list)


# --- 面板 5 & 面板 6：省市县爬虫订阅、Delta Pack 轻提醒与心血包迁移 ---

class PortalSubscriptionUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    portal_ids: list[str]
    is_active: bool


class DeltaPackApplyResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    new_public_base_version: str
    changed_clause_count: int
    frozen_exemption_note_ids: list[str]
    generated_light_alerts: list[dict[str, Any]]
    emitted_signals: list[BehaviorSignal] = Field(default_factory=lambda: [BehaviorSignal.LIGHT_ALERT_ONLY])


class OverlayRestoreResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    restored_overlay_id: str
    archived_base_version: str
    current_machine_base_version: str
    rescanned_light_alert_count: int
    frozen_exemption_count: int


# ==================== 网关依赖反转协议 ====================

class WorkbenchGatewayProtocol(Protocol):
    async def run_tree_turn(self, req: TreeTurnRequest) -> TreeTurnResponse: ...
    async def upload_ephemeral(
        self, session_id: str, upload_purpose: str, file_name: str, raw_bytes: bytes
    ) -> EphemeralUploadResponse: ...
    async def run_audit_turn(self, req: AuditTurnRequest) -> AuditTurnResponse: ...
    async def export_annotated_docx(self, ephemeral_doc_id: str) -> tuple[str, bytes]: ...

    # Panel 1
    async def stage_workbench_upload(
        self, doc_category: str, file_name: str, raw_bytes: bytes
    ) -> StagingItemSummary: ...
    async def list_staging_items(self, source_channel: str | None) -> list[StagingItemSummary]: ...
    async def get_reconstruct_preview(self, staging_id: str, page_no: int) -> ReconstructPagePreview: ...
    async def commit_staged_doc(self, staging_id: str, req: StageCommitRequest) -> dict[str, Any]: ...
    async def get_private_doc_ledger(self, enterprise_id: str | None) -> PrivateDocLedgerView: ...
    async def delete_private_doc(self, doc_id: str) -> DeletePrivateDocResponse: ...

    # Panel 2
    async def list_enterprises(self) -> list[dict[str, Any]]: ...
    async def create_enterprise(self, req: EnterpriseProfileCreateRequest) -> dict[str, Any]: ...
    async def activate_enterprise(self, enterprise_id: str) -> dict[str, Any]: ...
    async def get_enterprise_tree(self, enterprise_id: str) -> EnterpriseFullTreeView: ...
    async def upsert_facility_node(self, enterprise_id: str, req: FacilityNodeUpsertRequest) -> dict[str, Any]: ...
    async def replace_chemical_inventory(self, enterprise_id: str, rows: list[dict[str, Any]]) -> dict[str, Any]: ...
    async def bootstrap_extract_profile(self, file_name: str, raw_bytes: bytes) -> EnterpriseProfileDraft: ...

    # Panel 3
    async def lookup_reader_clause(self, clause_uri: str, enterprise_id: str) -> ReaderClauseLookupResponse: ...
    async def stream_offline_file(self, store: str, rel_path: str) -> tuple[str, bytes]: ...
    async def apply_override_hotfix(self, req: OverrideHotfixRequest) -> OverrideHotfixResponse: ...

    # Panel 4
    async def list_dual_layer_notes(self, enterprise_id: str, region_code: str) -> dict[str, Any]: ...
    async def create_dual_layer_note(self, req: DualLayerNoteCreateRequest) -> dict[str, Any]: ...
    async def patch_dual_layer_note(self, note_id: str, req: DualLayerNotePatchRequest) -> dict[str, Any]: ...
    async def list_negative_feedback(self) -> list[dict[str, Any]]: ...
    async def add_negative_feedback(self, req: NegativeFeedbackCreateRequest) -> dict[str, Any]: ...
    async def revoke_negative_feedback(self, feedback_id: str) -> dict[str, Any]: ...

    # Panel 5 & 6
    async def list_gov_portals(self, region_code: str | None) -> dict[str, Any]: ...
    async def update_portal_subscriptions(self, req: PortalSubscriptionUpdateRequest) -> dict[str, Any]: ...
    async def apply_delta_pack(self, pack_name: str) -> DeltaPackApplyResponse: ...
    async def list_light_alerts(self, enterprise_id: str | None) -> list[dict[str, Any]]: ...
    async def ack_light_alert(self, alert_id: str) -> dict[str, Any]: ...
    async def export_overlay_bundle(self) -> tuple[str, bytes]: ...
    async def restore_overlay_bundle(self, file_name: str, raw_bytes: bytes) -> OverlayRestoreResponse: ...


# ==================== FastAPI Router 工厂 ====================

API_PREFIX = "/plugins/dsh-compliance/api"


def build_compliance_router(gw: WorkbenchGatewayProtocol) -> APIRouter:
    router = APIRouter(prefix=API_PREFIX, tags=["DSH-Compliance-Workbench"])

    # --- 聊天主界面：树状追问 & 临时审稿沙盒 (通道 1) ---
    @router.post("/chat/tree-turn", response_model=TreeTurnResponse)
    async def chat_tree_turn(req: TreeTurnRequest) -> TreeTurnResponse:
        return await gw.run_tree_turn(req)

    @router.post("/audit/ephemeral-upload", response_model=EphemeralUploadResponse)
    async def audit_ephemeral_upload(
        session_id: str = Form(...),
        upload_purpose: Literal["AUDIT_DRAFT", "SUPPLEMENT_ATTACHMENT", "TEMP_MIXTURE_SDS"] = Form("AUDIT_DRAFT"),
        file: UploadFile = File(...),
    ) -> EphemeralUploadResponse:
        return await gw.upload_ephemeral(session_id, upload_purpose, file.filename or "draft.docx", await file.read())

    @router.post("/audit/run-turn", response_model=AuditTurnResponse)
    async def audit_run_turn(req: AuditTurnRequest) -> AuditTurnResponse:
        return await gw.run_audit_turn(req)

    @router.get("/audit/export-annotated/{ephemeral_doc_id}")
    async def audit_export_annotated(ephemeral_doc_id: str) -> Response:
        filename, content = await gw.export_annotated_docx(ephemeral_doc_id)
        return Response(
            content=content,
            media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    # --- 面板 1：知识入库 (通道 2)、1:1 回拼确认台与资产/缺件台账 ---
    @router.post("/kb/stage-upload", response_model=StagingItemSummary)
    async def kb_stage_upload(
        doc_category: str = Form(...),
        file: UploadFile = File(...),
    ) -> StagingItemSummary:
        return await gw.stage_workbench_upload(doc_category, file.filename or "doc.pdf", await file.read())

    @router.get("/kb/staging-list", response_model=list[StagingItemSummary])
    async def kb_staging_list(
        source_channel: Literal["WORKBENCH_UPLOAD", "CRAWLER_PDF_REVIEW"] | None = Query(None),
    ) -> list[StagingItemSummary]:
        return await gw.list_staging_items(source_channel)

    @router.get("/kb/reconstruct-preview/{staging_id}", response_model=ReconstructPagePreview)
    async def kb_reconstruct_preview(staging_id: str, page_no: int = Query(1, ge=1)) -> ReconstructPagePreview:
        return await gw.get_reconstruct_preview(staging_id, page_no)

    @router.post("/kb/stage-commit/{staging_id}")
    async def kb_stage_commit(staging_id: str, req: StageCommitRequest) -> dict[str, Any]:
        return await gw.commit_staged_doc(staging_id, req)

    @router.get("/kb/private-docs", response_model=PrivateDocLedgerView)
    async def kb_private_docs(enterprise_id: str | None = Query(None)) -> PrivateDocLedgerView:
        return await gw.get_private_doc_ledger(enterprise_id)

    @router.delete("/kb/private-docs/{doc_id}", response_model=DeletePrivateDocResponse)
    async def kb_delete_private_doc(doc_id: str) -> DeletePrivateDocResponse:
        return await gw.delete_private_doc(doc_id)

    # --- 面板 2：结构化企业 / 项目基本情况表编辑器 ---
    @router.get("/profile/enterprises")
    async def profile_list_enterprises() -> list[dict[str, Any]]:
        return await gw.list_enterprises()

    @router.post("/profile/enterprises")
    async def profile_create_enterprise(req: EnterpriseProfileCreateRequest) -> dict[str, Any]:
        return await gw.create_enterprise(req)

    @router.post("/profile/enterprises/{enterprise_id}/activate")
    async def profile_activate_enterprise(enterprise_id: str) -> dict[str, Any]:
        return await gw.activate_enterprise(enterprise_id)

    @router.get("/profile/enterprises/{enterprise_id}/tree", response_model=EnterpriseFullTreeView)
    async def profile_get_tree(enterprise_id: str) -> EnterpriseFullTreeView:
        return await gw.get_enterprise_tree(enterprise_id)

    @router.put("/profile/enterprises/{enterprise_id}/nodes")
    async def profile_upsert_node(enterprise_id: str, req: FacilityNodeUpsertRequest) -> dict[str, Any]:
        return await gw.upsert_facility_node(enterprise_id, req)

    @router.put("/profile/enterprises/{enterprise_id}/inventory")
    async def profile_replace_inventory(enterprise_id: str, rows: list[dict[str, Any]]) -> dict[str, Any]:
        return await gw.replace_chemical_inventory(enterprise_id, rows)

    @router.post("/profile/bootstrap-extract", response_model=EnterpriseProfileDraft)
    async def profile_bootstrap_extract(file: UploadFile = File(...)) -> EnterpriseProfileDraft:
        return await gw.bootstrap_extract_profile(file.filename or "ledger.xlsx", await file.read())

    # --- 面板 3：论文角标离线原件阅读器与双模 OCR 热修 ---
    @router.get("/reader/clause", response_model=ReaderClauseLookupResponse)
    async def reader_lookup_clause(
        clause_uri: str = Query(...),
        enterprise_id: str = Query("ent-fab-suzhou"),
    ) -> ReaderClauseLookupResponse:
        return await gw.lookup_reader_clause(clause_uri, enterprise_id)

    @router.get("/reader/raw-file")
    async def reader_raw_file(
        store: Literal["PUBLIC_BASE", "PRIVATE_OVERLAY"] = Query(...),
        rel_path: str = Query(...),
    ) -> Response:
        mime_type, raw_bytes = await gw.stream_offline_file(store, rel_path)
        return Response(content=raw_bytes, media_type=mime_type)

    @router.post("/reader/override-hotfix", response_model=OverrideHotfixResponse)
    async def reader_override_hotfix(req: OverrideHotfixRequest) -> OverrideHotfixResponse:
        return await gw.apply_override_hotfix(req)

    # --- 面板 4：双层实战批注、书签标签、熔断复核与负样本调教台 ---
    @router.get("/notes")
    async def notes_list(
        enterprise_id: str = Query(...),
        region_code: str = Query("320571"),
    ) -> dict[str, Any]:
        return await gw.list_dual_layer_notes(enterprise_id, region_code)

    @router.post("/notes")
    async def notes_create(req: DualLayerNoteCreateRequest) -> dict[str, Any]:
        return await gw.create_dual_layer_note(req)

    @router.patch("/notes/{note_id}")
    async def notes_patch(note_id: str, req: DualLayerNotePatchRequest) -> dict[str, Any]:
        return await gw.patch_dual_layer_note(note_id, req)

    @router.get("/feedback/negative")
    async def feedback_list_negative() -> list[dict[str, Any]]:
        return await gw.list_negative_feedback()

    @router.post("/feedback/negative")
    async def feedback_add_negative(req: NegativeFeedbackCreateRequest) -> dict[str, Any]:
        return await gw.add_negative_feedback(req)

    @router.delete("/feedback/negative/{feedback_id}")
    async def feedback_revoke_negative(feedback_id: str) -> dict[str, Any]:
        return await gw.revoke_negative_feedback(feedback_id)

    # --- 面板 5：全国省市县官网爬虫订阅与复杂 PDF 待阅确认箱 ---
    @router.get("/crawler/portals")
    async def crawler_list_portals(region_code: str | None = Query(None)) -> dict[str, Any]:
        return await gw.list_gov_portals(region_code)

    @router.put("/crawler/subscriptions")
    async def crawler_update_subscriptions(req: PortalSubscriptionUpdateRequest) -> dict[str, Any]:
        return await gw.update_portal_subscriptions(req)

    # --- 面板 6：Delta Pack 增量同步、关联轻提醒中心与个人心血包迁移台 ---
    @router.post("/bundle/delta-pack/apply", response_model=DeltaPackApplyResponse)
    async def bundle_apply_delta_pack(pack_name: str = Query("delta-2026-12.pack")) -> DeltaPackApplyResponse:
        return await gw.apply_delta_pack(pack_name)

    @router.get("/bundle/light-alerts")
    async def bundle_list_light_alerts(enterprise_id: str | None = Query(None)) -> list[dict[str, Any]]:
        return await gw.list_light_alerts(enterprise_id)

    @router.post("/bundle/light-alerts/{alert_id}/ack")
    async def bundle_ack_light_alert(alert_id: str) -> dict[str, Any]:
        return await gw.ack_light_alert(alert_id)

    @router.post("/bundle/overlay/export")
    async def bundle_export_overlay() -> Response:
        filename, zip_bytes = await gw.export_overlay_bundle()
        return Response(
            content=zip_bytes,
            media_type="application/zip",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    @router.post("/bundle/overlay/restore", response_model=OverlayRestoreResponse)
    async def bundle_restore_overlay(file: UploadFile = File(...)) -> OverlayRestoreResponse:
        return await gw.restore_overlay_bundle(file.filename or "backup.compliance-overlay.zip", await file.read())

    return router


def export_openapi_schema(output_path: Path) -> None:
    """无需启动服务，直接导出 OpenAPI JSON 供轨道 C 生成 TypeScript 类型声明"""
    class _DummyGateway:
        def __getattr__(self, name: str) -> Any:
            async def _noop(*args: Any, **kwargs: Any) -> Any:
                raise HTTPException(status_code=501, detail="Stub only")
            return _noop

    app = FastAPI(title="DSH Compliance Engine Contract API", version="1.0.0")
    app.include_router(build_compliance_router(_DummyGateway()))  # type: ignore[arg-type]
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(app.openapi(), ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--export-openapi", type=Path, required=True)
    args = parser.parse_args()
    export_openapi_schema(args.export_openapi)


python


--------------------------------------------------------------------------------


2. 

contracts/api/mock_server.py

（有状态 Mock FastAPI 服务）

# contracts/api/mock_server.py
"""
供轨道 C（DSH Cordis 插件 & 六大工作台面板）独立并行开发的本地有状态 Mock 服务。
启动命令：
    uvicorn contracts.api.mock_server:app --host 127.0.0.1 --port 18765 --reload
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware

from contracts.api.routes_stub import (
    AuditTurnRequest,
    DeletePrivateDocResponse,
    DeltaPackApplyResponse,
    DualLayerNoteCreateRequest,
    DualLayerNotePatchRequest,
    EnterpriseFullTreeView,
    EnterpriseProfileCreateRequest,
    EphemeralUploadResponse,
    FacilityNodeUpsertRequest,
    NegativeFeedbackCreateRequest,
    OverrideHotfixRequest,
    OverrideHotfixResponse,
    OverlayRestoreResponse,
    PortalSubscriptionUpdateRequest,
    PrivateDocLedgerView,
    ReaderClauseLookupResponse,
    ReconstructBoxOverlay,
    ReconstructPagePreview,
    StageCommitRequest,
    StagingItemSummary,
    build_compliance_router,
)
from contracts.py.enums import (
    AuditReviewMode,
    AuditVerdict,
    AuthorityLevel,
    BehaviorSignal,
    ClauseNature,
    ClauseRole,
    ClauseStatus,
    Stratum,
)
from contracts.py.models_reasoning import (
    AuditFinding,
    AuditHandoffState,
    AuditPreScanResult,
    AuditTurnResponse,
    BrokenBranchAnchor,
    ClarificationQuestion,
    CrossDomainAlert,
    EnterpriseProfileDraft,
    LinkedDocVerificationRecord,
    OutputContractCheckReport,
    ParallelPathBranch,
    ProfileWritebackSuggestion,
    TreeTurnRequest,
    TreeTurnResponse,
)
from contracts.py.models_retrieval import (
    ActiveNoteInjection,
    FigureAssetPointer,
    WeldedClauseClosure,
    WeldedPatchHeader,
)

_MINIMAL_PDF_BYTES = (
    b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
    b"2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n"
    b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 595 842]>>endobj\n"
    b"xref\n0 4\n0000000000 65535 f \n0000000009 00000 n \n"
    b"0000000052 00000 n \n0000000101 00000 n \n"
    b"trailer<</Size 4/Root 1 0 R>>\nstartxref\n164\n%%EOF"
)


def _now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class StatefulMockWorkbenchGateway:
    def __init__(self) -> None:
        self.public_base_version = "2026.12.01-r1"

        self.enterprises: dict[str, dict[str, Any]] = {
            "ent-fab-suzhou": {
                "enterprise_id": "ent-fab-suzhou",
                "enterprise_name": "某晶圆制造（苏州园区）有限公司",
                "is_active_context": True,
                "region_code": "320571",
                "industry_code": "SEMICONDUCTOR",
                "enable_intl_dual_track": True,
                "privacy_mode": "STRUCTURED_FULL",
                "updated_at": _now_iso(),
            },
            "ent-ext-audit-wx": {
                "enterprise_id": "ent-ext-audit-wx",
                "enterprise_name": "【外审临时切换】某精密光电（同属地测试厂）",
                "is_active_context": False,
                "region_code": "320571",
                "industry_code": "ELECTRONICS",
                "enable_intl_dual_track": False,
                "privacy_mode": "MINIMAL",
                "updated_at": _now_iso(),
            },
        }
        self.facility_nodes: dict[str, list[dict[str, Any]]] = {
            "ent-fab-suzhou": [
                {
                    "node_id": "node-fab1-2014",
                    "enterprise_id": "ent-fab-suzhou",
                    "parent_node_id": None,
                    "node_type": "PHASE_FAB",
                    "node_name": "一期 Fab 光刻/湿法洁净厂房（2014 建成无改扩建）",
                    "built_year": 2014,
                    "last_expansion_year": None,
                    "has_expansion": False,
                    "bound_oem_doc_id": None,
                    "reverse_clause_uris": ["GB50016-2014(2018)#3.4.1", "CORP-HOTWORK-2024#4.2"],
                    "change_recheck_remark": "",
                },
                {
                    "node_id": "node-gas2-2023",
                    "enterprise_id": "ent-fab-suzhou",
                    "parent_node_id": None,
                    "node_type": "GAS_STATION",
                    "node_name": "二期特气站 2 号 SiH4 特气柜",
                    "built_year": 2023,
                    "last_expansion_year": None,
                    "has_expansion": False,
                    "bound_oem_doc_id": None,
                    "reverse_clause_uris": ["GB50724-2011#6.2.3"],
                    "change_recheck_remark": "",
                },
            ],
            "ent-ext-audit-wx": [],
        }
        self.inventories: dict[str, list[dict[str, Any]]] = {
            "ent-fab-suzhou": [
                {
                    "inventory_id": "inv-1",
                    "node_id": "node-gas2-2023",
                    "cas_no": "7803-62-5",
                    "material_name": "甲硅烷 (SiH4)",
                    "concentration_pct": 100.0,
                    "max_storage_tons": 0.35,
                    "raw_qty_display": "47L Y钢瓶 × 6 瓶",
                    "critical_qty_tons": 0.5,
                }
            ]
        }

        self.private_docs: dict[str, dict[str, Any]] = {
            "doc-corp-hotwork": {
                "doc_id": "doc-corp-hotwork",
                "enterprise_id": "ent-fab-suzhou",
                "doc_title": "《公司动火安全管理规定》(中断超30min重测)",
                "doc_category": "ENTERPRISE_RULE",
                "version_tag": "v2024",
                "clause_uris": ["CORP-HOTWORK-2024#4.2"],
                "ingested_at": _now_iso(),
            },
            "doc-corp-ppe": {
                "doc_id": "doc-corp-ppe",
                "enterprise_id": "ent-fab-suzhou",
                "doc_title": "《公司劳动防护用品管理制度》",
                "doc_category": "ENTERPRISE_RULE",
                "version_tag": "v2025",
                "clause_uris": ["CORP-PPE-2025#3.1"],
                "ingested_at": _now_iso(),
            },
            "doc-semi-s2": {
                "doc_id": "doc-semi-s2",
                "enterprise_id": None,
                "doc_title": "SEMI S2-0821 EHS Guideline for Semiconductor Manufacturing Equipment",
                "doc_category": "INTL_STD",
                "version_tag": "0821",
                "clause_uris": ["SEMI-S2-0821#23.4"],
                "ingested_at": _now_iso(),
            },
        }
        self.tombstones: dict[str, dict[str, Any]] = {}
        self.clause_to_private_doc: dict[str, str] = {
            "CORP-HOTWORK-2024#4.2": "doc-corp-hotwork",
            "CORP-PPE-2025#3.1": "doc-corp-ppe",
            "SEMI-S2-0821#23.4": "doc-semi-s2",
        }
        self.broken_branches: list[dict[str, Any]] = [
            {
                "branch_id": "brk-hotwork-permit",
                "chapter_label": "第 5.3 节 气体采样与签批",
                "missing_target_title": "附件《动火安全作业票》",
                "missing_kind": "UNUPLOADED_ATTACHMENT",
            }
        ]
        self.staging_items: dict[str, StagingItemSummary] = {
            "stg-crawler-pdf-01": StagingItemSummary(
                staging_id="stg-crawler-pdf-01",
                source_channel="CRAWLER_PDF_REVIEW",
                doc_category="GOV_PDF",
                ocr_branch="GENERIC_LAYOUT",
                doc_title="苏州市工业园区2026工贸危化品使用专项整治技术指南(带复杂附表).pdf",
                page_count=12,
                review_status="PENDING",
                created_at=_now_iso(),
            )
        }

        self.override_patches: dict[str, OverrideHotfixRequest] = {}
        self.clauses: dict[str, WeldedClauseClosure] = {
            "GB50016-2014(2018)#3.4.1": WeldedClauseClosure(
                citation_index=1,
                clause_uri="GB50016-2014(2018)#3.4.1",
                doc_title="建筑设计防火规范 GB 50016-2014（2018年版）",
                std_family="GB 50016",
                stratum=Stratum.S3_DOMESTIC_TECH_STDS,
                authority_level=AuthorityLevel.L2,
                clause_role=ClauseRole.DUTY_NORM,
                clause_nature=ClauseNature.HARDWARE_DESIGN,
                clause_status=ClauseStatus.AMENDED,
                rerank_score=0.96,
                patch_headers=[
                    WeldedPatchHeader(
                        patch_id="patch-gb50016-m1",
                        patch_type="AMENDMENT_SLIP",
                        patch_title="《建筑设计防火规范》局部修订及修改单置顶覆盖",
                        effective_date="2018-10-01",
                        patched_display_text="甲类厂房与重要公共建筑的防火间距不应小于 50m，与明火或散发火花地点的防火间距不应小于 30m。",
                        source_doc_path="public/gb50016_amend1.pdf",
                        page_no=1,
                        bbox=[0.10, 0.18, 0.88, 0.30],
                    )
                ],
                display_text="3.4.1 除本规范另有规定外，厂房之间及与乙、丙、丁、戊类仓库、民用建筑等的防火间距不应小于表 3.4.1 的规定。",
                explanation_text="【条文说明】本条为强制性条文。确定甲类厂房防火间距主要考虑爆炸冲击波与热辐射影响。",
                figure_assets=[
                    FigureAssetPointer(
                        figure_id="fig-3-4-1",
                        caption="附图 3.4.1 防火间距起算边界示意（300-DPI 原样展示）",
                        source_doc_path="public/gb50016_2018.pdf",
                        page_no=42,
                        bbox=[0.12, 0.55, 0.86, 0.82],
                    )
                ],
                source_doc_path="public/gb50016_2018.pdf",
                page_no=41,
                bbox=[0.10, 0.22, 0.89, 0.48],
            ),
            "SEMI-S2-0821#23.4": WeldedClauseClosure(
                citation_index=2,
                clause_uri="SEMI-S2-0821#23.4",
                doc_title="SEMI S2-0821 EHS Guideline",
                std_family="SEMI S2",
                stratum=Stratum.S4_INTL_DUAL_TRACK,
                authority_level=AuthorityLevel.L7,
                clause_role=ClauseRole.DUTY_NORM,
                clause_nature=ClauseNature.HARDWARE_DESIGN,
                clause_status=ClauseStatus.ACTIVE,
                track_type="INTL_DUAL_TRACK",
                used_base_reranker_for_en=True,
                rerank_score=0.91,
                display_text="Section 23.4 Exhaust ventilation for wet benches using corrosive liquids shall maintain capture velocity with design flow >= 250 cfm.",
                source_doc_path="private/semi_s2_0821.pdf",
                page_no=88,
                bbox=[0.08, 0.30, 0.91, 0.44],
            ),
            "CORP-HOTWORK-2024#4.2": WeldedClauseClosure(
                citation_index=3,
                clause_uri="CORP-HOTWORK-2024#4.2",
                doc_title="《公司动火安全管理规定》(v2024)",
                std_family="CORP-HOTWORK",
                stratum=Stratum.S2_ENTERPRISE_PERMITS,
                authority_level=AuthorityLevel.L4,
                clause_role=ClauseRole.DUTY_NORM,
                clause_nature=ClauseNature.OPERATION_MGMT,
                clause_status=ClauseStatus.ACTIVE,
                rerank_score=0.94,
                display_text="第 4.2 条（严于国标 GB 30871）：特级、一级动火作业中断超过 30 分钟，恢复动火前必须重新进行可燃及有毒气体取样分析。",
                source_doc_path="private/corp_hotwork_2024.pdf",
                page_no=4,
                bbox=[0.11, 0.25, 0.88, 0.36],
            ),
        }

        self.notes: list[dict[str, Any]] = [
            {
                "note_id": "note-frozen-01",
                "triage_layer": "LAYER1_ENTERPRISE_NODE",
                "enterprise_id": "ent-fab-suzhou",
                "node_id": "node-fab1-2014",
                "region_code": "320571",
                "linked_clause_uris": ["GB50016-2014(2018)#3.4.1"],
                "note_content": "2023年内部评审暂缓改造局部排风联锁（旧豁免记录）",
                "is_bookmarked": True,
                "tags": ["历史豁免", "一期老厂"],
                "rectification_status": "TODO_UNFINISHED",
                "exemption_state": "FROZEN_BY_LAW_CHANGE",
                "freeze_reason": "触碰现行强制溯及《工贸企业重大事故隐患判定标准》，豁免已自动熔断失效，请人工复核",
                "updated_at": _now_iso(),
            },
            {
                "note_id": "note-pub-suzhou-01",
                "triage_layer": "LAYER2_REGIONAL_PUBLIC",
                "enterprise_id": None,
                "node_id": None,
                "region_code": "320571",
                "linked_clause_uris": ["GB50016-2014(2018)#3.4.1"],
                "note_content": "【属地公共经验】苏州园区应急与环保联合检查要求特气柜排风压差计必须带 DCS 远传历史趋势曲线。",
                "is_bookmarked": True,
                "tags": ["苏州园区验收口径"],
                "rectification_status": "NONE",
                "exemption_state": "NORMAL",
                "freeze_reason": "",
                "updated_at": _now_iso(),
            },
        ]
        self.negative_feedbacks: list[dict[str, Any]] = []
        self.light_alerts: list[dict[str, Any]] = [
            {
                "alert_id": "alert-01",
                "enterprise_id": "ent-fab-suzhou",
                "affected_target_type": "CONSTRUCTION_PLAN",
                "affected_target_id": "doc-plan-gas-pipe",
                "affected_target_title": "《二期特气管道安装施工方案》",
                "changed_clause_uri": "GB50724-2011#7.3.2",
                "change_summary": "检测到外部特气管道吹扫保压关联条款更新，仅作关联轻提醒，未在后台自动重审全文，建议人工查阅。",
                "is_acknowledged": False,
                "created_at": _now_iso(),
            }
        ]
        self.portals: list[dict[str, Any]] = [
            {
                "portal_id": "gov-mem-cn",
                "region_code": "CN-ALL",
                "dept_type": "EMERGENCY",
                "org_name": "中华人民共和国应急管理部",
                "domain_whitelist": "mem.gov.cn",
                "is_active": True,
                "activation_source": "NATIONAL_DEFAULT",
            },
            {
                "portal_id": "gov-sz-sip-emerg",
                "region_code": "320571",
                "dept_type": "EMERGENCY",
                "org_name": "苏州工业园区应急管理局",
                "domain_whitelist": "sipac.gov.cn",
                "is_active": True,
                "activation_source": "AUTO_PROFILE_REGION",
            },
            {
                "portal_id": "gov-remote-inactive",
                "region_code": "510100",
                "dept_type": "ECOLOGY_ENV",
                "org_name": "成都市生态环境局（非当前属地默认休眠）",
                "domain_whitelist": "sthj.chengdu.gov.cn",
                "is_active": False,
                "activation_source": "SLEEPING",
            },
        ]
        self.ephemeral_uploads: dict[str, EphemeralUploadResponse] = {}

    async def run_tree_turn(self, req: TreeTurnRequest) -> TreeTurnResponse:
        closures = list(self.clauses.values())[:2]
        if req.user_marked_uncertain or "还没定" in req.user_message:
            return TreeTurnResponse(
                session_id=req.session_id,
                turn_state="PARALLEL_FAN_OUT",
                answer_markdown="既然现场具体组分与暂存点尚未最终敲定，已为您并行推演两条主要合规路径供现场比选 [1][2]：",
                parallel_branches=[
                    ParallelPathBranch(
                        branch_title="路径 A：洁净室内专用防爆暂存柜（严控昼夜需用量）",
                        assumed_premises={"location": "Fab 洁净室内", "solvent": "正己烷型白电油"},
                        compliance_requirements_md="严格按一昼夜需用量限额存放，局部负压直排有机废气洗涤系统，严禁并入洁净室循环回风 [1]。",
                        engineering_cost_or_risk_note="土建改动小，但日常领用频次高且需配正己烷专项职卫体检。",
                        cited_indices=[1],
                    ),
                    ParallelPathBranch(
                        branch_title="路径 B：独立甲类中间仓库集中存放",
                        assumed_premises={"location": "厂房外独立甲类仓", "solvent": "低闪点石脑油型"},
                        compliance_requirements_md="按甲类储存定性，满足防火间距与防爆泄压面积要求，设可燃气体报警联锁事故排风 [1][2]。",
                        engineering_cost_or_risk_note="合规余量大，初期防爆土建与消防审验成本较高。",
                        cited_indices=[1, 2],
                    ),
                ],
                citations_drawer_index=closures,
                behavior_signals=[BehaviorSignal.PARALLEL_FAN_OUT],
                contract_check=OutputContractCheckReport(zero_hallucinated_citations=True),
            )

        if "BOE" in req.user_message.upper() or "白电油" in req.user_message:
            return TreeTurnResponse(
                session_id=req.session_id,
                turn_state="WAIT_CLARIFICATION",
                answer_markdown="（注：已将您提到的俗称『片碱』按标准术语『氢氧化钠』检索分析）在给出精确排风与接触限值对比前，需先确认以下分叉前提 [1][2]：",
                clarification_questions=[
                    ClarificationQuestion(
                        variable_key="boe_hf_concentration",
                        tree_tier="TRUNK_PIVOT",
                        question_text="现场使用的 BOE（缓冲氧化物刻蚀液）中氢氟酸（HF）质量浓度百分比是多少？（或直接拖入现场混配药水 SDS）",
                        candidate_options=["HF < 1% (低浓混配)", "HF 1% ~ 10% (常规刻蚀配比)", "现场还没定，把几种路径都列出来"],
                    ),
                    ClarificationQuestion(
                        variable_key="exhaust_destination",
                        tree_tier="ADJACENT_TWIG",
                        question_text="该湿法机台排风是接入厂务中央酸碱洗涤塔（Scrubber）还是独立局部处理？",
                        candidate_options=["接入厂务中央 Scrubber", "独立局部处理"],
                    ),
                ],
                citations_drawer_index=closures,
                behavior_signals=[BehaviorSignal.ALIAS_EXPLICIT_NOTICE, BehaviorSignal.WAIT_CLARIFICATION],
                contract_check=OutputContractCheckReport(zero_hallucinated_citations=True),
            )

        return TreeTurnResponse(
            session_id=req.session_id,
            turn_state="ANSWER_DELIVERED",
            answer_markdown=(
                "（注：已将您提到的俗称『片碱』按标准术语『氢氧化钠』检索分析）\n\n"
                "1. **国内强制性标准基线**：按一期车间建成年代与现行修改单核验防火间距与局部排风要求 [1]。\n"
                "2. **SEMI S2 国际行业双轨对比**：`SEMI S2`（半导体制造设备环境、健康与安全指南）第 23.4 节建议湿法清洗台设计排风量不低于 "
                "`250 cfm`（公制参考：约 `424.75 m³/h`）[2]；职业接触限值默认采用中国 `GBZ 2.1` 最高容许浓度口径（未擅自代算 `ppm` 与 `mg/m³`）。"
            ),
            cross_domain_alert=CrossDomainAlert(
                src_domain="ENV",
                target_domain="FIRE_SAFETY",
                is_direct_norm_conflict=False,
                severity_level="HIGH_REDLINE",
                objective_fact_notice="若后续将多路含 IPA/PGMEA 有机废气密闭并管接入 RTO（蓄热式热力焚化炉），将触发进炉浓度严禁超 25% LFL（爆炸下限）及阻火泄爆安全防爆红线。",
                follow_up_prompt="是否需要进一步展开 RTO 消防防爆联锁条款细则？",
                stashed_counter_clause_uris=["GB50016-2014(2018)#3.4.1"],
            ),
            profile_writeback_suggestion=ProfileWritebackSuggestion(
                target_node_name="一期 Fab 光刻/湿法洁净厂房",
                suggested_patch={"wet_bench_exhaust_cfm": 250},
                confirm_prompt_text="检测到机台排风工况参数，是否一键补充写入面板 2 企业基本情况表？",
            ),
            citations_drawer_index=closures,
            behavior_signals=[BehaviorSignal.ALIAS_EXPLICIT_NOTICE, BehaviorSignal.CROSS_DOMAIN_ALERT],
            contract_check=OutputContractCheckReport(zero_hallucinated_citations=True),
        )

    async def upload_ephemeral(
        self, session_id: str, upload_purpose: str, file_name: str, raw_bytes: bytes
    ) -> EphemeralUploadResponse:
        eph_id = f"eph-{uuid.uuid4().hex[:8]}"
        mode = (
            AuditReviewMode.SELF_RULE_REVISION
            if "管理制度" in file_name and "草案" in file_name
            else AuditReviewMode.SUBORDINATE_PLAN
        )
        resp = EphemeralUploadResponse(
            ephemeral_doc_id=eph_id,
            session_id=session_id,
            filename=file_name,
            upload_purpose=upload_purpose,  # type: ignore[arg-type]
            detected_review_mode=mode,
            frame_count=28,
        )
        self.ephemeral_uploads[eph_id] = resp
        return resp

    async def run_audit_turn(self, req: AuditTurnRequest) -> AuditTurnResponse:
        closures = list(self.clauses.values())
        ledger = AuditHandoffState(
            session_id=req.session_id,
            active_ephemeral_doc_id=req.ephemeral_doc_id,
            review_mode=AuditReviewMode.SUBORDINATE_PLAN,
            confirmed_premises=req.confirmed_premises or {"target_workshop": "一期洁净室改造", "hotwork_level": "特级动火"},
            verified_linked_docs=[
                LinkedDocVerificationRecord(
                    in_text_reference="按本公司《劳动防护用品管理制度》执行",
                    archived_doc_id="doc-corp-ppe",
                    verified_clause_uris=["CORP-PPE-2025#3.1"],
                    cleared_duty_slot_ids=["DUTY-HOTWORK-PPE"],
                )
            ],
            broken_branches=[
                BrokenBranchAnchor(
                    branch_id="brk-hotwork-permit",
                    chapter_label="第 5.3 节 气体采样与审批",
                    clause_heading="5.3.2 票证流转",
                    missing_target_title="附件《动火安全作业票》",
                    missing_kind="UNUPLOADED_ATTACHMENT",
                    suspended_duty_slot_ids=["DUTY-SAMPLE-LEADTIME"],
                )
            ],
            covered_duty_slot_ids=["DUTY-HOTWORK-PPE", "DUTY-FIRE-WATCH"],
        )

        if req.action == "PRE_SCAN":
            return AuditTurnResponse(
                session_id=req.session_id,
                stage="WAIT_PRE_SCAN_PREMISES",
                pre_scan=AuditPreScanResult(
                    ephemeral_doc_id=req.ephemeral_doc_id,
                    detected_review_mode=AuditReviewMode.SUBORDINATE_PLAN,
                    detected_topics=["HOT_WORK", "CLEANROOM_RETROFIT"],
                    has_blocking_missing_premises=True,
                    blocking_questions=[
                        ClarificationQuestion(
                            variable_key="hotwork_grade",
                            tree_tier="TRUNK_PIVOT",
                            question_text="开审前全局阻塞前提确认：本次洁净室风管动火期间相邻特气主管廊是否带压运行（决定按特级还是一级动火标尺核查）？",
                            candidate_options=["相邻管廊带压运行（特级动火）", "已吹扫置换隔离（一级动火）"],
                        )
                    ],
                ),
                handoff_snapshot=ledger,
                citations_drawer_index=closures,
                behavior_signals=[BehaviorSignal.WAIT_CLARIFICATION],
                contract_check=OutputContractCheckReport(zero_hallucinated_citations=True),
            )

        findings = [
            AuditFinding(
                finding_id="f-01",
                chapter_label="第 4.2 节 动火气体分析",
                target_excerpt="作业中断超过 45 分钟后继续动火前应重新进行气体分析。",
                verdict=AuditVerdict.ENTERPRISE_RULE_BELOW,
                reasoning_cot="核对国标 GB 30871 上限为 60 分钟，但调取本厂已归档《公司动火安全管理规定》第 4.2 条要求中断超 30 分钟必须重测，方案写 45 分钟低于本厂加严家规 [3]。",
                statute_or_rule_basis="《公司动火安全管理规定》第 4.2 条 [3]",
                cited_indices=[3],
                revision_suggestion="将动火中断重新取样分析的上限由 45 分钟收严为 30 分钟。",
            ),
            AuditFinding(
                finding_id="f-02",
                chapter_label="全文必填要素反向核查",
                target_excerpt="[全文缺失该法定必填要素]",
                verdict=AuditVerdict.CONFIRMED_SILENT_OMISSION,
                reasoning_cot="激活特级动火必填要素骨架，全文零条款提及特级动火期间连续可燃气体监测与全过程视频图像采集。",
                statute_or_rule_basis="GB 30871 特级动火强制要素",
                cited_indices=[1],
                revision_suggestion="增补特级动火连续气体检测仪配置与防爆摄录要求。",
            ),
            AuditFinding(
                finding_id="f-03",
                chapter_label="第 6.1 节 焊工个体防护",
                target_excerpt="焊工呼吸与护目装备按本公司《劳动防护用品管理制度》执行。",
                verdict=AuditVerdict.VERIFIED_VIA_LINKED_DOC,
                reasoning_cot="已自动跨文档调出私有仓已归档《公司劳动防护用品管理制度》第 3.1 条完成联动核销，不误报为沉默漏项。",
                statute_or_rule_basis="《公司劳动防护用品管理制度》第 3.1 条",
            ),
            AuditFinding(
                finding_id="f-04",
                chapter_label="第 5.3 节 气体采样与审批",
                target_excerpt="气体采样点位与签字审批详见附件《动火安全作业票》。",
                verdict=AuditVerdict.BRANCH_BROKEN_MISSING_DOC,
                reasoning_cot="文中引用的附件《动火安全作业票》尚未随会话上传，严守零脑补原则挂起本支线；同一会话补传后将依托 AuditHandoffLedger 原地增量续审。",
                statute_or_rule_basis="支线断链待补件",
            ),
        ]
        stage = "INCREMENTAL_BRANCH_RESUMED" if req.action == "RESUME_BROKEN_BRANCH" else "AUDIT_COMPLETED"
        return AuditTurnResponse(
            session_id=req.session_id,
            stage=stage,  # type: ignore[arg-type]
            findings=findings,
            handoff_snapshot=ledger,
            annotated_docx_export_path=f"/plugins/dsh-compliance/api/audit/export-annotated/{req.ephemeral_doc_id}",
            citations_drawer_index=closures,
            behavior_signals=[
                BehaviorSignal.ENTERPRISE_RULE_BELOW,
                BehaviorSignal.CONFIRMED_SILENT_OMISSION,
                BehaviorSignal.VERIFIED_VIA_LINKED_DOC,
                BehaviorSignal.BRANCH_BROKEN_MISSING_DOC,
            ],
            contract_check=OutputContractCheckReport(zero_hallucinated_citations=True),
        )

    async def export_annotated_docx(self, ephemeral_doc_id: str) -> tuple[str, bytes]:
        return f"annotated_{ephemeral_doc_id}.docx", b"PK\x03\x04MOCK_ANNOTATED_DOCX_PAYLOAD"

    async def stage_workbench_upload(
        self, doc_category: str, file_name: str, raw_bytes: bytes
    ) -> StagingItemSummary:
        stg_id = f"stg-{uuid.uuid4().hex[:8]}"
        branch = "GB_SEMANTIC" if file_name.upper().startswith("GB") else "GENERIC_LAYOUT"
        item = StagingItemSummary(
            staging_id=stg_id,
            source_channel="WORKBENCH_UPLOAD",
            doc_category=doc_category,
            ocr_branch=branch,  # type: ignore[arg-type]
            doc_title=file_name,
            page_count=5,
            review_status="PENDING",
            created_at=_now_iso(),
        )
        self.staging_items[stg_id] = item
        return item

    async def list_staging_items(self, source_channel: str | None) -> list[StagingItemSummary]:
        items = list(self.staging_items.values())
        return [i for i in items if not source_channel or i.source_channel == source_channel]

    async def get_reconstruct_preview(self, staging_id: str, page_no: int) -> ReconstructPagePreview:
        item = self.staging_items.get(staging_id)
        if not item:
            raise HTTPException(status_code=404, detail="staging_id not found")
        return ReconstructPagePreview(
            staging_id=staging_id,
            doc_title=item.doc_title,
            ocr_branch=item.ocr_branch,
            page_no=page_no,
            total_pages=item.page_count,
            raw_page_image_url=f"/plugins/dsh-compliance/api/reader/raw-file?store=PRIVATE_OVERLAY&rel_path={staging_id}_p{page_no}.pdf",
            overlays=[
                ReconstructBoxOverlay(
                    box_id="box-1",
                    clause_uri_preview=f"{staging_id}#4.1",
                    block_kind="MANDATORY_BOLD_TEXT",
                    bbox=[0.10, 0.15, 0.88, 0.28],
                    reconstructed_html_or_text="<b>4.1 [黑体强条识别] 特气柜排风系统应设自动压差报警联锁装置。</b>",
                    is_mandatory_black_bold=True,
                ),
                ReconstructBoxOverlay(
                    box_id="box-2-miscut",
                    clause_uri_preview=f"{staging_id}#4.2",
                    block_kind="FIGURE_CROP",
                    bbox=[0.10, 0.35, 0.88, 0.46],
                    reconstructed_html_or_text="[局部切片图框：可双击测试『误切为图转正文补录』]",
                ),
            ],
            toc_tree=[{"title": "第 4 章 工艺排风与联锁", "clauses": ["4.1", "4.2"]}],
        )

    async def commit_staged_doc(self, staging_id: str, req: StageCommitRequest) -> dict[str, Any]:
        item = self.staging_items.get(staging_id)
        if not item:
            raise HTTPException(status_code=404, detail="staging_id not found")
        item.review_status = "APPROVED"
        doc_id = req.replace_existing_doc_id or f"doc-{uuid.uuid4().hex[:6]}"
        self.private_docs[doc_id] = {
            "doc_id": doc_id,
            "enterprise_id": req.enterprise_id,
            "doc_title": item.doc_title,
            "doc_category": item.doc_category,
            "version_tag": req.version_tag,
            "clause_uris": [f"{doc_id}#1.1"],
            "ingested_at": _now_iso(),
        }
        return {"status": "COMMITTED", "doc_id": doc_id}

    async def get_private_doc_ledger(self, enterprise_id: str | None) -> PrivateDocLedgerView:
        docs = [
            d for d in self.private_docs.values()
            if not enterprise_id or d["enterprise_id"] in (None, enterprise_id)
        ]
        return PrivateDocLedgerView(
            docs=docs,
            broken_branch_missing_docs=self.broken_branches,
            tombstones=list(self.tombstones.values()),
        )

    async def delete_private_doc(self, doc_id: str) -> DeletePrivateDocResponse:
        doc = self.private_docs.pop(doc_id, None)
        if not doc:
            raise HTTPException(status_code=404, detail="doc_id not found")
        self.tombstones[doc_id] = {
            "doc_id": doc_id,
            "doc_title": doc["doc_title"],
            "doc_category": doc["doc_category"],
            "deleted_at": _now_iso(),
        }
        affected_nodes: list[str] = []
        removed_uris = set(doc.get("clause_uris", []))
        for nodes in self.facility_nodes.values():
            for node in nodes:
                if removed_uris.intersection(node.get("reverse_clause_uris", [])):
                    node["change_recheck_remark"] = f"关联家规/标准 {doc['doc_title']} 已于 {_now_iso()} 移除，请复核本节点合规备注"
                    affected_nodes.append(node["node_id"])
        return DeletePrivateDocResponse(
            deleted_doc_id=doc_id,
            tombstone_recorded=True,
            affected_profile_node_ids=affected_nodes,
        )

    async def list_enterprises(self) -> list[dict[str, Any]]:
        return list(self.enterprises.values())

    async def create_enterprise(self, req: EnterpriseProfileCreateRequest) -> dict[str, Any]:
        ent_id = f"ent-{uuid.uuid4().hex[:6]}"
        record = {"enterprise_id": ent_id, "is_active_context": False, **req.model_dump(), "updated_at": _now_iso()}
        self.enterprises[ent_id] = record
        self.facility_nodes[ent_id] = []
        return record

    async def activate_enterprise(self, enterprise_id: str) -> dict[str, Any]:
        if enterprise_id not in self.enterprises:
            raise HTTPException(status_code=404, detail="enterprise not found")
        for eid, ent in self.enterprises.items():
            ent["is_active_context"] = eid == enterprise_id
        return self.enterprises[enterprise_id]

    async def get_enterprise_tree(self, enterprise_id: str) -> EnterpriseFullTreeView:
        ent = self.enterprises.get(enterprise_id)
        if not ent:
            raise HTTPException(status_code=404, detail="enterprise not found")
        return EnterpriseFullTreeView(
            enterprise=ent,
            nodes=self.facility_nodes.get(enterprise_id, []),
            chemical_inventory=self.inventories.get(enterprise_id, []),
        )

    async def upsert_facility_node(self, enterprise_id: str, req: FacilityNodeUpsertRequest) -> dict[str, Any]:
        nodes = self.facility_nodes.setdefault(enterprise_id, [])
        node_id = req.node_id or f"node-{uuid.uuid4().hex[:6]}"
        payload = {"node_id": node_id, "enterprise_id": enterprise_id, **req.model_dump(exclude={"node_id"}), "reverse_clause_uris": [], "change_recheck_remark": ""}
        for idx, existing in enumerate(nodes):
            if existing["node_id"] == node_id:
                nodes[idx] = {**existing, **req.model_dump(exclude={"node_id"})}
                return nodes[idx]
        nodes.append(payload)
        return payload

    async def replace_chemical_inventory(self, enterprise_id: str, rows: list[dict[str, Any]]) -> dict[str, Any]:
        self.inventories[enterprise_id] = rows
        return {"enterprise_id": enterprise_id, "row_count": len(rows)}

    async def bootstrap_extract_profile(self, file_name: str, raw_bytes: bytes) -> EnterpriseProfileDraft:
        return EnterpriseProfileDraft(
            enterprise_name="从台账自动抽取：某半导体科技公司",
            region_code="320571",
            industry_code="SEMICONDUCTOR",
            facility_nodes=[
                {"node_type": "PHASE_FAB", "node_name": "一期 Fab 厂房", "built_year": 2014, "has_expansion": False},
                {"node_type": "GAS_STATION", "node_name": "二期大宗特气站", "built_year": 2023, "has_expansion": False},
            ],
            chemical_inventory_rows=[
                {"material_name": "甲硅烷 (SiH4)", "cas_no": "7803-62-5", "max_storage_tons": 0.35, "critical_qty_tons": 0.5},
                {"material_name": "无水氨 (NH3)", "cas_no": "7664-41-7", "max_storage_tons": 1.2, "critical_qty_tons": 10.0},
            ],
            source_filename=file_name,
        )

    async def lookup_reader_clause(self, clause_uri: str, enterprise_id: str) -> ReaderClauseLookupResponse:
        priv_doc_id = self.clause_to_private_doc.get(clause_uri)
        if priv_doc_id and priv_doc_id in self.tombstones:
            tomb = self.tombstones[priv_doc_id]
            return ReaderClauseLookupResponse(
                status="PRIVATE_SOURCE_REMOVED_BY_USER",
                removed_doc_title=tomb["doc_title"],
                friendly_message=f"该私有源文档 {tomb['doc_title']} 已由用户从本地知识库移除。",
            )
        closure = self.clauses.get(clause_uri)
        if not closure:
            raise HTTPException(status_code=404, detail=f"clause_uri {clause_uri} not found")
        updated = closure.model_copy(deep=True)
        if clause_uri in self.override_patches:
            patch = self.override_patches[clause_uri]
            updated.display_text = patch.patched_display_text
            updated.has_local_ocr_hotfix = True
        updated.active_notes = [
            ActiveNoteInjection(
                note_id=n["note_id"],
                triage_layer=n["triage_layer"],
                content=n["note_content"],
                rectification_status=n["rectification_status"],
                exemption_state=n["exemption_state"],
                freeze_reason=n["freeze_reason"],
            )
            for n in self.notes
            if clause_uri in n["linked_clause_uris"]
            and (n["triage_layer"] == "LAYER2_REGIONAL_PUBLIC" or n["enterprise_id"] == enterprise_id)
        ]
        store = "PRIVATE_OVERLAY" if updated.source_doc_path.startswith("private/") else "PUBLIC_BASE"
        return ReaderClauseLookupResponse(
            status="OK",
            closure=updated,
            offline_pdf_stream_url=f"/plugins/dsh-compliance/api/reader/raw-file?store={store}&rel_path={updated.source_doc_path}",
        )

    async def stream_offline_file(self, store: str, rel_path: str) -> tuple[str, bytes]:
        return "application/pdf", _MINIMAL_PDF_BYTES

    async def apply_override_hotfix(self, req: OverrideHotfixRequest) -> OverrideHotfixResponse:
        self.override_patches[req.target_clause_uri] = req
        return OverrideHotfixResponse(
            op_id=f"op-{uuid.uuid4().hex[:8]}",
            target_clause_uri=req.target_clause_uri,
            fts_and_vec_synced=True,
        )

    async def list_dual_layer_notes(self, enterprise_id: str, region_code: str) -> dict[str, Any]:
        layer1 = [
            n for n in self.notes
            if n["triage_layer"] == "LAYER1_ENTERPRISE_NODE" and n["enterprise_id"] == enterprise_id
        ]
        layer1.sort(key=lambda x: 0 if x["exemption_state"] == "FROZEN_BY_LAW_CHANGE" else 1)
        layer2 = [
            n for n in self.notes
            if n["triage_layer"] == "LAYER2_REGIONAL_PUBLIC" and n["region_code"] in ("CN-ALL", region_code)
        ]
        return {"layer1_enterprise_notes": layer1, "layer2_regional_public_notes": layer2}

    async def create_dual_layer_note(self, req: DualLayerNoteCreateRequest) -> dict[str, Any]:
        if req.manual_layer_override != "AUTO_LLM":
            layer = req.manual_layer_override
        elif any(k in req.note_content for k in ("应急局", "环保局", "园区验收", "一律要求")):
            layer = "LAYER2_REGIONAL_PUBLIC"
        else:
            layer = "LAYER1_ENTERPRISE_NODE"
        ent_region = self.enterprises.get(req.enterprise_id, {}).get("region_code", "320571")
        record = {
            "note_id": f"note-{uuid.uuid4().hex[:6]}",
            "triage_layer": layer,
            "enterprise_id": req.enterprise_id if layer == "LAYER1_ENTERPRISE_NODE" else None,
            "node_id": req.preferred_node_id if layer == "LAYER1_ENTERPRISE_NODE" else None,
            "region_code": ent_region,
            "linked_clause_uris": req.linked_clause_uris,
            "note_content": req.note_content,
            "is_bookmarked": req.is_bookmarked,
            "tags": req.tags,
            "rectification_status": req.rectification_status,
            "exemption_state": "NORMAL",
            "freeze_reason": "",
            "updated_at": _now_iso(),
        }
        self.notes.append(record)
        return record

    async def patch_dual_layer_note(self, note_id: str, req: DualLayerNotePatchRequest) -> dict[str, Any]:
        for n in self.notes:
            if n["note_id"] == note_id:
                if req.triage_layer:
                    n["triage_layer"] = req.triage_layer
                if req.rectification_status:
                    n["rectification_status"] = req.rectification_status
                if req.clear_exemption_freeze_after_review:
                    n["exemption_state"] = "NORMAL"
                    n["freeze_reason"] = ""
                n["updated_at"] = _now_iso()
                return n
        raise HTTPException(status_code=404, detail="note_id not found")

    async def list_negative_feedback(self) -> list[dict[str, Any]]:
        return [f for f in self.negative_feedbacks if not f["is_revoked"]]

    async def add_negative_feedback(self, req: NegativeFeedbackCreateRequest) -> dict[str, Any]:
        item = {"feedback_id": f"neg-{uuid.uuid4().hex[:6]}", **req.model_dump(), "is_revoked": False, "created_at": _now_iso()}
        self.negative_feedbacks.append(item)
        return item

    async def revoke_negative_feedback(self, feedback_id: str) -> dict[str, Any]:
        for f in self.negative_feedbacks:
            if f["feedback_id"] == feedback_id:
                f["is_revoked"] = True
                return f
        raise HTTPException(status_code=404, detail="feedback_id not found")

    async def list_gov_portals(self, region_code: str | None) -> dict[str, Any]:
        rows = [p for p in self.portals if not region_code or p["region_code"] in ("CN-ALL", region_code)]
        return {"total_builtin_registry_estimate": 21400, "portals": rows}

    async def update_portal_subscriptions(self, req: PortalSubscriptionUpdateRequest) -> dict[str, Any]:
        target_set = set(req.portal_ids)
        for p in self.portals:
            if p["portal_id"] in target_set:
                p["is_active"] = req.is_active
                p["activation_source"] = "USER_MANUAL" if req.is_active else "SLEEPING"
        return {"updated_count": len(target_set)}

    async def apply_delta_pack(self, pack_name: str) -> DeltaPackApplyResponse:
        self.public_base_version = "2026.12.22-delta2"
        new_alert = {
            "alert_id": f"alert-{uuid.uuid4().hex[:6]}",
            "enterprise_id": "ent-fab-suzhou",
            "affected_target_type": "ENTERPRISE_RULE",
            "affected_target_id": "doc-corp-hotwork",
            "affected_target_title": "《公司动火安全管理规定》(v2024)",
            "changed_clause_uri": "GB30871-2022#5.4.2",
            "change_summary": f"合入 {pack_name} 后检测到关联外部条款新增条文解释，建议人工查阅（未在后台静默跑大模型重审）。",
            "is_acknowledged": False,
            "created_at": _now_iso(),
        }
        self.light_alerts.insert(0, new_alert)
        return DeltaPackApplyResponse(
            new_public_base_version=self.public_base_version,
            changed_clause_count=14,
            frozen_exemption_note_ids=["note-frozen-01"],
            generated_light_alerts=[new_alert],
        )

    async def list_light_alerts(self, enterprise_id: str | None) -> list[dict[str, Any]]:
        return [a for a in self.light_alerts if not enterprise_id or a["enterprise_id"] == enterprise_id]

    async def ack_light_alert(self, alert_id: str) -> dict[str, Any]:
        for a in self.light_alerts:
            if a["alert_id"] == alert_id:
                a["is_acknowledged"] = True
                return a
        raise HTTPException(status_code=404, detail="alert_id not found")

    async def export_overlay_bundle(self) -> tuple[str, bytes]:
        return "private_overlay_backup.compliance-overlay.zip", b"PK\x03\x04MOCK_OVERLAY_ZIP_BUNDLE"

    async def restore_overlay_bundle(self, file_name: str, raw_bytes: bytes) -> OverlayRestoreResponse:
        return OverlayRestoreResponse(
            restored_overlay_id="ovl-restored-01",
            archived_base_version="2026.11.01-r1",
            current_machine_base_version=self.public_base_version,
            rescanned_light_alert_count=len(self.light_alerts),
            frozen_exemption_count=1,
        )


def create_mock_app() -> FastAPI:
    application = FastAPI(title="DSH Compliance Mock Server (Track C Sandbox)", version="1.0.0")
    application.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )
    application.include_router(build_compliance_router(StatefulMockWorkbenchGateway()))
    return application


app = create_mock_app()


python