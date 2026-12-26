# SPDX-License-Identifier: MIT
"""TrackBAuditEngine: stateless CitationGuardProtocol implementation wrapping CitationPostChecker."""

from __future__ import annotations

from contracts.py.models import (
    CitationVerifyRequest,
    CitationVerifyResult,
)

from .citation_check import CitationPostChecker


class TrackBAuditEngine:
    """Stateless CitationGuardProtocol engine (zero SQLite DB, zero TTL state)."""

    def __init__(self) -> None:
        self.citation_checker = CitationPostChecker()

    async def verify_citations(self, req: CitationVerifyRequest) -> CitationVerifyResult:
        return self.citation_checker.verify(req)

    def close(self) -> None:
        return None
