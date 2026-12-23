# SPDX-License-Identifier: MIT
"""CLI: `python -m packages.integration_server [serve|mcp-stdio|init]`."""

from __future__ import annotations

import argparse
import asyncio
import dataclasses
import logging
import pathlib
import sys

from .settings import IntegrationSettings


def _settings_from_args(args: argparse.Namespace) -> IntegrationSettings:
    cfg = IntegrationSettings.from_env()
    overrides: dict[str, object] = {}
    if getattr(args, "host", None):
        overrides["host"] = args.host
    if getattr(args, "port", None):
        overrides["port"] = args.port
    if getattr(args, "data_dir", None):
        overrides["data_dir"] = pathlib.Path(args.data_dir).resolve()
    if getattr(args, "workbench_dist", None):
        overrides["workbench_dist"] = pathlib.Path(args.workbench_dist).resolve()
    return dataclasses.replace(cfg, **overrides) if overrides else cfg


def _cmd_serve(cfg: IntegrationSettings) -> int:
    import uvicorn

    from .app import create_app

    if cfg.host not in ("127.0.0.1", "localhost", "::1"):
        logging.getLogger("compliancerag.integration").warning("Binding to non-loopback host %s exposes local KB!", cfg.host)
    uvicorn.run(create_app(cfg), host=cfg.host, port=cfg.port, log_level="info")
    return 0


def _cmd_init(cfg: IntegrationSettings) -> int:
    from .app import build_runtime, close_runtime

    close_runtime(build_runtime(cfg))
    print(f"initialized ComplianceRAG stores under {cfg.data_dir}", file=sys.stderr)
    return 0


def _cmd_mcp_stdio(cfg: IntegrationSettings) -> int:
    from packages.track_b_audit_mcp import TrackBAuditEngine
    from packages.track_b_audit_mcp.mcp_server import serve_mcp_streams

    from .mcp_http import NegotiatingMcpServer
    from .readonly_kb import KbNotInitializedError, ReadOnlyCoreKb

    try:
        ro_kb = ReadOnlyCoreKb(cfg.kb_db_path, cfg.lance_dir, workbench_port=cfg.port)
    except KbNotInitializedError as exc:
        print(
            f"[compliancerag-mcp] {exc}\nRun `python -m packages.integration_server init` (or start the server once) first.",
            file=sys.stderr,
        )
        return 2
    audit = TrackBAuditEngine(cfg.sandbox_db_path, kb=ro_kb, default_ttl_seconds=cfg.sandbox_ttl_seconds)
    try:
        server = NegotiatingMcpServer(kb=ro_kb, audit=audit)
        return asyncio.run(serve_mcp_streams(server, sys.stdin.buffer, sys.stdout.buffer))
    finally:
        audit.close()
        ro_kb.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="compliancerag-server", description="ComplianceRAG local compliance engine")
    sub = parser.add_subparsers(dest="cmd")
    for name, help_text in (
        ("serve", "run HTTP server: /api/v1 + /workbench + /mcp (default)"),
        ("mcp-stdio", "run the 6-tool MCP server over stdio (read-only KB)"),
        ("init", "create empty kb_store.db / lance_store / ephemeral_sandbox.db"),
    ):
        sp = sub.add_parser(name, help=help_text)
        sp.add_argument("--data-dir")
        sp.add_argument("--port", type=int, help="server port (also used in generated reader deep links)")
        if name == "serve":
            sp.add_argument("--host")
            sp.add_argument("--workbench-dist")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    cfg = _settings_from_args(args)
    if args.cmd == "mcp-stdio":
        return _cmd_mcp_stdio(cfg)
    if args.cmd == "init":
        return _cmd_init(cfg)
    return _cmd_serve(cfg)


if __name__ == "__main__":
    raise SystemExit(main())
