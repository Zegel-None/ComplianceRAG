# Track B Handoff (`packages/track_b_audit_mcp`)

## 1. Delivered Modules (Read-Only 3-Tool MCP + Citation Guardrail)
- `citation_check.py`: Stateless `CitationPostChecker` (`normalize_doc_token`, `CitationPostChecker.verify`) verifying `omega://` AnchorURIs, reader deep-links, dotted standard clauses, Chinese/Arabic statute articles (`《安全生产法》第X条` / `《XX条例》第88条`), and `参见/详见/对照《...》` cues, while passing through explicit `MISSING_REFERENCED_DOC` notices and blocking sensitive online query leaks.
- `engine.py`: Stateless `TrackBAuditEngine` implementing `CitationGuardProtocol` over `CitationPostChecker` (zero local database writes).
- `mcp_server.py`: `ComplianceMcpServer` negotiating MCP `2025-06-18` / `2025-03-26` / `2024-11-05`, injecting `COMPLIANCE_ADVISOR_INSTRUCTIONS`, exposing the 3 read-only tools (`get_active_enterprise_context`, `search_compliance_kb`, `verify_output_citations`) and native `compliance_qa` Prompt, and serving non-blocking `asyncio.to_thread` stdio streams over a physical `mode=ro` KB (`ReadOnlyCoreKb`).
- `region.py` & `mock_kb.py`: `GB/T 2260` administrative region cascade helper (`expand_region_cascade`) and `InMemoryCoreKb` contract test double.

## 2. Portable Host Skill
- `skills/compliancerag-advisor/SKILL.md`: Drop-in Antigravity/Agent skill codifying the 3-tool read-only compliance advisor & citation verification runbook (`agnix --target antigravity` 0 error).

## 3. Verification Commands
```powershell
$env:COMPLIANCE_RAG_REQUIRE_REAL_ENGINES="1"; .venv\Scripts\python.exe -m pytest contracts/tests packages/track_b_audit_mcp/tests -q
node D:\Agent-Studio\gemigravity-mcp-harness\local-runtime\engines\stage-gate.mjs --target packages/track_b_audit_mcp --profile py,sec
agnix --target antigravity skills/compliancerag-advisor/SKILL.md
```
