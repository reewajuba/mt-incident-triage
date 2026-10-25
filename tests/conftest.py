"""Shared fixtures."""

from __future__ import annotations

from pathlib import Path

import pytest

from triage.catalog import Catalog, Workspace, build_catalog

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(scope="session")
def fixture_workspace() -> Workspace:
    return Workspace.load(FIXTURES / "workspace.yaml")


@pytest.fixture(scope="session")
def fixture_catalog(fixture_workspace: Workspace) -> Catalog:
    return build_catalog(fixture_workspace)
