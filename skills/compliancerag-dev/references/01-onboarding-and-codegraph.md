# Phase 1: Fresh-Session Onboarding & Code Graph Orientation

Use this guide at the start of a new conversation or whenever exploring unfamiliar modules in `ComplianceRAG` (`D:/Agent-Studio/Web-MCP-Gemini-GoogleAIbuild/Gemini/ComplianceRAG`).

## 1. Three-Step Ground-Truth Triage

Never rely on stale assumptions when entering the repository. Establish live ground truth in one lightweight check:

1. **Inspect Git State**:
   Run `git status --short`, `git branch --show-current`, and `git log --oneline -5` inside `<REPO>` to see recent commits and any uncommitted work in flight.
2. **Read the Right `HANDOFF.md` (Avoid Historical Snapshot Traps)**:
   - **Canonical Track Maps (Authoritative)**:
     - Frontend Workbench (22 endpoints & UI module map): `packages/track_c_web_workbench/HANDOFF.md`
     - Core Knowledge Base: `packages/track_a_core_kb/HANDOFF.md`
     - Read-Only Compliance MCP: `packages/track_b_audit_mcp/HANDOFF.md`
   - **Root `HANDOFF.md` (Transient)**: If `<REPO>/HANDOFF.md` exists, treat it only as a point-in-time session transfer note. Cross-check its timestamp against `git log -1`; newer commits always supersede it.
3. **Load Visual & Contract Anchors Only If Needed**:
   - Touching UI? Read `packages/track_c_web_workbench/DESIGN.md`.
   - Checking live API capabilities? Inspect `contracts/api/routes_stub.py` or `contracts/ts/openapi.json` (do **not** use `CONTRACT_RFC.md` to judge what exists today, as `CONTRACT_RFC.md` records historical proposals that may already be implemented).

## 2. Navigate via AST Code Graph (Never Blind-Page Large Files)

`ComplianceRAG` maintains live AST/symbol indexes (`.codegraph/codegraph.db` and `.srclight/index.db`). Sequential unindexed paging across files over 200 lines wastes context tokens and triggers `[HARNESS_GUARD:BLIND_READ_BLOCKED]` on the 4th consecutive read.

When `Gemigravity Streamable Mcp Hub` (`repo-intel`) tools are mounted, query the graph in this order:

1. **Global Architecture & Hot Symbols (`<4KB`)**:
   `codebase_map(focus_repo="ComplianceRAG")`
2. **Pinpoint Symbol Line Spans (`Lstart-Lend`)**:
   `locate_symbol(query="<SymbolOrSubstring>", repo="ComplianceRAG")`
3. **Verify Callers & Callees Before Changing Signatures or Props**:
   `inspect_symbol_and_callers(symbol="<ExactSymbol>", repo="ComplianceRAG")`
4. **Skim Large Files (`>32KB`) Without Reading Full Source**:
   `file_skeleton(path="<repo-relative-path>", repo="ComplianceRAG")`
5. **Structural Pattern Search (Zero Comment/String Noise)**:
   `ast_search(pattern="<ast-grep-pattern>", repo="ComplianceRAG")`
6. **Targeted Slice Read**:
   Once you have exact line numbers from the tools above, call `read_lines(path="...", startLine=..., endLine=...)` on just that closed span.

### Fallback When Graph MCP Tools Are Unavailable

If running in a plain shell environment without `repo-intel` MCP tools, run `rg -n "<symbol_or_route>" contracts packages` via shell/python to get exact line numbers before reading file slices.

## 3. Transition to Phase 2

Once you know which files and contracts are affected:

- Load `references/02-coding-standards-and-sync.md` before modifying any schema, API route, Python module, or React component.
