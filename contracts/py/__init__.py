# SPDX-License-Identifier: MIT
"""ComplianceRAG Python contract types aligned with omega-ir v1.2 & RAG-Retrieval."""

from .enums import (
    AuthorityTier,
    BackupExportScope,
    DocRole,
    GenreAdapterId,
    OcrQualityFlag,
    TrackScope,
    ValidityStatus,
)
from .models import (
    BatchIngestRequest,
    CanonicalClauseCard,
    CitationVerifyRequest,
    CitationVerifyResult,
    DocumentMetaRecord,
    EvidenceClauseHit,
    IngestJobStatus,
    OcrAnomalyItem,
    SearchKbRequest,
    SearchKbResponse,
    SearchProbeChunk,
)
from .protocols import (
    CitationGuardProtocol,
    CoreKbProtocol,
    MechanicalGenreAdapterProtocol,
)

__all__ = [
    "AuthorityTier",
    "BackupExportScope",
    "BatchIngestRequest",
    "CanonicalClauseCard",
    "CitationGuardProtocol",
    "CitationVerifyRequest",
    "CitationVerifyResult",
    "CoreKbProtocol",
    "DocRole",
    "DocumentMetaRecord",
    "EvidenceClauseHit",
    "GenreAdapterId",
    "IngestJobStatus",
    "MechanicalGenreAdapterProtocol",
    "OcrAnomalyItem",
    "OcrQualityFlag",
    "SearchKbRequest",
    "SearchKbResponse",
    "SearchProbeChunk",
    "TrackScope",
    "ValidityStatus",
]
