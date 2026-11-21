"""Phase 4: 30-case benchmark, topology split, retrieval corpus, relevance labels, leak checks."""

import json
import re
from collections import Counter
from pathlib import Path

import pytest

from benchmark import build_corpus as bc
from benchmark.casework import CASES_DIR, load_label, load_spec
from benchmark.label import FAULT_TYPES, Fix, canary_for
from lineage.graph import load_graph

CASE_IDS = sorted(p.name for p in CASES_DIR.iterdir() if (p / "hidden" / "spec.json").exists())
LABELS = {c: load_label(CASES_DIR / c) for c in CASE_IDS}
SPLITS = bc.load_splits()
DOCS = {d["doc_id"]: d for d in bc.load_corpus()}
CORPUS_TEXT = bc.CORPUS_PATH.read_text()


# ---------------------------------------------------------------- benchmark shape

def test_thirty_cases_ten_per_topology():
    assert len(CASE_IDS) == 30
    assert Counter(l.topology for l in LABELS.values()) == {t: 10 for t in bc.TOPOLOGIES}


def test_every_fault_type_in_every_topology():
    by_topo = {t: {l.fault_type for l in LABELS.values() if l.topology == t} for t in bc.TOPOLOGIES}
    for t, types in by_topo.items():
        assert types == set(FAULT_TYPES), t
    assert set(Counter(l.fault_type for l in LABELS.values()).values()) == {5}


def test_difficulty_mix():
    """Each topology has an off-graph cause and a cause at least 3 hops from its symptom."""
    for t in bc.TOPOLOGIES:
        ls = [l for l in LABELS.values() if l.topology == t]
        assert any(not l.root_cause_on_graph for l in ls), t
        assert any(len(l.causal_path) - 1 >= 3 for l in ls), t


def test_every_config_error_has_a_lookalike():
    """A config error must share its primary symptom with some data fault in the same topology."""
    for l in LABELS.values():
        if l.fault_type == "config_error":
            twins = [o for o in LABELS.values() if o.topology == l.topology and o.fault_type != "config_error"
                     and o.primary_symptom == l.primary_symptom]
            assert twins, l.case_id


@pytest.mark.parametrize("pair", [("orders_c04", "orders_c06"), ("orders_c07", "orders_c10"), ("ad_events_c04", "ad_events_c10")])
def test_confusable_pairs_have_identical_symptoms(pair):
    a, b = (LABELS[c] for c in pair)
    assert a.symptom_nodes == b.symptom_nodes and a.root_cause != b.root_cause


# ---------------------------------------------------------------- split

def test_split_is_by_topology_with_no_overlap():
    dev, test = set(SPLITS["dev"]), set(SPLITS["test"])
    assert dev | test == set(CASE_IDS) and not dev & test
    assert {LABELS[c].topology for c in dev} == set(SPLITS["dev_topologies"])
    assert {LABELS[c].topology for c in test} == set(SPLITS["test_topologies"])
    assert not set(SPLITS["dev_topologies"]) & set(SPLITS["test_topologies"])
    assert len(dev) == 10 and len(test) == 20


def test_splits_file_is_current():
    assert bc.make_splits() == SPLITS


# ---------------------------------------------------------------- corpus

def test_corpus_contents():
    kinds = Counter(d["kind"] for d in DOCS.values())
    assert kinds["runbook"] == 7 and kinds["reference"] == 1 and kinds["incident"] == len(SPLITS["dev"])
    assert all(d["text"].strip() and d["title"].strip() for d in DOCS.values())
    for ft, rb in bc.RUNBOOK_FOR.items():
        assert rb in DOCS, ft


def test_incident_cards_come_only_from_dev():
    for d in DOCS.values():
        if d["kind"] == "incident":
            assert d["meta"]["source_case"] in SPLITS["dev"]


def test_corpus_is_reproducible():
    """Regenerating the corpus from the code and cases gives byte-identical docs.jsonl."""
    assert bc.serialize(bc.generate_docs(SPLITS)) == CORPUS_TEXT


def test_runbooks_are_topology_neutral():
    words = set()
    for l in LABELS.values():
        for n in l.symptom_nodes + l.causal_path:
            words.update(re.split(r"[._]", bc.short(n)))
    pipeline_words = {w for w in words if len(w) > 3} - {"assert", "unique", "null", "date", "present", "partition",
                                                         "matches", "match", "within", "exceed", "daily", "grain", "orchestrator",
                                                         "config", "run", "relationships", "field", "totals", "amount", "plan", "expected", "order"}
    for d in DOCS.values():
        if d["kind"] in ("runbook", "reference"):
            hits = sorted(w for w in pipeline_words if re.search(rf"\b{re.escape(w)}\b", d["text"], re.I))
            assert not hits, (d["doc_id"], hits)


# ---------------------------------------------------------------- leaks

def _public_text() -> str:
    """Text that is legitimately public: the clean pipeline code, and every dev case's hidden files
    (dev incidents are allowed into the corpus as past incident cards)."""
    from benchmark.pipeline import PROJECTS_DIR
    parts = [p.read_text() for p in PROJECTS_DIR.rglob("*") if p.suffix in (".sql", ".yml")]
    for c in SPLITS["dev"]:
        parts += [p.read_text() for p in (CASES_DIR / c / "hidden").glob("*")]
    return "\n".join(parts)


PUBLIC = _public_text()


def _test_case_secrets(cid: str) -> list[str]:
    """Strings specific to one test case: in its hidden files, but not in clean code or dev cases."""
    hidden = CASES_DIR / cid / "hidden"
    label = LABELS[cid]
    fix = Fix.model_validate_json((hidden / "fix.json").read_text())
    params = load_spec(CASES_DIR / cid)["fault"]["params"]
    out = [canary_for(cid), fix.description, *(a.hypothesis for a in label.alternatives)]
    if params.get("new_name"):
        out.append(params["new_name"])
    if fix.patch:
        out += [l[1:].strip() for l in fix.patch.splitlines() if l.startswith("+") and not l.startswith("+++") and len(l.strip()) > 12]
    return [s for s in out if s and s not in PUBLIC]


@pytest.mark.parametrize("cid", SPLITS["test"])
def test_no_test_case_secret_in_corpus(cid):
    hits = [s for s in _test_case_secrets(cid) if s in CORPUS_TEXT]
    assert not hits, hits


def test_no_canary_anywhere_in_corpus():
    assert "LLCANARY" not in CORPUS_TEXT


def test_every_test_case_has_specific_secrets_to_check():
    """Control: the leak check is not vacuous. Each test case keeps at least its canary and its
    case-specific alternatives or fix text, and pasting one into the corpus would be caught."""
    for cid in SPLITS["test"]:
        secrets = _test_case_secrets(cid)
        assert canary_for(cid) in secrets and len(secrets) >= 2, cid
        planted = CORPUS_TEXT + secrets[-1]
        assert any(s in planted for s in secrets)


def test_evaluated_code_never_reads_hidden_files():
    pattern = re.compile(r"label\.json|fix\.json|spec\.json|assertions\.sql|[\"'/]hidden[\"'/]|casework|build_corpus|load_label")
    for folder in ("tools", "retrieval", "agent", "llm"):
        for path in Path(folder).rglob("*.py"):
            # the one allowed mention is CaseEnv's guard that refuses hidden folders
            text = "\n".join(l for l in path.read_text().splitlines() if "root.parts" not in l)
            assert not pattern.search(text), path


# ---------------------------------------------------------------- relevance labels

@pytest.mark.parametrize("cid", CASE_IDS)
def test_relevance_labels(cid):
    l = LABELS[cid]
    rel = set(l.relevant_doc_ids)
    assert rel <= set(DOCS), rel - set(DOCS)
    assert bc.RUNBOOK_FOR[l.fault_type] in rel
    if l.root_cause_on_graph:
        assert bc.component_id(l.topology, l.root_cause) in rel
    else:
        assert bc.ORCHESTRATOR_DOC in rel
    own = {d for d, doc in DOCS.items() if doc["kind"] == "incident" and doc["meta"]["source_case"] == cid}
    assert not rel & own, "a case must never be labeled relevant to its own incident card"
    assert rel == set(bc.relevant_doc_ids(cid, l.topology, l.fault_type, l.root_cause))


# ---------------------------------------------------------------- gold paths against the case's own lineage

@pytest.mark.parametrize("cid", CASE_IDS)
def test_gold_path_is_real_lineage(cid):
    visible = CASES_DIR / cid / "visible"
    if not (visible / "manifest.json").exists():
        pytest.skip("visible/ not built (run benchmark.build_case --all)")
    l = LABELS[cid]
    g = load_graph(visible / "manifest.json")
    path = l.causal_path if l.root_cause_on_graph else l.causal_path[1:]
    for a, b in zip(path, path[1:]):
        assert g.has_edge(a, b), (a, b)
    assert set(l.blast_radius) <= set(g.nodes)


# ---------------------------------------------------------------- distractors (decision D10)

def test_every_case_has_two_distractors_off_the_root_cause():
    for cid, l in LABELS.items():
        assert len(l.distractors) == 2, cid
        assert all(d.target != l.root_cause for d in l.distractors), cid


def test_distractor_kinds_cover_every_topology():
    from benchmark.distractors import KINDS
    for t in bc.TOPOLOGIES:
        kinds = {d.kind for l in LABELS.values() if l.topology == t for d in l.distractors}
        assert kinds == set(KINDS), (t, kinds)


def test_many_cases_have_a_distractor_on_the_symptom_lineage():
    """Lineage alone must not be enough: most cases carry a benign change upstream of the symptom."""
    for t in bc.TOPOLOGIES:
        ls = [l for l in LABELS.values() if l.topology == t]
        assert sum(any(d.on_path for d in l.distractors) for l in ls) >= 6, t


def test_distractor_hypotheses_never_reach_the_corpus_for_test_cases():
    for cid in SPLITS["test"]:
        assert not [d.hypothesis for d in LABELS[cid].distractors if d.hypothesis in CORPUS_TEXT and d.hypothesis not in PUBLIC]
