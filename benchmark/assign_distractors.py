"""Write benign distractors into every case spec (one-shot, kept for reproducibility).

    uv run python -m benchmark.assign_distractors [--dry-run]

Each case gets two distractors, chosen deterministically from the case id:
  near : a change or anomaly upstream of the primary symptom (lineage alone cannot rule it out)
  far  : a change off the symptom's lineage, or a benign run config change
Kinds rotate across cases so every kind appears in every topology. A distractor never
touches the fault's own component, table or edited model. Harmlessness is proven later
by execution in casework.validate_run.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import tempfile
from pathlib import Path

from benchmark.build_corpus import _clean_build
from benchmark.casework import CASES_DIR, load_spec
from benchmark.orchestrator import DEFAULT_RUN_CONFIG
from lineage.graph import load_graph, resolve, upstream

# Raw columns that no tested model output depends on (verified by the distractors-alone run).
NULLABLE = {
    "orders": {"customers": "name", "payments": "method", "products": "name"},
    "subscriptions": {"accounts": "name", "plans": "billing_period", "usage_events": "feature"},
    "ad_events": {"advertisers": "country", "campaigns": "start_date"},
}
NEW_COLUMNS = [("ingest_batch_id", "b20261101"), ("source_system", "erp"), ("_extract_version", "3")]
COMMENTS = ["style: lowercase keywords", "see DATA-1187", "maintained by analytics engineering",
            "TODO: document column grain"]
CONFIG_CHANGES = [("retries", 2), ("owner", "analytics-eng")]
NEAR_KINDS = ["model_comment", "raw_add_column", "raw_null_noise"]
FAR_KINDS = ["config_change", "model_comment", "raw_add_column", "raw_null_noise"]


def _rng(case_id: str, salt: str) -> random.Random:
    return random.Random(int(hashlib.sha256(f"{case_id}:{salt}".encode()).hexdigest()[:12], 16))


def _excluded(spec: dict) -> set[str]:
    """Short names the fault touches: its root component, raw table and edited models."""
    p = spec["fault"]["params"]
    out = set()
    if p.get("table"):
        out.add(f"raw.{p['table']}")
    for k in ("staging_model", "error_model", "model"):
        if p.get(k):
            out.add(p[k])
    return out


def _candidates(topology: str, g, spec: dict) -> dict[str, list[dict]]:
    """kind -> list of (distractor, is_near)."""
    primary = resolve(g, spec["primary_symptom"])
    up = {g.nodes[n]["name"] for n in upstream(g, primary) | {primary}}
    bad = _excluded(spec)
    models = sorted(d["name"] for _, d in g.nodes(data=True) if d["resource_type"] == "model")
    tables = sorted(d["name"].split(".", 1)[1] for _, d in g.nodes(data=True) if d["resource_type"] == "source")
    cid = spec["case_id"]
    out: dict[str, list[tuple[dict, bool]]] = {k: [] for k in FAR_KINDS}
    for m in models:
        if m not in bad:
            text = COMMENTS[_rng(cid, m).randrange(len(COMMENTS))]
            out["model_comment"].append(({"kind": "model_comment", "model": m, "text": text}, m in up))
    loaded = spec["fault"]["params"]["value"] if spec["fault"]["params"].get("key") == "ingest_tables" else tables
    for t in tables:
        if f"raw.{t}" in bad or t not in loaded:  # a table that is not reloaded cannot show a data change
            continue
        col, val = NEW_COLUMNS[_rng(cid, "col" + t).randrange(len(NEW_COLUMNS))]
        out["raw_add_column"].append(({"kind": "raw_add_column", "table": t, "column": col, "value": val},
                                      f"raw.{t}" in up))
        if t in NULLABLE[topology]:
            seed = _rng(cid, "null" + t).randrange(1000)
            out["raw_null_noise"].append(({"kind": "raw_null_noise", "table": t, "column": NULLABLE[topology][t],
                                           "fraction": 0.1, "seed": seed}, f"raw.{t}" in up))
    for key, val in CONFIG_CHANGES:
        if spec["fault"]["params"].get("key") != key and DEFAULT_RUN_CONFIG[key] != val:
            out["config_change"].append(({"kind": "config_change", "key": key, "value": val}, False))
    return out


def _pick(cands, kinds: list[str], start: int, near: bool, rng: random.Random, taken: set) -> dict | None:
    for j in range(len(kinds)):
        kind = kinds[(start + j) % len(kinds)]
        pool = [d for d, n in cands[kind] if n == near and json.dumps(d, sort_keys=True) not in taken]
        if pool:
            return pool[rng.randrange(len(pool))]
    return None


def assign(spec: dict, index: int, g) -> list[dict]:
    cands = _candidates(spec["topology"], g, spec)
    rng = _rng(spec["case_id"], "pick")
    taken: set[str] = set()
    near = _pick(cands, NEAR_KINDS, index, True, rng, taken)
    if near:
        taken.add(json.dumps(near, sort_keys=True))
    far = _pick(cands, FAR_KINDS, index + 1, False, rng, taken)
    if far:
        taken.add(json.dumps(far, sort_keys=True))
    if near is None:  # symptom has no other upstream component: use a second far distractor
        near = _pick(cands, FAR_KINDS, index + 2, False, rng, taken)
    return [d for d in (near, far) if d]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    graphs = {}
    ids = sorted(p.name for p in CASES_DIR.iterdir() if (p / "hidden" / "spec.json").exists())
    for cid in ids:
        spec = load_spec(CASES_DIR / cid)
        t = spec["topology"]
        if t not in graphs:
            with tempfile.TemporaryDirectory(prefix="ll_clean_") as tmp:
                manifest, _ = _clean_build(t, Path(tmp))
                mp = Path(tmp) / "manifest.json"
                mp.write_text(json.dumps(manifest))
                graphs[t] = load_graph(mp)
        index = int(cid.rsplit("_c", 1)[1]) - 1
        spec["distractors"] = assign(spec, index, graphs[t])
        print(cid, [(d["kind"], d.get("model") or d.get("table") or d.get("key")) for d in spec["distractors"]])
        if not args.dry_run:
            path = CASES_DIR / cid / "hidden" / "spec.json"
            path.write_text(json.dumps(spec, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
