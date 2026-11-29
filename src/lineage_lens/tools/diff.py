"""inspect_schema_config_diff: what changed between day 1 and day 2.

Snapshots in history/day{N}/ are taken *before* day N runs (docs/workspace_format.md,
BUILD_PLAN.md A5), so:
- column changes compare history/day2/schema.json (the state after day 1) with the live
  warehouse (the state after day 2). That is the only place a day-2 raw schema change
  (drop/rename/retype) is visible.
- model SQL and dbt vars / extract config compare history/day1/ with history/day2/
  (file patches and var overrides are reflected in day 2).
- change-log entries come from history/changes.jsonl.
"""

from __future__ import annotations

import difflib
import json
import re
from typing import Any

from lineage_lens.schemas import ChangeEntry, ToolContext
from lineage_lens.tools.base import BaseTool, ToolError, ToolInput
from lineage_lens.tools.context import node_to_table, table_to_node, warehouse_schema
from lineage_lens.tools.guard import safe_path, sanitize

_MAX_DIFF_LINES = 200


def _read_json(ctx: ToolContext, rel: str, default: Any) -> Any:
    p = safe_path(ctx.observable_dir, rel)
    return json.loads(p.read_text()) if p.is_file() else default


def _model_sql(ctx: ToolContext, day: int) -> dict[str, str]:
    """{"models/marts/fct_orders.sql": text}"""
    root = safe_path(ctx.observable_dir, f"history/day{day}/models")
    if not root.is_dir():
        return {}
    out = {}
    for p in sorted(root.rglob("*.sql")):
        rel = p.relative_to(root).as_posix()
        out[f"models/{rel}"] = safe_path(ctx.observable_dir, f"history/day{day}/models/{rel}").read_text()
    return out


def column_changes(before: dict[str, dict[str, str]], after: dict[str, dict[str, str]]
                   ) -> dict[str, Any]:
    tables: dict[str, dict[str, Any]] = {}
    for t in sorted(set(before) & set(after)):
        b, a = before[t], after[t]
        dropped = sorted(set(b) - set(a))
        added = sorted(set(a) - set(b))
        renamed = []
        for d in list(dropped):  # rename-like: a dropped and an added column with the same type
            match = next((x for x in added if a[x] == b[d]), None)
            if match is not None:
                renamed.append({"from": d, "to": match, "type": b[d]})
                dropped.remove(d)
                added.remove(match)
        retyped = [{"column": c, "from": b[c], "to": a[c]}
                   for c in sorted(set(a) & set(b)) if a[c] != b[c]]
        if dropped or added or renamed or retyped:
            tables[t] = {"added": [{"column": c, "type": a[c]} for c in added],
                         "dropped": [{"column": c, "type": b[c]} for c in dropped],
                         "renamed_like": renamed, "type_changed": retyped}
    return {"tables": tables, "tables_added": sorted(set(after) - set(before)),
            "tables_removed": sorted(set(before) - set(after))}


def _dict_changes(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    return {k: {"before": before.get(k), "after": after.get(k)}
            for k in sorted(set(before) | set(after)) if before.get(k) != after.get(k)}


def _uses_var(sql: str, var: str) -> bool:
    return re.search(r"var\(\s*['\"]" + re.escape(var) + r"['\"]", sql) is not None


class InspectSchemaConfigDiff(BaseTool):
    name = "inspect_schema_config_diff"
    description = (
        "Compare day 1 with day 2: column adds/drops/rename-like/type changes per table, a "
        "unified diff of every changed model SQL file, dbt var and extract-config changes, "
        "and the change-log entries made between the runs. Optional node narrows the "
        "result to that node (its table, its SQL, the vars it uses, related change entries)."
    )

    class Input(ToolInput):
        node: str | None = None

    def _run(self, ctx: ToolContext, args: Input) -> tuple[Any, str, list[str]]:
        g = ctx.graph
        if args.node is not None and args.node not in g:
            raise ToolError(f"unknown lineage node {args.node!r}")

        before_schema = _read_json(ctx, "history/day2/schema.json", {})
        cols = column_changes(before_schema, warehouse_schema(ctx.con))

        sql1, sql2 = _model_sql(ctx, 1), _model_sql(ctx, 2)
        sql_diffs = {}
        for path in sorted(set(sql1) | set(sql2)):
            if sql1.get(path) != sql2.get(path):
                diff = list(difflib.unified_diff(
                    sql1.get(path, "").splitlines(), sql2.get(path, "").splitlines(),
                    f"day1/{path}", f"day2/{path}", lineterm="", n=2))
                sql_diffs[path] = "\n".join(diff[:_MAX_DIFF_LINES])

        cfg1 = _read_json(ctx, "history/day1/config.json", {})
        cfg2 = _read_json(ctx, "history/day2/config.json", {})
        var_changes = _dict_changes(cfg1.get("dbt_vars", {}), cfg2.get("dbt_vars", {}))
        extract_changes = _dict_changes(cfg1.get("extract", {}), cfg2.get("extract", {}))

        changes_path = safe_path(ctx.observable_dir, "history/changes.jsonl")
        entries = [ChangeEntry.model_validate_json(line).model_dump(mode="json")
                   for line in (changes_path.read_text().splitlines()
                                if changes_path.is_file() else []) if line.strip()]

        path_to_node = {g.node(n).path: n for n in g.nodes
                        if g.node(n).path and g.node(n).type in ("model", "snapshot", "seed")}

        # ---- optional narrowing to one node
        if args.node is not None:
            info = g.node(args.node)
            table = node_to_table(g, args.node)
            names = {info.name, args.node}
            if table:
                names.add(table.split(".", 1)[1])
            cols = {"tables": {t: v for t, v in cols["tables"].items() if t == table},
                    "tables_added": [t for t in cols["tables_added"] if t == table],
                    "tables_removed": [t for t in cols["tables_removed"] if t == table]}
            sql_diffs = {p: d for p, d in sql_diffs.items() if p == info.path}
            model_sql = sql1.get(info.path or "", "") + sql2.get(info.path or "", "")
            var_changes = {v: c for v, c in var_changes.items() if _uses_var(model_sql, v)}
            tname = table.split(".", 1)[1] if table and table.startswith("raw.") else None
            extract_changes = {t: c for t, c in extract_changes.items() if t == tname}
            entries = [e for e in entries
                       if (info.path and info.path in e["files"])
                       or any(n in e["message"] or any(n in f for f in e["files"]) for n in names)]

        # ---- target nodes
        targets: list[str] = [args.node] if args.node else []
        targets += [table_to_node(g, t) for t in cols["tables"]]
        targets += [path_to_node.get(p) for p in sql_diffs]
        for v in var_changes:
            targets += [path_to_node.get(p) for p, s in sql2.items() if _uses_var(s, v)]
        for t in extract_changes:
            targets += [n for n in g.nodes if n.startswith("task.") and n.endswith(f".extract_{t}")]
        for e in entries:
            targets += [path_to_node.get(f) for f in e["files"]]

        data = {"node": args.node, "compared": "day1 -> day2",
                "column_changes": cols, "sql_diffs": sql_diffs, "var_changes": var_changes,
                "extract_config_changes": extract_changes, "change_log": entries}
        return data, self._observe(data), [t for t in targets if t]

    @staticmethod
    def _observe(d: dict[str, Any]) -> str:
        scope = f" for {d['node']}" if d["node"] else ""
        lines = [f"Day 1 -> day 2 changes{scope}:"]
        cols = d["column_changes"]
        if not (cols["tables"] or cols["tables_added"] or cols["tables_removed"]):
            lines.append("Columns: no column changes.")
        for t, c in cols["tables"].items():
            bits = [f"added {x['column']} {x['type']}" for x in c["added"]]
            bits += [f"dropped {x['column']}" for x in c["dropped"]]
            bits += [f"renamed-like {x['from']} -> {x['to']}" for x in c["renamed_like"]]
            bits += [f"type {x['column']}: {x['from']} -> {x['to']}" for x in c["type_changed"]]
            lines.append(f"Columns {t}: " + "; ".join(bits))
        if cols["tables_added"]:
            lines.append("Tables added: " + ", ".join(cols["tables_added"]))
        if cols["tables_removed"]:
            lines.append("Tables removed: " + ", ".join(cols["tables_removed"]))
        if d["sql_diffs"]:
            for p, diff in d["sql_diffs"].items():
                lines.append(f"SQL diff {p}:\n" + sanitize(diff))
        else:
            lines.append("Model SQL: unchanged.")
        if d["var_changes"]:
            for v, c in d["var_changes"].items():
                lines.append(f"dbt var {v}: {c['before']!r} -> {c['after']!r}")
        else:
            lines.append("dbt vars: unchanged.")
        for t, c in d["extract_config_changes"].items():
            lines.append(f"extract config {t}: {c['before']!r} -> {c['after']!r}")
        if d["change_log"]:
            lines.append("Change log:")
            for e in d["change_log"]:
                lines.append(f"- {e['change_id']} {e['timestamp']} {e['kind']} "
                             f"files={','.join(e['files'])}: {sanitize(e['message'])}")
        else:
            lines.append("Change log: no entries.")
        return "\n".join(lines)
