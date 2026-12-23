# SPDX-License-Identifier: MIT
"""ComplianceRAG Python contract types aligned with omega-ir v1.2 & RAG-Retrieval."""

from .enums import (
    AuditReviewMode,
    AuthorityTier,
    BackupExportScope,
    DocRole,
    GenreAdapterId,
    OcrQualityFlag,
    SubmissionKind,
    TrackScope,
    ValidityStatus,
)
from .models import (
    BatchIngestRequest,
    CanonicalClauseCard,
    CitationVerifyRequest,
    CitationVerifyResult,
    DocumentMetaRecord,
    EphemeralStageRequest,
    EvidenceClauseHit,
    IngestJobStatus,
    OcrAnomalyItem,
    SearchKbRequest,
    SearchKbResponse,
    SearchProbeChunk,
)
from .protocols import (
    CoreKbProtocol,
    EphemeralAuditProtocol,
    MechanicalGenreAdapterProtocol,
)

__all__ = [
    "AuditReviewMode",
    "AuthorityTier",
    "BackupExportScope",
    "BatchIngestRequest",
    "CanonicalClauseCard",
    "CitationVerifyRequest",
    "CitationVerifyResult",
    "CoreKbProtocol",
    "DocRole",
    "DocumentMetaRecord",
    "EphemeralAuditProtocol",
    "EphemeralStageRequest",
    "EvidenceClauseHit",
    "GenreAdapterId",
    "IngestJobStatus",
    "MechanicalGenreAdapterProtocol",
    "OcrAnomalyItem",
    "OcrQualityFlag",
    "SearchKbRequest",
    "SearchKbResponse",
    "SearchProbeChunk",
    "SubmissionKind",
    "TrackScope",
    "ValidityStatus",
]
