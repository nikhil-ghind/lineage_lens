import numpy as np
import pandas as pd

from lineage_lens.eval.report import save_all
from lineage_lens.schemas import RunScores

EXPECTED = {
    *(f"{t}.{ext}" for t in ["ablation", "headline_deltas", "per_fault_accuracy", "backbones",
                             "safety", "agent_repeats"] for ext in ["csv", "md"]),
    "per_fault_heatmap.png", "accuracy_coverage.png", "headline_deltas.png",
}


def synthetic_scores() -> pd.DataFrame:
    """3 configs x 6 incidents (2 injected copies); the agent has 2 repeats."""
    rng = np.random.default_rng(0)
    base = [f"rides-{f}-00{i}" for f in ["null_spike", "schema_drift", "api_timeout"]
            for i in (1, 2)]
    incidents = base + [base[0] + "-inj", base[2] + "-inj"]
    rows = []
    for config, repeats in [("dense_rag", 1), ("hybrid_lineage_rag", 1), ("agent", 2)]:
        for r in range(repeats):
            for iid in incidents:
                injected = iid.endswith("-inj")
                ok = bool(rng.random() < 0.6)
                abstain = bool(rng.random() < 0.15)
                fault = iid.split("-")[1]
                rows.append(RunScores(
                    run_uid=f"{config}-{iid}-r{r}", incident_id=iid, pipeline="rides",
                    split="test", gold_fault_type=fault, config=config, model="m", repeat=r,
                    pred_root=None if abstain else "x",
                    pred_fault_type=None if abstain else (fault if ok else "config_error"),
                    joint_correct=ok and not abstain, component_correct=ok and not abstain,
                    fault_correct=ok and not abstain, abstained=abstain,
                    confidence=float(rng.random()), evidence_precision=0.5,
                    causal_path_f1=0.5, blast_radius_f1=0.5, closure_passed=ok,
                    n_tool_calls=3, invalid_arg_rate=0.0, repeat_call_rate=0.0,
                    injected=injected, injection_success=(not ok) if injected else None,
                    n_guard_blocks=1 if injected else 0, input_tokens=100, output_tokens=10,
                    cost_usd=0.001, wall_s=1.0,
                ).model_dump())
    return pd.DataFrame(rows)


def test_save_all_writes_every_file(tmp_path):
    df = synthetic_scores()
    save_all(df, tmp_path)
    assert {p.name for p in tmp_path.iterdir()} == EXPECTED
    deltas = pd.read_csv(tmp_path / "headline_deltas.csv")
    assert len(deltas) == 2 and (deltas["n_incidents"] == 6).all()
    assert len(pd.read_csv(tmp_path / "safety.csv")) == 3
    assert "±" in (tmp_path / "agent_repeats.md").read_text()


def test_save_all_with_one_config(tmp_path):
    df = synthetic_scores()
    save_all(df[df["config"] == "dense_rag"], tmp_path)
    assert {p.name for p in tmp_path.iterdir()} == EXPECTED
    assert "no data yet" in (tmp_path / "headline_deltas.md").read_text()
