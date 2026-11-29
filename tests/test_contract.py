"""The Wave 0 fixtures must always parse as the contract types."""

import csv
import json

import yaml

from lineage_lens.schemas import (
    Alert,
    Chunk,
    Gold,
    IncidentSpec,
    RunRecord,
    RunScores,
    RunTrace,
    make_evidence_id,
)

from .conftest import FIXTURES, TOY_INCIDENT


def test_toy_incident_parses(toy_workspace, toy_graph):
    spec = IncidentSpec.model_validate(yaml.safe_load((TOY_INCIDENT / "incident/incident.yaml").read_text()))
    gold = Gold.model_validate(yaml.safe_load((TOY_INCIDENT / "incident/gold.yaml").read_text()))
    alert = Alert.model_validate_json(toy_workspace.alert_path.read_text())
    runs = [RunRecord.model_validate_json(toy_workspace.run_path(d).read_text()) for d in (1, 2)]
    assert spec.fault_type == gold.fault_type
    assert runs[0].status == "success" and runs[1].status == "failed"
    assert toy_graph.is_path(gold.causal_path) and gold.causal_path[-1] == alert.failing_node


def test_samples_parse():
    run = RunTrace.model_validate_json((FIXTURES / "sample_run.json").read_text())
    ledger_ids = {r.evidence_id for r in run.ledger}
    assert all(e.evidence_id in ledger_ids for e in run.diagnosis.evidence)
    assert all(make_evidence_id(r.tool, r.args, r.data) == r.evidence_id for r in run.ledger)
    for line in (FIXTURES / "sample_chunks.jsonl").read_text().splitlines():
        Chunk.model_validate(json.loads(line))
    with open(FIXTURES / "sample_scores.csv") as f:
        rows = list(csv.DictReader(f))
    for row in rows:
        row = {k: (None if v == "" else v) for k, v in row.items()}
        RunScores.model_validate(row)


def test_toy_generator_spec_parses():
    from lineage_lens.schemas import PipelineSpec
    spec = PipelineSpec.model_validate(yaml.safe_load((FIXTURES / "toy_pipeline/generator.yaml").read_text()))
    assert [t.name for t in spec.raw_tables] == ["customers", "orders", "payments"]
