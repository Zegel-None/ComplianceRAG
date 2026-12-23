# SPDX-License-Identifier: MIT
"""Stateful Track-C mock server v2.2 (`uvicorn contracts.api.mock_server:app --host 127.0.0.1 --port 18765`)."""

from __future__ import annotations

import io
import json
import time
import uuid
import zipfile
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware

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
    PurgeSandboxResponse,
    ReaderLookupResponse,
    ReconstructPreviewResponse,
    ResolveAlertResponse,
    SandboxStatusResponse,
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
_DUMMY_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
    b"\x00\x00\x03\x01\x01\x00\xc9\xfe\x92\xef\x00\x00\x00\x00IEND\xaeB`\x82"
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
        self.docs: dict[str, DocumentListItem] = {
            "doc_gb50016_2014": DocumentListItem(
                doc_id="doc_gb50016_2014",
                norm_std_code="GB500162014",
                std_code_raw="GB 50016-2014",
                title="建筑设计防火规范 GB 50016-2014(2018年版)",
                corpus_layer="L2",
                doc_role=DocRole.EXTERNAL_NORM,
                genre_adapter=GenreAdapterId.NAT_STANDARD,
                enterprise_id=None,
                is_enabled=True,
            ),
            "doc_corp_hotwork": DocumentListItem(
                doc_id="doc_corp_hotwork",
                norm_std_code="CORP_HOTWORK_2026",
                std_code_raw="Q/ENT-A-EHS-01",
                title="《A公司动火安全管理规定》",
                corpus_layer="L4",
                doc_role=DocRole.CORP_ACTIVE_RULE,
                genre_adapter=GenreAdapterId.GENERIC_FALLBACK,
                enterprise_id="ent-a",
                is_enabled=True,
            ),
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
        self.artifacts: dict[str, tuple[bytes, str]] = {
            "doc_gb50016_2014::cl_3_4_1::fig_0": (_DUMMY_PNG, "image/png"),
            "art_office_preview_demo": (b"<!doctype html><title>Office Preview</title><p>Preview</p>", "text/html; charset=utf-8"),
        }
        self.enterprises: dict[str, EnterpriseRecord] = {
            "ent-a": EnterpriseRecord(
                enterprise_id="ent-a",
                enterprise_name="某半导体制造（苏州）有限公司",
                region_code="320571",
                industry_tag="半导体制造",
                background_note="",
                is_active=True,
            )
        }
        self.notes: dict[str, NoteRecord] = {}
        self.sandbox_doc_count = 0
        self.sandbox_slice_count = 0

    def _flag_notes_for_tokens(self, tokens: set[str], hint: str) -> None:
        for nid, note in list(self.notes.items()):
            if any(any(tok in uri for tok in tokens) for uri in note.bookmarked_uris):
                self.notes[nid] = note.model_copy(
                    update={"has_doc_change_alert": True, "change_alert_hint": hint}
                )

    async def start_batch_ingest(self, req: BatchIngestRequest) -> IngestJobStatus:
        if req.doc_role == DocRole.CORP_ACTIVE_RULE and not req.enterprise_id:
            raise HTTPException(status_code=400, detail="CORP_ACTIVE_RULE 必须指定归属 enterprise_id")
        if req.replace_doc_id is not None:
            if len(req.folder_or_file_paths) != 1:
                raise HTTPException(status_code=400, detail="replace_doc_id 非空时仅允许单文件入库")
            if req.replace_doc_id not in self.docs:
                raise HTTPException(status_code=404, detail=f"replace_doc_id not found: {req.replace_doc_id}")
            old_tokens: set[str] = {req.replace_doc_id}
            unique_clauses = {id(h): h for h in self.clauses.values()}.values()
            for hit in unique_clauses:
                if hit.doc_id == req.replace_doc_id and hit.validity_status == ValidityStatus.ACTIVE:
                    hit.validity_status = ValidityStatus.SUPERSEDED
                    old_tokens.update({hit.clause_id, hit.anchor_uri})
            self._flag_notes_for_tokens(old_tokens, f"关联文档 {req.replace_doc_id} 已上传新版替换")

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

    async def pick_host_paths(self, req: HostPickPathsRequest) -> HostPickPathsResponse:
        return HostPickPathsResponse(
            supported=False,
            paths=[],
            reason=f"Mock server headless environment does not open native {req.mode} dialog",
        )

    async def list_ocr_anomalies(self, only_pending: bool) -> list[OcrAnomalyItem]:
        return [x for x in self.anomalies.values() if not only_pending or x.review_status == "PENDING"]

    async def get_anomaly_reconstruct_preview(self, alert_id: str) -> ReconstructPreviewResponse:
        item = self.anomalies.get(alert_id)
        if not item:
            raise HTTPException(status_code=404, detail="alert_id not found")
        return ReconstructPreviewResponse(
            item=item,
            raw_pdf_url=f"/api/v1/reader/raw-pdf/{item.doc_id}",
            crop_image_url=f"/api/v1/ocr-review/{alert_id}/crop.png",
            reconstructed_image_url=None,
            overlays=[],
        )

    async def stream_ocr_crop_png(self, alert_id: str) -> bytes | Path:
        if alert_id not in self.anomalies:
            raise HTTPException(status_code=404, detail="alert_id not found")
        return _DUMMY_PNG

    async def resolve_ocr_anomaly(self, alert_id: str, action: Literal["FIXED", "IGNORED"]) -> ResolveAlertResponse:
        if alert_id not in self.anomalies:
            raise HTTPException(status_code=404, detail="alert_id not found")
        self.anomalies[alert_id].review_status = action
        return ResolveAlertResponse(alert_id=alert_id, review_status=action)

    async def list_kb_docs(self, enterprise_id: str | None) -> list[DocumentListItem]:
        return [d for d in self.docs.values() if not enterprise_id or d.enterprise_id in (None, enterprise_id)]

    async def patch_kb_doc(self, doc_id: str, req: DocPatchRequest) -> DocumentListItem:
        doc = self.docs.get(doc_id)
        if not doc:
            raise HTTPException(status_code=404, detail="doc_id not found")
        updated = doc.model_copy(update={"is_enabled": req.is_enabled, "updated_at": int(time.time())})
        self.docs[doc_id] = updated
        return updated

    async def delete_kb_doc(self, doc_id: str) -> DeleteDocResponse:
        if doc_id not in self.docs:
            raise HTTPException(status_code=404, detail="doc_id not found")
        doc = self.docs.pop(doc_id)
        self.removed_docs.add(doc_id)
        tokens = {doc_id, doc.norm_std_code}
        unique_clauses = {id(h): h for h in self.clauses.values()}.values()
        for hit in unique_clauses:
            if hit.doc_id == doc_id:
                tokens.update({hit.clause_id, hit.anchor_uri})
        self._flag_notes_for_tokens(tokens, f"关联源文档《{doc.title}》已由用户移除")
        return DeleteDocResponse(deleted=True, deleted_doc_id=doc_id, tombstone_recorded=True)

    async def set_clause_mute(self, clause_id: str, req: ClauseMuteRequest) -> ClauseMuteResponse:
        hit = self.clauses.get(clause_id)
        if not hit:
            raise HTTPException(status_code=404, detail="clause_id not found")
        hit.is_muted = req.is_muted
        return ClauseMuteResponse(clause_id=hit.clause_id, doc_id=hit.doc_id, is_muted=req.is_muted)

    async def lookup_clause_for_reader(self, anchor_uri_or_clause_id: str) -> ReaderLookupResponse:
        hit = self.clauses.get(anchor_uri_or_clause_id)
        if not hit:
            raise HTTPException(status_code=404, detail="clause not found")
        if hit.doc_id in self.removed_docs:
            return ReaderLookupResponse(status="SOURCE_REMOVED_BY_USER", friendly_message="该源文档已由用户移除。")
        return ReaderLookupResponse(status="OK", clause=hit, raw_pdf_url=f"/api/v1/reader/raw-pdf/{hit.doc_id}")

    async def stream_raw_pdf(self, doc_id: str) -> bytes | Path:
        return _DUMMY_PDF

    async def stream_reader_artifact(self, artifact_id: str) -> tuple[bytes | Path, str]:
        art = self.artifacts.get(artifact_id)
        if not art:
            raise HTTPException(status_code=404, detail=f"Artifact not found: {artifact_id}")
        return art

    async def apply_hotfix(self, req: HotfixRequest) -> HotfixResponse:
        key = req.anchor_uri if req.anchor_uri in self.clauses else (req.clause_id or "")
        if key not in self.clauses:
            raise HTTPException(status_code=404, detail="clause not found")
        hit = self.clauses[key]
        hit.body_text = req.patched_text
        hit.verification_state = "HUMAN_VERIFIED"
        return HotfixResponse(
            status="SYNCED",
            op_id=f"op_{uuid.uuid4().hex[:8]}",
            op_type=req.op_type,
            clause_id=hit.clause_id,
            anchor_uri=hit.anchor_uri,
            normative_digest=hit.normative_digest,
        )

    async def list_enterprises(self) -> list[EnterpriseRecord]:
        return list(self.enterprises.values())

    async def upsert_enterprise(self, req: EnterpriseUpsertRequest) -> EnterpriseRecord:
        eid = req.enterprise_id or f"ent-{uuid.uuid4().hex[:6]}"
        prev = self.enterprises.get(eid)
        rec = EnterpriseRecord(
            enterprise_id=eid,
            enterprise_name=req.enterprise_name,
            region_code=req.region_code,
            industry_tag=req.industry_tag,
            background_note=req.background_note,
            is_active=prev.is_active if prev else False,
            updated_at=int(time.time()),
        )
        self.enterprises[eid] = rec
        return rec

    async def activate_enterprise(self, enterprise_id: str) -> EnterpriseRecord:
        if enterprise_id not in self.enterprises:
            raise HTTPException(status_code=404, detail="enterprise not found")
        for k, v in list(self.enterprises.items()):
            self.enterprises[k] = v.model_copy(update={"is_active": k == enterprise_id})
        return self.enterprises[enterprise_id]

    async def list_notes(self, enterprise_id: str | None) -> list[NoteRecord]:
        return [
            n
            for n in self.notes.values()
            if n.scope_type == "PERSONAL_GENERAL" or n.enterprise_id == enterprise_id
        ]

    async def upsert_note(self, req: BookmarkNoteUpsertRequest) -> NoteRecord:
        if req.scope_type == "ENTERPRISE_PRIVATE" and not req.enterprise_id:
            raise HTTPException(status_code=400, detail="企业私有笔记必须绑定 enterprise_id")
        nid = req.note_id or f"note-{uuid.uuid4().hex[:6]}"
        prev = self.notes.get(nid)
        has_alert = False if (req.ack_change_alert or prev is None) else prev.has_doc_change_alert
        hint = "" if (req.ack_change_alert or prev is None) else prev.change_alert_hint
        rec = NoteRecord(
            note_id=nid,
            scope_type=req.scope_type,
            enterprise_id=req.enterprise_id if req.scope_type == "ENTERPRISE_PRIVATE" else None,
            note_content=req.note_content,
            todo_status=req.todo_status,
            bookmarked_uris=list(req.bookmarked_uris),
            has_doc_change_alert=has_alert,
            change_alert_hint=hint,
            updated_at=int(time.time()),
        )
        self.notes[nid] = rec
        return rec

    async def export_backup(self, scope: BackupExportScope, enterprise_id: str | None) -> tuple[str, bytes]:
        name = (
            "compliancerag_personal_general.zip"
            if scope == BackupExportScope.PERSONAL_GENERAL_ONLY
            else f"compliancerag_full_{enterprise_id or 'all'}.zip"
        )
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("manifest.json", json.dumps({"format_version": "2.2.0", "scope": scope.value}))
            zf.writestr("personal_general_notes.json", "[]")
            zf.writestr("override_ops.json", "[]")
        return name, buf.getvalue()

    async def restore_backup(self, zip_bytes: bytes) -> BackupRestoreResponse:
        try:
            with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
                names = set(zf.namelist())
                ent_n = len(json.loads(zf.read("enterprises.json"))) if "enterprises.json" in names else 0
                notes_n = sum(
                    len(json.loads(zf.read(fn)))
                    for fn in ("personal_general_notes.json", "enterprise_private_notes.json")
                    if fn in names
                )
                ops_n = len(json.loads(zf.read("override_ops.json"))) if "override_ops.json" in names else 0
        except (zipfile.BadZipFile, ValueError, KeyError) as exc:
            raise HTTPException(status_code=400, detail=f"Invalid backup ZIP: {exc}") from exc
        return BackupRestoreResponse(
            restored=True,
            enterprises=ent_n,
            notes=notes_n,
            override_ops=ops_n,
            replayed_clauses=0,
        )

    async def get_sandbox_status(self) -> SandboxStatusResponse:
        return SandboxStatusResponse(
            session_count=0,
            doc_count=self.sandbox_doc_count,
            slice_count=self.sandbox_slice_count,
            nearest_expire_ts=None,
            ttl_seconds=86400,
        )

    async def purge_sandbox(self) -> PurgeSandboxResponse:
        removed = self.sandbox_doc_count
        self.sandbox_doc_count = 0
        self.sandbox_slice_count = 0
        return PurgeSandboxResponse(purged=True, purged_docs=removed)


app = FastAPI(title="ComplianceRAG Mock Workbench Server", version="2.2.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://127.0.0.1:5173",
        "http://localhost:5173",
        "http://127.0.0.1:18765",
        "http://localhost:18765",
    ],
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "Accept", "Range"],
)
app.include_router(build_workbench_router(MockWorkbenchGateway()))
