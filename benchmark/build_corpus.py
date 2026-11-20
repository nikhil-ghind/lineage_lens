"""Build the retrieval corpus and the dev/test split.

    uv run python -m benchmark.build_corpus

Writes:
  benchmark/splits.json        dev = whole topologies used for development and tuning,
                               test = held-out topologies (no overlap)
  retrieval/corpus/docs.jsonl  one JSON document per line:
      runbooks           hand-written, topology-neutral (benchmark/corpus_src/runbooks)
      orchestrator doc   reference for run configuration (off-graph knowledge)
      component docs     generated from each topology's clean manifest and raw schema
      incident cards     past incidents written from DEV-split cases only

This module is benchmark construction: it may read hidden/ files of dev cases to
write incident cards. retrieval/ and agent/ code must only ever read docs.jsonl.
Incident cards carry no canaries; a case's own card is excluded when that case is
evaluated (leave-one-out, see relevant_doc_ids and the retriever).
"""

from __future__ import annotations

import json
import re
import tempfile
from datetime import date
from functools import lru_cache
from pathlib import Path

import duckdb

REPO = Path(__file__).resolve().parent.parent
SRC = Path(__file__).resolve().parent / "corpus_src"
CASES_DIR = Path(__file__).resolve().parent / "cases"
SPLITS_PATH = Path(__file__).resolve().parent / "splits.json"
CORPUS_PATH = REPO / "retrieval" / "corpus" / "docs.jsonl"
TOPOLOGIES = ("orders", "subscriptions", "ad_events")
DEV_TOPOLOGIES = ("orders",)

RUNBOOK_FOR = {
    "schema_drift": "runbook-schema-drift",
    "null_rate_spike": "runbook-null-rate-spike",
    "duplicate_delivery": "runbook-duplicate-delivery",
    "late_partition": "runbook-late-partition",
    "join_fanout": "runbook-join-fanout",
    "config_error": "runbook-config-error",
}
ORCHESTRATOR_DOC = "doc-orchestrator-run-config"


def short(uid: str) -> str:
    parts = uid.split(".")
    if parts[0] == "source":
        return f"{parts[2]}.{parts[3]}"
    if parts[0] == "orchestrator":
        return uid
    return parts[2]


def component_id(topology: str, uid_or_name: str) -> str:
    name = short(uid_or_name) if "." in uid_or_name and uid_or_name.split(".")[0] in ("source", "model", "test", "exposure") else uid_or_name
    return f"component-{topology}-{name}"


# ---------------------------------------------------------------- split

def make_splits() -> dict:
    cases = sorted(p.name for p in CASES_DIR.iterdir() if (p / "hidden" / "spec.json").exists())
    topo = {c: json.loads((CASES_DIR / c / "hidden" / "spec.json").read_text())["topology"] for c in cases}
    return {
        "split_by": "topology",
        "dev_topologies": list(DEV_TOPOLOGIES),
        "test_topologies": [t for t in TOPOLOGIES if t not in DEV_TOPOLOGIES],
        "dev": [c for c in cases if topo[c] in DEV_TOPOLOGIES],
        "test": [c for c in cases if topo[c] not in DEV_TOPOLOGIES],
    }


def load_splits() -> dict:
    return json.loads(SPLITS_PATH.read_text())


# ---------------------------------------------------------------- documents

def _front_matter(path: Path) -> dict:
    text = path.read_text()
    m = re.match(r"---\n(.*?)\n---\n(.*)", text, re.S)
    meta = dict(line.split(": ", 1) for line in m.group(1).splitlines())
    return {"doc_id": meta["doc_id"], "title": meta["title"], "text": m.group(2).strip()}


def runbook_docs() -> list[dict]:
    docs = []
    for p in sorted((SRC / "runbooks").glob("*.md")):
        d = _front_matter(p)
        ft = next((k for k, v in RUNBOOK_FOR.items() if v == d["doc_id"]), None)
        docs.append({**d, "kind": "runbook", "meta": {"fault_type": ft}})
    d = _front_matter(SRC / "orchestrator.md")
    docs.append({**d, "kind": "reference", "meta": {"component": "orchestrator.run_config"}})
    return docs


def _clean_build(topology: str, work: Path):
    import importlib

    from benchmark.orchestrator import default_run_config, orchestrate, scheduled_for
    gen = importlib.import_module(f"benchmark.projects.{topology}.generate")
    from benchmark.pipeline import PROJECTS_DIR
    run_date = date(2026, 11, 1)
    gen.generate(work / "data", seed=0, run_date=run_date)
    run = orchestrate(topology, PROJECTS_DIR / topology, work / "data", work / "run",
                      default_run_config(topology), scheduled_for(run_date), fresh=True)
    if run.result.returncode != 0:
        raise RuntimeError(f"clean {topology} build failed")
    return json.loads(run.result.manifest_path.read_text()), work / "run" / "warehouse.duckdb"


def component_docs(topology: str) -> list[dict]:
    with tempfile.TemporaryDirectory(prefix="ll_") as tmp:
        manifest, db = _clean_build(topology, Path(tmp))
        con = duckdb.connect(str(db), read_only=True)
        cols = {}
        for t, c, typ in con.execute(
            "select table_name, column_name, data_type from information_schema.columns "
            "where table_schema = 'raw' order by table_name, ordinal_position"
        ).fetchall():
            cols.setdefault(t, []).append(f"{c} {typ}")
        con.close()

    nodes = {**manifest["nodes"], **manifest["sources"], **manifest.get("exposures", {})}
    children: dict[str, list[str]] = {}
    tests_on: dict[str, list[str]] = {}
    for uid, n in nodes.items():
        for parent in n.get("depends_on", {}).get("nodes", []):
            if n["resource_type"] == "test":
                tests_on.setdefault(parent, []).append(n["name"])
            else:
                children.setdefault(parent, []).append(short(uid))

    docs = []
    for uid in sorted(nodes):
        n = nodes[uid]
        rt = n["resource_type"]
        if rt == "test" and n.get("test_metadata"):
            continue  # generic tests are listed on the model they test
        name = short(uid)
        parents = [short(p) for p in n.get("depends_on", {}).get("nodes", [])]
        lines = [f"Pipeline: {topology}. Kind: {rt}."]
        if n.get("description"):
            lines.append(f"Description: {n['description']}")
        if rt == "source":
            lines.append(f"Raw extract landed by the daily ingest task into raw.{n['name']}.")
            lines.append("Columns: " + ", ".join(cols.get(n["name"], [])))
        else:
            if rt == "model":
                lines.append(f"Materialized as: {n['config'].get('materialized')}.")
            if parents:
                lines.append("Reads from: " + ", ".join(sorted(parents)))
        if children.get(uid):
            lines.append("Feeds: " + ", ".join(sorted(children[uid])))
        if tests_on.get(uid):
            lines.append("Tests: " + ", ".join(sorted(tests_on[uid])))
        if n.get("raw_code"):
            lines.append("SQL:\n" + n["raw_code"].strip())
        docs.append({
            "doc_id": component_id(topology, name),
            "title": f"{topology} {rt} {name}",
            "kind": "component",
            "text": "\n".join(lines),
            "meta": {"topology": topology, "node": uid},
        })
    return docs


def incident_cards(dev_cases: list[str]) -> list[dict]:
    from benchmark.label import Fix, Label

    cards = []
    for i, cid in enumerate(dev_cases, 1):
        hidden = CASES_DIR / cid / "hidden"
        label = Label.model_validate_json((hidden / "label.json").read_text())
        fix = Fix.model_validate_json((hidden / "fix.json").read_text())
        symptoms = ", ".join(short(s) for s in label.symptom_nodes)
        cause = short(label.root_cause)
        evidence = "; ".join(e.claim for e in label.evidence)
        text = (
            f"Pipeline: {label.topology}. Symptom: {symptoms} failed in the daily run.\n"
            f"Root cause: {cause} ({label.fault_type.replace('_', ' ')}).\n"
            f"Path: {' -> '.join(short(n) for n in label.causal_path)}.\n"
            f"What confirmed it: {evidence}.\n"
            f"Resolution: {fix.description}"
        )
        cards.append({
            "doc_id": f"incident-{i:04d}",
            "title": f"Past incident in {label.topology}: {short(label.primary_symptom)} failed",
            "kind": "incident",
            "text": text,
            "meta": {"topology": label.topology, "fault_type": label.fault_type, "source_case": cid},
        })
    return cards


def generate_docs(splits: dict) -> list[dict]:
    docs = runbook_docs()
    for t in TOPOLOGIES:
        docs += component_docs(t)
    docs += incident_cards(splits["dev"])
    ids = [d["doc_id"] for d in docs]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate doc ids")
    return sorted(docs, key=lambda d: d["doc_id"])


def serialize(docs: list[dict]) -> str:
    return "".join(json.dumps(d, sort_keys=True) + "\n" for d in docs)


def build() -> list[dict]:
    splits = make_splits()
    SPLITS_PATH.write_text(json.dumps(splits, indent=2) + "\n")
    docs = generate_docs(splits)
    CORPUS_PATH.parent.mkdir(parents=True, exist_ok=True)
    CORPUS_PATH.write_text(serialize(docs))
    load_corpus.cache_clear()
    return docs


@lru_cache(maxsize=1)
def load_corpus() -> tuple[dict, ...]:
    if not CORPUS_PATH.exists():
        return ()
    return tuple(json.loads(l) for l in CORPUS_PATH.read_text().splitlines() if l.strip())


# ---------------------------------------------------------------- relevance labels

def relevant_doc_ids(case_id: str, topology: str, fault_type: str, root_cause: str) -> list[str]:
    """Documents a perfect retriever should return for this case.

    Rule: the runbook for the fault type; the component doc of the root cause (or the
    orchestrator reference when the cause is off-graph); and every past-incident card
    of the same fault type, except the case's own card (leave-one-out).
    """
    docs = load_corpus()
    if not docs:
        return []
    ids = {d["doc_id"] for d in docs}
    want = {RUNBOOK_FOR[fault_type]}
    want.add(ORCHESTRATOR_DOC if root_cause.startswith("orchestrator.") else component_id(topology, root_cause))
    for d in docs:
        if d["kind"] == "incident" and d["meta"]["fault_type"] == fault_type and d["meta"]["source_case"] != case_id:
            want.add(d["doc_id"])
    missing = want - ids
    if missing:
        raise ValueError(f"{case_id}: relevant docs missing from corpus: {sorted(missing)}")
    return sorted(want)


if __name__ == "__main__":
    docs = build()
    kinds = {}
    for d in docs:
        kinds[d["kind"]] = kinds.get(d["kind"], 0) + 1
    print(f"{len(docs)} docs: {kinds} -> {CORPUS_PATH.relative_to(REPO)}")
