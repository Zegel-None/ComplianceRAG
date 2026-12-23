# SPDX-License-Identifier: MIT
"""
Host-agnostic MCP 6-tool contract exposed to any Harness / Agent.
Security invariant: ZERO tools in this module can write documents into permanent `kb_store`.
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
        """Tool 1: Fetch active enterprise region cascade, industry tag, and open todo summary."""
        resp = await self._kb.search_kb(SearchKbRequest(query="__CONTEXT_PING__", top_k=1))
        return resp.active_enterprise_summary or {}

    async def search_compliance_kb(self, req: SearchKbRequest) -> SearchKbResponse:
        """Tool 2: Hybrid search permanent `kb_store` returning AnchorURI v1 & offline PDF deep-links."""
        return await self._kb.search_kb(req)

    async def stage_ephemeral_audit_doc(self, req: EphemeralStageRequest) -> dict[str, Any]:
        """Tool 3: Slice draft plan/rule into TTL-expiring `ephemeral_sandbox` (never touches `kb_store`)."""
        return await self._audit.stage_ephemeral_doc(req)

    async def get_ephemeral_audit_slices(self, ledger_id: str, offset: int = 0, limit: int = 10) -> dict[str, Any]:
        """Tool 4: Paginate draft slices + `AuditHandoffLedger` state across long review turns."""
        return await self._audit.get_audit_slices(ledger_id, offset, limit)

    async def update_ephemeral_audit_ledger(self, ledger_id: str, patch: dict[str, Any]) -> dict[str, Any]:
        """Tool 5: Record chapter review findings, cross-doc rule checks, or trigger commented .docx export."""
        return await self._audit.update_audit_ledger(ledger_id, patch)

    async def verify_output_citations(self, req: CitationVerifyRequest) -> CitationVerifyResult:
        """Tool 6: Verify citation AnchorURIs/clause_ids, allow unuploaded missing-doc notices, block sensitive leaks."""
        return await self._audit.verify_citations(req)
