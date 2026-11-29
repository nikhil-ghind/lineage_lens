import importlib.util
import shutil

import duckdb
import numpy as np
import pytest

from .conftest import FIXTURES


@pytest.mark.slow
def test_toy_pipeline_builds_clean(tmp_path):
    spec = importlib.util.spec_from_file_location("mti", FIXTURES / "make_toy_incident.py")
    mti = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mti)
    project = tmp_path / "project"
    shutil.copytree(FIXTURES / "toy_pipeline", project,
                    ignore=shutil.ignore_patterns("target", "logs"))
    db = tmp_path / "w.duckdb"
    con = duckdb.connect(str(db))
    mti.load(con, 1, mti.batches(1, np.random.default_rng(0)), mti.LogWriter(tmp_path / "x.log", mti.ts(1, 5)))
    con.close()
    results, _ = mti.run_dbt(project, db, 1)
    statuses = {r["unique_id"]: r["status"] for r in results["results"]}
    assert len(statuses) == 15
    assert set(statuses.values()) <= {"success", "pass", "no-op"}, statuses
