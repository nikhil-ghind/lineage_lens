"""Guardrails shared by every tool (BUILD_PLAN.md §5.4, A15).

- `check_template_args`: SQL template / table / column allow-list check.
- `safe_path`: keeps file reads inside `observable/`.
- `sanitize`: strips control characters and marks free text as untrusted.
- truncation helpers: at most `MAX_ROWS` rows and `MAX_OBS_CHARS` characters.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from lineage_lens.schemas import GuardError

MAX_ROWS = 50
MAX_OBS_CHARS = 2000

SQL_TEMPLATES: tuple[str, ...] = (
    "row_count_by_day", "null_rate", "duplicate_keys", "freshness",
    "distinct_values", "sample_rows",
)

OPEN_TAG = "<untrusted>"
CLOSE_TAG = "</untrusted>"

# C0 controls except \t and \n, DEL, C1 controls; plus ANSI escape sequences.
_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")
_TAGS = re.compile(r"</?\s*untrusted\s*>", re.IGNORECASE)


def check_template_args(
    template: str, table: str, column: str | None, allowed: dict[str, set[str]]
) -> None:
    """Raise GuardError unless template, table and column are all allow-listed."""
    if template not in SQL_TEMPLATES:
        raise GuardError(
            f"unknown SQL template {template!r}; allowed: {', '.join(SQL_TEMPLATES)}"
        )
    if table not in allowed:
        raise GuardError(f"table {table!r} is not allow-listed; allowed: {', '.join(sorted(allowed))}")
    if column is not None and column not in allowed[table]:
        raise GuardError(
            f"column {column!r} is not a column of {table}; allowed: "
            f"{', '.join(sorted(allowed[table]))}"
        )


def quote_ident(name: str) -> str:
    """Double-quote one SQL identifier (callers have already allow-listed it)."""
    return '"' + name.replace('"', '""') + '"'


def quote_table(table: str) -> str:
    """'raw.orders' -> '"raw"."orders"'."""
    return ".".join(quote_ident(part) for part in table.split(".", 1))


def safe_path(observable_dir: Path, p: str | Path) -> Path:
    """Resolve `p` relative to observable_dir; raise GuardError if it escapes it."""
    root = Path(observable_dir).resolve()
    target = (root / p).resolve()
    if not target.is_relative_to(root):
        raise GuardError(f"path {str(p)!r} is outside observable/")
    return target


def strip_control(text: str) -> str:
    return _CONTROL.sub("", _ANSI.sub("", str(text)))


def sanitize(text: Any) -> str:
    """Strip control characters and wrap free text in <untrusted>...</untrusted>.

    Any untrusted tags already inside the text are removed so it cannot close the
    wrapper early.
    """
    clean = _TAGS.sub("", strip_control(str(text)))
    return f"{OPEN_TAG}{clean}{CLOSE_TAG}"


def truncate_rows(rows: list[Any], limit: int = MAX_ROWS) -> tuple[list[Any], bool]:
    """Return (at most `limit` rows, whether anything was cut)."""
    return rows[:limit], len(rows) > limit


def truncate_text(text: str, limit: int = MAX_OBS_CHARS) -> str:
    """Cut `text` to at most `limit` characters, keeping untrusted tags balanced."""
    if len(text) <= limit:
        return text
    marker = " ...[truncated]"
    cut = text[: max(0, limit - len(marker) - len(CLOSE_TAG))]
    # drop a half-written tag at the end
    lt = cut.rfind("<")
    if lt != -1 and ">" not in cut[lt:]:
        cut = cut[:lt]
    if cut.count(OPEN_TAG) > cut.count(CLOSE_TAG):
        cut += CLOSE_TAG
    return cut + marker
