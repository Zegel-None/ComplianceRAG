# SPDX-License-Identifier: MIT
"""RAG-8 Stage 4 & Stage 5 Black-Box Evaluation Harness (`bench/`).

Strictly interacts ONLY through public HTTP `/api/v1/*`, `/workbench/*`, `/healthz`,
Streamable HTTP `POST /mcp`, and `mcp-stdio` under `RAG8_REQUIRE_REAL_ENGINES=1`.
"""
