# Phase 2: Coding Standards, Full-Stack Contract Sync & Living Docs

Load this guide before writing or refactoring code in `ComplianceRAG` (`D:/Agent-Studio/Web-MCP-Gemini-GoogleAIbuild/Gemini/ComplianceRAG`).

## 1. Six Non-Negotiable Engineering Invariants

1. **Read-Only Sibling Repositories**: Never modify `../omega-ir`, `../RAG-OCR`, `../RAG-Office`, `../RAG-Retrieval`, or external corpora (`C:/RAG-Bench`).
2. **Physical Single-DB Read-Only MCP Lock**: All MCP code paths (`packages/track_b_audit_mcp`) must access `kb_store.db` strictly via `ReadOnlyCoreKb` (`mode=ro`) with zero writes from MCP tools.
3. **Zero AGPL & Zero Pseudo-Hash**: Never introduce `pymupdf` (`fitz`) or pseudo-hash embeddings, and never point embedding/rerank URLs at external `:8888` or `:8082` services.
4. **Zero External CDN (Air-Gapped UI)**: `packages/track_c_web_workbench` must bundle all CSS, fonts, SVG icons, and `pdfjs-dist` workers/CMaps locally into `dist/`. Never reference `fonts.googleapis.com`, `cdn.tailwindcss.com`, `unpkg.com`, or `jsdelivr`.
5. **Zero Fake or Unwired UI Controls**: Every rendered `<button>`, switch, select, or menu item must trigger either a wired `src/api/client.ts` request or a unit-tested local view state change. Never ship disabled "待契约 / pending contract" buttons, empty `onClick={() => {}}` handlers, or memory-only mutations that pretend to persist.
6. **Same-Turn Orphan Removal & UTF-8/LF Hygiene**: Delete replaced components, dead helpers, and unused CSS tokens in the same turn (no `*Old.tsx`, `*Backup.tsx`, or `*V2.tsx`). Save every file as **UTF-8 without BOM** with **LF (`\n`)** line endings.

## 2. Change Execution Paths

### Path A: Full-Stack / Schema / API Change (Contract-First 5 Steps)

Follow this exact sequence whenever adding or changing a database field, enum, Pydantic model, `/api/v1/*` route, or MCP tool:

1. **SQLite Schema**: Update `contracts/sql/schema_kb.sql` and add constraint tests in `contracts/tests/test_phase0_contracts.py`.
2. **Python Contracts & Router**: Update `contracts/py/enums.py`, `contracts/py/models.py` (keep `ConfigDict(extra="forbid")` on workbench request/response models), `contracts/api/routes_stub.py`, and `contracts/api/mock_server.py` (plus `contracts/api/mcp_tools_stub.py` if MCP tool signatures change).
3. **Two-Part TypeScript Contract Sync (Critical)**:
   - **Auto-export OpenAPI JSON** (never hand-edit `openapi.json`):
     ```powershell
     .venv\Scripts\python.exe -m contracts.api.routes_stub --export-openapi contracts/ts/openapi.json
     ```
   - **Manually sync `contracts/ts/api_types.d.ts`**: There is no automatic `.d.ts` codegen script. Update the TypeScript interfaces and `ComplianceRagApiEndpoints` map in `contracts/ts/api_types.d.ts` to match `routes_stub.py` 1-to-1 (enforced at compile time by `expectTypeOf` in `client.test.ts`).
4. **Backend Implementation & Gateway Wiring**: Implement logic in `packages/track_a_core_kb` or `packages/track_b_audit_mcp`, wire the `WorkbenchApiProtocol` method in `packages/integration_server/gateway.py`, and add pytest coverage.
5. **Frontend Typed Client & FakeServer**: Update `ENDPOINTS` and methods in `packages/track_c_web_workbench/src/api/client.ts`, local aliases in `src/api/types.ts`, offline test routes in `src/test/fakeServer.ts`, and endpoint count/payload assertions in `src/api/client.test.ts`.

### Path B: Frontend-Only UI / Interaction Change (`contracts/` Read-Only)

1. Treat `contracts/` as strictly read-only. If a desired button lacks a backend route in `contracts/ts/openapi.json`, **omit the control** and note the proposal in `packages/track_c_web_workbench/CONTRACT_RFC.md` rather than rendering a dead button.
2. Follow `packages/track_c_web_workbench/DESIGN.md`:
   - Reuse `--cr-*` Google Workspace surface tokens and `4px` spacing multiples.
   - Use explicit CJK-safe monospace stacks (`"JetBrains Mono", "Cascadia Mono", Consolas, monospace` with `tabular-nums`; never bare `monospace` alone on Windows Chinese systems, which falls back to SimSun).
   - Preserve SPA base `/workbench/`, deep-link query params (`?clause_id=`, `?anchor_uri=`, `?doc_id=&page=&bbox=`, `&highlight=`), and the `#D93025` locating red arrow in the PDF reader.
3. Keep component files modular and single-purpose (target under 200 lines) and delete superseded files in the same turn.

## 3. Real-Time Living Documentation Sync Matrix

Update canonical docs in the **same turn** as your code edits (never spawn ad-hoc markdown notes):

| What Changed | Canonical Files to Update Immediately | Cleanup Action |
| :--- | :--- | :--- |
| Frontend components, routes, or state machines added/renamed/deleted | `packages/track_c_web_workbench/HANDOFF.md` | Remove deleted filenames and retired props from the module map |
| Shared visual tokens, semantic colors, or app shell layout changed | `packages/track_c_web_workbench/DESIGN.md` | Remove unused `--cr-*` CSS variables |
| REST `/api/v1/*` endpoints, CLI flags, or `COMPLIANCE_RAG_*` env vars changed | `README.md`, `contracts/ts/openapi.json`, `contracts/ts/api_types.d.ts`, `packages/track_c_web_workbench/CONTRACT_RFC.md` | Mark resolved RFC gap items as closed so later sessions do not misread them |
| MCP 3-tool schemas, prompts, or compliance reasoning rules changed | `skills/compliancerag-advisor/SKILL.md` | Re-lint with `agnix` during Phase 3 |

When edits and doc updates are complete, load `references/03-delivery-gates-and-handoff.md` to verify and report.
