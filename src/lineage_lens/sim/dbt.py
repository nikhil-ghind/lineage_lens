"""Run `dbt build`, turn run_results.json into NodeResults, normalize the manifest (§2, §3, §5)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from lineage_lens.schemas import NodeResult
from lineage_lens.sim.common import LogWriter, ts, zfmt

DBT = str(Path(sys.executable).with_name("dbt"))


class DbtError(RuntimeError):
    """dbt produced no run_results.json (e.g. the project failed to parse)."""


def run_dbt(project: Path, db: Path, logical_date: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """`dbt build` with only `logical_date` passed as a var. Returns (run_results, manifest)."""
    target = project / "target"
    for name in ("run_results.json", "manifest.json"):
        (target / name).unlink(missing_ok=True)
    env = {
        **os.environ,
        "LL_DUCKDB_PATH": str(db),
        "DBT_SEND_ANONYMOUS_USAGE_STATS": "false",
        "DBT_PARTIAL_PARSE": "false",
    }
    proc = subprocess.run(
        [DBT, "build", "--project-dir", str(project), "--profiles-dir", str(project),
         "--vars", json.dumps({"logical_date": logical_date}), "--quiet"],
        env=env, capture_output=True, text=True, check=False,
    )
    rr, mf = target / "run_results.json", target / "manifest.json"
    if not rr.exists() or not mf.exists():
        raise DbtError(f"dbt build produced no results:\n{proc.stdout}\n{proc.stderr}")
    return json.loads(rr.read_text()), json.loads(mf.read_text())


def _clean(msg: str | None, project: Path) -> str:
    msg = (msg or "").replace(str(project.resolve()), "project").replace(str(project), "project")
    return " ".join(msg.split())


def _stable_order(results: list[dict[str, Any]], manifest: dict[str, Any]) -> list[dict[str, Any]]:
    """Topological order of the manifest (lexicographic tie-break); unknown ids last."""
    import networkx as nx

    g = nx.DiGraph()
    for section in ("nodes", "exposures", "sources"):
        for uid, node in manifest.get(section, {}).items():
            g.add_node(uid)
            for dep in (node.get("depends_on") or {}).get("nodes", []):
                g.add_edge(dep, uid)
    rank = {uid: i for i, uid in enumerate(nx.lexicographical_topological_sort(g))}
    return sorted(results, key=lambda r: (rank.get(r["unique_id"], len(rank)), r["unique_id"]))


def node_results(
    run_results: dict[str, Any], manifest: dict[str, Any], log: LogWriter, project: Path,
) -> list[NodeResult]:
    """One NodeResult per run_results entry; writes the dbt log lines (§3).

    Results are put in a fixed order first: dbt reports skipped nodes in a
    nondeterministic order after an upstream failure, which would otherwise change the
    logs, run records and evidence ids between identical builds.
    """
    out = []
    for r in _stable_order(run_results["results"], manifest):
        uid = r["unique_id"]
        node = (manifest.get("nodes", {}).get(uid)
                or manifest.get("exposures", {}).get(uid)
                or manifest.get("sources", {}).get(uid) or {})
        rtype = node.get("resource_type", uid.split(".")[0])
        name = node.get("name", uid)
        attached = node.get("attached_node") if rtype == "test" else None
        msg = _clean(r.get("message"), project)
        status = r["status"]
        rows = (r.get("adapter_response") or {}).get("rows_affected")
        log("INFO", uid, f"START {rtype} {name}")
        if status == "success":
            log("INFO", uid, f"OK {msg or 'done'}")
        elif status == "pass":
            log("INFO", uid, "PASS")
        elif status == "no-op":
            log("INFO", uid, "OK no-op")
        elif status in ("fail", "warn"):
            log("ERROR" if status == "fail" else "WARN", uid, f"{status.upper()} {msg}")
        elif status == "skipped":
            log("WARN", uid, f"SKIP {msg or 'upstream failure'}")
        else:
            status = "error"
            log("ERROR", uid, f"ERROR {msg}")
        out.append(NodeResult(node_id=uid, status=status, message=msg, rows_affected=rows,
                              execution_time_s=0.0, attached_node=attached))
    return out


def normalize_manifest(manifest: dict[str, Any], run_id: str, project: Path) -> dict[str, Any]:
    """Drop run-specific timestamps/ids and absolute paths so the same seed gives identical files."""
    meta = manifest.setdefault("metadata", {})
    meta["generated_at"] = zfmt(ts(2, 6))
    meta["invocation_id"] = run_id
    meta.pop("invocation_started_at", None)
    meta.pop("run_started_at", None)
    roots = sorted({str(project.resolve()), str(project)}, key=len, reverse=True)

    def scrub(obj: Any) -> Any:
        if isinstance(obj, dict):
            return {k: (0 if k == "created_at" else scrub(v)) for k, v in obj.items()}
        if isinstance(obj, list):
            return [scrub(v) for v in obj]
        if isinstance(obj, str):
            for root in roots:
                obj = obj.replace(root, "project")
            return obj
        return obj

    return scrub(manifest)
