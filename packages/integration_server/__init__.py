# SPDX-License-Identifier: MIT
"""ComplianceRAG integration server: one local process hosting Track A KB, Track B read-only MCP and Track C workbench."""

from .app import create_app
from .settings import IntegrationSettings

__all__ = ["IntegrationSettings", "create_app"]
