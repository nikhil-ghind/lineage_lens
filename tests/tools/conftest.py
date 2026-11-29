import pytest

from lineage_lens.tools import make_context


@pytest.fixture
def ctx(toy_workspace, toy_graph):
    c = make_context(toy_workspace, toy_graph, None)
    yield c
    c.con.close()
