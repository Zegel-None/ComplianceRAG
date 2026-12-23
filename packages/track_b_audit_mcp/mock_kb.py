# SPDX-License-Identifier: MIT
"""Table-driven in-memory CoreKbProtocol implementation for Track B standalone & BM acceptance tests."""

from __future__ import annotations

import re
from typing import Any

from contracts.py.enums import BackupExportScope, DocRole, TrackScope, ValidityStatus
from contracts.py.models import (
    BatchIngestRequest,
    DocumentMetaRecord,
    EvidenceClauseHit,
    IngestJobStatus,
    OcrAnomalyItem,
    SearchKbRequest,
    SearchKbResponse,
)


def expand_region_cascade(region_code: str) -> list[str]:
    """Expand a 6-digit administrative code upward to city, province, and CN national level."""
    code = region_code.strip()
    cascade = ["CN"]
    if len(code) == 6 and code.isdigit():
        for candidate in (f"{code[:2]}0000", f"{code[:4]}00", code):
            if candidate not in cascade:
                cascade.append(candidate)
    elif code and code not in cascade:
        cascade.append(code)
    return cascade


def _norm(s: str) -> str:
    return re.sub(r"[\s《》()（）\-_/.,:：;；]+", "", s).casefold()


class InMemoryCoreKb:
    """Zero-LLM, table-driven in-memory CoreKbProtocol double (strictly read-only from MCP tools)."""

    def __init__(self) -> None:
        self.enterprises: dict[str, dict[str, Any]] = {}
        self.active_enterprise_id: str | None = None
        self.docs: dict[str, DocumentMetaRecord] = {}
        self.clauses: list[EvidenceClauseHit] = []
        self.notes: list[dict[str, Any]] = []

    def add_enterprise(
        self,
        enterprise_id: str,
        enterprise_name: str,
        region_code: str,
        industry_tag: str = "",
        *,
        is_active: bool = False,
    ) -> None:
        self.enterprises[enterprise_id] = {
            "enterprise_id": enterprise_id,
            "enterprise_name": enterprise_name,
            "region_code": region_code,
            "region_cascade": expand_region_cascade(region_code),
            "industry_tag": industry_tag,
        }
        if is_active or self.active_enterprise_id is None:
            self.active_enterprise_id = enterprise_id

    def activate_enterprise(self, enterprise_id: str) -> None:
        if enterprise_id not in self.enterprises:
            raise KeyError(f"Unknown enterprise_id: {enterprise_id!r}")
        self.active_enterprise_id = enterprise_id

    def register_doc_and_clauses(self, doc: DocumentMetaRecord, clauses: list[EvidenceClauseHit]) -> None:
        if doc.doc_role == DocRole.CORP_ACTIVE_RULE and not doc.enterprise_id:
            raise ValueError("CORP_ACTIVE_RULE requires enterprise_id")
        self.docs[doc.doc_id] = doc
        self.clauses.extend(clauses)

    def add_note(
        self,
        note_id: str,
        note_content: str,
        *,
        scope_type: str = "PERSONAL_GENERAL",
        enterprise_id: str | None = None,
        todo_status: str = "NONE",
    ) -> None:
        self.notes.append(
            {
                "note_id": note_id,
                "scope_type": scope_type,
                "enterprise_id": enterprise_id,
                "note_content": note_content,
                "todo_status": todo_status,
            }
        )

    def _active_summary(self, eid: str | None) -> dict[str, Any] | None:
        if not eid or eid not in self.enterprises:
            return None
        ent = dict(self.enterprises[eid])
        visible_notes = [
            n for n in self.notes if n["scope_type"] == "PERSONAL_GENERAL" or n["enterprise_id"] == eid
        ]
        ent["notes"] = visible_notes
        ent["open_todos"] = [n for n in visible_notes if n["todo_status"] == "OPEN_TODO"]
        return ent

    async def search_kb(self, req: SearchKbRequest) -> SearchKbResponse:
        eid = req.enterprise_id or self.active_enterprise_id
        summary = self._active_summary(eid)
        allowed_regions = set(summary["region_cascade"]) if summary else {"CN"}
        has_intl = any(d.language == "en" or d.region_code == "INTL" for d in self.docs.values())
        if req.query == "__CONTEXT_PING__":
            return SearchKbResponse(active_enterprise_summary=summary, has_intl_stds_in_kb=has_intl)

        q_norm = _norm(req.query)
        q_tokens = [t for t in re.split(r"\s+", req.query.strip()) if t]
        domestic: list[EvidenceClauseHit] = []
        intl: list[EvidenceClauseHit] = []
        baseline: list[EvidenceClauseHit] = []

        for hit in self.clauses:
            doc = self.docs.get(hit.doc_id)
            if doc is None:
                continue
            if doc.doc_role == DocRole.HISTORICAL_ARCHIVE and not req.include_historical_archive:
                continue
            if doc.doc_role == DocRole.CORP_ACTIVE_RULE and doc.enterprise_id != eid:
                continue
            if hit.validity_status == ValidityStatus.SUPERSEDED and not req.include_superseded:
                continue
            is_intl = doc.language == "en" or doc.region_code == "INTL"
            if not is_intl and doc.region_code not in allowed_regions:
                continue

            hay = f"{hit.doc_title} {hit.norm_std_code} {hit.std_code_raw} {hit.clause_path} {hit.body_text} {hit.doc_id}"
            hay_norm = _norm(hay)
            matched = (q_norm and (q_norm in hay_norm or hay_norm in q_norm)) or any(
                _norm(tok) and _norm(tok) in hay_norm for tok in q_tokens
            )
            if not matched:
                continue

            if req.exclude_corp_doc_id_to_diff and hit.doc_id == req.exclude_corp_doc_id_to_diff:
                baseline.append(hit)
            elif is_intl:
                if req.track_scope in (TrackScope.INTL_ONLY, TrackScope.DUAL_COMPARE):
                    intl.append(hit)
            elif req.track_scope in (TrackScope.CN_ONLY, TrackScope.DUAL_COMPARE):
                domestic.append(hit)

        extra: dict[str, Any] = {}
        if not domestic and not intl and not baseline:
            extra["local_kb_policy_gap"] = True
            extra["notice"] = "本地知识库暂未收录匹配条款；若允许外联检索，外发搜索词严禁包含企业名称、车间代号与机密参数。"
        return SearchKbResponse(
            active_enterprise_summary=summary,
            has_intl_stds_in_kb=has_intl,
            domestic_hits=domestic[: req.top_k],
            intl_hits=intl[: req.top_k],
            baseline_diff_hits=baseline[: req.top_k],
            extra_meta=extra,
        )

    async def start_batch_ingest(self, req: BatchIngestRequest) -> IngestJobStatus:
        raise NotImplementedError("Not exposed in Track B")

    async def get_ingest_job(self, job_id: str) -> IngestJobStatus:
        raise NotImplementedError("Not exposed in Track B")

    async def list_ocr_anomalies(self, only_pending: bool = True) -> list[OcrAnomalyItem]:
        return []

    async def apply_hotfix(
        self, clause_id_or_anchor_uri: str, op_type: str, patched_text: str, crop_bbox: list[float] | None = None
    ) -> dict[str, Any]:
        raise NotImplementedError("Not exposed in Track B")

    async def export_backup(self, scope: BackupExportScope, enterprise_id: str | None) -> tuple[str, bytes]:
        raise NotImplementedError("Not exposed in Track B")
