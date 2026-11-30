SRC, STG, FCT = "source.toy.raw.orders", "model.toy.stg_orders", "model.toy.fct_orders"
TASK, DASH = "task.toy.extract_orders", "exposure.toy.orders_dashboard"


def test_nodes_and_edges(toy_graph):
    types = {n: toy_graph.node(n).type for n in toy_graph.nodes}
    assert sum(t == "model" for t in types.values()) == 5
    assert sum(t == "source" for t in types.values()) == 3
    assert sum(t == "extract_task" for t in types.values()) == 3
    assert types[DASH] == "exposure"
    assert toy_graph.edge_type(TASK, SRC) == "produces"
    assert toy_graph.edge_type(SRC, STG) == "depends_on"
    assert any(t.startswith("test.toy.not_null_fct_orders") for t in toy_graph.node(FCT).tests)


def test_distance_path_blast_radius(toy_graph):
    assert toy_graph.distance(SRC, FCT) == 2
    assert toy_graph.distance(TASK, DASH) == 4
    assert toy_graph.distance(SRC, SRC) == 0
    assert toy_graph.is_path([SRC, STG, FCT])
    assert not toy_graph.is_path([FCT, STG])           # wrong direction
    assert not toy_graph.is_path([SRC, FCT])           # skips a hop
    assert not toy_graph.is_path([])
    assert toy_graph.blast_radius(SRC) == [DASH, "model.toy.dim_customers", FCT, STG]
    assert toy_graph.upstream(FCT, depth=1) == ["model.toy.stg_customers", STG,
                                                "model.toy.stg_payments"]
