"""LineageLens viewer for saved runs (A21, §5.10).

Launch:  streamlit run src/lineage_lens/ui/app.py
Paths come from LINEAGE_LENS_RESULTS_DIR / LINEAGE_LENS_SCORES / LINEAGE_LENS_WORKSPACE
or the sidebar, defaulting to the test fixtures.
"""

from __future__ import annotations

from pathlib import Path

import streamlit as st

from lineage_lens.ui import data

st.set_page_config(page_title="LineageLens", layout="wide")


def investigation_page(results_dir: str, workspace_dir: str) -> None:
    st.header("Investigation")
    runs = data.list_runs(results_dir)
    if not runs:
        st.warning(f"No RunTrace JSON files found under {results_dir}")
        return
    root = Path(results_dir)
    choice = st.selectbox("Run file", runs, format_func=lambda p: str(p.relative_to(root)))
    trace = data.load_run(choice)
    d = trace.diagnosis

    st.caption(f"{trace.run_uid} | incident {trace.incident_id} | config {trace.config} | "
               f"model {trace.model} | repeat {trace.repeat}")
    if trace.error:
        st.error(f"Run error: {trace.error}")

    st.subheader("Alert")
    a = trace.alert
    st.markdown(f"**{a.signal}** on `{a.failing_node}` (run `{a.run_id}`, {a.timestamp})")
    st.code(a.message, language=None)

    reason = data.abstention_reason(trace)
    if reason:
        st.warning(f"Abstained: {reason}")

    st.subheader("Tool-call trace")
    for row in data.step_rows(trace):
        title = f"Step {row['index']}: {row['action'] or '(no planner action)'}"
        with st.expander(title, expanded=False):
            if row["thought"]:
                st.markdown(f"**Thought:** {row['thought']}")
            if row["args"] is not None:
                st.markdown("**Args**")
                st.json(row["args"])
            if row["observation"] is not None:
                ok = "ok" if row["ok"] else "FAILED"
                st.markdown(f"**Observation** (`{row['evidence_id']}`, {ok})")
                st.code(row["observation"], language=None)
            if row["critic"] is not None:
                st.markdown(f"**Critic:** passed={row['critic'].passed}, "
                            f"missing={row['critic'].missing}")
            if row["error"]:
                st.error(row["error"])

    st.subheader("Evidence ledger")
    rows = data.ledger_rows(trace)
    if rows:
        st.dataframe(rows, width='stretch', hide_index=True)
    else:
        st.info("Ledger is empty.")

    st.subheader("Lineage around the causal path")
    graph = data.load_graph(workspace_dir, trace.incident_id)
    if graph is None:
        st.info(f"No manifest.json under {workspace_dir}/observable; lineage not shown.")
    else:
        st.graphviz_chart(data.lineage_dot(graph, trace))
        st.caption("Red: root cause. Orange: causal path. Double border: alerted node.")

    col1, col2 = st.columns(2)
    with col1:
        st.subheader("Alternatives ruled out")
        if d.alternatives_ruled_out:
            st.dataframe([r.model_dump() for r in d.alternatives_ruled_out],
                         width='stretch', hide_index=True)
        else:
            st.info("None.")
    with col2:
        st.subheader("Closure checklist")
        closure = data.last_closure(trace)
        if closure is None:
            st.info("No critic step in this run.")
        else:
            for cond, ok in sorted(closure.conditions.items()):
                st.markdown(f"{'[x]' if ok else '[ ]'} **{cond}**")
            st.markdown(f"Passed: **{closure.passed}**"
                        + (f" (missing: {', '.join(closure.missing)})" if closure.missing else ""))

    st.subheader("Final diagnosis")
    st.json(d.model_dump(mode="json"))


def results_page(scores_path: str) -> None:
    st.header("Results")
    if not Path(scores_path).is_file():
        st.warning(f"scores.csv not found: {scores_path}")
        return
    df = data.load_scores(scores_path)
    st.caption(f"{len(df)} scored runs from {scores_path}")

    st.subheader("Ablation table")
    st.dataframe(data.ablation_table(df), width='stretch', hide_index=True)

    st.subheader("Joint accuracy per fault class")
    st.bar_chart(data.per_fault_accuracy(df), stack=False)

    st.subheader("Accuracy vs coverage")
    curve = data.accuracy_coverage(df)
    if curve.empty:
        st.info("No answered runs.")
    else:
        st.line_chart(curve, x="coverage", y="accuracy", color="series")

    st.subheader("Cost and latency")
    st.dataframe(data.cost_latency_table(df), width='stretch', hide_index=True)


def main() -> None:
    defaults = data.default_paths()
    with st.sidebar:
        st.title("LineageLens")
        page = st.radio("Page", ["Investigation", "Results"])
        results_dir = st.text_input("Results directory", defaults["results_dir"])
        workspace_dir = st.text_input(
            "Workspace directory (a workspaces/ root or one workspace)", defaults["workspace"])
        scores_path = st.text_input("scores.csv", defaults["scores"])
    if page == "Investigation":
        investigation_page(results_dir, workspace_dir)
    else:
        results_page(scores_path)


main()
