# SPDX-License-Identifier: MIT
"""LanceDB probe vector store (1:1 RAG_CHUNKS_SCHEMA) & unified multilingual embedder."""

from __future__ import annotations

import hashlib
import os
import pathlib
import re
import threading
from typing import Any, Protocol

import httpx
import jieba
import lancedb
import numpy as np
import pyarrow as pa

from contracts.py.models import SearchProbeChunk

LANCE_TABLE_NAME = "rag_chunks"
DEFAULT_EMBED_DIM = 256

# Data-driven bilingual general technical morpheme table (zero industry if/else branches)
_BILINGUAL_CONCEPT_PAIRS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("CONCEPT_EXHAUST_VENT", ("排风", "排气", "通风", "风速", "风量", "exhaust", "ventilation", "airflow", "duct")),
    ("CONCEPT_WET_CLEAN", ("湿法", "清洗", "槽体", "清洗机", "wet", "cleaning", "bench", "bath", "rinse")),
    ("CONCEPT_EQUIPMENT", ("设备", "装置", "机台", "设施", "equipment", "apparatus", "system", "tool")),
    ("CONCEPT_INTERLOCK", ("联锁", "互锁", "切断", "报警", "interlock", "shutdown", "alarm", "trip")),
    ("CONCEPT_SAFETY_REQ", ("安全", "防护", "要求", "规范", "safety", "protection", "requirement", "hazard")),
    ("CONCEPT_FIRE_EXPL", ("防火", "消防", "间距", "防爆", "动火", "明火", "fire", "explosion", "hotwork", "flame", "clearance")),
    ("CONCEPT_CHEM_EXPOSURE", ("接触", "浓度", "限值", "容许", "泄漏", "检测", "exposure", "concentration", "limit", "oel", "leak", "detector")),
    ("CONCEPT_ELEC_GROUND", ("接地", "电气", "静电", "断电", "grounding", "electrical", "esd", "power")),
    ("CONCEPT_PRESSURE_FLOW", ("压力", "压差", "负压", "流量", "pressure", "vacuum", "differential", "flow")),
    ("CONCEPT_PPE_CONTROL", ("个体防护", "护目镜", "呼吸器", "手套", "劳保", "ppe", "respirator", "goggles", "gloves")),
)
_TOKEN_RE = re.compile(r"[a-z0-9]+(?:[-./][a-z0-9]+)*|[\u4e00-\u9fff]+", re.IGNORECASE)
_JIEBA_INIT_LOCK = threading.Lock()
_JIEBA_READY = False


def ensure_jieba_ready() -> None:
    global _JIEBA_READY
    if _JIEBA_READY:
        return
    with _JIEBA_INIT_LOCK:
        if not _JIEBA_READY:
            jieba.initialize()
            _JIEBA_READY = True


def build_rag_chunks_schema(embed_dim: int = DEFAULT_EMBED_DIM) -> pa.Schema:
    """Exact 23-column LanceDB schema matching RAG-Retrieval RAG_CHUNKS_SCHEMA."""
    return pa.schema([
        pa.field("chunk_id", pa.utf8(), nullable=False),
        pa.field("clause_id", pa.utf8(), nullable=False),
        pa.field("parent_chunk_id", pa.utf8(), nullable=True),
        pa.field("chunk_kind", pa.utf8(), nullable=False),
        pa.field("doc_id", pa.utf8(), nullable=False),
        pa.field("corpus_layer", pa.utf8(), nullable=False),
        pa.field("norm_std_code", pa.utf8(), nullable=False),
        pa.field("std_family", pa.utf8(), nullable=False),
        pa.field("version_tag", pa.utf8(), nullable=False),
        pa.field("clause_path", pa.utf8(), nullable=False),
        pa.field("anchor_uri", pa.utf8(), nullable=False),
        pa.field("effective_from", pa.int64(), nullable=False),
        pa.field("effective_to", pa.int64(), nullable=False),
        pa.field("status", pa.utf8(), nullable=False),
        pa.field("is_mandatory_bold", pa.bool_(), nullable=False),
        pa.field("deontic_level", pa.int32(), nullable=False),
        pa.field("verification_state", pa.utf8(), nullable=False),
        pa.field("text_clean", pa.utf8(), nullable=False),
        pa.field("bm25_body", pa.utf8(), nullable=False),
        pa.field("bm25_crumb", pa.utf8(), nullable=False),
        pa.field("embedding_status", pa.utf8(), nullable=False),
        pa.field("embedding_model", pa.utf8(), nullable=True),
        pa.field("dense_vec", pa.list_(pa.float32(), embed_dim), nullable=True),
    ])


class EmbeddingRulerProtocol(Protocol):
    model_name: str
    embed_dim: int
    call_count: int

    def embed_texts(self, texts: list[str]) -> list[list[float]]: ...


class UnifiedMultilingualEmbedder:
    """Single shared embedding ruler (Qwen3-Embedding HTTP or deterministic offline multilingual hashing)."""

    def __init__(self, embed_dim: int = DEFAULT_EMBED_DIM, endpoint_url: str | None = None) -> None:
        self.embed_dim = embed_dim
        self.endpoint_url = endpoint_url or os.environ.get("RAG8_EMBED_URL")
        self.model_name = "Qwen3-Embedding" if self.endpoint_url else f"Qwen3-UnifiedHash-{embed_dim}"
        self.call_count = 0
        if not self.endpoint_url:
            ensure_jieba_ready()

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        self.call_count += len(texts)
        if self.endpoint_url:
            resp = httpx.post(
                self.endpoint_url,
                json={"model": "Qwen3-Embedding", "input": texts},
                timeout=30.0,
            )
            resp.raise_for_status()
            data = resp.json()["data"]
            return [[float(x) for x in item["embedding"][: self.embed_dim]] for item in data]
        return [self._hash_embed_one(t) for t in texts]

    def _hash_embed_one(self, text: str) -> list[float]:
        vec = np.zeros(self.embed_dim, dtype=np.float32)
        low = text.lower()
        features: list[tuple[str, float]] = []
        for seg in _TOKEN_RE.findall(low):
            if any("\u4e00" <= c <= "\u9fff" for c in seg):
                ensure_jieba_ready()
                for w in jieba.cut_for_search(seg):
                    if w.strip():
                        features.append((w, 1.0))
                for i in range(len(seg) - 1):
                    features.append((seg[i : i + 2], 0.7))
            else:
                features.append((seg, 1.1))
        for concept_id, triggers in _BILINGUAL_CONCEPT_PAIRS:
            if any(tr in low for tr in triggers):
                features.append((concept_id, 2.2))
        for feat, weight in features:
            digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
            idx = int.from_bytes(digest[:4], "little") % self.embed_dim
            sign = 1.0 if (digest[4] & 1) == 0 else -1.0
            vec[idx] += np.float32(sign * weight)
        norm = float(np.linalg.norm(vec))
        if norm > 1e-8:
            vec /= np.float32(norm)
        else:
            vec[0] = np.float32(1.0)
        return vec.tolist()


class LanceProbeIndex:
    """LanceDB dense probe index supporting incremental clause hotfix & zero-embed status flips."""

    def __init__(
        self,
        lance_dir: pathlib.Path | str,
        embedder: EmbeddingRulerProtocol | None = None,
    ) -> None:
        self.lance_dir = pathlib.Path(lance_dir)
        self.lance_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.embedder = embedder or UnifiedMultilingualEmbedder()
        self.schema = build_rag_chunks_schema(self.embedder.embed_dim)
        self.db = lancedb.connect(str(self.lance_dir))
        self.table = self._ensure_table()

    def _ensure_table(self) -> Any:
        existing = set(self.db.list_tables().tables if hasattr(self.db.list_tables(), "tables") else self.db.list_tables())
        if LANCE_TABLE_NAME in existing:
            return self.db.open_table(LANCE_TABLE_NAME)
        return self.db.create_table(LANCE_TABLE_NAME, schema=self.schema)

    @staticmethod
    def _esc(val: str) -> str:
        return val.replace("'", "''")

    def upsert_probes(self, probes: list[SearchProbeChunk], *, precomputed_only: bool = False) -> int:
        if not probes:
            return 0
        need_idx = [i for i, p in enumerate(probes) if p.dense_vec is None and not precomputed_only]
        if need_idx:
            vecs = self.embedder.embed_texts([probes[i].text_clean for i in need_idx])
            for idx_pos, vec in zip(need_idx, vecs, strict=True):
                probes[idx_pos].dense_vec = vec
                probes[idx_pos].embedding_status = "READY"
                probes[idx_pos].embedding_model = self.embedder.model_name

        chunk_ids = ", ".join(f"'{self._esc(p.chunk_id)}'" for p in probes)
        rows = [
            {
                "chunk_id": p.chunk_id,
                "clause_id": p.clause_id,
                "parent_chunk_id": p.parent_chunk_id,
                "chunk_kind": p.chunk_kind,
                "doc_id": p.doc_id,
                "corpus_layer": p.corpus_layer,
                "norm_std_code": p.norm_std_code,
                "std_family": p.std_family,
                "version_tag": p.version_tag,
                "clause_path": p.clause_path,
                "anchor_uri": p.anchor_uri,
                "effective_from": int(p.effective_from),
                "effective_to": int(p.effective_to),
                "status": p.status,
                "is_mandatory_bold": bool(p.is_mandatory_bold),
                "deontic_level": int(p.deontic_level),
                "verification_state": p.verification_state,
                "text_clean": p.text_clean,
                "bm25_body": p.bm25_body or p.text_clean,
                "bm25_crumb": p.bm25_crumb,
                "embedding_status": p.embedding_status,
                "embedding_model": p.embedding_model,
                "dense_vec": p.dense_vec,
            }
            for p in probes
        ]
        with self._lock:
            self.table.delete(f"chunk_id IN ({chunk_ids})")
            self.table.add(pa.Table.from_pylist(rows, schema=self.schema))
        return len(rows)

    def replace_clause_probes(self, clause_id: str, new_probes: list[SearchProbeChunk]) -> int:
        with self._lock:
            self.table.delete(f"clause_id = '{self._esc(clause_id)}'")
            return self.upsert_probes(new_probes)

    def update_clause_status_scalar_only(self, clause_id: str, new_status: str) -> None:
        """Update status scalar in LanceDB with ZERO embedding recomputation."""
        with self._lock:
            self.table.update(where=f"clause_id = '{self._esc(clause_id)}'", values={"status": new_status})

    def delete_doc_probes(self, doc_id: str) -> None:
        with self._lock:
            self.table.delete(f"doc_id = '{self._esc(doc_id)}'")

    def vector_search(
        self,
        query: str,
        *,
        limit: int = 30,
        include_superseded: bool = False,
    ) -> list[dict[str, Any]]:
        if self.table.count_rows() == 0:
            return []
        qvec = self.embedder.embed_texts([query])[0]
        q = self.table.search(qvec, vector_column_name="dense_vec").metric("cosine")
        if not include_superseded:
            q = q.where("status = 'ACTIVE'", prefilter=True)
        results: list[dict[str, Any]] = q.limit(limit).to_list()
        for r in results:
            dist = float(r.get("_distance", 1.0))
            r["dense_score"] = max(0.0, 1.0 - dist)
        return results
