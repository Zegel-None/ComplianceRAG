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
            "rag8_personal_general.zip"
            if scope == BackupExportScope.PERSONAL_GENERAL_ONLY
            else f"rag8_full_{enterprise_id or 'all'}.zip"
        )
        return name, b"PK\x03\x04MOCK_ZIP"

    async def purge_sandbox(self) -> dict[str, Any]:
        return {"purged": True}


app = FastAPI(title="RAG-8 Mock Workbench Server", version="2.1.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
app.include_router(build_workbench_router(MockWorkbenchGateway()))
