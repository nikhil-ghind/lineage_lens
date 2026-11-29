"""Locate and load an incident's spec, gold and lineage graph.

Path rule (used by scripts/score.py and OracleDiagnoser):
  incident dir  = <incidents>/<incident_id>/  if it has incident.yaml,
                  else <incidents>/ itself     if it has incident.yaml (single-incident dir)
  workspace dir = <workspaces>/<incident_id>/ if it has observable/,
                  else <workspaces>/ itself    if it has observable/
The fallback lets the toy fixture (tests/fixtures/toy_incident/{incident,workspace}) be
used directly.
"""

from __future__ import annotations

from pathlib import Path

import yaml

from lineage_lens.lineage.graph import LineageGraph
from lineage_lens.schemas import Gold, IncidentSpec, Workspace


def resolve_incident_dir(incidents: Path, incident_id: str) -> Path:
    incidents = Path(incidents)
    for cand in (incidents / incident_id, incidents):
        if (cand / "incident.yaml").exists() and load_spec(cand).incident_id == incident_id:
            return cand
    raise FileNotFoundError(f"no incident.yaml for {incident_id} under {incidents}")


def resolve_workspace(workspaces: Path, incident_id: str) -> Workspace:
    workspaces = Path(workspaces)
    for cand in (workspaces / incident_id, workspaces):
        if (cand / "observable").is_dir():
            return Workspace(cand)
    raise FileNotFoundError(f"no observable/ for {incident_id} under {workspaces}")


def load_spec(incident_dir: Path) -> IncidentSpec:
    return IncidentSpec.model_validate(yaml.safe_load((incident_dir / "incident.yaml").read_text()))


def load_gold(incident_dir: Path) -> Gold:
    return Gold.model_validate(yaml.safe_load((incident_dir / "gold.yaml").read_text()))


def load_graph(workspace: Workspace) -> LineageGraph:
    return LineageGraph.from_manifest(workspace.manifest_path, workspace.lineage_extras_path)
