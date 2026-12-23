# SPDX-License-Identifier: MIT
"""Pytest fixtures for ComplianceRAG end-to-end integration tests."""

from __future__ import annotations

import pathlib
from collections.abc import Iterator

import pytest
from _support import ComplianceRagClient, make_fake_workbench_dist
from fastapi.testclient import TestClient

from packages.integration_server import IntegrationSettings, create_app


@pytest.fixture
def settings(tmp_path: pathlib.Path) -> IntegrationSettings:
    return IntegrationSettings(
        data_dir=tmp_path / "data",
        workbench_dist=make_fake_workbench_dist(tmp_path / "web" / "dist"),
        sandbox_ttl_seconds=3600,
        sandbox_sweep_seconds=3600,
    )


@pytest.fixture
def compliancerag(settings: IntegrationSettings) -> Iterator[ComplianceRagClient]:
    with TestClient(create_app(settings)) as client:
        yield ComplianceRagClient(client)