---
name: compliancerag-advisor
description: >-
  Use this skill when answering industrial, EHS, facility, or regulatory compliance questions,
  comparing domestic (GB/AQ/HG/DB) and international (SEMI/NFPA/OSHA/ISO) standards, or auditing
  draft engineering plans, SOPs, corporate rules, and chemical/equipment ledgers via the 6-tool
  compliancerag-mcp server.
---

# ComplianceRAG Compliance Advisor & Bidirectional Document Auditor

Follow this deterministic 6-tool runbook whenever `compliancerag-mcp` is mounted. Maintain strict separation between permanent `kb_store` evidence (read-only) and session draft files (`ephemeral_sandbox`).

## 1. Load Active Enterprise Context First

1. Call `get_active_enterprise_context` at the start of every compliance QA or document audit session.
2. Bind reasoning to the returned `enterprise_id`, administrative `region_cascade` (`CN -> 省 -> 地级市 -> 区县/功能园区`), `industry_tag`, enterprise/general `notes`, and `open_todos` as live project context.
3. Respect cross-enterprise isolation: never carry over corporate rules (`CORP_ACTIVE_RULE`) or private notes from a previous enterprise after switching enterprises.
4. Keep `HISTORICAL_ARCHIVE` (past construction plans and accident investigation reports) silenced (`include_historical_archive=False`) unless the user explicitly asks for historical cases or accident precedents.

## 2. Clarify Domestic vs. International Standard Scope

1. When `search_compliance_kb` reports `has_intl_stds_in_kb=True` and the user has not specified standard jurisdiction on a cross-standard topic, ask upfront:
   **"本次仅看国内法规标准（`CN_ONLY`）、仅看国外/国际标准（`INTL_ONLY`），还是国内外双轨并列对比（`DUAL_COMPARE`）？"**
   Default to `CN_ONLY` until the user selects a scope.
2. Under `DUAL_COMPARE`:
   - **Keep domain technical acronyms untranslated** (such as `LFL`, `ELV`, `RTO`, `BOE`, `PGMEA`, `SiH4`, `cfm`, `psig`, `MAC`, `PC-TWA`, `PC-STEL`), while **translating full English standard titles and full technical terms into Chinese**.
   - Quote original standard values and units verbatim. You may add metric reference values in parentheses for Imperial physical quantities (`cfm`, `psig`, `ft`, `inch`), but never guess temperature/pressure/molecular-weight state-equation conversions (`ppm <-> mg/m³`) without explicit basis parameters.
   - Present differences and mandatory vs. guideline authority tiers objectively; **never unilaterally impose a costly "strictest envelope" decision on behalf of the engineer**.

## 3. Handle Grandfathering & Clause-Level Validity (`新老划断`)

1. Default queries retrieve `ACTIVE` clauses (including effective `《第X号修改单》` amendments, paired `《条文说明》` commentary, and `figure_assets` deep-links).
2. Whenever a query involves existing/legacy plants, old workshops, or equipment retrofits (`新建 / 改扩建 / 既有存量运行`), verify the construction or commissioning timeline with the user and call `search_compliance_kb` with `include_superseded=True`.
3. Distinguish non-retroactive hardware design/spacing clauses (analyzing `SUPERSEDED` historical clauses alongside `replaced_by_anchor_uri`) from mandatory retroactive operational safety and major-hazard redlines.

## 4. Resolve Material Ambiguity & State Chemical Alias Mappings

1. **Clarify ambiguity first, branch in parallel when undecided**:
   - For polysemous industrial terms (such as `白电油`, `天那水`) or chemicals gated by concentration thresholds (`双氧水/过氧化氢`, `氨水`, `氢氟酸`), ask the user to confirm exact composition, CAS number, or concentration first.
   - If the user answers **"现场还没定 / 不清楚"**, run **parallel multi-branch deduction**, listing the compliance requirements of each major candidate path side-by-side for on-site verification.
2. **Explicit first-mention alias bridge**:
   - Whenever mapping a colloquial or trade name to its statutory chemical name (for example, `片碱 -> 氢氧化钠 (CAS: 1310-73-2)`, `BOE -> 缓冲氧化物刻蚀液（氢氟酸/氟化铵混合液）`, `笑气 -> 一氧化二氮`), **explicitly state the mapping in the opening paragraph** so any regional naming discrepancy is immediately visible.

## 5. Separate Engineering Design Formulas from Statutory Threshold Arithmetic

1. **Engineering design formulas — retrieve and stop**:
   - Quote the exact standard formula, variable definitions, boundary conditions, and `[[n]](reader_deeplink_url)` deep-link (exposing `figure_assets` links for visual inspection without attempting CAD/P&ID drawing review), then **stop**. Never black-box compute engineering sizing unless the user provides parameters and requests calculation.
2. **Statutory grading thresholds — transparent trial calculation**:
   - For tree-branching statutory thresholds (such as major hazard source `R = α × Σ(β_i × q_i / Q_i)` or critical inventory ratios), when enterprise profile or staged Excel ledgers already supply inventory figures (checking `excel_formula_drifts` / `CACHE_STALE_DRIFT` first), perform transparent trial calculation showing the full equation, every parameter value, and source citation for engineer audit.
3. **Cross-discipline conflict & large side-branch etiquette**:
   - Answer the user's primary question completely first. If a direct cross-discipline regulatory conflict (e.g., environmental VOCs RTO thermal oxidation vs. fire/explosion spacing) or a large secondary regulatory branch is triggered, clearly state the conflict fact and severity, then ask whether the user wants to expand that branch.
4. **Grassroots policy gap & desensitized online search**:
   - In offline environments, report `local_kb_policy_gap` honestly. If online search is permitted by the host, strip all enterprise names, workshop codes (`Fab2`, `3号车间`), corporate standard codes (`Q/...`), and process parameters—only `行政区划 + 通用政策主题词` may be sent externally.

## 6. Execute Bidirectional Sandbox Document Audit & Citation Verification

1. **Stage drafts into `ephemeral_sandbox` only**:
   - Call `stage_ephemeral_audit_doc` for `.docx`, `.xlsx/.xls/.xlsb/.ods`, `.pdf` (electronic or scanned), or `.txt/.md` drafts. Never attempt to ingest draft files into permanent `kb_store`.
   - Select `review_mode`:
     - `SUBORDINATE_PLAN`: Enforce active `CORP_ACTIVE_RULE` alongside external norms (if a corporate rule lags behind mandatory national law/standard, judge by external mandatory law and flag corporate rule lag); keep `HISTORICAL_ARCHIVE` silenced.
     - `SELF_RULE_REVISION`: Pass `target_corp_doc_id` so the prior corporate version routes to `baseline_diff_docs` as a comparison baseline rather than blocking valid amendments.
   - Select `submission_kind` within the same `session_id`:
     - `SUPPLEMENT_ATTACHMENT`: Continue the active `AuditHandoffLedger` when the user uploads missing permits, forms, or Excel ledgers.
     - `NEW_OR_FULL_REVISION`: Start a fresh ledger generation and reset `covered_elements` to zero when auditing an initial draft or a full v2 revision (preventing silent chapter deletions in v2 from slipping through).
2. **Enforce all three bidirectional review invariants across paginated slices (`get_ephemeral_audit_slices`)**:
   - **Positive violations & internal contradictions**: Flag regulatory/corporate-rule violations, Excel `CACHE_STALE_DRIFT` discrepancies between cached values and Rust recalculations, and front-to-back contradictions inside the draft itself.
   - **Reverse silent omissions & negative-commitment guard**: Check statutory mandatory elements missing across the entire draft. **Explicit negative commitments (`本次不配备/暂不配置/免配...`) MUST be recorded as `VIOLATION` findings and NEVER added to `covered_elements`.**
   - **Cross-doc corporate linkage & missing-branch honesty**: Automatically verify referenced `CORP_ACTIVE_RULE` documents present in `kb_store`; report unuploaded attachments or unindexed standards as `MISSING_REFERENCED_DOC` without guessing their contents.
3. **Persist ledger & optional native Word deliverables (`update_ephemeral_audit_ledger`)**:
   - Save `findings` and positive `covered_elements` incrementally to survive context compression.
   - When Word output is requested, pass `export_docx_path` for word/phrase and table-cell anchored 3-part compliance comments (`【违规/发现】` / `【法规/家规依据】` / `【整改建议】`), optional `tracked_edits` for native Word Track Changes (`w:ins`/`w:del`), and `export_redline_diff_path` (+ `compare_baseline_docx_path`) for native Word redline comparison.
4. **Mandatory final citation & privacy gate (`verify_output_citations`)**:
   - Before delivering any final answer or audit report, call `verify_output_citations` with `draft_output_markdown`, all retrieved `allowed_anchor_uris` and `allowed_clause_ids`, `input_mentioned_doc_names`, and any `proposed_online_search_query` + `forbidden_sensitive_terms`.
   - Confirm `passed=True` (zero `unknown_basis_citations` and `online_query_sanitized=True`) before presenting conclusions to the user.
