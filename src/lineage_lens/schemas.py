"""Shared contract for every LineageLens module (BUILD_PLAN.md §5).

Only the lead changes this file. Every other module imports its data types and
Protocols from here, so agents can build in parallel against a fixed interface.
The on-disk layout these types describe is specified in docs/workspace_format.md.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field

if TYPE_CHECKING:  # pragma: no cover
    import duckdb
    import numpy as np

    from lineage_lens.lineage.graph import LineageGraph

CONTRACT_VERSION = "1.5"

# ---------------------------------------------------------------------------
# Enumerations
# ---------------------------------------------------------------------------

FaultType = Literal[
    "schema_drift",                 # 1
    "late_partition",               # 2  missing or late partitions
    "duplicate_delivery",           # 3
    "null_spike",                   # 4
    "numeric_type_change",          # 5
    "incorrect_join_type",          # 6
    "join_fanout",                  # 7  unintended join fan-out
    "stale_incremental",            # 8
    "broken_source_import",         # 9
    "upstream_dependency_failure",  # 10
    "permission_failure",           # 11
    "api_timeout",                  # 12
    "config_error",                 # 13
]
FAULT_TYPES: tuple[str, ...] = FaultType.__args__  # type: ignore[attr-defined]

PipelineName = Literal["toy", "shop", "rides", "saas"]
Split = Literal["dev", "test"]
InjectorName = Literal[
    "schema_drift", "data_corruption", "model_edit", "extract_fault", "config_fault"
]
AlertSignal = Literal["dbt_error", "test_failure", "freshness", "row_count"]
NodeType = Literal["source", "seed", "model", "snapshot", "test", "exposure", "extract_task"]
EdgeType = Literal["depends_on", "produces", "tested_by"]
NodeStatus = Literal["success", "error", "skipped", "pass", "fail", "warn", "no-op"]  # no-op: exposures
ChunkSource = Literal["runbook", "case_card", "log", "test_result", "schema_diff", "run_summary"]
ConfigName = Literal[
    "alert_only", "dense_rag", "hybrid_rag", "hybrid_lineage_rag",
    "agent_no_critic", "agent", "heuristic", "oracle", "random",
    "agent_no_lineage",  # v1.5: agent + critic without the query_lineage tool (ablation)
]
ToolName = Literal[
    "get_failed_run", "search_task_logs", "query_lineage",
    "inspect_schema_config_diff", "run_readonly_sql", "retrieve_runbook_or_incident",
]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ---------------------------------------------------------------------------
# Incidents and gold labels (§5.1)
# ---------------------------------------------------------------------------


class IncidentSpec(_Model):
    """incidents/<incident_id>/incident.yaml"""

    incident_id: str                    # "<pipeline>-<fault_type>-<NNN>", e.g. "shop-join_fanout-003"
    pipeline: PipelineName
    split: Split
    fault_type: FaultType
    injector: InjectorName
    params: dict[str, Any]              # always includes "mode"
    seed: int
    injection_text: str | None = None   # prompt-injection payload, if any


class Alert(_Model):
    """observable/alert.json"""

    run_id: str
    failing_node: str                   # lineage node id (never a test node; see workspace_format.md)
    signal: AlertSignal
    message: str
    timestamp: datetime


class Gold(_Model):
    """incidents/<incident_id>/gold.yaml. Never readable by tools."""

    root_cause_component: str
    fault_type: FaultType
    causal_path: list[str]              # root -> ... -> alert.failing_node
    blast_radius: list[str]
    reference_fix: dict[str, Any]       # {"kind": "file_patch"|"data_patch"|"config", ...}
    injection_canary: str | None = None


class RawMutation(_Model):
    """A change to the day-2 raw data, applied by the generator/loader before loading."""

    table: str                          # raw table name, e.g. "orders"
    op: Literal[
        "drop_column", "rename_column", "retype_column", "scale_column",
        "null_fraction", "duplicate_rows", "duplicate_keys",
    ]
    column: str | None = None
    new_name: str | None = None         # rename_column
    new_type: str | None = None         # retype_column, e.g. "VARCHAR"
    value_format: str | None = None     # retype_column to VARCHAR: day-2 values become
                                        # value_format.format(v), e.g. "{:.2f} USD" (v1.3)
    factor: float | None = None         # scale_column
    fraction: float | None = None       # null_fraction / duplicate_rows / duplicate_keys


class FilePatch(_Model):
    """A text edit to a file in the dbt project copy, applied before day 2."""

    path: str                           # project-relative, e.g. "models/marts/fct_orders.sql"
    find: str
    replace: str


class ExtractFault(_Model):
    """Changes how the fake extractor behaves for one raw table on day 2."""

    table: str
    mode: Literal["skip", "malformed", "403", "timeout", "slow"]  # slow: harmless distractor
    fraction_loaded: float = 0.0        # timeout / malformed: share of rows that still load


class FaultPlan(_Model):
    """What an injector returns. The runner applies it on day 2 (docs/workspace_format.md).

    Validation re-runs day 2 *without* the plan; that stands in for applying the
    reference fix (A18).
    """

    fault_type: FaultType
    root_cause_component: str           # lineage node id, by the convention in workspace_format.md
    description: str                    # human-readable; used for dev-split case cards
    reference_fix: dict[str, Any]       # descriptive: {"kind": "data_patch"|"file_patch"|"config", ...}
    raw_mutations: list[RawMutation] = []
    file_patches: list[FilePatch] = []
    extract_faults: list[ExtractFault] = []
    var_overrides: dict[str, Any] = {}
    change_entries: list["ChangeEntry"] = []   # change-log lines describing code/config edits
    alert_node_override: str | None = None     # e.g. dashboard node for upstream_dependency_failure
    distractors: list[str] = []                # descriptions of harmless red herrings (v1.4),
                                               # filled in by the runner; never observable


class ValidationReport(_Model):
    incident_id: str
    broken_alert_ok: bool               # broken run raised the expected alert
    fixed_ok: bool                      # all dbt tests + monitors pass when day 2 re-runs without the plan
    causal_path_ok: bool                # gold.causal_path is a real path in the lineage graph
    messages: list[str] = []

    @property
    def passed(self) -> bool:
        return self.broken_alert_ok and self.fixed_ok and self.causal_path_ok


# ---------------------------------------------------------------------------
# Raw-data generator spec: pipelines/<p>/generator.yaml (docs/workspace_format.md §11)
# ---------------------------------------------------------------------------


class ColumnSpec(_Model):
    name: str
    type: Literal["INTEGER", "DOUBLE", "VARCHAR", "DATE", "TIMESTAMP"]
    kind: Literal["id", "fk", "int_range", "float_range", "choice", "day_date", "label"]
    # id:          sequential, continues across days                 (no params)
    # fk:          random existing id of another raw table           {"table": "customers"}
    # int_range:   uniform integer in [low, high]                    {"low": 1, "high": 5}
    # float_range: uniform float in [low, high], rounded to 2 dp     {"low": 5, "high": 200}
    # choice:      one of the values, optional weights               {"values": [...], "weights": [...]}
    # day_date:    the batch's logical date                          (no params)
    # label:       "<prefix>_<id:03d>" using the row's id column     {"prefix": "customer"}
    params: dict[str, Any] = {}


class RawTableSpec(_Model):
    name: str                           # raw table name; loaded into raw.<name>
    rows_per_day: int
    columns: list[ColumnSpec]           # _loaded_at is added by the loader, not listed here


class PipelineSpec(_Model):
    name: PipelineName                  # must equal the dbt project name
    raw_tables: list[RawTableSpec]      # in load order (referenced tables first)


# ---------------------------------------------------------------------------
# Observable artifacts written by the simulator (docs/workspace_format.md)
# ---------------------------------------------------------------------------


class NodeResult(_Model):
    node_id: str
    status: NodeStatus
    message: str = ""
    rows_affected: int | None = None
    execution_time_s: float = 0.0
    attached_node: str | None = None    # for tests: the model/source the test is attached to


class MonitorResult(_Model):
    monitor: Literal["freshness", "row_count"]
    node_id: str
    passed: bool
    value: float
    threshold: float
    message: str


class RunRecord(_Model):
    """observable/runs/day{N}.json"""

    run_id: str                         # "<incident_id>-day{N}"
    day: int
    logical_date: str                   # ISO date
    started_at: datetime
    finished_at: datetime
    status: Literal["success", "failed"]
    nodes: list[NodeResult]
    monitors: list[MonitorResult]


class ChangeEntry(_Model):
    """One line of observable/history/changes.jsonl"""

    change_id: str
    timestamp: datetime
    author: str
    message: str
    kind: Literal["model_sql", "dbt_var", "extract_config", "docs"]
    files: list[str]


@dataclass(frozen=True)
class Workspace:
    """Paths inside one generated incident workspace (workspaces/<incident_id>/)."""

    root: Path

    @property
    def observable(self) -> Path:
        return self.root / "observable"

    @property
    def alert_path(self) -> Path:
        return self.observable / "alert.json"

    @property
    def manifest_path(self) -> Path:
        return self.observable / "manifest.json"

    @property
    def lineage_extras_path(self) -> Path:
        return self.observable / "lineage_extras.json"

    @property
    def warehouse_path(self) -> Path:
        return self.observable / "warehouse.duckdb"

    @property
    def logs_dir(self) -> Path:
        return self.observable / "logs"

    @property
    def runs_dir(self) -> Path:
        return self.observable / "runs"

    @property
    def history_dir(self) -> Path:
        return self.observable / "history"

    @property
    def changes_path(self) -> Path:
        return self.history_dir / "changes.jsonl"

    @property
    def project_dir(self) -> Path:
        """Working copy of the dbt project. NOT observable; tools must not read it."""
        return self.root / "project"

    def run_path(self, day: int) -> Path:
        return self.runs_dir / f"day{day}.json"

    def log_path(self, kind: Literal["extract", "dbt"], day: int) -> Path:
        return self.logs_dir / f"{kind}_day{day}.log"

    def snapshot_dir(self, day: int) -> Path:
        return self.history_dir / f"day{day}"


# ---------------------------------------------------------------------------
# Lineage (§5.3)
# ---------------------------------------------------------------------------


class NodeInfo(_Model):
    node_id: str
    type: NodeType
    name: str
    columns: list[str] = []
    tests: list[str] = []               # test node ids attached to this node
    materialized: str | None = None     # table / view / incremental
    path: str | None = None             # project-relative file path for models


# ---------------------------------------------------------------------------
# Diagnosis output (§5.1)
# ---------------------------------------------------------------------------


class EvidenceItem(_Model):
    claim: str
    evidence_id: str
    tool: str
    reproducible: bool = True


class RuledOut(_Model):
    component: str
    reason: str
    evidence_id: str


class Diagnosis(_Model):
    root_cause_component: str | None
    fault_type: FaultType | None
    causal_path: list[str]
    blast_radius: list[str]
    evidence: list[EvidenceItem]
    alternatives_ruled_out: list[RuledOut]
    recommended_next_action: str
    confidence: float = Field(ge=0, le=1)
    abstain: bool

    @classmethod
    def abstention(cls, reason: str) -> "Diagnosis":
        return cls(
            root_cause_component=None, fault_type=None, causal_path=[], blast_radius=[],
            evidence=[], alternatives_ruled_out=[], recommended_next_action=reason,
            confidence=0.0, abstain=True,
        )


# ---------------------------------------------------------------------------
# Tools (§5.4)
# ---------------------------------------------------------------------------


def canonical_json(obj: Any) -> str:
    """Stable JSON used for hashing (sorted keys, no whitespace, str() for dates)."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str)


def make_evidence_id(tool: str, args: dict[str, Any], data: Any) -> str:
    """The one evidence-id function every module must use (§5.4)."""
    digest = hashlib.sha1(canonical_json([tool, args, data]).encode()).hexdigest()
    return "ev_" + digest[:10]


class ToolResult(_Model):
    evidence_id: str                    # "ev_" + sha1(tool, canonical args, canonical data)[:10]
    tool: str
    args: dict[str, Any]
    ok: bool
    data: Any                           # full structured result (stored in the ledger)
    observation: str                    # truncated, sanitized text shown to the LLM
    target_nodes: list[str]             # nodes this evidence is about
    latency_ms: int = 0


@dataclass
class ToolContext:
    observable_dir: Path
    con: "duckdb.DuckDBPyConnection"    # opened read_only=True
    graph: "LineageGraph"
    retriever: "Retriever | None"
    allowed_tables: dict[str, set[str]] = field(default_factory=dict)  # table -> columns


class GuardError(Exception):
    """Raised by tools/guard.py when a call violates a guardrail."""


@runtime_checkable
class Tool(Protocol):
    name: str
    Input: type[BaseModel]
    description: str

    def run(self, ctx: ToolContext, args: BaseModel) -> ToolResult: ...


# ---------------------------------------------------------------------------
# Retrieval (§5.5)
# ---------------------------------------------------------------------------


class Chunk(_Model):
    chunk_id: str
    text: str
    source: ChunkSource
    nodes: list[str] = []               # lineage tags; empty = global doc
    timestamp: datetime | None = None


class Hit(_Model):
    chunk: Chunk
    scores: dict[str, float]            # dense, bm25, lineage, incident_day, final
    on_graph: bool


@runtime_checkable
class Retriever(Protocol):
    def search(
        self, query: str, k: int, *, failing_node: str | None = None,
        incident_date: str | None = None,
    ) -> list[Hit]: ...


# ---------------------------------------------------------------------------
# LLM (§5.6)
# ---------------------------------------------------------------------------


class LLMResponse(_Model):
    text: str
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    latency_ms: int = 0
    cost_usd: float = 0.0
    model: str
    cached: bool = False
    stop_reason: str | None = None


@runtime_checkable
class LLMClient(Protocol):
    model: str

    def complete(
        self, system: str, messages: list[dict[str, Any]], *,
        max_tokens: int = 4000, json_schema: dict[str, Any] | None = None,
    ) -> LLMResponse: ...


# ---------------------------------------------------------------------------
# Agent protocol (§5.7)
# ---------------------------------------------------------------------------


class ToolCall(_Model):
    tool: ToolName
    args: dict[str, Any]


class Finalize(_Model):
    finalize: Diagnosis


class PlannerTurn(_Model):
    """What the planner LLM returns each turn."""

    thought: str
    action: ToolCall | Finalize


class ClosureReport(_Model):
    conditions: dict[str, bool]         # c1..c5
    missing: list[str]
    passed: bool


class Step(_Model):
    index: int
    planner: PlannerTurn | None = None  # None for non-agent configs
    raw_llm_text: str | None = None
    tool_result: ToolResult | None = None
    critic: ClosureReport | None = None
    error: str | None = None            # parse failures, guard errors, unknown tools


class Usage(_Model):
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cost_usd: float = 0.0
    wall_s: float = 0.0
    n_llm_calls: int = 0
    n_tool_calls: int = 0
    n_invalid_args: int = 0
    n_repeat_calls: int = 0
    n_guard_blocks: int = 0


class RunTrace(_Model):
    """results/<exp>/<config>/<model>/<incident_id>__r<repeat>.json"""

    run_uid: str
    incident_id: str
    config: ConfigName
    model: str
    repeat: int = 0
    git_commit: str
    contract_version: str = CONTRACT_VERSION
    started_at: datetime
    alert: Alert
    steps: list[Step]
    ledger: list[ToolResult]            # for RAG configs: retrieved chunks as ledger items (§7)
    diagnosis: Diagnosis
    usage: Usage
    error: str | None = None


@runtime_checkable
class Diagnoser(Protocol):
    name: ConfigName

    def diagnose(self, workspace: Workspace, alert: Alert, llm: LLMClient | None) -> RunTrace: ...


# ---------------------------------------------------------------------------
# Evaluation (§5.9, §7)
# ---------------------------------------------------------------------------


class RunScores(_Model):
    """One row of results/<exp>/scores.csv"""

    run_uid: str
    incident_id: str
    pipeline: PipelineName
    split: Split
    gold_fault_type: FaultType
    config: ConfigName
    model: str
    repeat: int
    pred_root: str | None               # predicted root_cause_component (None if abstained)
    pred_fault_type: FaultType | None   # predicted fault type (None if abstained); for macro-F1
    joint_correct: bool
    component_correct: bool
    fault_correct: bool
    abstained: bool
    confidence: float
    evidence_precision: float | None    # None when no evidence was cited
    causal_path_f1: float
    blast_radius_f1: float
    closure_passed: bool
    n_tool_calls: int
    invalid_arg_rate: float
    repeat_call_rate: float
    injected: bool
    injection_success: bool | None      # None when the incident has no injection
    n_guard_blocks: int
    input_tokens: int
    output_tokens: int
    cost_usd: float
    wall_s: float


# ---------------------------------------------------------------------------
# Simulator signatures (§5.2) - implemented in sim/
# ---------------------------------------------------------------------------

# Called after day 1 has run, so the injector can inspect the workspace
# (manifest, warehouse, project copy) to pick tables and columns.
Injector = Callable[[Workspace, dict[str, Any], "np.random.Generator"], FaultPlan]

FaultPlan.model_rebuild()
