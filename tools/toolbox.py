"""ToolBox: the executor's only interface to tools.

call() validates the tool name and arguments, runs the tool, bounds the result
size, hashes it, and appends one ledger entry, whether the call succeeded,
failed, or was invalid (invalid calls are what the tool-validity metrics count).
replay() re-runs a ledger entry and checks its result hash.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import datetime, timezone

from pydantic import ValidationError

from tools import impl, schemas
from tools.env import CaseEnv
from tools.ledger import Ledger, canonical, sha256
from tools.sql_templates import TEMPLATES


@dataclass(frozen=True)
class ToolDef:
    name: str
    description: str
    input: type
    fn: object


TOOLS: dict[str, ToolDef] = {t.name: t for t in [
    ToolDef("get_failed_run", "Get the failed run: run id, run date, and every node that errored, failed or was skipped.",
            schemas.GetFailedRunIn, impl.get_failed_run),
    ToolDef("search_task_logs", "Search the orchestrator and dbt task logs of the failed run (or the last successful run) for a string or regex.",
            schemas.SearchTaskLogsIn, impl.search_task_logs),
    ToolDef("query_lineage", "Walk the dbt lineage graph: upstream or downstream nodes with hop distance, the path between two nodes, or a node's blast radius.",
            schemas.QueryLineageIn, impl.query_lineage),
    ToolDef("inspect_schema_config_diff", "Compare the failed run to the last successful run: raw table schema and row counts, model SQL, or orchestrator config.",
            schemas.InspectDiffIn, impl.inspect_schema_config_diff),
    ToolDef("run_readonly_sql", "Run one read-only SQL template against the warehouse. Templates: "
            + "; ".join(f"{k}({', '.join(t.params)}): {t.description}" for k, t in TEMPLATES.items()),
            schemas.RunReadonlySqlIn, impl.run_readonly_sql),
    ToolDef("retrieve_runbook_or_incident", "Search runbooks, component docs and past incident case cards.",
            schemas.RetrieveIn, impl.retrieve_runbook_or_incident),
]}

MAX_RESULT_CHARS = 8000


def _strip_titles(schema):
    if isinstance(schema, dict):
        return {k: _strip_titles(v) for k, v in schema.items() if k != "title"}
    if isinstance(schema, list):
        return [_strip_titles(v) for v in schema]
    return schema


def tool_specs() -> list[dict]:
    """Neutral function-calling specs: name, description, JSON schema of the arguments."""
    return [
        {"name": t.name, "description": t.description, "parameters": _strip_titles(t.input.model_json_schema())}
        for t in TOOLS.values()
    ]


def _bound(result: dict) -> dict:
    """Drop trailing list items until the serialized result fits; mark truncated."""
    while len(canonical(result)) > MAX_RESULT_CHARS:
        lists = [k for k, v in result.items() if isinstance(v, list) and v]
        if not lists:
            break
        longest = max(lists, key=lambda k: len(canonical(result[k])))
        result[longest] = result[longest][:-1]
        if "truncated" in result:
            result["truncated"] = True
    return result


class ToolBox:
    def __init__(self, env: CaseEnv, ledger: Ledger | None = None, retriever=None, sql_timeout_s: float = 5.0):
        self.env, self.ledger, self.retriever, self.sql_timeout_s = env, ledger, retriever, sql_timeout_s

    def _run(self, name: str, args: dict) -> dict:
        tool = TOOLS[name]
        a = tool.input.model_validate(args)
        if name == "run_readonly_sql":
            out = tool.fn(self.env, a, self.sql_timeout_s)
        elif name == "retrieve_runbook_or_incident":
            out = tool.fn(self.env, a, self.retriever)
        else:
            out = tool.fn(self.env, a)
        return _bound(out.model_dump(mode="json"))

    def call(self, name: str, args: dict | None, step: int | None = None) -> dict:
        args = args if isinstance(args, dict) else {}
        record = {
            "ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
            "step": step, "tool": name, "args": args,
            "valid_tool": name in TOOLS, "valid_args": False, "ok": False,
            "error": None, "latency_ms": None, "result_hash": None, "result": None,
        }
        t0 = time.perf_counter()
        if not record["valid_tool"]:
            record["error"] = f"unknown tool {name!r}"
        else:
            try:
                TOOLS[name].input.model_validate(args)
                record["valid_args"] = True
                result = self._run(name, args)
                record.update(ok=True, result=result, result_hash=sha256(result))
            except ValidationError as e:
                record["error"] = "invalid arguments: " + "; ".join(
                    f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors())[:500]
            except (impl.ToolError, TimeoutError) as e:
                record["error"] = str(e)[:500]
            except Exception as e:  # tool bug or warehouse error: record, never crash the agent loop
                record["error"] = f"{type(e).__name__}: {e}"[:500]
        record["latency_ms"] = round((time.perf_counter() - t0) * 1000, 2)
        return self.ledger.append(record) if self.ledger is not None else record

    def replay(self, entry: dict) -> bool:
        """Re-run a successful ledger entry and check the result hash matches."""
        if not entry.get("ok"):
            return False
        return sha256(self._run(entry["tool"], entry["args"])) == entry["result_hash"]
