---
name: compliancerag-dev
description: >-
  Develop, refactor, and maintain the ComplianceRAG full-stack repository across
  SQLite/LanceDB schemas, FastAPI v1 contracts, MCP server tools, and the Track C
  React 19 + Vite + Tailwind v4 offline web workbench. Use whenever onboarding a
  fresh session to ComplianceRAG, inspecting its code graph, adding features,
  changing API fields or models, modifying UI panels, running delivery gates, or
  syncing project documentation.
---

# compliancerag-dev

Progressive-disclosure engineering workflow for the **ComplianceRAG** repository. Keep the context window lean by loading only the reference guide that matches your current development phase.

## When to Use

- Resuming or onboarding a fresh conversation on ComplianceRAG and needing fast code-graph orientation
- Adding or modifying SQLite/LanceDB schemas, Pydantic v2 contracts, FastAPI `/api/v1/*` routes, or MCP tools
- Building, refactoring, or auditing the offline React 19 + Vite + Tailwind v4 workbench (`packages/track_c_web_workbench`)
- Running pre-delivery verification gates, updating living docs, and reporting results without output-token bloat

## Explicit Workspace Coordinates (Zero-Context Baseline)

- **Repository Root (`<REPO>`)**: `D:/Agent-Studio/Web-MCP-Gemini-GoogleAIbuild/Gemini/ComplianceRAG`
- **Python Virtualenv**: `<REPO>/.venv/Scripts/python.exe` (CPython 3.12 with editable install)
- **Read-Only Sibling Engine Repos** (under `D:/Agent-Studio/Web-MCP-Gemini-GoogleAIbuild/Gemini/`, never edit): `omega-ir`, `RAG-OCR`, `RAG-Office`, `RAG-Retrieval`
- **Internal Package Map**:
  - `contracts/`: Single source of truth (`sql/`, `py/`, `api/routes_stub.py`, `ts/openapi.json`, `ts/api_types.d.ts`)
  - `packages/track_a_core_kb/`: Permanent KB (`kb_store.db`, LanceDB, Jieba Tantivy BM25, `vault/`), ingest, `PaddleOCR-VL-1.8` + `.docx` 1:1 twin reconstruction & 9D mechanical QA shield, hotfix, notes, backup
  - `packages/track_b_audit_mcp/`: 3-tool + 1-prompt (`compliance_qa`) read-only MCP server (`mode=ro` physical read-only lock on `kb_store.db`)
  - `packages/track_c_web_workbench/`: Air-gapped React 19 SPA mounted at `/workbench/`, governed visually by `packages/track_c_web_workbench/DESIGN.md`
  - `packages/integration_server/`: Single-process FastAPI (22 `/api/v1/*` routes) + MCP assembly (`compliancerag-server`, default `127.0.0.1:18765`)
- **Skill Boundary**: `skills/compliancerag-advisor` governs *using* the 3 read-only MCP tools for EHS compliance consulting; `compliancerag-dev` governs *developing and maintaining* the ComplianceRAG codebase.

## Phase-Based Lazy Loading Router

Do **not** load all reference files upfront. Identify your active phase and load only the corresponding file:

| Current Phase | Trigger Situation | Reference Path to Load On Demand |
| :--- | :--- | :--- |
| **Phase 1: Onboarding & Code Graph** | Starting a fresh conversation, checking recent repo state, locating symbols, or tracing callers before planning edits | `references/01-onboarding-and-codegraph.md` |
| **Phase 2: Coding Standards & Sync** | Designing or editing schemas, API contracts, backend packages, React UI components, pruning old files, or syncing docs | `references/02-coding-standards-and-sync.md` |
| **Phase 3: Delivery Gates & Handoff** | Finishing an implementation milestone, running test/dead-code gates, updating `HANDOFF.md`, and formatting the final report | `references/03-delivery-gates-and-handoff.md` |

### How to Load a Phase Reference

- **In Gemini Web (Skill Tools available)**: Call `skills:get_skill_resources(name="user:compliancerag-dev", filenames=["references/<file>.md"])`.
- **In Local MCP Workers (Build / Antigravity / DSH)**: Call `read_lines` on `D:/Agent-Studio/Web-MCP-Gemini-GoogleAIbuild/Gemini/ComplianceRAG/skills/compliancerag-dev/references/<file>.md` (always read from `<REPO>/skills/...` inside `D:/Agent-Studio` rather than `C:/Users/...` so workspace path guards pass).
