"""The diagnosis every configuration must return (configs 1 to 5c and the baseline)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

FaultType = Literal["schema_drift", "null_rate_spike", "duplicate_delivery", "late_partition", "join_fanout", "config_error"]


class Candidate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    component: str
    fault_type: FaultType
    confidence: float = Field(ge=0, le=1)


class Diagnosis(BaseModel):
    model_config = ConfigDict(extra="forbid")
    abstain: bool
    root_cause: str | None = Field(description="Component that caused the failure: a dbt node name such as raw.orders or stg_orders, or orchestrator.run_config for orchestrator configuration.")
    fault_type: FaultType | None
    confidence: float = Field(ge=0, le=1)
    candidates: list[Candidate] = Field(max_length=3, description="Up to three ranked hypotheses, most likely first.")
    causal_path: list[str] = Field(description="Components from the root cause to the failing node.")
    cited_evidence: list[str] = Field(description="Ids of the documents or evidence entries the diagnosis relies on.")
    explanation: str


def diagnosis_json_schema() -> dict:
    """JSON schema for constrained decoding: every key required, nulls allowed where the model allows them."""
    def strip(o):
        if isinstance(o, dict):
            return {k: strip(v) for k, v in o.items() if k not in ("title", "default")}
        if isinstance(o, list):
            return [strip(v) for v in o]
        return o
    schema = strip(Diagnosis.model_json_schema())
    schema["required"] = list(schema["properties"])
    for d in schema.get("$defs", {}).values():
        d["required"] = list(d["properties"])
    return schema
