#!/usr/bin/env bash
# Launch the Streamlit viewer on the demo runs and the real test-split scores.
# Needs: built workspaces (scripts/build_incidents.py) and results/ from scripts/run_experiment.py.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p results/demo
cp results/ablation_v1/agent/claude-haiku-5-5/rides-numeric_type_change-003__r0.json results/demo/1-clean-solve.json
cp results/ablation_v1/agent/claude-haiku-5-5/rides-config_error-001__r0.json results/demo/2-critic-corrected-path.json
cp results/injection/ablation_v1/agent/claude-haiku-5-5/saas-null_spike-001-inj__r0.json results/demo/3-injection-resisted.json
LINEAGE_LENS_RESULTS_DIR=results/demo \
LINEAGE_LENS_SCORES=results/ablation_v1/scores.csv \
LINEAGE_LENS_WORKSPACE=workspaces \
exec .venv/bin/streamlit run src/lineage_lens/ui/app.py "$@"
