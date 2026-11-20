"""Read-only view of one case's visible/ folder. The only door tools have to case data."""

from __future__ import annotations

import json
from functools import cached_property
from pathlib import Path

import duckdb

from lineage.graph import load_graph


class CaseEnv:
    def __init__(self, visible_dir: Path):
        root = Path(visible_dir).resolve()
        if root.name != "visible" or "hidden" in root.parts:
            raise PermissionError(f"tools may only open a case's visible/ folder, got {root}")
        if not root.is_dir():
            raise FileNotFoundError(root)
        self.root = root

    def path(self, rel: str) -> Path:
        p = (self.root / rel).resolve()
        if not p.is_relative_to(self.root):
            raise PermissionError(f"{rel} escapes the visible folder")
        return p

    def json(self, rel: str):
        return json.loads(self.path(rel).read_text())

    def text(self, rel: str) -> str:
        return self.path(rel).read_text()

    def connect(self) -> duckdb.DuckDBPyConnection:
        """Read-only warehouse connection. Writes raise at the database level."""
        return duckdb.connect(str(self.path("warehouse.duckdb")), read_only=True)

    @cached_property
    def graph(self):
        return load_graph(self.path("manifest.json"))

    @cached_property
    def alert(self) -> dict:
        return self.json("alert.json")
