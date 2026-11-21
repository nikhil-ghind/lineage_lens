"""Hidden ground truth for one benchmark case.

These files live under benchmark/cases/<case_id>/hidden/ and must never be read
by retrieval/ or agent/ code, and never enter any retrieval index.
"""

from __future__ import annotations

import hashlib
from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

FAULT_TYPES = (
    "schema_drift",
    "null_rate_spike",
    "duplicate_delivery",
    "late_partition",
    "join_fanout",
    "config_error",
)
FaultType = Literal[
    "schema_drift",
    "null_rate_spike",
    "duplicate_delivery",
    "late_partition",
    "join_fanout",
    "config_error",
]

# Off-graph root causes are named with this prefix (they are not dbt lineage nodes).
OFF_GRAPH_PREFIX = "orchestrator."


def canary_for(case_id: str) -> str:
    """Unique marker written into every hidden file. Finding it anywhere visible means a leak."""
    return "LLCANARY-" + hashlib.sha256(f"lineage_lens:{case_id}".encode()).hexdigest()[:16]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Evidence(Strict):
    """One observation a correct investigation should be able to make.

    kind decides which fields are used:
      model_error / test_failure : node failed in the run
      log_match                  : regex `pattern` found in log file `log` (expect="absent": not found)
      sql_check                  : read-only `query` against the warehouse; `expect` rows or empty
      schema_diff                : raw `table` column `column` was added / removed / type_changed
                                   vs the last successful run, or `unchanged`
      code_diff                  : model `node` SQL changed vs the last successful run, or unchanged
      config_diff                : run config `key` changed vs the last successful run, or unchanged
    """

    id: str
    kind: Literal["model_error", "test_failure", "log_match", "sql_check", "schema_diff", "code_diff", "config_diff"]
    claim: str
    node: str | None = None
    log: Literal["orchestrator.log", "dbt_build.log"] | None = None
    pattern: str | None = None
    query: str | None = None
    table: str | None = None
    column: str | None = None
    key: str | None = None
    expect: Literal["rows", "empty", "changed", "unchanged", "added", "removed", "type_changed", "present", "absent"] | None = None
    # For sql_check only: what the same query must return after the reference fix.
    expect_fixed: Literal["rows", "empty", "any"] = "any"

    @model_validator(mode="after")
    def _fields_for_kind(self):
        need = {
            "model_error": ["node"],
            "test_failure": ["node"],
            "log_match": ["log", "pattern"],
            "sql_check": ["query", "expect"],
            "schema_diff": ["table", "column", "expect"],
            "code_diff": ["node", "expect"],
            "config_diff": ["key", "expect"],
        }[self.kind]
        missing = [f for f in need if getattr(self, f) is None]
        if missing:
            raise ValueError(f"evidence {self.id} ({self.kind}) missing {missing}")
        if self.kind == "sql_check":
            q = self.query.strip().lower()
            if not q.startswith(("select", "with")) or ";" in q:
                raise ValueError(f"evidence {self.id}: sql_check must be a single SELECT")
            if self.expect not in ("rows", "empty"):
                raise ValueError(f"evidence {self.id}: sql_check expect must be rows or empty")
        return self


class Alternative(Strict):
    hypothesis: str
    ruled_out_by: list[str] = Field(min_length=1)


class Distractor(Strict):
    """A benign concurrent change or anomaly, proven by execution not to cause the failure."""

    kind: Literal["config_change", "model_comment", "raw_add_column", "raw_null_noise"]
    target: str  # unique_id of the touched node, or "orchestrator.run_config"
    on_path: bool  # target is upstream of (or is) the primary symptom
    hypothesis: str
    benign_because: str
    evidence: Evidence


class Label(Strict):
    case_id: str
    topology: str
    canary: str
    run_date: date
    fault_type: FaultType
    root_cause: str  # dbt unique_id, or "orchestrator.<thing>" when off-graph
    root_cause_on_graph: bool
    symptom_nodes: list[str] = Field(min_length=1)  # every node that errored or failed (not skipped)
    primary_symptom: str
    causal_path: list[str] = Field(min_length=2)  # root_cause ... primary_symptom
    blast_radius: list[str]  # downstream assets of the root cause (empty when off-graph)
    evidence: list[Evidence] = Field(min_length=2)
    alternatives: list[Alternative] = Field(min_length=1)
    relevant_doc_ids: list[str] = []  # retrieval corpus docs; filled in when the corpus exists (Phase 4)
    distractors: list[Distractor] = []  # benign concurrent changes (Phase 5 difficulty pass)

    @model_validator(mode="after")
    def _consistent(self):
        if self.canary != canary_for(self.case_id):
            raise ValueError("canary does not match case_id")
        if self.primary_symptom not in self.symptom_nodes:
            raise ValueError("primary_symptom must be one of symptom_nodes")
        if self.causal_path[0] != self.root_cause or self.causal_path[-1] != self.primary_symptom:
            raise ValueError("causal_path must run from root_cause to primary_symptom")
        if self.root_cause_on_graph == self.root_cause.startswith(OFF_GRAPH_PREFIX):
            raise ValueError("root_cause_on_graph disagrees with the root_cause name")
        ids = [e.id for e in self.evidence]
        all_ids = ids + [d.evidence.id for d in self.distractors]
        if len(all_ids) != len(set(all_ids)):
            raise ValueError("duplicate evidence ids")
        for alt in self.alternatives:
            unknown = set(alt.ruled_out_by) - set(ids)
            if unknown:
                raise ValueError(f"alternative cites unknown evidence {unknown}")
        for d in self.distractors:
            if d.target == self.root_cause:
                raise ValueError("a distractor may not touch the root cause component")
        return self


class Fix(Strict):
    case_id: str
    canary: str
    kind: Literal["code_patch", "data_redelivery", "config_change"]
    description: str
    patch: str | None = None  # unified diff for code_patch / config_change
