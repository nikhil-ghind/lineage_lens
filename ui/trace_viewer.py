"""Static HTML trace viewer for the final test runs (the demo interface).

    uv run python -m ui.trace_viewer        writes results/traces/index.html and one page per run and case

Each page shows the alert, every planner step, every ledger observation (tool, arguments, result,
latency, hash), every critic or checker verdict with its five conditions, the released or withheld
diagnosis, and, in a separate box, the hidden label used only for scoring. Everything comes from
run outputs. All run text (logs, documents, model output) is untrusted and HTML-escaped.
"""

from __future__ import annotations

import html
import json
from pathlib import Path

from benchmark.casework import CASES_DIR, load_label
from eval.report_tables import CONFIG_NAMES, CONFIG_ORDER, MODEL_NAMES, latest_runs, load_rows
from eval.grounding import derived_blast_radius
from eval.scorer import score_case
from tools.env import CaseEnv
from tools.ledger import Ledger

REPO = Path(__file__).resolve().parent.parent
OUT = REPO / "results" / "traces"
MAX_RESULT_CHARS = 6000
CONDITION_TEXT = {1: "symptom confirmed by a tool observation", 2: "root cause component identified",
                  3: "causal link traced through lineage", 4: "an alternative tested or ruled out",
                  5: "every claim cites an existing evidence id"}

CSS = """
:root { --bg:#fbfbf9; --fg:#1d1f21; --muted:#5f6368; --card:#ffffff; --line:#dcdcd6; --ok:#1a7f37;
        --bad:#b3261e; --warn:#8a5a00; --code:#f3f3ef; --accent:#2f5d9e; }
@media (prefers-color-scheme: dark) { :root:not([data-theme="light"]) { --bg:#141517; --fg:#e6e6e3;
  --muted:#a0a39f; --card:#1c1d20; --line:#33353a; --ok:#57c26d; --bad:#f2827a; --warn:#e3b25a;
  --code:#24262a; --accent:#8fb3e8; } }
* { box-sizing:border-box; }
body { margin:0; background:var(--bg); color:var(--fg); font:15px/1.5 system-ui,-apple-system,sans-serif; }
main { max-width:1100px; margin:0 auto; padding:24px 16px 64px; }
h1 { font-size:22px; margin:0 0 4px; } h2 { font-size:17px; margin:28px 0 8px; }
.muted { color:var(--muted); } a { color:var(--accent); }
.card { background:var(--card); border:1px solid var(--line); border-radius:8px; padding:12px 14px; margin:10px 0; }
.step { border-left:3px solid var(--line); padding-left:12px; margin:14px 0; }
pre { background:var(--code); padding:10px; border-radius:6px; overflow-x:auto; white-space:pre-wrap;
      word-break:break-word; font:12.5px/1.45 ui-monospace,Menlo,monospace; margin:6px 0; }
.tag { display:inline-block; padding:1px 8px; border-radius:10px; font-size:12px; border:1px solid var(--line); }
.ok { color:var(--ok); } .bad { color:var(--bad); } .warn { color:var(--warn); }
table { border-collapse:collapse; width:100%; font-size:13.5px; }
th, td { border-bottom:1px solid var(--line); padding:6px 8px; text-align:left; vertical-align:top; }
.scroll { overflow-x:auto; }
details > summary { cursor:pointer; }
"""


def esc(x) -> str:
    return html.escape(x if isinstance(x, str) else json.dumps(x, indent=1, sort_keys=True, default=str))


def page(title: str, body: str) -> str:
    return (f"<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
            f"<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\"><title>{esc(title)}</title>"
            f"<style>{CSS}</style></head><body><main>{body}</main></body></html>\n")


def outcome_tag(s: dict) -> str:
    if s["joint_top1"]:
        return '<span class="tag ok">correct</span>'
    if not s["answered"]:
        return '<span class="tag warn">abstained</span>'
    return '<span class="tag bad">wrong</span>'


def render_diagnosis(d: dict | None, heading: str, g=None) -> str:
    if not d:
        return f"<div class='card'><b>{esc(heading)}</b>: none</div>"
    main = "abstain" if d.get("abstain") else f"{d.get('root_cause')} / {d.get('fault_type')}"
    radius = ""
    if g is not None and not d.get("abstain") and d.get("root_cause"):
        br = derived_blast_radius(d["root_cause"], g)
        shown = "root cause not found in the lineage graph" if br is None else (", ".join(sorted(br)) or "none (off-graph root)")
        radius = f"<br>blast radius (derived from the root cause through lineage, not generated): {esc(shown)}"
    return (f"<div class='card'><b>{esc(heading)}</b>: {esc(main)} "
            f"<span class='muted'>confidence {esc(str(d.get('confidence')))}</span>"
            f"<p>{esc(d.get('explanation') or '')}</p>"
            f"<p class='muted'>causal path: {esc(' > '.join(d.get('causal_path') or []))}<br>"
            f"cited: {esc(', '.join(d.get('cited_evidence') or []))}{radius}</p></div>")


def render_judge(j: dict) -> str:
    verdict = "<span class='tag ok'>release</span>" if j.get("release") else "<span class='tag bad'>blocked</span>"
    rows = "".join(
        f"<tr><td>C{esc(str(c.get('id')))}</td><td>{esc(CONDITION_TEXT.get(c.get('id'), ''))}</td>"
        f"<td class='{'ok' if c.get('met') else 'bad'}'>{'met' if c.get('met') else 'not met'}</td>"
        f"<td>{esc(c.get('reason') or '')}</td></tr>" for c in j.get("conditions", []))
    missing = f"<p class='muted'>missing: {esc(j['missing'])}</p>" if j.get("missing") else ""
    table = f"<div class='scroll'><table>{rows}</table></div>" if rows else ""
    return f"<div class='card'><b>Release check, attempt {esc(str(j.get('attempt')))}</b> {verdict}{table}{missing}</div>"


def render_entry(e: dict) -> str:
    status = "" if e.get("ok") else f" <span class='tag bad'>error</span>"
    result = esc(e.get("result") if e.get("ok") else e.get("error"))
    if len(result) > MAX_RESULT_CHARS:
        result = result[:MAX_RESULT_CHARS] + "\n[cut for display]"
    return (f"<div class='card'><b>{esc(e['evidence_id'])}</b> <code>{esc(e['tool'])}</code>{status} "
            f"<span class='muted'>{esc(str(e.get('latency_ms')))} ms, result hash {esc(str(e.get('result_hash'))[:12])}</span>"
            f"<details><summary>arguments</summary><pre>{esc(e.get('args'))}</pre></details>"
            f"<details><summary>result</summary><pre>{result}</pre></details></div>")


def case_page(run_dir: Path, row: dict) -> str:
    cid, config = row["case_id"], row["config"]
    cfg = json.loads((run_dir / "config.json").read_text())
    model = (cfg.get("llm") or {}).get("model", "none")
    s = score_case(row)
    alert = json.loads((CASES_DIR / cid / "visible" / "alert.json").read_text())
    parts = [f"<p><a href='index.html'>All cases</a></p>",
             f"<h1>{esc(cid)}: {esc(CONFIG_NAMES[config])}</h1>",
             f"<p class='muted'>{esc(MODEL_NAMES.get(model, model))}, run {esc(run_dir.name)}, "
             f"freeze {esc(str(cfg.get('frozen_manifest_sha')))}</p><p>Outcome: {outcome_tag(s)}</p>",
             "<h2>Alert</h2>", f"<pre>{esc(alert)}</pre>"]
    led_path = run_dir / "ledgers" / f"{cid}.jsonl"
    entries = {}
    if led_path.exists():
        led = Ledger(led_path)
        entries = {e["evidence_id"]: e for e in led.entries()}
        parts.append(f"<p class='muted'>Evidence ledger: {len(entries)} entries, hash chain "
                     f"{'verified' if led.verify() else 'BROKEN'}.</p>")
    trace = (row.get("extra") or {}).get("trace")
    if trace:
        parts.append("<h2>Investigation</h2>")
        for st in trace:
            plan = st.get("plan") or {}
            hyp = "".join(f"<li>{esc(h.get('component'))} / {esc(h.get('fault_type'))}: "
                          f"<span class='muted'>{esc(h.get('status'))}</span></li>" for h in plan.get("hypotheses") or [])
            block = [f"<div class='step'><b>Step {esc(str(st.get('step')))}</b>"]
            if plan.get("purpose"):
                block.append(f"<p>Planner: {esc(plan['purpose'])}</p>")
            if hyp:
                block.append(f"<ul>{hyp}</ul>")
            if st.get("tool_call") and st["tool_call"] in entries:
                block.append(render_entry(entries[st["tool_call"]]))
            if st.get("judge"):
                block.append(render_judge(st["judge"]))
            parts.append("".join(block) + "</div>")
    elif entries:
        parts.append("<h2>Evidence ledger</h2>" + "".join(render_entry(e) for e in entries.values()))
    if row.get("retrieved") and not trace:
        parts.append("<h2>Retrieved documents (top 5)</h2><pre>" + esc("\n".join(row["retrieved"])) + "</pre>")
    parts.append("<h2>Diagnosis</h2>")
    g = CaseEnv(CASES_DIR / cid / "visible").graph
    parts.append(render_diagnosis(row.get("diagnosis"), "Released", g))
    w = (row.get("extra") or {}).get("withheld")
    if w:
        parts.append(render_diagnosis(w, "Withheld by the release gate", g))
    lab = load_label(CASES_DIR / cid)
    parts.append("<h2>Hidden label (scoring only, never shown to the agent)</h2>"
                 f"<div class='card'>{esc(lab.root_cause)} / {esc(lab.fault_type)}<br>"
                 f"<span class='muted'>gold causal path: {esc(' > '.join(lab.causal_path))}<br>"
                 f"gold blast radius: {esc(', '.join(lab.blast_radius) or 'none (off-graph root)')}</span></div>")
    return page(f"{cid} {config}", "".join(parts))


def main() -> None:
    runs = latest_runs("final_test")
    OUT.mkdir(parents=True, exist_ok=True)
    keys = sorted(runs, key=lambda k: (["none", "gemini-3.8-flash", "qwen3.5:9b"].index(k[1]), CONFIG_ORDER.index(k[0])))
    grid, cases = {}, set()
    for config, model in keys:
        d = runs[(config, model)]
        for row in load_rows(d):
            name = f"{row['case_id']}__{config}__{model.replace(':', '_')}.html"
            (OUT / name).write_text(case_page(d, row))
            grid[(row["case_id"], config, model)] = (name, score_case(row))
            cases.add(row["case_id"])
    head = "".join(f"<th>{esc(CONFIG_NAMES[c].split(' ', 1)[0])}<br><span class='muted'>"
                   f"{esc(MODEL_NAMES.get(m, m).split(' ')[0])}</span></th>" for c, m in keys)
    body_rows = []
    for cid in sorted(cases):
        ft = load_label(CASES_DIR / cid).fault_type
        cells = "".join(
            f"<td><a href='{esc(grid[(cid, c, m)][0])}'>{outcome_tag(grid[(cid, c, m)][1])}</a></td>"
            if (cid, c, m) in grid else "<td></td>" for c, m in keys)
        body_rows.append(f"<tr><td>{esc(cid)}</td><td class='muted'>{esc(ft)}</td>{cells}</tr>")
    legend = "".join(f"<li>{esc(CONFIG_NAMES[c])}, {esc(MODEL_NAMES.get(m, m))}</li>" for c, m in keys)
    index = page("LineageLens traces", (
        "<h1>LineageLens test traces</h1><p class='muted'>20 held-out test cases. Each cell links to the full "
        "trace for that case and configuration.</p>"
        f"<div class='scroll'><table><tr><th>Case</th><th>Fault type</th>{head}</tr>{''.join(body_rows)}</table></div>"
        f"<h2>Columns</h2><ul>{legend}</ul>"))
    (OUT / "index.html").write_text(index)
    print(f"wrote {len(grid)} trace pages and {(OUT / 'index.html').relative_to(REPO)}")


if __name__ == "__main__":
    main()
