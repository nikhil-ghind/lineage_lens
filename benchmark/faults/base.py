"""Shared pieces for fault injectors.

A Workspace is one pipeline deployment state: landed data, dbt project code and
orchestrator run config. Injectors mutate a copy of the clean workspace; fixes
mutate a copy of the broken one.

Every injector module exposes:
  FAULT_TYPE                  one of benchmark.label.FAULT_TYPES
  inject(ws, params)          break the workspace
  fix(ws, clean, params)      apply the reference fix; returns (fix_kind, description)
  describe(params, run_date)  ground truth parts: root_cause, evidence, alternatives, assertions
  targets(params)             workspace-relative files the injector is allowed to change
Node names inside describe() are short names; casework resolves them to unique_ids.
"""

from __future__ import annotations

import csv
import json
import shutil
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Workspace:
    root: Path

    @property
    def data_dir(self) -> Path:
        return self.root / "data"

    @property
    def project_dir(self) -> Path:
        return self.root / "project"

    @property
    def config_path(self) -> Path:
        return self.root / "run_config.json"

    def run_config(self) -> dict:
        return json.loads(self.config_path.read_text())

    def write_run_config(self, cfg: dict) -> None:
        self.config_path.write_text(json.dumps(cfg, indent=2, sort_keys=True) + "\n")

    def copy_to(self, dest: Path) -> "Workspace":
        shutil.copytree(self.root, dest)
        return Workspace(Path(dest))

    def files(self) -> dict[str, bytes]:
        """workspace-relative path -> content, for diffing."""
        return {
            str(p.relative_to(self.root)): p.read_bytes()
            for p in sorted(self.root.rglob("*"))
            if p.is_file() and "__pycache__" not in p.parts
        }


def read_csv(path: Path) -> tuple[list[str], list[list[str]]]:
    with path.open(newline="") as f:
        rows = list(csv.reader(f))
    return rows[0], rows[1:]


def write_csv(path: Path, header: list[str], rows: list[list[str]]) -> None:
    with path.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


def edit_once(path: Path, find: str, replace: str) -> None:
    """Replace exactly one occurrence of `find`; fail loudly otherwise."""
    text = path.read_text()
    n = text.count(find)
    if n != 1:
        raise ValueError(f"{path.name}: expected exactly one {find!r}, found {n}")
    path.write_text(text.replace(find, replace))


def model_path(ws: Workspace, model: str) -> Path:
    matches = list((ws.project_dir / "models").rglob(f"{model}.sql"))
    if len(matches) != 1:
        raise FileNotFoundError(f"model {model} matched {len(matches)} files")
    return matches[0]


def model_relpath(model: str, layer: str) -> str:
    return f"project/models/{layer}/{model}.sql"


def restore_file(ws: Workspace, clean: Workspace, rel: str) -> None:
    shutil.copyfile(clean.root / rel, ws.root / rel)
