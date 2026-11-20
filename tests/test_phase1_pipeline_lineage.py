"""Phase 1: clean orders pipeline builds, data is deterministic, lineage graph is correct."""

import hashlib
import json

import pytest

from benchmark.pipeline import PROJECTS_DIR, build
from benchmark.projects.orders.generate import generate
from lineage.graph import (
    blast_radius,
    causal_path,
    distance,
    downstream,
    load_graph,
    resolve,
    upstream,
)


@pytest.fixture(scope="module")
def clean_run(tmp_path_factory):
    work = tmp_path_factory.mktemp("orders_clean")
    generate(work / "data", seed=0)
    result = build("orders", work / "data", work / "run")
    return result


@pytest.fixture(scope="module")
def g(clean_run):
    return load_graph(clean_run.manifest_path)


def names(g, ids):
    return {g.nodes[i]["name"] for i in ids}


# ---------- pipeline ----------

def test_clean_build_passes(clean_run):
    assert clean_run.returncode == 0, clean_run.stdout[-2000:]
    assert clean_run.failed == {}


def test_build_runs_models_and_tests(clean_run):
    kinds = [uid.split(".")[0] for uid in clean_run.statuses]
    assert kinds.count("model") == 9
    assert kinds.count("test") >= 20


def test_generator_is_deterministic(tmp_path):
    def digest(d):
        return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(d.glob("*.csv"))}

    generate(tmp_path / "a", seed=0)
    generate(tmp_path / "b", seed=0)
    generate(tmp_path / "c", seed=1)
    assert digest(tmp_path / "a") == digest(tmp_path / "b")
    assert digest(tmp_path / "a") != digest(tmp_path / "c")


def test_generator_covers_run_date(tmp_path):
    generate(tmp_path, seed=0)
    dates = {line.split(",")[2] for line in (tmp_path / "orders.csv").read_text().splitlines()[1:]}
    assert "2026-11-01" in dates and len(dates) == 30


def test_project_folder_not_written(clean_run):
    project = PROJECTS_DIR / "orders"
    assert not (project / "target").exists()
    assert not (project / "logs").exists()


# ---------- lineage graph ----------

def test_graph_matches_manifest(clean_run, g):
    m = json.loads(clean_run.manifest_path.read_text())
    entries = {**m["nodes"], **m["sources"], **m["exposures"]}
    expected_edges = sum(len(e.get("depends_on", {}).get("nodes", [])) for e in entries.values())
    assert g.number_of_nodes() == len(entries)
    assert g.number_of_edges() == expected_edges


def test_resolve_short_names(g):
    assert resolve(g, "stg_orders") == "model.orders.stg_orders"
    assert resolve(g, "raw.orders") == "source.orders.raw.orders"
    with pytest.raises(KeyError):
        resolve(g, "does_not_exist")


def test_causal_path(g):
    path = causal_path(g, "raw.order_items", "fct_daily_revenue")
    assert [g.nodes[n]["name"] for n in path] == [
        "raw.order_items", "stg_order_items", "int_order_totals", "fct_orders", "fct_daily_revenue",
    ]
    assert causal_path(g, "fct_daily_revenue", "raw.orders") is None  # against data flow


def test_upstream_depth(g):
    assert names(g, upstream(g, "fct_orders", depth=1)) == {"stg_orders", "int_order_totals", "stg_payments"}
    assert "raw.payments" in names(g, upstream(g, "fct_orders"))


def test_distance(g):
    assert distance(g, "stg_orders", "fct_orders") == 1
    assert distance(g, "raw.orders", "fct_daily_revenue") == 3
    assert distance(g, "stg_customers", "fct_orders") == 2  # via dim_customers
    assert distance(g, "fct_orders", "fct_orders") == 0


def test_blast_radius_is_all_downstream_assets(g):
    src = "raw.products"
    expected = {n for n in downstream(g, src) if g.nodes[n]["resource_type"] != "test"}
    assert blast_radius(g, src) == expected
    assert names(g, blast_radius(g, src)) == {
        "stg_products", "int_order_totals", "fct_orders", "dim_customers", "fct_daily_revenue", "revenue_dashboard",
    }
    assert blast_radius(g, "fct_daily_revenue") == {"exposure.orders.revenue_dashboard"}


def test_tests_are_not_assets(g):
    assert all(g.nodes[n]["resource_type"] != "test" for n in blast_radius(g, "raw.orders"))
    assert any(g.nodes[n]["resource_type"] == "test" for n in downstream(g, "raw.orders", include_tests=True))


def test_distance_ignores_test_shortcuts(tmp_path):
    """A test touching two unrelated models must not make them look adjacent."""
    manifest = {
        "nodes": {
            "model.p.a": {"resource_type": "model", "name": "a", "depends_on": {"nodes": []}},
            "model.p.b": {"resource_type": "model", "name": "b", "depends_on": {"nodes": ["model.p.a"]}},
            "model.p.c": {"resource_type": "model", "name": "c", "depends_on": {"nodes": ["model.p.b"]}},
            "test.p.t": {"resource_type": "test", "name": "t", "depends_on": {"nodes": ["model.p.a", "model.p.c"]}},
        },
        "sources": {},
        "exposures": {},
    }
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(manifest))
    tiny = load_graph(path)
    assert distance(tiny, "a", "c") == 2


def test_partition_check_can_fail(tmp_path):
    """Sanity: the run-date partition test is not vacuous. Data ending one day early must fail it."""
    from datetime import date

    generate(tmp_path / "data", seed=0, run_date=date(2026, 10, 31))
    result = build("orders", tmp_path / "data", tmp_path / "run")
    assert result.returncode != 0
    assert any("assert_run_date_partition_present" in uid for uid in result.failed)
