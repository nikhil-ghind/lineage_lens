"""Small helpers shared by the simulator: simulated clock and log writer (workspace_format.md §2-3)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

DAYS = {1: "2026-03-01", 2: "2026-03-02"}


def ts(day: int, hh: int, mm: int = 0, ss: int = 0) -> datetime:
    """Timezone-aware UTC timestamp on simulated day `day`."""
    return datetime.fromisoformat(DAYS[day]).replace(tzinfo=UTC, hour=hh, minute=mm, second=ss)


def zfmt(t: datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


class LogWriter:
    """Writes `<ts> <LEVEL> [<node>] <message>` lines, advancing 1 second per line."""

    def __init__(self, path: Path, start: datetime):
        self.path = path
        self.t = start
        self.lines: list[str] = []
        self.times: dict[str, datetime] = {}  # node -> time of its last WARN/ERROR line

    def __call__(self, level: str, node: str, msg: str) -> datetime:
        msg = " ".join(str(msg).split())  # messages are single-line
        at = self.t
        self.lines.append(f"{zfmt(at)} {level} [{node}] {msg}")
        if level != "INFO":
            self.times[node] = at
        self.t += timedelta(seconds=1)
        return at

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text("\n".join(self.lines) + "\n")
