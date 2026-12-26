# SPDX-License-Identifier: MIT
"""Cross-track protocols directly bridging omega-ir IngestHandoffEnvelope & RAG-Retrieval."""

from __future__ import annotations

from typing import Any, Protocol

from .enums import BackupExportScope, GenreAdapterId
from .models import (
    BatchIngestRequest,
    CanonicalClauseCard,
    CitationVerifyRequest,
    CitationVerifyResult,
    IngestJobStatus,
    OcrAnomalyItem,
    SearchKbRequest,
    SearchKbResponse,
    SearchProbeChunk,
)


class MechanicalGenreAdapterProtocol(Protocol):
    """
    Pluggable zero-LLM mechanical adapter operating directly on an omega-ir
    `IngestHandoffEnvelope` / `CanonicalIRBatch` (produced by RAG-OCR or RAG-Office).
    Phase 1 locked implementations: NAT_STANDARD, STATUTE_LAW, SDS_16SEC + GENERIC_FALLBACK.
    """

    adapter_id: GenreAdapterId

    def sniff(self, handoff_or_batch: Any) -> float: ...

    def extract_doc_subject(self, handoff_or_batch: Any) -> dict[str, Any]: ...

    def compile_cards_and_probes(
        self,
        handoff_or_batch: Any,
        doc_subject: dict[str, Any],
    ) -> tuple[list[CanonicalClauseCard], list[SearchProbeChunk]]: ...


class CoreKbProtocol(Protocol):
    """Track A contract: batch silent ingest, quality_alerts queue, unified search, override_ops hotfix, backup."""

    async def start_batch_ingest(self, req: BatchIngestRequest) -> IngestJobStatus: ...
    async def get_ingest_job(self, job_id: str) -> IngestJobStatus: ...
    async def list_ocr_anomalies(self, only_pending: bool = True) -> list[OcrAnomalyItem]: ...
    async def search_kb(self, req: SearchKbRequest) -> SearchKbResponse: ...
    async def apply_hotfix(
        self,
        clause_id_or_anchor_uri: str,
        op_type: str,
        patched_text: str,
        crop_bbox: list[float] | None = None,
    ) -> dict[str, Any]: ...
    async def export_backup(self, scope: BackupExportScope, enterprise_id: str | None) -> tuple[str, bytes]: ...


class CitationGuardProtocol(Protocol):
    """Track B contract: stateless citation post-check and sensitive online-query guard."""

    async def verify_citations(self, req: CitationVerifyRequest) -> CitationVerifyResult: ...
