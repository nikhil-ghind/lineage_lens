from pathlib import Path

import pytest

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

APP = Path(__file__).resolve().parents[2] / "src" / "lineage_lens" / "ui" / "app.py"


def test_app_renders_both_pages_with_fixture_defaults():
    at = AppTest.from_file(str(APP), default_timeout=30).run()
    assert not at.exception
    assert "sample_run.json" in str(at.selectbox[0].value)
    assert at.subheader.len >= 5

    at.sidebar.radio[0].set_value("Results").run()
    assert not at.exception
    assert any("Ablation" in s.value for s in at.subheader)
    assert at.dataframe.len >= 2
