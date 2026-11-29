"""Freeze the experiment: one manifest of everything a final run depends on.

    uv run python -m eval.freeze            write eval/frozen_config.json (refuses to overwrite)
    uv run python -m eval.freeze --check    list differences between the tree and the manifest

eval.run --frozen refuses to start when check() finds any difference, and takes the model
settings from the manifest instead of the command line. Changing a prompt, a weight, the corpus,
a tool, the closure checker or a budget after the freeze therefore needs an explicit refreeze,
which shows up in git.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

from agent import configs, loop, prompts
from agent.schemas import diagnosis_json_schema
from benchmark.build_corpus import load_splits
from llm.client import OLLAMA_NUM_CTX, PRICES_PATH
from retrieval.corpus import corpus_hash, load_docs
from retrieval.hybrid import MAX_INCIDENTS, WEIGHTS_PATH

REPO = Path(__file__).resolve().parent.parent
FROZEN_PATH = REPO / "eval" / "frozen_config.json"

# Source files whose behaviour the results depend on. The harness and scorer are hashed too:
# a scorer change after the freeze must be visible.
SOURCE_FILES = sorted(
    str(p.relative_to(REPO)) for pkg in ("agent", "tools", "retrieval", "lineage", "llm", "eval")
    for p in (REPO / pkg).glob("*.py")
    if p.name not in ("freeze.py", "tune_endtask.py", "tune_retrieval.py", "report_tables.py", "grounding.py")
)

MODELS = {
    "gemini": {
        "backend": "gemini", "model": "gemini-3.8-flash", "reported_model_version": "gemini-3.8-flash",
        "service_tier": "standard", "thinking": "low", "temperature": 0.0, "seed": 0, "max_output_tokens": 2048,
        "configs": ["1_alert_only", "2_dense", "3_hybrid", "4_rerank", "5a_agent", "5b_checker", "5c_critic"],
    },
    "qwen": {
        "backend": "ollama", "model": "qwen3.5:9b", "ollama_digest": "56671c2ab938", "quantization": "Q4_K_M",
        "thinking": None, "temperature": 0.0, "seed": 0, "max_output_tokens": 2048, "num_ctx": OLLAMA_NUM_CTX,
        "configs": ["4_rerank", "5b_checker", "5c_critic"],
    },
}


def _sha(b: bytes | str) -> str:
    return hashlib.sha256(b.encode() if isinstance(b, str) else b).hexdigest()[:16]


def current() -> dict:
    """Everything that is frozen, computed from the tree as it is now (no timestamps)."""
    return {
        "models": MODELS,
        "prompt_shas": {n: _sha(getattr(prompts, n)) for n in
                        ("SYSTEM", "PLANNER_SYSTEM", "EXECUTOR_SYSTEM", "DIAGNOSE_SYSTEM", "CRITIC_SYSTEM")},
        "output_schema_sha": _sha(json.dumps(diagnosis_json_schema(), sort_keys=True)),
        "agent": {"max_tool_calls": loop.MAX_TOOL_CALLS, "max_release_attempts": loop.MAX_RELEASE_ATTEMPTS,
                  "checkpoint_at": loop.CHECKPOINT_AT, "seed_retrieval": loop.SEED_RETRIEVAL,
                  "configs": dict(loop.AGENT_CONFIGS)},
        "retrieval": {"k": configs.K, "off_graph_slots": configs.OFF_GRAPH_SLOTS, "max_incidents": MAX_INCIDENTS,
                      "weights": {m: json.loads(WEIGHTS_PATH.read_text())[m]["weights"] for m in ("hybrid", "rerank")},
                      "weights_sha": _sha(WEIGHTS_PATH.read_bytes()),
                      "corpus_hash": corpus_hash(load_docs())},
        "splits": load_splits(),
        "prices": json.loads(PRICES_PATH.read_text()),
        "source_shas": {f: _sha((REPO / f).read_bytes()) for f in SOURCE_FILES},
    }


def _diff(a, b, path="") -> list[str]:
    if isinstance(a, dict) and isinstance(b, dict):
        out = []
        for k in sorted(set(a) | set(b)):
            p = f"{path}.{k}" if path else k
            if k not in a:
                out.append(f"{p}: not in the frozen manifest")
            elif k not in b:
                out.append(f"{p}: frozen but missing now")
            else:
                out += _diff(a[k], b[k], p)
        return out
    return [] if a == b else [f"{path}: frozen {a!r}, now {b!r}"]


def load() -> dict:
    if not FROZEN_PATH.exists():
        raise FileNotFoundError(f"{FROZEN_PATH} does not exist; run python -m eval.freeze first")
    return json.loads(FROZEN_PATH.read_text())


def check(frozen: dict | None = None) -> list[str]:
    """Differences between the frozen manifest and the tree. Empty means the tree is frozen."""
    frozen = frozen if frozen is not None else load()
    return _diff(frozen["frozen"], json.loads(json.dumps(current())))


def model_for(backend: str, model: str) -> dict:
    for m in load()["frozen"]["models"].values():
        if m["backend"] == backend and m["model"] == model:
            return m
    raise KeyError(f"{backend}:{model} is not a frozen model")


def manifest_sha() -> str:
    return _sha(FROZEN_PATH.read_bytes())


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--force", action="store_true", help="overwrite an existing manifest (a refreeze)")
    args = ap.parse_args(argv)
    if args.check:
        d = check()
        print("frozen: tree matches the manifest" if not d else "\n".join(d))
        raise SystemExit(1 if d else 0)
    if FROZEN_PATH.exists() and not args.force:
        raise SystemExit(f"{FROZEN_PATH.name} exists; pass --force to refreeze")
    doc = {"frozen_at": datetime.now(timezone.utc).isoformat(), "frozen": current()}
    FROZEN_PATH.write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n")
    print(f"wrote {FROZEN_PATH.relative_to(REPO)} sha {manifest_sha()}")


if __name__ == "__main__":
    main()
