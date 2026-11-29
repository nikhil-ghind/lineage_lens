"""Common wrapper: argument validation, error capture, evidence ids, truncation."""

from __future__ import annotations

import datetime as dt
import json
import time
from decimal import Decimal
from typing import Any, ClassVar

from pydantic import BaseModel, ConfigDict, ValidationError

from lineage_lens.schemas import GuardError, ToolContext, ToolResult, make_evidence_id
from lineage_lens.tools.guard import strip_control, truncate_text


class ToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ToolError(Exception):
    """A readable, non-guard failure (unknown node, missing run, ...)."""


class BaseTool:
    name: ClassVar[str]
    description: ClassVar[str]
    Input: ClassVar[type[BaseModel]]

    def run(self, ctx: ToolContext, args: BaseModel | dict[str, Any] | None) -> ToolResult:
        """Never raises: every failure becomes ok=False with data={"error", "guard_block"}."""
        t0 = time.perf_counter()
        if isinstance(args, BaseModel):
            raw = args.model_dump(mode="json")
        else:
            raw = dict(args or {})
        try:
            parsed = args if isinstance(args, self.Input) else self.Input.model_validate(raw)
            canon = parsed.model_dump(mode="json")
        except ValidationError as e:
            msgs = "; ".join(
                f"{'.'.join(map(str, err['loc'])) or 'args'}: {err['msg']}" for err in e.errors()
            )
            return self._fail(raw, f"invalid arguments: {msgs}", False, t0)
        try:
            data, observation, targets = self._run(ctx, parsed)
        except GuardError as e:
            return self._fail(canon, f"blocked by guard: {e}", True, t0)
        except ToolError as e:
            return self._fail(canon, str(e), False, t0)
        except Exception as e:  # noqa: BLE001 - tools must never raise to the caller
            return self._fail(canon, f"{type(e).__name__}: {e}", False, t0)
        data = jsonable(data)
        return ToolResult(
            evidence_id=make_evidence_id(self.name, canon, data),
            tool=self.name, args=canon, ok=True, data=data,
            observation=truncate_text(observation),
            target_nodes=sorted(dict.fromkeys(t for t in targets if t)),
            latency_ms=_ms(t0),
        )

    def _run(self, ctx: ToolContext, args: Any) -> tuple[Any, str, list[str]]:
        raise NotImplementedError

    def _fail(self, args: dict[str, Any], error: str, guard: bool, t0: float) -> ToolResult:
        error = strip_control(error)
        data = {"error": error, "guard_block": guard}
        return ToolResult(
            evidence_id=make_evidence_id(self.name, args, data), tool=self.name,
            args=jsonable(args), ok=False, data=data,
            observation=truncate_text(f"ERROR ({self.name}): {error}"),
            target_nodes=[], latency_ms=_ms(t0),
        )


def _ms(t0: float) -> int:
    return int((time.perf_counter() - t0) * 1000)


def jsonable(obj: Any) -> Any:
    """Convert DuckDB/py values (dates, decimals, sets) into plain JSON types."""
    if isinstance(obj, dict):
        return {str(k): jsonable(v) for k, v in obj.items()}
    if isinstance(obj, list | tuple | set):
        items = [jsonable(v) for v in obj]
        return sorted(items, key=json.dumps) if isinstance(obj, set) else items
    if isinstance(obj, Decimal):
        return float(obj)
    if isinstance(obj, dt.datetime | dt.date | dt.time):
        return obj.isoformat()
    if isinstance(obj, float | int | str | bool) or obj is None:
        return obj
    return str(obj)
