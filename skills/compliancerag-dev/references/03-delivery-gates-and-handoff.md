# Phase 3: Pre-Delivery Verification Gates & Concise Handoff Protocol

Load this guide when coding and doc updates are complete and you are ready to verify, checkpoint, and report.

## 1. Graded Pre-Delivery Verification Gates

Run all gates matching your change scope from `D:\Agent-Studio\Web-MCP-Gemini-GoogleAIbuild\Gemini\ComplianceRAG` and verify actual exit codes before claiming completion.

### Gate 1: Fast Full-Stack Sync, Zero-CDN, Anti-Fake-UI & UTF-8/LF Check (Always Run, `<2s`)

```powershell
.venv\Scripts\python.exe scripts/verify_fullstack_sync.py
```

- Verifies zero drift between `routes_stub.py` and `contracts/ts/openapi.json`, exact set parity with frontend `ENDPOINTS`, zero external CDN links in `src/` and `dist/`, zero placeholder fake-button patterns, required living docs presence, and UTF-8 (no BOM) + LF line endings.

### Gate 2: Frontend Workbench & Dead-Code Gate (Run Whenever `packages/track_c_web_workbench` or `contracts/ts` Changed)

```powershell
cd packages\track_c_web_workbench
npm run typecheck
npm run build
npx vitest run
node D:\Agent-Studio\gemigravity-mcp-harness\local-runtime\engines\stage-gate.mjs --target . --profile ts
cd ..\..
```

- **Fallback on machines without `stage-gate.mjs`**: Run `npx @biomejs/biome check .` and `npx knip` inside `packages/track_c_web_workbench` to confirm **0 lint/format errors, 0 orphan files, and 0 unused exports**.
- Re-run `scripts/verify_fullstack_sync.py` once after `npm run build` so the fresh `dist/` bundle is also scanned for accidental external URLs.

### Gate 3: Real-Engine Backend Anti-Cheat Gate (Run Whenever `contracts/` or Python Packages Changed)

```powershell
$env:COMPLIANCE_RAG_REQUIRE_REAL_ENGINES="1"
.venv\Scripts\python.exe -m pytest -q
```

- **Important Operational Context**: Setting `COMPLIANCE_RAG_REQUIRE_REAL_ENGINES=1` forbids silent mock fallbacks and exercises the real sibling engines (`omega-ir`, `RAG-OCR` worker venv, `RAG-Office`, `RAG-Retrieval` + local CUDA `Qwen3-0.6B` subprocesses). Skip this heavy GPU/subprocess suite on pure `packages/track_c_web_workbench` CSS/TSX changes; require `0 failed, 0 skipped` whenever backend Python or `contracts/` changed.
- If core retrieval ranking, OCR table slicing, or bidirectional audit logic changed, also run `.venv\Scripts\python.exe -m bench.run_bench`.

### Gate 4: Skill Specification Gate (Run Whenever `skills/*/SKILL.md` Changed)

```powershell
agnix --target antigravity skills/compliancerag-advisor/SKILL.md
agnix --target antigravity skills/compliancerag-dev/SKILL.md
```

- If `agnix` is not installed on PATH, verify manually that YAML frontmatter contains valid single-block `name` (lowercase hyphenated) and `description` (`<1024` chars) with UTF-8/LF encoding.

## 2. Post-Gate Handoff Hygiene

1. Ensure affected track handoff files (e.g., `packages/track_c_web_workbench/HANDOFF.md`) reflect the final file list and test counts.
2. Update root `<REPO>/HANDOFF.md` **only** when pausing across sessions or explicitly requested by the user/orchestrator.
3. Never run `git push` or publish releases unless explicitly instructed by the user.

## 3. Concise Delivery Reporting Protocol (Anti-Double-Output-Tax)

Do **not** paste full source files or long markdown bodies that were already written to disk back into the chat response. Keep your delivery receipt concise (target **8-15 lines**):

1. **Changed Files Summary**: List added, modified, and **deleted** file paths (one short phrase per group).
2. **Living Docs Synced**: Name the exact canonical docs updated (e.g., `track_c_web_workbench/HANDOFF.md`, `DESIGN.md`, `CONTRACT_RFC.md`).
3. **Gate Receipts**: Report exact commands run, exit codes, and test counts (e.g., `verify_fullstack_sync: PASS (rc=0)`, `typecheck: rc=0`, `build: rc=0`, `vitest: 96 passed`, `stage-gate ts (biome+knip): PASS`).
4. **Open Decisions / Risks**: Note any genuine follow-up items (or `None`). If operating as a peer worker in a `peer-msg.mjs` mission group, send the pointer summary via `peer-msg.mjs` as instructed by your work order.
