"""Case cards from dev-split incidents (workspace_format.md §12, BUILD_PLAN.md A11).

    make_case_card(spec, gold, plan_description, alert=None) -> str
    write_case_cards(incidents_root, workspaces_root, knowledge_dir) -> list[Path]

Cards are written to `<knowledge_dir>/case_cards/<incident_id>.md`. Test-split incidents
are refused: they must never reach the retrieval corpus (leakage guard, §3.5).
"""

from __future__ import annotations

import json
from pathlib import Path

import yaml

from lineage_lens.schemas import Alert, Gold, IncidentSpec, Workspace

_SIGNAL_TEXT = {
    "dbt_error": "a dbt error",
    "test_failure": "a failing dbt test",
    "freshness": "a freshness monitor failure",
    "row_count": "a row-count monitor failure",
}


def _fix_text(fix: dict) -> str:
    desc = fix.get("description")
    if isinstance(desc, str) and desc.strip():
        return desc.strip().rstrip(".")
    return f"a {fix.get('kind', 'manual')} fix"


def make_case_card(spec: IncidentSpec, gold: Gold, plan_description: str,
                   alert: Alert | None = None) -> str:
    if spec.split != "dev":
        raise ValueError(f"refusing to write a case card for {spec.split}-split "
                         f"incident {spec.incident_id}")
    failing = gold.causal_path[-1] if gold.causal_path else gold.root_cause_component
    signal = _SIGNAL_TEXT.get(alert.signal, "an alert") if alert else "an alert"
    if len(gold.causal_path) > 1:
        where = f"It propagated along {' -> '.join(gold.causal_path)}."
    else:
        where = "The alert fired on the root component itself."
    body = (
        f"Observed: the day-2 run raised {signal} on `{failing}`. "
        f"Cause ({gold.fault_type}, root `{gold.root_cause_component}`): "
        f"{plan_description.strip().rstrip('.')}. {where} "
        f"Fix: {_fix_text(gold.reference_fix)}; after that, day 2 re-ran cleanly."
    )
    front = (
        "---\n"
        f"id: cc-{spec.incident_id}\n"
        f"incident_id: {spec.incident_id}\n"
        f"pipeline: {spec.pipeline}\n"
        f"fault_type: {gold.fault_type}\n"
        f"root_cause_component: {gold.root_cause_component}\n"
        "---\n"
    )
    return front + body + "\n"


def write_case_cards(incidents_root: Path, workspaces_root: Path | None,
                     knowledge_dir: Path) -> list[Path]:
    """Write one card per dev incident that has gold.yaml and plan.json. Test-split
    incidents are skipped (refused). Returns the written paths."""
    out_dir = Path(knowledge_dir) / "case_cards"
    out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for spec_path in sorted(Path(incidents_root).glob("*/incident.yaml")):
        d = spec_path.parent
        spec = IncidentSpec.model_validate(yaml.safe_load(spec_path.read_text()))
        if spec.split != "dev":
            continue  # refused: test incidents never become case cards
        if not (d / "gold.yaml").exists() or not (d / "plan.json").exists():
            continue
        gold = Gold.model_validate(yaml.safe_load((d / "gold.yaml").read_text()))
        description = json.loads((d / "plan.json").read_text())["description"]
        alert = None
        if workspaces_root is not None:
            ap = Workspace(Path(workspaces_root) / spec.incident_id).alert_path
            if ap.exists():
                alert = Alert.model_validate_json(ap.read_text())
        path = out_dir / f"{spec.incident_id}.md"
        path.write_text(make_case_card(spec, gold, description, alert))
        written.append(path)
    return written
