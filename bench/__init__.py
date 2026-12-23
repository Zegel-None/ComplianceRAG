# SPDX-License-Identifier: MIT
"""ComplianceRAG Stage 4 & Stage 5 Black-Box Evaluation Harness (`bench/`).

Strictly interacts ONLY through public HTTP `/api/v1/*`, `/workbench/*`, `/healthz`,
Streamable HTTP `POST /mcp`, and `mcp-stdio` under `COMPLIANCE_RAG_REQUIRE_REAL_ENGINES=1`.
"""
