# Track B Handoff (`packages/track_b_audit_mcp`)

## 1. Delivered Modules (Stage 2B — `RAG-Office` + `RAG-OCR` + MCP Prompts)
- `slicer.py`: Zero-LLM multi-format draft slicer powered by `RAG-Office` & `RAG-OCR`:
  - `.docx`: `rag_office.word.parser.parse_docx_to_handoff` + `docx-scalpel` + `omml_latex`, preserving Word automatic numbering (`<w:numPr>`), `<w:sdt>` content controls, merged/nested table header paths, OMML math formulas (as LaTeX), accepted revisions, and exact paragraph/cell `anchor_id` locators.
  - `.xlsx / .xls / .xlsb / .ods`: `rag_office.excel.engine` (`audit_spreadsheet` + `parse_spreadsheet_to_handoff`), recalculating `.xlsx` formulas in Rust and emitting `excel_formula_drifts` (`CACHE_STALE_DRIFT`) alerts.
  - `.pdf`: Hybrid electronic (`pypdf`) + scanned/garbled PDF subprocess fallback to `RAG-OCR` (`rag_ocr.cli run`).
  - Guardrails: Rejects unknown/binary extensions with `ValueError`; enforces `COMPLIANCE_RAG_MAX_AUDIT_FILE_MB` (default `64`) and `COMPLIANCE_RAG_MAX_AUDIT_SLICES` (default `5000`).
- `sandbox_db.py`: `EphemeralSandboxStore` bound strictly to `contracts/sql/schema_ephemeral.sql` (`PRAGMA secure_delete = ON`), enforcing physical `kb_store` isolation, TTL auto-erasure, and `purge_expired_or_all(force_all=True)`.
- `docx_comments.py` & `ledger.py`: `AuditHandoffService` & `rag_office.word.review` (`docx-scalpel`) exporter:
  - Surgical word/phrase & table-cell (`<w:tc>/<w:p>`) 3-part compliance comments (`【违规/发现】` / `【法规/家规依据】` / `【整改建议】`) with OOXML deliverable verification (zero `xml.etree.ElementTree` namespace corruption).
  - Native Word Track Changes (`tracked_edits` -> `apply_tracked_edits`) and `SELF_RULE_REVISION` Word redline comparison (`compare_baseline_docx_path` / `export_redline_diff_path` -> `compare_docx_redline`).
  - Typeset `.docx` baseline synthesis (`create_formatted_docx`) for `.pdf` / `.xlsx` / `.txt` drafts; deduplicated + session-cached `_classify_references`.
- `citation_check.py`: `CitationPostChecker` verifying `omega://` AnchorURIs, reader deep-links, dotted standard clauses, Chinese/Arabic statute articles (`《安全生产法》第X条` / `《XX条例》第88条`), and `参见/详见/对照《...》` cues, while passing through explicit `MISSING_REFERENCED_DOC` notices and blocking sensitive online query leaks.
- `mcp_server.py`: `ComplianceMcpServer` negotiating MCP `2025-06-18` / `2025-03-26` / `2024-11-05`, injecting `instructions`, exposing native `prompts/list` & `prompts/get` (`compliance_qa`, `audit_long_document`), and serving non-blocking `asyncio.to_thread` stdio streams.

## 2. Portable Host Skill
- `skills/compliancerag-advisor/SKILL.md`: Drop-in Antigravity/Agent skill codifying the 6-tool compliance advisor & bidirectional audit runbook (`agnix --target antigravity` 0 error).

## 3. Verification Commands
```powershell
$env:COMPLIANCE_RAG_REQUIRE_REAL_ENGINES="1"; .venv\Scripts\python.exe -m pytest contracts/tests packages/track_b_audit_mcp/tests -q
node D:\Agent-Studio\gemigravity-mcp-harness\local-runtime\engines\stage-gate.mjs --target packages/track_b_audit_mcp --profile py,sec
agnix --target antigravity skills/compliancerag-advisor/SKILL.md
```
