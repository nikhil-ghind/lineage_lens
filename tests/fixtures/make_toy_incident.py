"""Build the reference toy incident (tests/fixtures/toy_incident/).

This is a one-off, hand-written example of docs/workspace_format.md, made by the lead
in Wave 0 so that every Wave 1 agent has a real incident to test against. It is NOT the
simulator (that is src/lineage_lens/sim/, built by the sim-core agent) and only handles
the single null-spike case below.

Run:  .venv/bin/python tests/fixtures/make_toy_incident.py
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

import duckdb
import numpy as np
import yaml

from lineage_lens.lineage.graph import LineageGraph
from lineage_lens.schemas import (
    Alert,
    ChangeEntry,
    Gold,
    IncidentSpec,
    MonitorResult,
    NodeResult,
    RunRecord,
    Workspace,
)

HERE = Path(__file__).parent
PIPELINE = HERE / "toy_pipeline"
OUT = HERE / "toy_incident"
INCIDENT_ID = "toy-null_spike-001"
DAYS = {1: "2026-03-01", 2: "2026-03-02"}
RAW_TABLES = ["orders", "customers", "payments"]
DBT = str(Path(sys.executable).with_name("dbt"))
UTC = UTC


def ts(day: int, hh: int, mm: int = 0, ss: int = 0) -> datetime:
    d = datetime.fromisoformat(DAYS[day]).replace(tzinfo=UTC)
    return d.replace(hour=hh, minute=mm, second=ss)


def zfmt(t: datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


class LogWriter:
    def __init__(self, path: Path, start: datetime):
        self.path, self.t, self.lines = path, start, []

    def __call__(self, level: str, node: str, msg: str) -> None:
        self.lines.append(f"{zfmt(self.t)} {level} [{node}] {msg}")
        self.t += timedelta(seconds=1)

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text("\n".join(self.lines) + "\n")


# --------------------------------------------------------------------------- data
def batches(day: int, rng: np.random.Generator) -> dict[str, list[dict]]:
    loaded = zfmt(ts(day, 5))
    base = (day - 1) * 20
    customers = [
        {"customer_id": i, "name": f"customer_{i:03d}", "signup_date": "2026-01-15",
         "_loaded_at": loaded}
        for i in range((day - 1) * 5 + 1, day * 5 + 1)
    ]
    n_customers = day * 5
    statuses = ["placed", "shipped", "completed", "returned"]
    orders, payments = [], []
    for k in range(20):
        oid = base + k + 1
        orders.append({
            "order_id": oid, "customer_id": int(rng.integers(1, n_customers + 1)),
            "order_date": DAYS[day], "status": statuses[int(rng.integers(0, 4))],
            "_loaded_at": loaded,
        })
        payments.append({
            "payment_id": oid, "order_id": oid,
            "amount": round(float(rng.uniform(5, 200)), 2),
            "method": ["card", "paypal"][int(rng.integers(0, 2))], "_loaded_at": loaded,
        })
    return {"orders": orders, "customers": customers, "payments": payments}


RAW_DDL = {
    "orders": "order_id INTEGER, customer_id INTEGER, order_date DATE, status VARCHAR, "
              "_loaded_at TIMESTAMP",
    "customers": "customer_id INTEGER, name VARCHAR, signup_date DATE, _loaded_at TIMESTAMP",
    "payments": "payment_id INTEGER, order_id INTEGER, amount DOUBLE, method VARCHAR, "
                "_loaded_at TIMESTAMP",
}


def load(con: duckdb.DuckDBPyConnection, day: int, data: dict[str, list[dict]],
         log: LogWriter) -> None:
    con.execute("create schema if not exists raw")
    for table in RAW_TABLES:
        task = f"task.toy.extract_{table}"
        con.execute(f"create table if not exists raw.{table} ({RAW_DDL[table]})")
        log("INFO", task, f"START extract raw.{table} partition={DAYS[day]}")
        rows = data[table]
        cols = list(rows[0].keys())
        con.executemany(
            f"insert into raw.{table} ({', '.join(cols)}) values ({', '.join('?' * len(cols))})",
            [[r[c] for c in cols] for r in rows],
        )
        log("INFO", task, f"loaded {len(rows)} rows into raw.{table}")


# --------------------------------------------------------------------------- snapshots
def snapshot(ws: Workspace, day: int, project: Path, db: Path) -> None:
    d = ws.snapshot_dir(day)
    con = duckdb.connect(str(db))
    rows = con.execute(
        "select table_schema, table_name, column_name, data_type from information_schema.columns "
        "where table_catalog = current_database() order by 1, 2, ordinal_position"
    ).fetchall()
    con.close()
    schema: dict[str, dict[str, str]] = {}
    for s, t, c, typ in rows:
        schema.setdefault(f"{s}.{t}", {})[c] = typ
    d.mkdir(parents=True, exist_ok=True)
    (d / "schema.json").write_text(json.dumps(schema, indent=2, sort_keys=True))
    dbt_vars = yaml.safe_load((project / "dbt_project.yml").read_text())["vars"]
    config = {"dbt_vars": dbt_vars, "extract": {t: {"enabled": True} for t in RAW_TABLES}}
    (d / "config.json").write_text(json.dumps(config, indent=2, sort_keys=True))
    for sql in sorted((project / "models").rglob("*.sql")):
        dst = d / "models" / sql.relative_to(project / "models")
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(sql, dst)


# --------------------------------------------------------------------------- dbt
def run_dbt(project: Path, db: Path, day: int) -> tuple[dict, dict]:
    env = {**os.environ, "LL_DUCKDB_PATH": str(db), "DBT_SEND_ANONYMOUS_USAGE_STATS": "false"}
    subprocess.run(
        [DBT, "build", "--project-dir", str(project), "--profiles-dir", str(project),
         "--vars", json.dumps({"logical_date": DAYS[day]}), "--quiet"],
        env=env, capture_output=True, text=True, check=False,
    )
    target = project / "target"
    return (json.loads((target / "run_results.json").read_text()),
            json.loads((target / "manifest.json").read_text()))


def node_results(run_results: dict, manifest: dict, log: LogWriter) -> list[NodeResult]:
    out = []
    for r in run_results["results"]:
        uid = r["unique_id"]
        node = manifest["nodes"].get(uid, {})
        node = node or manifest.get("exposures", {}).get(uid, {})
        rtype = node.get("resource_type", "node")
        name = node.get("name", uid)
        attached = node.get("attached_node") if rtype == "test" else None
        msg = " ".join((r.get("message") or "").split())
        status = r["status"]
        rows = (r.get("adapter_response") or {}).get("rows_affected")
        log("INFO", uid, f"START {rtype} {name}")
        if status == "success":
            log("INFO", uid, f"OK {msg or 'done'}")
        elif status == "pass":
            log("INFO", uid, "PASS")
        elif status == "no-op":
            log("INFO", uid, "OK no-op")
        elif status == "fail":
            log("ERROR", uid, f"FAIL {msg}")
        elif status == "skipped":
            log("WARN", uid, f"SKIP {msg or 'upstream failure'}")
        else:
            log("ERROR", uid, f"ERROR {msg}")
        out.append(NodeResult(
            node_id=uid, status=status, message=msg, rows_affected=rows,
            execution_time_s=0.0, attached_node=attached,
        ))
    return out


def monitors(db: Path, day: int, manifest: dict, day1: dict[str, float]) -> list[MonitorResult]:
    con = duckdb.connect(str(db), read_only=True)
    at = ts(day, 6, 30).replace(tzinfo=None)
    res = []
    for table in RAW_TABLES:
        newest = con.execute(f"select max(_loaded_at) from raw.{table}").fetchone()[0]
        hours = (at - newest).total_seconds() / 3600 if newest else 48.0
        res.append(MonitorResult(
            monitor="freshness", node_id=f"source.toy.raw.{table}", passed=hours <= 24,
            value=round(hours, 2), threshold=24, message=f"raw.{table} last loaded {hours:.1f}h ago",
        ))
    for uid, node in manifest["nodes"].items():
        col = ((node.get("meta") or {}).get("ll_monitor") or {}).get("date_column")
        if node.get("resource_type") != "model" or not col:
            continue
        n = con.execute(
            f"select count(*) from main.{node['name']} where {col} = ?", [DAYS[day]]
        ).fetchone()[0]
        base = day1.get(uid, n)
        change = abs(n - base) / max(base, 1)
        res.append(MonitorResult(
            monitor="row_count", node_id=uid, passed=day == 1 or change <= 0.30,
            value=float(n), threshold=0.30,
            message=f"{node['name']} has {n} rows for {DAYS[day]} (day-1: {base}, change {change:.0%})",
        ))
    con.close()
    return res


def normalize_manifest(manifest: dict, run_id: str) -> dict:
    """Remove dbt's run-specific timestamps/ids so the same seed gives identical files."""
    meta = manifest.get("metadata", {})
    meta["generated_at"] = zfmt(ts(2, 6))
    meta["invocation_id"] = run_id
    meta.pop("invocation_started_at", None)
    meta.pop("run_started_at", None)

    def scrub(obj):
        if isinstance(obj, dict):
            for k in list(obj):
                if k == "created_at":
                    obj[k] = 0
                else:
                    scrub(obj[k])
        elif isinstance(obj, list):
            for v in obj:
                scrub(v)

    scrub(manifest)
    return manifest


# --------------------------------------------------------------------------- alert
SIGNAL_RANK = {"dbt_error": 0, "test_failure": 1, "freshness": 2, "row_count": 3}


def choose_alert(run: RunRecord, graph: LineageGraph) -> Alert:
    cands: list[tuple[str, str, str]] = []
    for n in run.nodes:
        if n.status == "error" and not n.node_id.startswith("test."):
            cands.append((n.node_id, "dbt_error", n.message))
        elif n.status in ("fail", "error") and n.node_id.startswith("test."):
            cands.append((n.attached_node or n.node_id, "test_failure",
                          f"{n.node_id.split('.')[2]}: {n.message}"))
    for m in run.monitors:
        if not m.passed:
            cands.append((m.node_id, m.monitor, m.message))
    order = {n: i for i, n in enumerate(graph.topological_order())}
    node, signal, msg = min(cands, key=lambda c: (order[c[0]], SIGNAL_RANK[c[1]]))
    return Alert(run_id=run.run_id, failing_node=node, signal=signal, message=msg,
                 timestamp=run.finished_at)


# --------------------------------------------------------------------------- main
def main() -> None:
    if OUT.exists():
        shutil.rmtree(OUT)
    ws = Workspace(OUT / "workspace")
    ws.observable.mkdir(parents=True)
    rng = np.random.default_rng(7)
    with tempfile.TemporaryDirectory() as tmp:
        project = Path(tmp) / "project"
        shutil.copytree(PIPELINE, project, ignore=shutil.ignore_patterns("target", "logs"))
        db = Path(tmp) / "warehouse.duckdb"
        day1_counts: dict[str, float] = {}
        changes = [ChangeEntry(
            change_id="chg-0001", timestamp=ts(1, 11, 20), author="dana@example.com",
            message="docs: clarify fct_orders description", kind="docs",
            files=["models/schema.yml"],
        )]
        for day in (1, 2):
            data = batches(day, rng)
            if day == 2:  # the fault: 30% of day-2 orders arrive with a NULL customer_id
                for row in data["orders"][::3]:
                    row["customer_id"] = None
            xlog = LogWriter(ws.log_path("extract", day), ts(day, 5))
            con = duckdb.connect(str(db))
            load(con, day, data, xlog)
            con.close()
            xlog.save()
            run_results, manifest = run_dbt(project, db, day)
            snapshot(ws, day, project, db)  # v1.2: after the run (project unchanged by it)
            dlog = LogWriter(ws.log_path("dbt", day), ts(day, 6))
            dlog("INFO", "runner", f"dbt build logical_date={DAYS[day]}")
            nodes = node_results(run_results, manifest, dlog)
            mons = monitors(db, day, manifest, day1_counts)
            if day == 1:
                day1_counts = {m.node_id: m.value for m in mons if m.monitor == "row_count"}
            for m in mons:
                dlog("INFO" if m.passed else "WARN", m.node_id,
                     f"MONITOR {m.monitor} {'OK' if m.passed else 'FAILED'}: {m.message}")
            dlog.save()
            failed = any(n.status in ("error", "fail") for n in nodes) or not all(
                m.passed for m in mons)
            run = RunRecord(
                run_id=f"{INCIDENT_ID}-day{day}", day=day, logical_date=DAYS[day],
                started_at=ts(day, 6), finished_at=ts(day, 6, 30),
                status="failed" if failed else "success", nodes=nodes, monitors=mons,
            )
            ws.runs_dir.mkdir(parents=True, exist_ok=True)
            ws.run_path(day).write_text(run.model_dump_json(indent=2))
        ws.manifest_path.write_text(
            json.dumps(normalize_manifest(manifest, f"{INCIDENT_ID}-day2"), sort_keys=True))
        extras = {
            "nodes": [{"id": f"task.toy.extract_{t}", "type": "extract_task",
                       "name": f"extract_{t}"} for t in RAW_TABLES],
            "edges": [{"src": f"task.toy.extract_{t}", "dst": f"source.toy.raw.{t}",
                       "type": "produces"} for t in RAW_TABLES],
        }
        ws.lineage_extras_path.write_text(json.dumps(extras, indent=2))
        ws.changes_path.write_text("".join(c.model_dump_json() + "\n" for c in changes))
        shutil.copy(db, ws.warehouse_path)

    graph = LineageGraph.from_manifest(ws.manifest_path, ws.lineage_extras_path)
    alert = choose_alert(run, graph)
    if alert.signal in ("test_failure", "dbt_error"):  # v1.2: time of the FAIL/ERROR line
        for line in ws.log_path("dbt", 2).read_text().splitlines():
            if " ERROR [" in line and (" FAIL " in line or " ERROR " in line):
                alert = alert.model_copy(update={"timestamp": datetime.fromisoformat(
                    line.split()[0].replace("Z", "+00:00"))})
                break
    ws.alert_path.write_text(alert.model_dump_json(indent=2))

    root = "source.toy.raw.orders"
    gold = Gold(
        root_cause_component=root, fault_type="null_spike",
        causal_path=[root, "model.toy.stg_orders", "model.toy.fct_orders"],
        blast_radius=graph.blast_radius(root),
        reference_fix={"kind": "data_patch",
                       "description": "re-deliver day-2 orders with customer_id populated"},
    )
    assert graph.is_path(gold.causal_path) and gold.causal_path[-1] == alert.failing_node, alert
    spec = IncidentSpec(
        incident_id=INCIDENT_ID, pipeline="toy", split="dev", fault_type="null_spike",
        injector="data_corruption",
        params={"mode": "nulls", "table": "orders", "column": "customer_id", "fraction": 0.3},
        seed=7,
    )
    inc = OUT / "incident"
    inc.mkdir()
    (inc / "incident.yaml").write_text(yaml.safe_dump(spec.model_dump(mode="json"), sort_keys=False))
    (inc / "gold.yaml").write_text(yaml.safe_dump(gold.model_dump(mode="json"), sort_keys=False))
    print(f"alert: {alert.signal} on {alert.failing_node}: {alert.message}")


if __name__ == "__main__":
    main()
