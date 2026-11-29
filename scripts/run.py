"""Run one diagnoser config over a set of incidents and save one RunTrace per run.

    python scripts/run.py --config alert_only --model claude-haiku-5-5 \
        --incidents tests/fixtures/toy_incident/incident \
        --workspaces tests/fixtures/toy_incident/workspace \
        --out results --repeats 1 --scripted responses.json

Output: <out>/<experiment>/<config>/<model>/<incident_id>__r<repeat>.json

Wave 1 wires only `alert_only` and the LLM clients. The `make_*` factories below are
where Wave 2 plugs in the real tools, retrievers and critic.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import yaml

from lineage_lens.agents.common import Budgets
from lineage_lens.agents.loop import AgentDiagnoser
from lineage_lens.agents.rag import AlertOnlyDiagnoser, RAGDiagnoser
from lineage_lens.llm.scripted import ScriptedLLM
from lineage_lens.schemas import (
    Alert,
    Diagnoser,
    LLMClient,
    Retriever,
    Tool,
    ToolContext,
    Workspace,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_EXPERIMENT = REPO_ROOT / "configs" / "ablation_v1.yaml"
FEWSHOT_DIR = REPO_ROOT / "src" / "lineage_lens" / "agents" / "prompts" / "fewshot"


# ---------------------------------------------------------------------------
# Factories (Wave 2 fills the NotImplementedError ones)
# ---------------------------------------------------------------------------


def make_tools() -> dict[str, Tool]:
    """All 6 tools from `lineage_lens.tools`, keyed by tool name."""
    raise NotImplementedError("Wave 2: return {tool.name: tool} for the 6 tools in tools/")


def make_tool_context(workspace: Workspace) -> ToolContext:
    """Open the read-only DuckDB connection, graph, retriever and allow-list for a workspace."""
    raise NotImplementedError("Wave 2: build ToolContext from tools/ (read_only DuckDB etc.)")


def make_retriever_factory(mode: str, retrieval_cfg: dict[str, Any]):
    """Return `(workspace, graph) -> Retriever` for dense_rag / hybrid_rag / hybrid_lineage_rag."""

    def factory(workspace: Workspace, graph: Any) -> Retriever:
        raise NotImplementedError(f"Wave 2: build the {mode} retriever from retrieval/")

    return factory


def make_critic():
    """Return `check_closure(draft, ledger, graph, alert) -> ClosureReport`."""
    from lineage_lens.agents.critic import check_closure  # built by eval+critic agent

    return check_closure


def load_fewshot() -> list[str] | None:
    shots = sorted(FEWSHOT_DIR.glob("*.md")) + sorted(FEWSHOT_DIR.glob("*.txt"))
    return [p.read_text() for p in shots] or None


def make_diagnoser(config: str, exp: dict[str, Any]) -> Diagnoser:
    budgets = Budgets.from_config(exp.get("budgets"), exp.get("llm"))
    retrieval = exp.get("retrieval", {})
    if config == "alert_only":
        return AlertOnlyDiagnoser(budgets=budgets)
    if config in ("dense_rag", "hybrid_rag", "hybrid_lineage_rag"):
        return RAGDiagnoser(
            config, make_retriever_factory(config, retrieval), k=retrieval.get("k", 8),
            budgets=budgets,
        )
    if config in ("agent", "agent_no_critic"):
        return AgentDiagnoser(
            config, tools=make_tools(), make_ctx=make_tool_context,
            critic=make_critic() if config == "agent" else None,
            budgets=budgets, fewshot=load_fewshot(),
        )
    raise NotImplementedError(f"config {config!r} is not wired into run.py yet")


def make_llm(model: str, exp: dict[str, Any], scripted: list[Any] | None) -> LLMClient:
    if scripted is not None:
        return ScriptedLLM(list(scripted), model=model)
    from lineage_lens.llm.claude import ClaudeClient

    return ClaudeClient(model, effort=exp.get("llm", {}).get("effort", "medium"))


# ---------------------------------------------------------------------------
# Incident discovery
# ---------------------------------------------------------------------------


def resolve_incidents(incidents: list[str], workspaces: Path) -> list[tuple[str, Workspace]]:
    """Accept incident ids, incident dirs (with incident.yaml) or a dir of incident dirs."""
    ids: list[str] = []
    for item in incidents:
        p = Path(item)
        if (p / "incident.yaml").exists():
            ids.append(yaml.safe_load((p / "incident.yaml").read_text())["incident_id"])
        elif p.is_dir():
            ids += sorted(d.name for d in p.iterdir() if (d / "incident.yaml").exists())
        else:
            ids.append(item)
    single = (workspaces / "observable").is_dir()   # --workspaces points at one workspace
    out = []
    for incident_id in ids:
        ws = Workspace(workspaces if single else workspaces / incident_id)
        if not ws.alert_path.exists():
            raise FileNotFoundError(f"no alert for {incident_id} at {ws.alert_path}")
        out.append((incident_id, ws))
    return out


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--config", required=True, help="diagnoser config, e.g. alert_only, agent")
    ap.add_argument("--model", default="claude-haiku-5-5")
    ap.add_argument("--incidents", nargs="+", required=True, help="ids, incident dirs, or a parent dir")
    ap.add_argument("--workspaces", type=Path, required=True, help="workspaces/ dir or one workspace")
    ap.add_argument("--out", type=Path, default=REPO_ROOT / "results")
    ap.add_argument("--repeats", type=int, default=1)
    ap.add_argument("--experiment", type=Path, default=DEFAULT_EXPERIMENT,
                    help="experiment yaml (budgets, retrieval, llm settings, experiment name)")
    ap.add_argument("--scripted", type=Path, default=None,
                    help="JSON list of responses for ScriptedLLM (replayed for every run)")
    return ap.parse_args(argv)


def main(argv: list[str] | None = None) -> list[Path]:
    args = parse_args(argv)
    exp = yaml.safe_load(args.experiment.read_text())
    scripted = json.loads(args.scripted.read_text()) if args.scripted else None
    diagnoser = make_diagnoser(args.config, exp)
    out_dir = args.out / exp["experiment"] / args.config / args.model
    out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for incident_id, ws in resolve_incidents(args.incidents, args.workspaces):
        alert = Alert.model_validate_json(ws.alert_path.read_text())
        for r in range(args.repeats):
            llm = make_llm(args.model, exp, scripted)
            trace = diagnoser.diagnose(ws, alert, llm)
            trace = trace.model_copy(update={
                "repeat": r, "incident_id": incident_id,
                "run_uid": f"{args.config}-{incident_id}-{args.model}-r{r}",
            })
            path = out_dir / f"{incident_id}__r{r}.json"
            path.write_text(trace.model_dump_json(indent=2))
            written.append(path)
            d = trace.diagnosis
            status = "ABSTAIN" if d.abstain else f"{d.root_cause_component} / {d.fault_type}"
            print(f"{path}: {status}" + (f" [error: {trace.error}]" if trace.error else ""))
    return written


if __name__ == "__main__":
    main(sys.argv[1:])
