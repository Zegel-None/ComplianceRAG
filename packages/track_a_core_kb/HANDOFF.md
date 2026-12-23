# Track A (`packages/track_a_core_kb`) Handoff — Stage 2A Real-Engine Upgrade

## 1. Primary Entrypoint & Symbol Compatibility
- **`CoreKbService(workspace_dir, *, db_filename='kb_store.db', lance_dirname='lance_store', embedder=None, registry=None, workbench_port=18765)`** (`packages.track_a_core_kb.CoreKbService`)
- Preserves 100% compatibility with `contracts.py.protocols.CoreKbProtocol`, `WorkbenchApiProtocol`, and `packages.integration_server.readonly_kb` (`LANCE_TABLE_NAME`, `LanceProbeIndex`, `UnifiedMultilingualEmbedder`, `build_rag_chunks_schema` in `packages.track_a_core_kb.lance_index`, upgraded internally to **`1024`-dim**).
- **Zero AGPL / Zero Pseudo-Vectors**: `pymupdf` removed from `pyproject.toml` and Track A (`pypdfium2` + `Pillow` + `betteroffice-docx/xlsx`); `_BILINGUAL_CONCEPT_PAIRS` and `_hash_embed_one` physically deleted.

## 2. Four Real Local Engines Wired End-to-End
1. **`omega-ir v1.2` (`hashing.py`, `sqlite_kb.py`, `adapters/*`)**:
   - `hashing.py` delegates 100% to `omega_ir` (`compute_normative_digest`, `compute_deontic_level`, `compute_text_affix_hashes`, `build_anchor_uri`, `parse_anchor_uri`, `normalize_std_code`, `split_std_family_and_year`).
   - `sqlite_kb.py` persists all 9 structured tables (`table_assets`, `table_cells`, `metrics`, `page_manifests`, `artifacts`, `handoff_manifests`, `jtms_rev_adj`, `index_outbox`, `sync_watermark`) into `kb_store.db`.
   - `adapters/base.py` (`bind_tables_to_clause_slots`, `format_tables_for_card_and_probes`, `compile_standalone_table_cards`) attaches cross-page and pure-table continuation pages to their parent clause card (or standalone table card) and embeds structured Markdown/HTML tables + footnotes in `body_text` & `rich_content`.
2. **`RAG-OCR` Persistent Hot Worker Bridge (`bridges/ocr_worker_bridge.py`)**:
   - Spawns `rag_ocr.batch_worker --worker --profile <COMPLIANCE_RAG_HARDWARE_PROFILE>` (default `8gb_dgpu`) inside a Win32 Job Object (`KILL_ON_JOB_CLOSE`) + `CREATE_NO_WINDOW` stdio JSONL bridge.
   - Copies `alerts/*_raw.png`, `figures/*.png`, and `result.json` into `vault/{doc_id}/`, records `peak_gpu_memory_mb` in `ingest_jobs`, eliminates normal-figure false-positive alerts, upgrades `get_anomaly_reconstruct_preview(alert_id)` with real OCR `overlays` + `reconstructed_image_url`, and shuts down cleanly on batch finish / `CoreKbService.close()` with `0.0 MB` WDDM GPU VRAM residual.
3. **`RAG-Office` Native Ingest (`bridges/office_bridge.py`)**:
   - `SUPPORTED_EXTENSIONS` covers `.pdf`, `.docx`, `.xlsx`, `.xls`, `.xlsb`, `.ods`, `.md`, `.txt`, `.json`.
   - `.docx` -> `rag_office.word.parser.parse_docx_to_handoff` (`docx-scalpel` `<w:numPr>` numbering, `omml_latex` formulas, HTML/PNG previews in `artifacts`).
   - `.xlsx/.xls/.xlsb/.ods` -> `rag_office.excel.engine.parse_spreadsheet_to_handoff` (Rust formula recalculation catching `CACHE_STALE_DRIFT` into `quality_alerts`, merged header propagation, `metrics` into `metrics`, preview PNG into `artifacts`).
4. **`RAG-Retrieval` Rank-Core v2 + 1024-dim `Qwen3-Embedding-0.6B` (`lance_index.py`, `search.py`, `chemical_aliases.py`)**:
   - Auto-wires `Qwen3EmbeddingClient` via `COMPLIANCE_RAG_EMBED_URL`/`COMPLIANCE_RAG_LLAMA_SWAP_URL` or Win32 Job Object + Idle-TTL managed local `C:\RAG-Bench\models\llama-cpu\llama-server.exe -m C:\RAG-Bench\models\Qwen3-Embedding-0.6B-Q8_0.gguf --embedding --pooling last` (with `DEFAULT_QUERY_INSTRUCT`); supports `COMPLIANCE_RAG_RETRIEVAL_PROFILE=cpu_lexical` via offline Jieba (`C:\RAG-Bench\exp_b2_corpus_ws\vendor\lance_models`) dual-field Tantivy BM25 (`bm25_body` + `bm25_crumb` + `DEFAULT_EHS_TERMS`).
   - Integrates Rank-Core v2 RRF / temperature-calibrated `[0,1]` fusion, `TieredQwen3Reranker` (`COMPLIANCE_RAG_RERANK_URL`), and `AbstainGate` (`decide_abstain`), with zero SQL `LIKE '%...%'` full-table scans and zero N+1 bookmark/citation queries.
   - `chemical_aliases.py` provides deterministic bidirectional hazardous-chemical & semiconductor special-gas colloquial expansion (`片碱/烧碱 <-> 氢氧化钠`, `双氧水 <-> 过氧化氢`, `BOE`, `PGMEA`, `TMAH`, `IPA`, `NMP`, `硅烷 <-> SiH4`, `笑气 <-> N2O`, dynamic `SDS_16SEC` aliases, plus `白电油/天那水/洗板水` multi-substance ambiguity warnings in `SearchKbResponse.extra_meta["matched_chemical_aliases"]`).

## 3. Environment Variables
- `COMPLIANCE_RAG_REQUIRE_REAL_ENGINES=1`: Strict anti-cheat mode — raises immediately on any missing upstream package, binary, model, or subprocess failure.
- `COMPLIANCE_RAG_OCR_REPO` / `COMPLIANCE_RAG_OCR_PYTHON` / `COMPLIANCE_RAG_HARDWARE_PROFILE` (`8gb_dgpu` default).
- `COMPLIANCE_RAG_EMBED_URL` / `COMPLIANCE_RAG_LLAMA_SWAP_URL` / `COMPLIANCE_RAG_RERANK_URL` / `COMPLIANCE_RAG_LLAMA_SERVER_EXE` / `COMPLIANCE_RAG_QWEN3_EMBED_GGUF` / `COMPLIANCE_RAG_RETRIEVAL_PROFILE` (`gpu_dense` / `cpu_lexical`).
