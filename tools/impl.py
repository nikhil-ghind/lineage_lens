"""The six read-only tools. Each takes (CaseEnv, typed input) and returns a typed output.

None of them writes anything: files are read through CaseEnv, the warehouse is
opened read-only, and SQL comes only from tools.sql_templates.
"""

from __future__ import annotations

import datetime as dt
import decimal
import difflib
import re

import networkx as nx

from lineage.graph import blast_radius, causal_path, resolve
from tools import sql_templates
from tools.env import CaseEnv
from tools.schemas import (
    Change,
    Doc,
    Failure,
    GetFailedRunIn,
    GetFailedRunOut,
    InspectDiffIn,
    InspectDiffOut,
    LineageNode,
    LogHit,
    QueryLineageIn,
    QueryLineageOut,
    RetrieveIn,
    RetrieveOut,
    RunReadonlySqlIn,
    RunReadonlySqlOut,
    SearchTaskLogsIn,
    SearchTaskLogsOut,
)
from tools.untrusted import clean, suspicious

MAX_NODES = 50
MAX_SKIPPED = 30
MAX_DIFF_CHARS = 1500


class ToolError(Exception):
    """A well-formed call that cannot be answered (unknown node, unknown run, ...)."""


def get_failed_run(env: CaseEnv, a: GetFailedRunIn) -> GetFailedRunOut:
    alert = env.alert
    if a.run_id and a.run_id != alert["run_id"]:
        raise ToolError(f"unknown run_id {a.run_id!r}; the alerting run is {alert['run_id']}")
    results = env.json("run_results.json")["results"]
    g = env.graph
    failures = [
        Failure(
            node=r["unique_id"],
            resource_type=g.nodes[r["unique_id"]]["resource_type"] if r["unique_id"] in g else r["unique_id"].split(".")[0],
            status=r["status"],
            message=clean(r.get("message") or "", 600),
        )
        for r in sorted(results, key=lambda r: r["unique_id"])
        if r["status"] in ("error", "fail")
    ]
    skipped = sorted(r["unique_id"] for r in results if r["status"] == "skipped")
    return GetFailedRunOut(
        run_id=alert["run_id"],
        dag_id=alert["dag_id"],
        run_date=alert["run_date"],
        scheduled_at=alert["scheduled_at"],
        failed_at=alert["failed_at"],
        failures=failures,
        skipped=skipped[:MAX_SKIPPED],
        n_skipped=len(skipped),
        n_passed=sum(r["status"] in ("success", "pass", "no-op") for r in results),
        truncated=len(skipped) > MAX_SKIPPED,
    )


def search_task_logs(env: CaseEnv, a: SearchTaskLogsIn) -> SearchTaskLogsOut:
    base = "logs" if a.run == "current" else "history/last_success/logs"
    logs = ["orchestrator.log", "dbt_build.log"] if a.log == "any" else [a.log]
    if a.regex:
        try:
            rx = re.compile(a.query, re.IGNORECASE)
        except re.error as e:
            raise ToolError(f"bad regex: {e}") from e
        match = lambda line: rx.search(line) is not None  # noqa: E731
    else:
        q = a.query.lower()
        match = lambda line: q in line.lower()  # noqa: E731
    hits, total = [], 0
    for name in logs:
        for i, line in enumerate(env.text(f"{base}/{name}").splitlines(), 1):
            if match(line[:2000]):
                total += 1
                if len(hits) < a.max_hits:
                    hits.append(LogHit(log=name, line_no=i, text=clean(line, 400), suspected_injection=suspicious(line)))
    return SearchTaskLogsOut(hits=hits, total_matches=total, truncated=total > len(hits))


def _lineage_node(g, uid: str, distance: int) -> LineageNode:
    d = g.nodes[uid]
    return LineageNode(unique_id=uid, name=d["name"], resource_type=d["resource_type"], distance=distance)


def _resolve(g, name: str) -> str:
    """resolve(), plus a dbt unique_id given without its trailing hash (test.<project>.<name>)."""
    try:
        return resolve(g, name)
    except KeyError:
        matches = [u for u in g if u.startswith(name.strip() + ".")]
        if len(matches) == 1:
            return matches[0]
        raise


def query_lineage(env: CaseEnv, a: QueryLineageIn) -> QueryLineageOut:
    g = env.graph
    try:
        start = _resolve(g, a.node)
    except KeyError as e:
        raise ToolError(f"unknown node {a.node!r}") from e
    path = None
    if a.direction == "path":
        if not a.target:
            raise ToolError("direction=path needs a target")
        try:
            target = _resolve(g, a.target)
        except KeyError as e:
            raise ToolError(f"unknown node {a.target!r}") from e
        path = causal_path(g, start, target)
        found = [(n, i) for i, n in enumerate(path or [])]
    else:
        graph = g.reverse(copy=False) if a.direction == "upstream" else g
        lengths = nx.single_source_shortest_path_length(graph, start, cutoff=None if a.direction == "blast_radius" else a.depth)
        lengths.pop(start)
        keep = blast_radius(g, start) if a.direction == "blast_radius" else set(lengths)
        found = [
            (n, d) for n, d in lengths.items()
            if n in keep and (a.include_tests or g.nodes[n]["resource_type"] != "test")
        ]
        found.sort(key=lambda x: (x[1], x[0]))
    nodes = [_lineage_node(g, n, d) for n, d in found[:MAX_NODES]]
    return QueryLineageOut(node=start, direction=a.direction, nodes=nodes, path=path, truncated=len(found) > MAX_NODES)


def _bounded_diff(before: str, after: str, name: str) -> str:
    d = "".join(difflib.unified_diff(before.splitlines(True), after.splitlines(True), f"last_success/{name}", f"current/{name}"))
    return d if len(d) <= MAX_DIFF_CHARS else d[:MAX_DIFF_CHARS] + "\n[truncated]"


def inspect_schema_config_diff(env: CaseEnv, a: InspectDiffIn) -> InspectDiffOut:
    changes: list[Change] = []
    unchanged = 0
    if a.scope == "schema":
        before = env.json("history/last_success/schema_snapshot.json")
        con = env.connect()
        try:
            rows = con.execute(
                "select table_name, column_name, data_type from information_schema.columns "
                "where table_schema = 'raw' order by table_name, ordinal_position"
            ).fetchall()
            after: dict[str, dict] = {}
            for t, c, typ in rows:
                after.setdefault(t, {"columns": {}})["columns"][c] = typ
            for t in after:
                after[t]["row_count"] = con.execute(f'select count(*) from raw."{t}"').fetchone()[0]
        finally:
            con.close()
        target = a.target.split(".")[-1] if a.target else None
        for t in sorted(set(before) | set(after)):
            if target and t != target:
                continue
            bc, ac = before.get(t, {}).get("columns", {}), after.get(t, {}).get("columns", {})
            for c in list(bc) + [c for c in ac if c not in bc]:
                obj = f"raw.{t}.{c}"
                if c not in ac:
                    changes.append(Change(object=obj, change="removed", before=bc[c]))
                elif c not in bc:
                    changes.append(Change(object=obj, change="added", after=ac[c]))
                elif bc[c] != ac[c]:
                    changes.append(Change(object=obj, change="type_changed", before=bc[c], after=ac[c]))
                else:
                    unchanged += 1
            br, ar = before.get(t, {}).get("row_count"), after.get(t, {}).get("row_count")
            changes.append(Change(object=f"raw.{t}", change="row_count", before=str(br), after=str(ar)))
        compared = "raw schema and row counts: last successful run vs current warehouse"
    elif a.scope == "code":
        bn = env.json("history/last_success/manifest.json")["nodes"]
        an = env.json("manifest.json")["nodes"]
        kinds = ("model", "test", "seed", "snapshot")
        for uid in sorted(set(bn) | set(an)):
            node = an.get(uid) or bn.get(uid)
            if node["resource_type"] not in kinds:
                continue
            name = node["name"]
            if a.target and a.target not in (uid, name):
                continue
            b, c = bn.get(uid, {}).get("raw_code"), an.get(uid, {}).get("raw_code")
            if b is None:
                changes.append(Change(object=uid, change="added", diff=_bounded_diff("", c, name)))
            elif c is None:
                changes.append(Change(object=uid, change="removed", diff=_bounded_diff(b, "", name)))
            elif b != c:
                changes.append(Change(object=uid, change="modified", diff=_bounded_diff(b, c, name)))
            else:
                unchanged += 1
        compared = "dbt node SQL: last successful run manifest vs current manifest"
    else:
        b, c = env.json("history/last_success/run_config.json"), env.json("run_config.json")
        for k in sorted(set(b) | set(c)):
            if a.target and k != a.target:
                continue
            if k not in c:
                changes.append(Change(object=k, change="removed", before=str(b[k])))
            elif k not in b:
                changes.append(Change(object=k, change="added", after=str(c[k])))
            elif b[k] != c[k]:
                changes.append(Change(object=k, change="modified", before=str(b[k]), after=str(c[k])))
            else:
                unchanged += 1
        compared = "orchestrator run config: last successful run vs current run"
    note = None
    if a.target and not changes and not unchanged:
        note = (f"{a.target!r} matched nothing in scope={a.scope}. scope=schema covers raw source tables "
                f"(raw.<table>), scope=code covers dbt model and test SQL, scope=config covers run config keys.")
    return InspectDiffOut(scope=a.scope, compared=compared, changes=changes[:MAX_NODES], n_unchanged=unchanged,
                          note=note, truncated=len(changes) > MAX_NODES)


def _jsonable(v):
    if v is None or isinstance(v, (bool, int, str)):
        return clean(v, 300) if isinstance(v, str) else v
    if isinstance(v, float):
        return v
    if isinstance(v, (decimal.Decimal, dt.date, dt.datetime, dt.time)):
        return str(v)
    return clean(str(v), 300)


def run_readonly_sql(env: CaseEnv, a: RunReadonlySqlIn, timeout_s: float = 5.0) -> RunReadonlySqlOut:
    con = env.connect()
    try:
        try:
            sql, values = sql_templates.render(con, a.template, a.params, a.explain)
        except sql_templates.SqlRejected as e:
            raise ToolError(str(e)) from e
        cols, rows, truncated = sql_templates.execute(con, sql, values, timeout_s)
    finally:
        con.close()
    return RunReadonlySqlOut(
        template=a.template, sql=sql, values=values, columns=cols,
        rows=[[_jsonable(v) for v in r] for r in rows], truncated=truncated,
    )


def retrieve_runbook_or_incident(env: CaseEnv, a: RetrieveIn, retriever=None) -> RetrieveOut:
    """Search operational documents. The retriever is plugged in (Phase 5 builds the hybrid one)."""
    if retriever is None:
        return RetrieveOut(retriever="none", docs=[])
    docs = [
        Doc(doc_id=d["doc_id"], title=clean(d["title"], 200), snippet=clean(d["text"], 800),
            score=round(float(d["score"]), 6), suspected_injection=suspicious(d["text"]))
        for d in retriever.search(a.query, a.k)
    ]
    return RetrieveOut(retriever=retriever.name, docs=docs)
