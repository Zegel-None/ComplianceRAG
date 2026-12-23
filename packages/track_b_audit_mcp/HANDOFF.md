# Track B Handoff (`packages/track_b_audit_mcp`)

## 1. Delivered Modules
- `slicer.py`: Zero-LLM draft slicer for `.docx` (with OA/WPS ZIP entry casing repair), `.pdf` (`pypdf`), and plain text; extracts `mentioned_docs` (`《...》` & domestic/international standard codes) and table-driven `negative_commitments`.
- `sandbox_db.py`: `EphemeralSandboxStore` bound strictly to `contracts/sql/schema_ephemeral.sql` (`PRAGMA secure_delete = ON`), enforcing physical `kb_store.db` path rejection, automatic TTL expiry erasure, and manual `purge_expired_or_all(force_all=True)` (`VACUUM` + WAL truncate).
- `ledger.py`: `AuditHandoffService` implementing table-driven `SUBORDINATE_PLAN` vs `SELF_RULE_REVISION` (`exclude_corp_doc_id_to_diff` baseline routing), cross-doc `CORP_ACTIVE_RULE` verification (`HISTORICAL_ARCHIVE` silenced), `SUPPLEMENT_ATTACHMENT` branch continuation vs `NEW_OR_FULL_REVISION` coverage reset, and negative-mention anti-clearance guard.
- `docx_comments.py`: Native OOXML Word comment injector (`word/comments.xml` + `w:commentRangeStart/End/Reference`) supporting both original `.docx` writeback and synthesized `.docx` export from `.pdf`/`.txt` slices.
- `citation_check.py`: `CitationPostChecker` verifying `omega://` AnchorURIs, workbench reader deep-links, and dotted clause citations, passing through explicit missing-doc notices (`MISSING_REFERENCED_DOC`), and blocking enterprise/workshop/parameter leaks in `proposed_online_search_query`.
- `engine.py` & `mcp_server.py`: `TrackBAuditEngine` (`EphemeralAuditProtocol`) and `ComplianceMcpServer` (`UniversalComplianceMcpTools` 6-Tool JSON-RPC 2.0 server supporting both JSONL and LSP `Content-Length` stdio framing).
- `mock_kb.py`: Table-driven `InMemoryCoreKb` (`CoreKbProtocol`) for standalone verification.

## 2. Integration Wiring (`integration_server`)
```python
from packages.track_b_audit_mcp import ComplianceMcpServer, TrackBAuditEngine

audit_engine = TrackBAuditEngine(db_path="runtime/ephemeral_sandbox.db", kb=core_kb)
mcp_server = ComplianceMcpServer(kb=core_kb, audit=audit_engine)
# Workbench POST /api/v1/sandbox/purge -> await audit_engine.purge_expired_or_all(force_all=True)
# Stdio MCP Harness -> serve_mcp_stdio(kb=core_kb, audit=audit_engine)
```

## 3. Contract & Security Invariants
- Zero edits to `contracts/`, `PRD-Notebook-Archive-2026-12-22/`, or upstream repos (`CONTRACT_RFC.md` not required).
- Zero MCP tools or Track B code paths can open or mutate permanent `kb_store.db`.
- Zero hardcoded industry `if/else`; all policies and patterns are table/contract-driven.

## 4. Verification Commands
```bash
pytest packages/track_b_audit_mcp/tests -q
node D:/Agent-Studio/gemigravity-mcp-harness/local-runtime/engines/stage-gate.mjs --target . --profile quick
```
