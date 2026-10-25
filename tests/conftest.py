"""Shared fixtures."""

from __future__ import annotations

from pathlib import Path

import pytest

from investigator.catalog import Catalog, Workspace, build_catalog

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(scope="session")
def fixture_workspace() -> Workspace:
    ws = Workspace.load(FIXTURES / "workspace.yaml")
    # The fixture manifest names a relative root; anchor it to the repo.
    ws.root = (FIXTURES.parent.parent / ws.root).resolve()
    return ws


@pytest.fixture(scope="session")
def fixture_catalog(fixture_workspace: Workspace) -> Catalog:
    return build_catalog(fixture_workspace)
