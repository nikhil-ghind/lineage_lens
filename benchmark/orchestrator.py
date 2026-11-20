"""Simulated daily orchestrator (stands in for Airflow).

A DAG run has a scheduled time and a run config. The orchestrator resolves the
logical run date from the config, ingests the landed CSVs, runs `dbt build`
with that run date, and writes two task logs:

  orchestrator.log  task states, resolved config, ingest row counts
  dbt_build.log     dbt's own console output, re-timestamped onto the run clock

Timestamps are synthetic and deterministic (derived from the scheduled time),
so the logs line up with the alert regardless of when the benchmark is built.
"""

from __future__ import annotations

import copy
import csv
import json
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

from benchmark.pipeline import BuildResult, build

DEFAULT_RUN_CONFIG = {
    "dag_id": "{project}_daily",
    "schedule": "0 2 * * *",
    # Logical run date = scheduled date + offset. A daily 02:00 run processes yesterday.
    "run_date_offset_days": -1,
    "dbt_command": "build",
    "dbt_target": "dev",
    "landing_dir": "landing/{project}",
    # "all", or an explicit list of raw tables to reload on each run.
    "ingest_tables": "all",
    "retries": 0,
    "owner": "data-platform",
}


def default_run_config(project: str) -> dict:
    cfg = copy.deepcopy(DEFAULT_RUN_CONFIG)
    cfg["dag_id"] = cfg["dag_id"].format(project=project)
    cfg["landing_dir"] = cfg["landing_dir"].format(project=project)
    return cfg


def resolve_run_date(run_config: dict, scheduled_at: datetime) -> date:
    return scheduled_at.date() + timedelta(days=int(run_config["run_date_offset_days"]))


def scheduled_for(run_date: date) -> datetime:
    """The scheduled time of the run that (with a correct config) processes run_date."""
    return datetime.combine(run_date + timedelta(days=1), datetime.min.time()) + timedelta(hours=2)


@dataclass
class OrchestratedRun:
    result: BuildResult
    run_id: str
    scheduled_at: datetime
    run_date: date
    finished_at: datetime


def _ts(t: datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


_DBT_TIME = re.compile(r"^(\d\d):(\d\d):(\d\d)")


def _retime_dbt_output(stdout: str, start: datetime) -> tuple[str, datetime]:
    """Replace dbt's wall-clock HH:MM:SS prefixes with times on the synthetic run clock."""
    lines = stdout.splitlines()
    first = None
    out = []
    last = start
    for line in lines:
        m = _DBT_TIME.match(line)
        if m:
            secs = int(m[1]) * 3600 + int(m[2]) * 60 + int(m[3])
            if first is None:
                first = secs
            delta = (secs - first) % 86400
            last = start + timedelta(seconds=delta)
            line = _ts(last) + line[8:]
        out.append(line)
    return "\n".join(out) + "\n", last


def _csv_shape(path: Path) -> tuple[list[str], int]:
    with path.open(newline="") as f:
        reader = csv.reader(f)
        header = next(reader)
        n = sum(1 for _ in reader)
    return header, n


def orchestrate(
    project: str,
    project_dir: Path,
    data_dir: Path,
    work_dir: Path,
    run_config: dict,
    scheduled_at: datetime,
    fresh: bool,
) -> OrchestratedRun:
    """Run one DAG run end to end. Logs go to work_dir/logs_out/."""
    work_dir = Path(work_dir)
    log_dir = work_dir / "logs_out"
    log_dir.mkdir(parents=True, exist_ok=True)
    dag = run_config["dag_id"]
    run_id = f"{dag}__{_ts(scheduled_at)}"
    run_date = resolve_run_date(run_config, scheduled_at)
    run_vars = {"run_date": run_date.isoformat()}

    t = scheduled_at
    log = [
        f"{_ts(t)} INFO  dag={dag} run_id={run_id} state=started",
        f"{_ts(t)} INFO  config schedule=\"{run_config['schedule']}\" "
        f"run_date_offset_days={run_config['run_date_offset_days']} resolved run_date={run_date.isoformat()}",
        f"{_ts(t)} INFO  worker=worker-1 pool=default slots=4",
        f"{_ts(t)} INFO  task=ingest_raw state=running landing_dir={run_config['landing_dir']}",
    ]
    wanted = run_config.get("ingest_tables", "all")
    tables = None if wanted == "all" else list(wanted)
    for csv_path in sorted(Path(data_dir).glob("*.csv")):
        if tables is not None and csv_path.stem not in tables:
            continue
        t += timedelta(seconds=1)
        header, n = _csv_shape(csv_path)
        log.append(
            f"{_ts(t)} INFO  task=ingest_raw loaded table=raw.{csv_path.stem} rows={n} "
            f"columns={','.join(header)} file={csv_path.name}"
        )
    t += timedelta(seconds=1)
    log.append(f"{_ts(t)} INFO  task=ingest_raw state=success")
    t += timedelta(seconds=1)
    log.append(
        f"{_ts(t)} INFO  task=dbt_build state=running "
        f"command=\"dbt {run_config['dbt_command']} --target {run_config['dbt_target']} --vars '{json.dumps(run_vars)}'\""
    )

    result = build(project, data_dir, work_dir, project_dir=project_dir, run_vars=run_vars, fresh=fresh,
                   ingest_tables=tables)
    dbt_log, t_end = _retime_dbt_output(result.stdout, t)
    (log_dir / "dbt_build.log").write_text(dbt_log)

    t = t_end + timedelta(seconds=1)
    if result.returncode == 0:
        log.append(f"{_ts(t)} INFO  task=dbt_build state=success exit_code=0")
        log.append(f"{_ts(t)} INFO  dag={dag} run_id={run_id} state=success")
    else:
        log.append(
            f"{_ts(t)} ERROR task=dbt_build state=failed exit_code={result.returncode} "
            f"errors={len(result.errored)} skipped={len(result.skipped)} see=dbt_build.log"
        )
        log.append(f"{_ts(t)} ERROR dag={dag} run_id={run_id} state=failed")
    (log_dir / "orchestrator.log").write_text("\n".join(log) + "\n")
    return OrchestratedRun(result, run_id, scheduled_at, run_date, t)
