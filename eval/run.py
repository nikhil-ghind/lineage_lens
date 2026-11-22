"""Run one configuration over a split and score it.

    uv run python -m eval.run --config 4_rerank --split dev --backend ollama --model qwen3.5:9b
    uv run python -m eval.run --config 0_baseline --split dev

Every run writes runs/<run_id>/:
  config.json    snapshot: config, model, sampling, retrieval weights, corpus and prompt hashes,
                 git commit, case list. A result that cannot be reproduced from this is not a result.
  outcomes.jsonl one row per case (diagnosis, retrieved docs, tokens, latency, cost)
  ledgers/       evidence ledger per case (tool-using configs)
  scores.json    scorer output
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from agent import baseline, configs, prompts
from agent import loop
from agent.loop import AGENT_CONFIGS, run_agent
from agent.schemas import diagnosis_json_schema
from benchmark.build_corpus import load_splits
from benchmark.casework import CASES_DIR
from eval.scorer import score
from llm.client import LLMClient
from retrieval.corpus import corpus_hash, load_docs
from retrieval.hybrid import WEIGHTS_PATH
from tools.env import CaseEnv
from tools.ledger import Ledger
from tools.toolbox import ToolBox

RUNS = Path(__file__).resolve().parent.parent / "runs"
ALL_CONFIGS = ["0_baseline", *configs.SINGLE_CALL, *AGENT_CONFIGS]


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def _git_commit() -> str | None:
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    except Exception:
        return None


def snapshot(config: str, case_ids: list[str], llm: LLMClient | None) -> dict:
    return {
        "config": config,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "git_commit": _git_commit(),
        "cases": case_ids,
        "llm": None if llm is None else {
            "backend": llm.backend, "model": llm.model, "service_tier": llm.service_tier,
            "temperature": llm.temperature, "seed": llm.seed, "max_output_tokens": llm.max_output_tokens,
            "thinking": llm.thinking, "num_ctx": getattr(llm, "num_ctx", None),
        },
        "retrieval": {"k": configs.K, "off_graph_slots": configs.OFF_GRAPH_SLOTS,
                      "weights_sha": _sha(WEIGHTS_PATH.read_text()) if WEIGHTS_PATH.exists() else None,
                      "weights": {m: json.loads(WEIGHTS_PATH.read_text())[m]["weights"] for m in ("hybrid", "rerank")}
                      if WEIGHTS_PATH.exists() else None,
                      "corpus_hash": corpus_hash(load_docs())},
        "prompt_sha": _sha(prompts.SYSTEM),
        "agent": {"max_tool_calls": loop.MAX_TOOL_CALLS, "max_release_attempts": loop.MAX_RELEASE_ATTEMPTS, "checkpoint_at": loop.CHECKPOINT_AT,
                  "prompt_shas": {n: _sha(getattr(prompts, n)) for n in
                                  ("PLANNER_SYSTEM", "EXECUTOR_SYSTEM", "DIAGNOSE_SYSTEM", "CRITIC_SYSTEM")}}
        if config in AGENT_CONFIGS else None,
        "output_schema_sha": _sha(json.dumps(diagnosis_json_schema(), sort_keys=True)),
    }


def run(config: str, case_ids: list[str], llm: LLMClient | None, out_root: Path = RUNS, tag: str = "",
        frozen: bool = False) -> Path:
    if config not in ALL_CONFIGS:
        raise ValueError(f"unknown config {config}; choose from {ALL_CONFIGS}")
    snap = snapshot(config, case_ids, llm)
    if frozen:
        from eval import freeze
        diffs = freeze.check()
        if diffs:
            raise RuntimeError("tree differs from eval/frozen_config.json:\n  " + "\n  ".join(diffs))
        snap["frozen_manifest_sha"] = freeze.manifest_sha()
    model = "none" if llm is None else f"{llm.backend}-{llm.model.replace(':', '_')}"
    run_id = f"{datetime.now(timezone.utc):%Y%m%dT%H%M%S}_{config}_{model}{'_' + tag if tag else ''}"
    out = Path(out_root) / run_id
    (out / "ledgers").mkdir(parents=True)
    (out / "config.json").write_text(json.dumps(snap, indent=2) + "\n")
    rows = []
    with (out / "outcomes.jsonl").open("w") as f:
        for cid in case_ids:
            env = CaseEnv(CASES_DIR / cid / "visible")
            if config == "0_baseline":
                ledger = Ledger(out / "ledgers" / f"{cid}.jsonl")
                diag = baseline.diagnose(ToolBox(env, ledger))
                row = dataclasses.asdict(configs.Outcome(case_id=cid, config=config, diagnosis=diag.model_dump(),
                                                         valid=True, error=None, tool_calls=len(ledger)))
                row["evidence_ids"] = [e["evidence_id"] for e in ledger.entries()]
            elif config in AGENT_CONFIGS:
                ledger = Ledger(out / "ledgers" / f"{cid}.jsonl")
                row = dataclasses.asdict(run_agent(config, env, cid, llm, ledger))
                row["evidence_ids"] = row["extra"]["evidence_ids"]
            else:
                row = dataclasses.asdict(configs.run_single_call(config, env, cid, llm))
            rows.append(row)
            f.write(json.dumps(row, default=str) + "\n")
            f.flush()
    scores = score(rows)
    (out / "scores.json").write_text(json.dumps(scores, indent=2, default=str) + "\n")
    return out


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True, choices=ALL_CONFIGS)
    ap.add_argument("--split", choices=["dev", "test"], default="dev")
    ap.add_argument("--cases", nargs="*")
    ap.add_argument("--backend", default="ollama", choices=["ollama", "gemini"])
    ap.add_argument("--model", default="qwen3.5:9b")
    ap.add_argument("--tier", default="standard")
    ap.add_argument("--thinking", default="off")
    ap.add_argument("--max-output-tokens", type=int, default=2048)
    ap.add_argument("--tag", default="")
    ap.add_argument("--frozen", action="store_true",
                    help="refuse to run unless the tree matches eval/frozen_config.json; model settings come from it")
    args = ap.parse_args(argv)
    case_ids = args.cases or load_splits()[args.split]
    if args.config == "0_baseline":
        llm = None
    elif args.frozen:
        from eval import freeze
        m = freeze.model_for(args.backend, args.model)
        if args.config not in m["configs"]:
            raise SystemExit(f"{args.config} is not frozen for {args.model}; frozen configs: {m['configs']}")
        llm = LLMClient(m["backend"], m["model"], thinking=m["thinking"], temperature=m["temperature"], seed=m["seed"],
                        max_output_tokens=m["max_output_tokens"], service_tier=m.get("service_tier") or "standard",
                        timeout_s=600, **({"num_ctx": m["num_ctx"]} if m.get("num_ctx") else {}))
    else:
        llm = LLMClient(args.backend, args.model, thinking=None if args.thinking == "off" else args.thinking,
                        service_tier=args.tier, timeout_s=600, max_output_tokens=args.max_output_tokens)
    out = run(args.config, case_ids, llm, tag=args.tag, frozen=args.frozen)
    s = json.loads((out / "scores.json").read_text())["summary"]
    print(out.relative_to(RUNS.parent))
    for k in ("n", "joint_top1", "joint_top3", "coverage", "fault_type_macro_f1", "recall_at_k", "root_doc_hit", "latency_s_mean"):
        print(f"  {k}: {s[k]}")


if __name__ == "__main__":
    main()
