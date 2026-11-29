"""Seeded raw-data generator driven by a pipeline's generator.yaml (workspace_format.md §11)."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import yaml

from lineage_lens.schemas import PipelineSpec, RawTableSpec

Row = dict[str, Any]


def load_pipeline_spec(path: Path) -> PipelineSpec:
    """Load a PipelineSpec from `generator.yaml` (or from a pipeline dir containing it)."""
    path = Path(path)
    if path.is_dir():
        path = path / "generator.yaml"
    return PipelineSpec.model_validate(yaml.safe_load(path.read_text()))


@dataclass
class GeneratorState:
    """Carries the last generated id of each table across days."""

    last_id: dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"last_id": dict(self.last_id)}

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "GeneratorState":
        return cls(last_id={k: int(v) for k, v in d.get("last_id", {}).items()})


def id_column(table: RawTableSpec) -> str | None:
    return next((c.name for c in table.columns if c.kind == "id"), None)


def generate_table(
    table: RawTableSpec, logical_date: str, rng: np.random.Generator, state: GeneratorState
) -> list[Row]:
    """One day's batch for one table. Updates `state` (id counters)."""
    start = state.last_id.get(table.name, 0)
    id_col = id_column(table)
    rows: list[Row] = []
    for k in range(table.rows_per_day):
        rid = start + k + 1
        row: Row = {}
        for col in table.columns:
            p = col.params
            if col.kind == "id":
                row[col.name] = rid
            elif col.kind == "fk":
                n = state.last_id.get(p["table"], 0)
                if n < 1:
                    raise ValueError(f"fk {table.name}.{col.name}: no ids in {p['table']} yet")
                row[col.name] = int(rng.integers(1, n + 1))
            elif col.kind == "int_range":
                row[col.name] = int(rng.integers(int(p["low"]), int(p["high"]) + 1))
            elif col.kind == "float_range":
                row[col.name] = round(float(rng.uniform(float(p["low"]), float(p["high"]))), 2)
            elif col.kind == "choice":
                values = list(p["values"])
                weights = p.get("weights")
                if weights:
                    w = np.asarray(weights, dtype=float)
                    idx = int(rng.choice(len(values), p=w / w.sum()))
                else:
                    idx = int(rng.integers(0, len(values)))
                row[col.name] = values[idx]
            elif col.kind == "day_date":
                row[col.name] = logical_date
            elif col.kind == "label":
                if id_col is None:
                    raise ValueError(f"label column {table.name}.{col.name} needs an id column")
                row[col.name] = f"{p['prefix']}_{rid:03d}"
            else:  # pragma: no cover - guarded by the pydantic Literal
                raise ValueError(f"unknown column kind {col.kind}")
        rows.append(row)
    if id_col is not None:
        state.last_id[table.name] = start + table.rows_per_day
    return rows


def generate_day(
    spec: PipelineSpec, logical_date: str, rng: np.random.Generator, state: GeneratorState
) -> dict[str, list[Row]]:
    """All raw tables' batches for one day, in load order (so fks see today's parent ids)."""
    return {t.name: generate_table(t, logical_date, rng, state) for t in spec.raw_tables}
