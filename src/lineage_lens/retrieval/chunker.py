"""Split one incident's observable artifacts into retrieval chunks (A10).

Reads only ``observable/`` (docs/workspace_format.md). Every chunk is tagged with the
lineage nodes it is about and a timestamp, which the lineage reranker uses.
"""

from __future__ import annotations

import difflib
import json
import re
from datetime import datetime
from pathlib import Path

from lineage_lens.lineage.graph import LineageGraph
from lineage_lens.schemas import ChangeEntry, Chunk, RunRecord, Workspace

LOG_CONTEXT_BEFORE = 2
LOG_CONTEXT_AFTER = 1
MAX_DIFF_LINES = 30

_LOG_LINE = re.compile(r"^(\S+Z) (INFO|WARN|ERROR) \[([^\]]+)\] (.*)$")
_DAY_FILE = re.compile(r"day(\d+)\.json$")


def chunks_from_workspace(ws: Workspace, graph: LineageGraph) -> list[Chunk]:
    """All incident-local chunks: logs, test results, schema/config diffs, run summaries."""
    ctx = _Ctx(ws, graph)
    chunks: list[Chunk] = []
    for day, run in ctx.runs.items():
        chunks += _log_chunks(ctx, day)
        chunks += _test_chunks(ctx, day, run)
        chunks.append(_run_summary(ctx, run))
    chunks += _diff_chunks(ctx)
    return chunks


# ---------------------------------------------------------------------------- context


class _Ctx:
    def __init__(self, ws: Workspace, graph: LineageGraph):
        self.ws = ws
        self.graph = graph
        self.pipeline = _pipeline_name(ws, graph)
        self.runs: dict[int, RunRecord] = {}
        if ws.runs_dir.exists():
            for p in sorted(ws.runs_dir.glob("day*.json")):
                m = _DAY_FILE.search(p.name)
                if m:
                    self.runs[int(m.group(1))] = RunRecord.model_validate_json(p.read_text())
        self.test_parent: dict[str, str] = {}
        self.table_node: dict[str, str] = {}   # "raw.orders" / "fct_orders" -> node id
        self.path_node: dict[str, str] = {}    # "models/marts/fct_orders.sql" -> node id
        for n in graph.nodes:
            info = graph.node(n)
            for t in info.tests:
                self.test_parent.setdefault(t, n)
            if info.type == "source":
                parts = n.split(".")
                self.table_node[".".join(parts[2:])] = n          # raw.orders
            elif info.type in ("model", "seed", "snapshot"):
                self.table_node[info.name] = n
                if info.path:
                    self.path_node[info.path] = n
        for run in self.runs.values():
            for r in run.nodes:
                if r.attached_node:
                    self.test_parent[r.node_id] = r.attached_node

    def tag(self, node_id: str) -> list[str]:
        """Lineage tag for a node mentioned in an artifact (tests map to their parent)."""
        if node_id == "runner":
            return []
        if node_id in self.test_parent:
            return [self.test_parent[node_id]]
        return [node_id]

    def table_to_node(self, table: str) -> list[str]:
        """'raw.orders' -> source node; 'main.fct_orders' -> model node."""
        if table in self.table_node:
            return [self.table_node[table]]
        name = table.split(".")[-1]
        return [self.table_node[name]] if name in self.table_node else []

    def path_to_node(self, path: str) -> list[str]:
        if path in self.path_node:
            return [self.path_node[path]]
        stem = Path(path).stem
        if path.endswith(".sql") and stem in self.table_node:
            return [self.table_node[stem]]
        return []


def _pipeline_name(ws: Workspace, graph: LineageGraph) -> str:
    try:
        return json.loads(ws.manifest_path.read_text())["metadata"]["project_name"]
    except (OSError, KeyError, ValueError):
        for n in graph.nodes:
            if n.count(".") >= 2:
                return n.split(".")[1]
    return "pipeline"


def _ts(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


# ---------------------------------------------------------------------------- logs


def _parse_log(path: Path) -> list[tuple[str, str, str, str]]:
    if not path.exists():
        return []
    out = []
    for line in path.read_text().splitlines():
        m = _LOG_LINE.match(line)
        if m:
            out.append((m.group(1), m.group(2), m.group(3), line))
    return out


def _log_chunks(ctx: _Ctx, day: int) -> list[Chunk]:
    chunks = []
    for kind in ("extract", "dbt"):
        lines = _parse_log(ctx.ws.log_path(kind, day))
        for i, (ts, level, node, _raw) in enumerate(lines):
            if level not in ("WARN", "ERROR"):
                continue
            lo, hi = max(0, i - LOG_CONTEXT_BEFORE), min(len(lines), i + LOG_CONTEXT_AFTER + 1)
            text = "\n".join(raw for *_, raw in lines[lo:hi])
            chunks.append(Chunk(
                chunk_id=f"log-{ctx.pipeline}-day{day}-{kind}-{i:04d}",
                text=f"{kind} log day {day} {level}:\n{text}",
                source="log", nodes=ctx.tag(node), timestamp=_ts(ts),
            ))
    return chunks


def _log_times(ctx: _Ctx, day: int) -> dict[str, datetime]:
    """Last dbt-log timestamp per node (the node's result line)."""
    return {node: _ts(ts) for ts, _lvl, node, _raw in _parse_log(ctx.ws.log_path("dbt", day))}


# ---------------------------------------------------------------------------- run records


def _test_chunks(ctx: _Ctx, day: int, run: RunRecord) -> list[Chunk]:
    times = _log_times(ctx, day)
    chunks = []
    for r in run.nodes:
        if not r.node_id.startswith("test."):
            continue
        name = r.node_id.split(".")[2] if r.node_id.count(".") >= 2 else r.node_id
        parent = r.attached_node or ctx.test_parent.get(r.node_id)
        msg = f" ({r.message})" if r.message else ""
        chunks.append(Chunk(
            chunk_id=f"test-{ctx.pipeline}-day{day}-{name}",
            text=f"test {name} on {parent or 'unknown'}: {r.status}{msg} [day {day}, {run.logical_date}]",
            source="test_result", nodes=[parent] if parent else [],
            timestamp=times.get(r.node_id, run.finished_at),
        ))
    return chunks


def _run_summary(ctx: _Ctx, run: RunRecord) -> Chunk:
    failed_tests = [r for r in run.nodes if r.node_id.startswith("test.") and r.status in ("fail", "error")]
    warned_tests = [r for r in run.nodes if r.node_id.startswith("test.") and r.status == "warn"]
    errored = [r for r in run.nodes if not r.node_id.startswith("test.") and r.status == "error"]
    skipped = [r for r in run.nodes if r.status == "skipped"]
    bad_monitors = [m for m in run.monitors if not m.passed]
    parts = [
        f"run {run.run_id} ({run.logical_date}) {run.status}:",
        f"{len(failed_tests)} test(s) failed, {len(warned_tests)} warned, "
        f"{len(errored)} node(s) errored, {len(skipped)} skipped;",
    ]
    if failed_tests:
        parts.append("failed tests: " + ", ".join(
            f"{r.node_id.split('.')[2]} on {r.attached_node}" for r in failed_tests) + ";")
    if errored:
        parts.append("errored: " + ", ".join(f"{r.node_id} ({r.message})" for r in errored) + ";")
    if skipped:
        parts.append("skipped: " + ", ".join(r.node_id for r in skipped) + ";")
    if bad_monitors:
        parts.append("failing monitors: " + "; ".join(
            f"{m.monitor} on {m.node_id}: {m.message}" for m in bad_monitors))
    else:
        parts.append("all monitors passed")
    nodes: list[str] = []
    for nid in ([r.attached_node or "" for r in failed_tests] + [r.node_id for r in errored]
                + [m.node_id for m in bad_monitors]):
        if nid and nid not in nodes:
            nodes.append(nid)
    return Chunk(
        chunk_id=f"run-{ctx.pipeline}-day{run.day}", text=" ".join(parts),
        source="run_summary", nodes=nodes, timestamp=run.finished_at,
    )


# ---------------------------------------------------------------------------- history diffs


def _read_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def _warehouse_schema(ws: Workspace) -> dict[str, dict[str, str]]:
    """Final (after day 2) schema from the read-only warehouse, same shape as schema.json."""
    if not ws.warehouse_path.exists():
        return {}
    try:
        import duckdb

        con = duckdb.connect(str(ws.warehouse_path), read_only=True)
        try:
            rows = con.execute(
                "select table_schema, table_name, column_name, data_type "
                "from information_schema.columns"
            ).fetchall()
        finally:
            con.close()
    except Exception:  # noqa: BLE001 - a missing/locked warehouse just means no final state
        return {}
    out: dict[str, dict[str, str]] = {}
    for schema, table, col, typ in rows:
        out.setdefault(f"{schema}.{table}", {})[col] = typ
    return out


def _schema_states(ctx: _Ctx) -> tuple[dict, dict]:
    """(old, new) schema states to compare.

    A snapshot is taken *before* each day's run, so history/day1 is often empty and
    day-2 raw changes only show up after the day-2 run. Compare the latest non-empty
    earlier state with the final warehouse state (falling back to the day-2 snapshot).
    """
    day1 = _read_json(ctx.ws.snapshot_dir(1) / "schema.json")
    day2 = _read_json(ctx.ws.snapshot_dir(2) / "schema.json")
    final = _warehouse_schema(ctx.ws)
    if final:
        return (day2 or day1), final
    return day1, day2


def _diff_chunks(ctx: _Ctx) -> list[Chunk]:
    day2_run = ctx.runs.get(2) or (ctx.runs[max(ctx.runs)] if ctx.runs else None)
    ts = day2_run.started_at if day2_run else None
    p = ctx.pipeline
    chunks: list[Chunk] = []

    # table schemas
    old, new = _schema_states(ctx)
    if old:
        for table in sorted(set(old) | set(new)):
            a, b = old.get(table), new.get(table)
            if a == b:
                continue
            if a is None:
                desc = f"new table with columns {', '.join(f'{c} {t}' for c, t in sorted(b.items()))}"
            elif b is None:
                desc = "table removed"
            else:
                changes = []
                for c in sorted(set(a) | set(b)):
                    if c not in b:
                        changes.append(f"column {c} removed (was {a[c]})")
                    elif c not in a:
                        changes.append(f"column {c} added ({b[c]})")
                    elif a[c] != b[c]:
                        changes.append(f"column {c} type changed {a[c]} -> {b[c]}")
                desc = "; ".join(changes)
            chunks.append(Chunk(
                chunk_id=f"diff-{p}-schema-{table}",
                text=f"schema diff day1 -> day2 for {table}: {desc}",
                source="schema_diff", nodes=ctx.table_to_node(table), timestamp=ts,
            ))

    # model SQL
    m1, m2 = ctx.ws.snapshot_dir(1) / "models", ctx.ws.snapshot_dir(2) / "models"
    files1 = {f.relative_to(m1).as_posix(): f for f in m1.rglob("*.sql")} if m1.exists() else {}
    files2 = {f.relative_to(m2).as_posix(): f for f in m2.rglob("*.sql")} if m2.exists() else {}
    for rel in sorted(set(files1) | set(files2)):
        a = files1[rel].read_text().splitlines() if rel in files1 else []
        b = files2[rel].read_text().splitlines() if rel in files2 else []
        if a == b:
            continue
        path = f"models/{rel}"
        diff = list(difflib.unified_diff(a, b, f"day1/{path}", f"day2/{path}", lineterm="", n=1))
        chunks.append(Chunk(
            chunk_id=f"diff-{p}-sql-{rel}",
            text=f"model SQL diff day1 -> day2 for {path}:\n" + "\n".join(diff[:MAX_DIFF_LINES]),
            source="schema_diff", nodes=ctx.path_to_node(path), timestamp=ts,
        ))

    # dbt vars and extract config
    c1 = _read_json(ctx.ws.snapshot_dir(1) / "config.json")
    c2 = _read_json(ctx.ws.snapshot_dir(2) / "config.json")
    v1, v2 = c1.get("dbt_vars", {}), c2.get("dbt_vars", {})
    for var in sorted(set(v1) | set(v2)):
        if var == "logical_date" or v1.get(var) == v2.get(var):
            continue
        chunks.append(Chunk(
            chunk_id=f"diff-{p}-var-{var}",
            text=f"dbt var change day1 -> day2: {var}: {json.dumps(v1.get(var))} -> "
                 f"{json.dumps(v2.get(var))}",
            source="schema_diff", nodes=_models_using_var(var, files2 or files1, ctx), timestamp=ts,
        ))
    e1, e2 = c1.get("extract", {}), c2.get("extract", {})
    for table in sorted(set(e1) | set(e2)):
        if e1.get(table) == e2.get(table):
            continue
        task = f"task.{p}.extract_{table}"
        chunks.append(Chunk(
            chunk_id=f"diff-{p}-extract-{table}",
            text=f"extract config change day1 -> day2 for {table}: {json.dumps(e1.get(table))} -> "
                 f"{json.dumps(e2.get(table))}",
            source="schema_diff", nodes=[task] if task in ctx.graph else [], timestamp=ts,
        ))

    # change log
    if ctx.ws.changes_path.exists():
        for line in ctx.ws.changes_path.read_text().splitlines():
            if not line.strip():
                continue
            e = ChangeEntry.model_validate_json(line)
            nodes: list[str] = []
            for f in e.files:
                for n in ctx.path_to_node(f):
                    if n not in nodes:
                        nodes.append(n)
            chunks.append(Chunk(
                chunk_id=f"change-{p}-{e.change_id}",
                text=f"change {e.change_id} ({e.kind}) by {e.author}: {e.message}; "
                     f"files: {', '.join(e.files)}",
                source="schema_diff", nodes=nodes, timestamp=e.timestamp,
            ))
    return chunks


def _models_using_var(var: str, files: dict[str, Path], ctx: _Ctx) -> list[str]:
    pat = re.compile(r"var\(\s*['\"]" + re.escape(var) + r"['\"]")
    nodes: list[str] = []
    for rel, f in sorted(files.items()):
        if pat.search(f.read_text()):
            nodes += [n for n in ctx.path_to_node(f"models/{rel}") if n not in nodes]
    return nodes
