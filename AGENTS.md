# AGENTS.md - ComplianceRAG Engineering Entrypoint (Progressive Disclosure)

Repository Root: `D:/Agent-Studio/Web-MCP-Gemini-GoogleAIbuild/Gemini/ComplianceRAG`

## 1. Progressive-Disclosure Skill Router (`skills/compliancerag-dev/`)

Do **not** read every doc upfront. Load only the phase reference matching your current task:

1. **Phase 1 - Onboarding & Code Graph** (new session, checking repo state, locating symbols via `codebase_map` / `locate_symbol` / `inspect_symbol_and_callers` without blind file paging):
   -> `skills/compliancerag-dev/references/01-onboarding-and-codegraph.md`
2. **Phase 2 - Coding Standards & Full-Stack Sync** (editing `contracts/`, backend Python, or Track C React UI under `DESIGN.md`, zero fake buttons, same-turn dead-file deletion, and living doc sync matrix):
   -> `skills/compliancerag-dev/references/02-coding-standards-and-sync.md`
3. **Phase 3 - Pre-Delivery Gates & Concise Handoff** (running `verify_fullstack_sync.py`, frontend/backend gates, updating track `HANDOFF.md`, and 8-15 line pointer reporting):
   -> `skills/compliancerag-dev/references/03-delivery-gates-and-handoff.md`

*(Note: `skills/compliancerag-advisor/SKILL.md` is for EHS compliance QA/review agents consuming the 3 read-only MCP tools, not for repository code maintenance.)*

## 2. Core Hard Red Lines (Always Active)

- **Read-Only Siblings**: Never modify `../omega-ir`, `../RAG-OCR`, `../RAG-Office`, `../RAG-Retrieval`, or `C:/RAG-Bench`.
- **MCP Read-Only Boundary**: Keep `kb_store.db` physically `mode=ro` (`ReadOnlyCoreKb`) on all MCP paths; MCP exposes strictly the 3 read-only tools (`get_active_enterprise_context`, `search_compliance_kb`, `verify_output_citations`) and `compliance_qa` Prompt.
- **Contract Parity**: `contracts/` is the single source of truth (read-only during frontend-only tasks). When `routes_stub.py` changes, regenerate `contracts/ts/openapi.json` via `.venv\Scripts\python.exe -m contracts.api.routes_stub --export-openapi contracts/ts/openapi.json` AND manually align `contracts/ts/api_types.d.ts`.
- **Zero Fake Controls / Zero Orphan Files / Zero External CDN**: No unwired or "待契约" buttons, delete superseded files in the same turn (`knip` 0 unused), bundle all UI assets/fonts/icons offline, and keep all text files **UTF-8 without BOM + LF (`\n`)**.
