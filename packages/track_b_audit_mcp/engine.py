# SPDX-License-Identifier: MIT
"""TrackBAuditEngine: full EphemeralAuditProtocol implementation binding B1 sandbox, B2 ledger, and B3 citation checker."""

from __future__ import annotations

import pathlib
from collections.abc import Callable
from typing import Any

from contracts.py.models import (
    CitationVerifyRequest,
    CitationVerifyResult,
    EphemeralStageRequest,
)
from contracts.py.protocols import CoreKbProtocol

from .citation_check import CitationPostChecker
from .ledger import AuditHandoffService
from .sandbox_db import EphemeralSandboxStore


class TrackBAuditEngine:
    """Concrete EphemeralAuditProtocol engine isolated on ephemeral_sandbox.db."""

    def __init__(
        self,
        db_path: str | pathlib.Path = ":memory:",
        *,
        kb: CoreKbProtocol | None = None,
        default_ttl_seconds: int = 86400,
        clock: Callable[[], int] | None = None,
    ) -> None:
        self.store = EphemeralSandboxStore(
            db_path,
            default_ttl_seconds=default_ttl_seconds,
            clock=clock,
        )
        self.ledger_service = AuditHandoffService(self.store, kb=kb)
        self.citation_checker = CitationPostChecker()

    async def stage_ephemeral_doc(self, req: EphemeralStageRequest) -> dict[str, Any]:
        return await self.ledger_service.stage_ephemeral_doc(req)

    async def get_audit_slices(self, ledger_id: str, offset: int = 0, limit: int = 10) -> dict[str, Any]:
        return await self.ledger_service.get_audit_slices(ledger_id, offset=offset, limit=limit)

    async def update_audit_ledger(self, ledger_id: str, patch: dict[str, Any]) -> dict[str, Any]:
        return await self.ledger_service.update_audit_ledger(ledger_id, patch=patch)

    async def verify_citations(self, req: CitationVerifyRequest) -> CitationVerifyResult:
        return self.citation_checker.verify(req)

    async def purge_expired_or_all(self, force_all: bool = False) -> int:
        return self.store.purge_expired_or_all(force_all=force_all)

    async def get_sandbox_status(self) -> dict[str, Any]:
        return self.store.get_status()

    def close(self) -> None:
        self.store.close()
