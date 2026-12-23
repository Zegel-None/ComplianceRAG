# Track A (`packages/track_a_core_kb`) Handoff

## 1. Primary Entrypoint
- **`CoreKbService(workspace_dir, *, db_filename='kb_store.db', lance_dirname='lance_store', embedder=None, registry=None, workbench_port=18765)`** (`packages.track_a_core_kb.CoreKbService`)
- Satisfies **`contracts.py.protocols.CoreKbProtocol`** (`start_batch_ingest`, `get_ingest_job`, `list_ocr_anomalies`, `search_kb`, `apply_hotfix`, `export_backup`) and directly provides the KB/Reader/Enterprise/Note methods required by **`WorkbenchApiProtocol`**.

## 2. Storage & Index Architecture (Milestone A1)
- **SQLite (`kb_store.db`, WAL + FK)**: Executes `contracts/sql/schema_kb.sql` unmodified (100% additive-compatible with `omega-ir v1.2` & `RAG-Retrieval`).
- **Dual-Layer Card-Probe Split**:
  - Upper layer (`clauses`): Canonical semantic cards with split content digest (`normative_digest`) vs status/metadata hash (`meta_hash`).
  - Lower layer (`search_probes` + `probes_fts_trigram` + LanceDB `rag_chunks` 23-column `RAG_CHUNKS_SCHEMA`): Subject-stamped mechanical probes.
- **Zero-Recompute Status Flip**: `supersede_clause()` / `update_clause_validity_metadata_only()` flips `validity_status` + `meta_hash` + LanceDB `status` scalar with **0** embedding calls.
- **Privacy-Partitioned Backup**: `export_backup()` / `restore_backup()` strictly separates `PERSONAL_GENERAL_ONLY` (zero enterprise rows/private notes/private overrides) from `WITH_ENTERPRISE_PRIVATE`, replaying `override_ops` on restore.

## 3. Batch Ingest & 3+1 Mechanical Adapters (Milestone A2)
- **Non-Blocking Batch Ingest (`BatchIngestEngine`)**: Recursively ingests `.pdf`, `.docx`, `.md`, `.txt`, and `omega-ir` `.json` handoff bundles; low-confidence/garbled/miscut pages are pushed to `quality_alerts` (`OcrQualityFlag.LOW_CONFIDENCE_WARN`) without blocking the batch.
- **Pluggable `3+1` Adapters (`AdapterRegistry`, zero industry `if/else`, zero LLM rewriting)**:
  1. `NAT_STANDARD`: Dotted clause hierarchy, inline & appendix `条文说明` binding, table header stamping, figure bindings, and `修改单` auto-superseding.
  2. `STATUTE_LAW`: `第X条` article consolidation (`款`/`项` sub-probes) + bidirectional 1-hop obligation/penalty `citations`.
  3. `SDS_16SEC`: 16-section chemical safety card stamping `[Chem | CAS | Sec]` locked to China statutory basis (`CN_GB_T_16483_GBZ_2_1`).
  4. `GENERIC_FALLBACK`: Heading/paragraph sliding window (`<=800` chars, `15%` overlap).
- **Unit Redline (`units.py`)**: `Pint` pure physical dimensionality reference brackets (`[≈ ...]`) only; `ppm <-> mg/m³` without T/P/MW raises `DimensionalityConversionForbiddenError`.

## 4. Unified 3-Path Hybrid Search & Dual-Mode Hotfix (Milestone A3)
- **`HybridKbSearchEngine`**: Exact identifier/CAS/std/article path + SQLite FTS5 trigram/lexical + LanceDB dense vector recall (`RAG8_EMBED_URL` / `RAG8_RERANK_URL` or offline multilingual concept+hash ruler) -> `O(1)` parent card dedup -> 1-hop assembly (`explanation_text`, `cross_ref_uris`, `figure_assets`, `attached_notes`, `reader_deeplink_url`).
- **Gates**: `ACTIVE`/`SUPERSEDED` switch (+ explicit repealed std fallback), `doc_role` gate (`CORP_ACTIVE_RULE` tenant-isolated, `HISTORICAL_ARCHIVE` silenced by default, `exclude_corp_doc_id_to_diff` -> `baseline_diff_hits`), `CN_ONLY`/`INTL_ONLY`/`DUAL_COMPARE`, GB/T 2260 upward region cascade (`320571 -> CN/320000/320500/320571`), and sanitized online query suggestion (`extra_meta['sanitized_online_search_query']`).
- **`InPlaceHotfixEngine`**: `TEXT_FIX` and `IMAGE_TO_TEXT` write `override_ops`, incrementally refresh only the single touched card's probes/embeddings, and mark pending `quality_alerts` `FIXED`.

## 5. Integration Notes for Track B / Track C / Integration Server
- `CoreKbService.apply_hotfix` accepts either `(clause_id_or_anchor_uri, op_type, patched_text, crop_bbox)` (`CoreKbProtocol`) or `HotfixRequest` (`WorkbenchApiProtocol`).
- `lookup_clause_for_reader` returns `ReaderLookupResponse(status='SOURCE_REMOVED_BY_USER', ...)` when a bookmarked document was deleted (`tombstone_docs`).
- Verified via `pytest packages/track_a_core_kb/tests` (11 Track A tests + 4 Phase 0 contract tests passing, covering A1~A3 & `BM-01`..`BM-08`).
