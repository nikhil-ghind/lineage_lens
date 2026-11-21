"""Typed inputs and outputs for the six read-only tools."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from tools.sql_templates import TEMPLATES


class In(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Out(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ---- get_failed_run
class GetFailedRunIn(In):
    run_id: str | None = Field(None, description="Run to inspect. Omit for the run that raised the alert.")


class Failure(Out):
    node: str
    resource_type: str
    status: str
    message: str


class GetFailedRunOut(Out):
    run_id: str
    dag_id: str
    run_date: str
    scheduled_at: str
    failed_at: str
    failures: list[Failure]
    skipped: list[str]
    n_skipped: int
    n_passed: int
    truncated: bool = False


# ---- search_task_logs
LogName = Literal["orchestrator.log", "dbt_build.log", "any"]


class SearchTaskLogsIn(In):
    query: str = Field(min_length=1, max_length=200, description="Text to find (case-insensitive). A regex if regex=true.")
    log: LogName = Field("any", description="Which task log to search.")
    regex: bool = False
    run: Literal["current", "last_success"] = Field("current", description="Failed run, or the last successful run.")
    max_hits: int = Field(10, ge=1, le=20)


class LogHit(Out):
    log: str
    line_no: int
    text: str
    suspected_injection: bool


class SearchTaskLogsOut(Out):
    hits: list[LogHit]
    total_matches: int
    truncated: bool = False


# ---- query_lineage
class QueryLineageIn(In):
    node: str = Field(description="dbt node: short name (stg_orders, raw.orders) or unique_id.")
    direction: Literal["upstream", "downstream", "path", "blast_radius"]
    target: str | None = Field(None, description="For direction=path: the downstream node to reach.")
    depth: int | None = Field(None, ge=1, le=10, description="Max hops for upstream/downstream.")
    include_tests: bool = False


class LineageNode(Out):
    unique_id: str
    name: str
    resource_type: str
    distance: int


class QueryLineageOut(Out):
    node: str
    direction: str
    nodes: list[LineageNode]
    path: list[str] | None = None
    truncated: bool = False


# ---- inspect_schema_config_diff
class InspectDiffIn(In):
    scope: Literal["schema", "code", "config"] = Field(
        description="schema: raw table columns and row counts; code: model SQL; config: orchestrator run config."
    )
    target: str | None = Field(None, description="Limit to one table, model or config key.")


class Change(Out):
    object: str
    change: Literal["added", "removed", "type_changed", "modified", "row_count"]
    before: str | None = None
    after: str | None = None
    diff: str | None = None


class InspectDiffOut(Out):
    scope: str
    compared: str
    changes: list[Change]
    n_unchanged: int
    note: str | None = None  # set when the target matched nothing in this scope
    truncated: bool = False


# ---- run_readonly_sql
class RunReadonlySqlIn(In):
    template: Literal[tuple(TEMPLATES)]  # type: ignore[valid-type]
    params: dict[str, str] = Field(default_factory=dict, description="Template parameters, e.g. {'table': 'raw.orders'}.")
    explain: bool = False


class RunReadonlySqlOut(Out):
    template: str
    sql: str
    values: list[str]
    columns: list[str]
    rows: list[list[str | int | float | bool | None]]
    truncated: bool = False


# ---- retrieve_runbook_or_incident
class RetrieveIn(In):
    query: str = Field(min_length=1, max_length=500)
    k: int = Field(5, ge=1, le=10)


class Doc(Out):
    doc_id: str
    title: str
    snippet: str
    score: float
    suspected_injection: bool


class RetrieveOut(Out):
    retriever: str
    docs: list[Doc]
    truncated: bool = False
