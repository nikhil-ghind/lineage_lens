"""search_task_logs: case-insensitive substring search over the extract and dbt logs."""

from __future__ import annotations

import re
from typing import Any

from pydantic import Field

from lineage_lens.schemas import ToolContext
from lineage_lens.tools.base import BaseTool, ToolInput
from lineage_lens.tools.guard import safe_path, sanitize

CONTEXT_LINES = 2
_LINE = re.compile(r"^(\S+) (INFO|WARN|ERROR) \[([^\]]+)\] ?(.*)$")
_FILE = re.compile(r"^(extract|dbt)_day(\d+)\.log$")


def parse_line(line: str) -> dict[str, str] | None:
    m = _LINE.match(line)
    if not m:
        return None
    return {"timestamp": m[1], "level": m[2], "node": m[3], "message": m[4]}


class SearchTaskLogs(BaseTool):
    name = "search_task_logs"
    description = (
        "Case-insensitive substring search over the extract and dbt logs "
        "(e.g. 'FAIL', 'ERROR', '403', 'timeout', a column name). Optional filters: "
        "node (exact lineage node id in the log line) and day (1 or 2). "
        "Returns matching lines with 2 lines of context either side."
    )

    class Input(ToolInput):
        query: str = Field(min_length=1)
        node: str | None = None
        day: int | None = Field(default=None, ge=1, le=2)
        max_hits: int = Field(default=20, ge=1, le=50)

    def _run(self, ctx: ToolContext, args: Input) -> tuple[Any, str, list[str]]:
        logs_dir = safe_path(ctx.observable_dir, "logs")
        files = []
        for p in sorted(logs_dir.glob("*.log")) if logs_dir.is_dir() else []:
            m = _FILE.match(p.name)
            if m and (args.day is None or int(m[2]) == args.day):
                files.append((p.name, int(m[2])))
        # extract runs before dbt within a day
        files.sort(key=lambda f: (f[1], 0 if f[0].startswith("extract") else 1))

        needle = args.query.lower()
        hits: list[dict[str, Any]] = []
        total = 0
        for fname, day in files:
            lines = safe_path(ctx.observable_dir, f"logs/{fname}").read_text().splitlines()
            for i, line in enumerate(lines):
                parsed = parse_line(line)
                if args.node is not None and (parsed is None or parsed["node"] != args.node):
                    continue
                if needle not in line.lower():
                    continue
                total += 1
                if len(hits) >= args.max_hits:
                    continue
                lo, hi = max(0, i - CONTEXT_LINES), min(len(lines), i + CONTEXT_LINES + 1)
                hits.append({
                    "file": f"logs/{fname}", "day": day, "line_no": i + 1, "line": line,
                    "node": parsed["node"] if parsed else None,
                    "level": parsed["level"] if parsed else None,
                    "context_before": lines[lo:i], "context_after": lines[i + 1:hi],
                })

        data = {"query": args.query, "total_matches": total, "returned": len(hits),
                "files_searched": [f"logs/{f}" for f, _ in files], "hits": hits}

        head = f"{total} matching log lines for {args.query!r}"
        if args.node:
            head += f" on node {args.node}"
        if args.day:
            head += f" on day {args.day}"
        if total > len(hits):
            head += f" (showing first {len(hits)})"
        parts = [head + "."]
        for h in hits:
            block = h["context_before"] + [">> " + h["line"]] + h["context_after"]
            parts.append(f"{h['file']}:{h['line_no']}\n" + sanitize("\n".join(block)))

        targets: list[str] = []
        for h in hits:
            node = h["node"]
            if node and node in ctx.graph:
                targets.append(node)
                if ctx.graph.node(node).type == "test":
                    targets += ctx.graph.upstream(node, depth=1)  # attached model/source
        if args.node and args.node in ctx.graph:
            targets.append(args.node)
        return data, "\n".join(parts), targets
