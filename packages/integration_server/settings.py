# SPDX-License-Identifier: MIT
"""Environment-driven settings for the integration server (all paths resolve to local disk only)."""

from __future__ import annotations

import os
import pathlib
from dataclasses import dataclass, field

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
DEFAULT_DATA_DIR = REPO_ROOT / ".runtime" / "data"
DEFAULT_WORKBENCH_DIST = REPO_ROOT / "packages" / "track_c_web_workbench" / "dist"

KB_DB_FILENAME = "kb_store.db"
SANDBOX_DB_FILENAME = "ephemeral_sandbox.db"
LANCE_DIRNAME = "lance_store"


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    return int(raw) if raw else default


@dataclass(frozen=True)
class IntegrationSettings:
    host: str = "127.0.0.1"
    port: int = 18765
    data_dir: pathlib.Path = DEFAULT_DATA_DIR
    workbench_dist: pathlib.Path = DEFAULT_WORKBENCH_DIST
    sandbox_ttl_seconds: int = 86400
    sandbox_sweep_seconds: int = 300
    extra_allowed_origins: tuple[str, ...] = field(default_factory=tuple)

    @classmethod
    def from_env(cls) -> IntegrationSettings:
        extra = tuple(o.strip().rstrip("/") for o in os.environ.get("COMPLIANCE_RAG_ALLOWED_ORIGINS", "").split(",") if o.strip())
        return cls(
            host=os.environ.get("COMPLIANCE_RAG_HOST", "127.0.0.1").strip() or "127.0.0.1",
            port=_env_int("COMPLIANCE_RAG_PORT", 18765),
            data_dir=pathlib.Path(os.environ.get("COMPLIANCE_RAG_DATA_DIR", "") or DEFAULT_DATA_DIR).resolve(),
            workbench_dist=pathlib.Path(os.environ.get("COMPLIANCE_RAG_WORKBENCH_DIST", "") or DEFAULT_WORKBENCH_DIST).resolve(),
            sandbox_ttl_seconds=_env_int("COMPLIANCE_RAG_SANDBOX_TTL_SECONDS", 86400),
            sandbox_sweep_seconds=_env_int("COMPLIANCE_RAG_SANDBOX_SWEEP_SECONDS", 300),
            extra_allowed_origins=extra,
        )

    @property
    def kb_db_path(self) -> pathlib.Path:
        return self.data_dir / KB_DB_FILENAME

    @property
    def sandbox_db_path(self) -> pathlib.Path:
        return self.data_dir / SANDBOX_DB_FILENAME

    @property
    def lance_dir(self) -> pathlib.Path:
        return self.data_dir / LANCE_DIRNAME

    @property
    def allowed_origins(self) -> frozenset[str]:
        """Browser origins allowed to call state-changing endpoints (workbench itself + Vite dev server)."""
        base = {
            f"http://127.0.0.1:{self.port}",
            f"http://localhost:{self.port}",
            "http://127.0.0.1:5173",
            "http://localhost:5173",
        }
        return frozenset(base | set(self.extra_allowed_origins))
