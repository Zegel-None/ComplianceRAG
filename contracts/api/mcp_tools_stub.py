# SPDX-License-Identifier: MIT
"""
Host-agnostic MCP 3-tool read-only contract exposed to any Harness / Agent.
Security invariant: ZERO tools in this module can write documents into permanent `kb_store`.
"""

from __future__ import annotations

from typing import Any

from contracts.py.models import (
    CitationVerifyRequest,
    CitationVerifyResult,
    SearchKbRequest,
    SearchKbResponse,
)
from contracts.py.protocols import CitationGuardProtocol, CoreKbProtocol


class UniversalComplianceMcpTools:
    def __init__(self, kb: CoreKbProtocol, citation_guard: CitationGuardProtocol) -> None:
        self._kb = kb
        self._citation_guard = citation_guard

    async def get_active_enterprise_context(self) -> dict[str, Any]:
        """Tool 1: Fetch active enterprise region cascade, industry tag, and open todo summary."""
        resp = await self._kb.search_kb(SearchKbRequest(query="__CONTEXT_PING__", top_k=1))
        return resp.active_enterprise_summary or {}

    async def search_compliance_kb(self, req: SearchKbRequest) -> SearchKbResponse:
        """Tool 2: Hybrid search permanent `kb_store` returning AnchorURI v1 & offline PDF deep-links."""
        return await self._kb.search_kb(req)

    async def verify_output_citations(self, req: CitationVerifyRequest) -> CitationVerifyResult:
        """Tool 3: Verify citation AnchorURIs/clause_ids, allow unuploaded missing-doc notices, block sensitive leaks."""
        return await self._citation_guard.verify_citations(req)
