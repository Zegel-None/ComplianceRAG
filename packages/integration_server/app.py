# SPDX-License-Identifier: MIT
"""FastAPI assembly: /api/v1 (Track A via gateway), /mcp (Track B 6-tool MCP), /workbench (Track C dist)."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import mimetypes
import pathlib
from collections.abc import AsyncGenerator
from dataclasses import dataclass
from typing import Any, cast
from urllib.parse import urlencode

from fastapi import FastAPI, Request
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    RedirectResponse,
    Response,
)

from contracts.api.routes_stub import WorkbenchApiProtocol, build_workbench_router
from packages.track_a_core_kb import CoreKbService
from packages.track_b_audit_mcp import TrackBAuditEngine

from .gateway import WorkbenchGateway
from .mcp_http import NegotiatingMcpServer, build_mcp_router
from .readonly_kb import ReadOnlyCoreKb
from .settings import IntegrationSettings

log = logging.getLogger("compliancerag.integration")

_MEDIA_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json",
    ".svg": "image/svg+xml",
    ".bcmap": "application/octet-stream",
    ".pfb": "application/octet-stream",
    ".ttf": "font/ttf",
}
_SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


@dataclass
class Runtime:
    kb: CoreKbService
    ro_kb: ReadOnlyCoreKb
    audit: TrackBAuditEngine
    mcp: NegotiatingMcpServer
    gateway: WorkbenchGateway


class _LazyGateway:
    """Router is built at import time; the real gateway only exists after lifespan startup."""

    def __init__(self, app: FastAPI) -> None:
        self._app = app

    def __getattr__(self, name: str) -> Any:
        return getattr(self._app.state.compliancerag.gateway, name)


def build_runtime(settings: IntegrationSettings) -> Runtime:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    kb = CoreKbService(settings.data_dir, workbench_port=settings.port)  # creates kb_store.db + lance_store
    ro_kb = ReadOnlyCoreKb(settings.kb_db_path, settings.lance_dir, workbench_port=settings.port)
    audit = TrackBAuditEngine(settings.sandbox_db_path, kb=ro_kb, default_ttl_seconds=settings.sandbox_ttl_seconds)
    mcp = NegotiatingMcpServer(kb=ro_kb, audit=audit)
    return Runtime(kb=kb, ro_kb=ro_kb, audit=audit, mcp=mcp, gateway=WorkbenchGateway(kb, audit))


def close_runtime(rt: Runtime) -> None:
    rt.audit.close()
    rt.ro_kb.close()
    rt.kb.close()


async def _sandbox_sweeper(audit: TrackBAuditEngine, every_s: int) -> None:
    while True:
        await asyncio.sleep(every_s)
        try:
            removed = await audit.purge_expired_or_all(force_all=False)
            if removed:
                log.info("ephemeral sandbox TTL sweep removed %s staged docs", removed)
        except Exception:
            log.exception("ephemeral sandbox TTL sweep failed")


def _workbench_file(dist: pathlib.Path, rel: str) -> pathlib.Path | None:
    root = dist.resolve()
    candidate = (root / rel).resolve()
    if not candidate.is_relative_to(root) or not candidate.is_file():
        return None
    return candidate


def create_app(settings: IntegrationSettings | None = None) -> FastAPI:
    cfg = settings or IntegrationSettings.from_env()

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
        rt = build_runtime(cfg)
        app.state.compliancerag = rt
        sweeper = asyncio.create_task(_sandbox_sweeper(rt.audit, max(5, cfg.sandbox_sweep_seconds)))
        log.info("ComplianceRAG integration server ready: data_dir=%s", cfg.data_dir)
        try:
            yield
        finally:
            sweeper.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await sweeper
            close_runtime(rt)

    app = FastAPI(
        title="ComplianceRAG Integration Server",
        version="0.1.1",
        lifespan=lifespan,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
        redoc_url=None,
    )
    app.state.settings = cfg

    @app.middleware("http")
    async def origin_guard(request: Request, call_next: Any) -> Response:
        # Defense against cross-site requests / DNS rebinding from browser pages to this local service.
        if request.method not in _SAFE_METHODS or request.url.path.startswith("/mcp"):
            origin = request.headers.get("origin")
            if origin and origin.rstrip("/") not in cfg.allowed_origins:
                return JSONResponse({"detail": f"Origin not allowed: {origin}"}, status_code=403)
        return await call_next(request)

    app.include_router(build_workbench_router(cast(WorkbenchApiProtocol, _LazyGateway(app))))
    app.include_router(build_mcp_router(lambda: app.state.compliancerag.mcp))

    @app.get("/healthz", include_in_schema=False)
    async def healthz() -> dict[str, Any]:
        return {
            "status": "ok",
            "kb_db": str(cfg.kb_db_path),
            "sandbox_db": str(cfg.sandbox_db_path),
            "workbench_built": (cfg.workbench_dist / "index.html").is_file(),
            "mcp_endpoint": "/mcp",
        }

    @app.get("/", include_in_schema=False)
    async def root() -> RedirectResponse:
        return RedirectResponse("/workbench/")

    @app.get("/reader", include_in_schema=False)
    async def legacy_reader(request: Request) -> RedirectResponse:
        """Compat for early Track A links `/reader?uri=<anchor>` -> contract `/workbench/reader?anchor_uri=`."""
        params = dict(request.query_params)
        if "uri" in params and "anchor_uri" not in params:
            params["anchor_uri"] = params.pop("uri")
        return RedirectResponse(f"/workbench/reader?{urlencode(params)}" if params else "/workbench/reader")

    @app.get("/workbench", include_in_schema=False)
    async def workbench_root() -> RedirectResponse:
        return RedirectResponse("/workbench/")

    @app.get("/workbench/{rel_path:path}", include_in_schema=False)
    async def workbench(rel_path: str) -> Response:
        dist = cfg.workbench_dist
        index = dist / "index.html"
        if not index.is_file():
            return HTMLResponse(
                "<h1>ComplianceRAG workbench not built</h1><p>Run <code>npm ci &amp;&amp; npm run build</code> in "
                "<code>packages/track_c_web_workbench</code>, or set <code>COMPLIANCE_RAG_WORKBENCH_DIST</code>.</p>",
                status_code=503,
            )
        hit = _workbench_file(dist, rel_path) if rel_path else None
        if hit is not None:
            mt = _MEDIA_TYPES.get(hit.suffix.lower()) or mimetypes.guess_type(hit.name)[0] or "application/octet-stream"
            cache = "public, max-age=31536000, immutable" if "/assets/" in hit.as_posix() else "no-cache"
            return FileResponse(hit, media_type=mt, headers={"Cache-Control": cache})
        if rel_path.startswith(("assets/", "pdfjs/")):
            return Response(status_code=404)
        # SPA fallback: /workbench/reader, /workbench/enterprise, /workbench/backup ...
        return FileResponse(index, media_type=_MEDIA_TYPES[".html"], headers={"Cache-Control": "no-cache"})

    return app
