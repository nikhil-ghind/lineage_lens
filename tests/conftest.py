from pathlib import Path

import pytest

from lineage_lens.lineage.graph import LineageGraph
from lineage_lens.schemas import Workspace

FIXTURES = Path(__file__).parent / "fixtures"
TOY_INCIDENT = FIXTURES / "toy_incident"


@pytest.fixture
def toy_workspace() -> Workspace:
    return Workspace(TOY_INCIDENT / "workspace")


@pytest.fixture
def toy_graph(toy_workspace: Workspace) -> LineageGraph:
    return LineageGraph.from_manifest(toy_workspace.manifest_path, toy_workspace.lineage_extras_path)
