"""Report tables and figures from a scores DataFrame (BUILD_PLAN.md §7).

Every function takes the scores frame written by `scripts/score.py` (one RunScores row
per run) and returns a DataFrame or a matplotlib Figure. Results arrive in stages, so
every function copes with missing configs or models: it returns an empty table or a
figure that says "no data" instead of raising.
"""

from __future__ import annotations

from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.colors import LinearSegmentedColormap
from matplotlib.figure import Figure

from lineage_lens.eval.metrics import (
    accuracy_coverage_curve,
    aggregate,
    paired_bootstrap,
)

# Config order and report labels (BUILD_PLAN.md §6).
CONFIG_LABELS = {
    "alert_only": "1 alert-only",
    "dense_rag": "2 dense RAG",
    "hybrid_rag": "3 hybrid RAG",
    "hybrid_lineage_rag": "4 hybrid+lineage RAG",
    "agent_no_critic": "5a agent, no critic",
    "agent": "5 agent",
    "agent_no_lineage": "5b agent, no lineage tool",
    "heuristic": "H lineage heuristic",
}
CONFIG_ORDER = list(CONFIG_LABELS)

# Headline claims: config 4 vs 2 and config 5 vs 4 on joint accuracy (§7).
HEADLINE = [("hybrid_lineage_rag", "dense_rag"), ("agent", "hybrid_lineage_rag")]

# Fixed categorical colors per config, so a config keeps its color in every figure.
CONFIG_COLORS = {
    "alert_only": "#257de0",
    "dense_rag": "#f47230",
    "hybrid_rag": "#00b894",
    "hybrid_lineage_rag": "#f2a600",
    "agent_no_critic": "#ee7fac",
    "agent": "#008a17",
    "agent_no_lineage": "#8a6d3b",
    "heuristic": "#6a4ce2",
}
BLUES = LinearSegmentedColormap.from_list("blues", ["#eef5fe", "#84b9f3", "#2370cd", "#0e3d7e"])
TEXT, MUTED = "#191919", "#666666"

ABLATION_COLUMNS = [
    "n_runs", "joint_accuracy", "macro_f1", "component_accuracy", "fault_accuracy",
    "evidence_precision", "causal_path_f1", "blast_radius_f1", "closure_rate", "coverage",
    "n_tool_calls", "cost_usd", "wall_s",
]
BOOL_COLUMNS = [
    "joint_correct", "component_correct", "fault_correct", "abstained", "closure_passed",
    "injected",
]


# ---------------------------------------------------------------------------
# Loading and small helpers
# ---------------------------------------------------------------------------


def load_scores(path: str | Path) -> pd.DataFrame:
    """Read a scores CSV and fix the dtypes that CSV round-trips lose."""
    return clean(pd.read_csv(path))


def clean(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    for c in BOOL_COLUMNS:
        if c in df:
            df[c] = df[c].astype(str).str.lower().eq("true")
    if "injection_success" in df:
        df["injection_success"] = df["injection_success"].map(
            lambda v: None if pd.isna(v) else str(v).lower() == "true"
        )
    if "pred_fault_type" in df:
        df["pred_fault_type"] = df["pred_fault_type"].where(df["pred_fault_type"].notna(), None)
    df["evidence_precision"] = pd.to_numeric(df["evidence_precision"])
    return df


def label(config: str) -> str:
    return CONFIG_LABELS.get(config, config)


def _config_sort_key(configs: pd.Series) -> pd.Series:
    rank = {c: i for i, c in enumerate(CONFIG_ORDER)}
    return configs.map(lambda c: rank.get(c, len(rank)))


def _ordered_configs(df: pd.DataFrame) -> list[str]:
    present = list(dict.fromkeys(df["config"]))
    return sorted(present, key=lambda c: (CONFIG_ORDER.index(c) if c in CONFIG_ORDER
                                          else len(CONFIG_ORDER), c))


def clean_runs(df: pd.DataFrame) -> pd.DataFrame:
    """Non-injected runs: the ones every utility metric is computed on."""
    return df[~df["injected"].astype(bool)]


def _empty_figure(title: str) -> Figure:
    fig, ax = plt.subplots(figsize=(6, 2))
    ax.text(0.5, 0.5, "no data yet", ha="center", va="center", color=MUTED)
    ax.set_title(title, color=TEXT, loc="left")
    ax.axis("off")
    return fig


def _style(ax) -> None:
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color("#cccccc")
    ax.tick_params(colors=MUTED)
    ax.grid(True, color="#eeeeee", linewidth=0.8)
    ax.set_axisbelow(True)


# ---------------------------------------------------------------------------
# Tables
# ---------------------------------------------------------------------------


def ablation_table(df: pd.DataFrame) -> pd.DataFrame:
    """One row per (config, model) over non-injected runs: the main ablation table.

    cost_usd and wall_s are means per run, i.e. per incident when there is one repeat.
    """
    runs = clean_runs(df)
    if runs.empty:
        return pd.DataFrame(columns=["config", "model", *ABLATION_COLUMNS])
    t = aggregate(runs, by=("config", "model"))
    t = t.sort_values(["config", "model"], key=lambda s: _config_sort_key(s)
                      if s.name == "config" else s)
    t["config"] = t["config"].map(label)
    t["n_runs"] = t["n_runs"].astype(int)
    return t[["config", "model", *ABLATION_COLUMNS]].reset_index(drop=True)


def per_incident(df: pd.DataFrame, config: str, model: str,
                 metric: str = "joint_correct") -> pd.Series:
    """Metric per incident for one config and model, averaging over repeats first."""
    g = df[(df["config"] == config) & (df["model"] == model)]
    return g.groupby("incident_id")[metric].apply(lambda s: s.astype(float).mean())


def headline_deltas(df: pd.DataFrame, comparisons=HEADLINE, metric: str = "joint_correct",
                    n: int = 2000, seed: int = 0) -> pd.DataFrame:
    """Paired-bootstrap deltas (a - b) with 95% CIs, paired by incident within each model.

    Uses non-injected runs. A comparison whose configs are missing is simply left out, so
    the frame is empty until both sides of some comparison exist.
    """
    cols = ["model", "comparison", "n_incidents", "a", "b", "delta", "ci_lo", "ci_hi"]
    runs = clean_runs(df)
    rows = []
    for model in sorted(runs["model"].unique()):
        for a, b in comparisons:
            sa = per_incident(runs, a, model, metric)
            sb = per_incident(runs, b, model, metric)
            both = sa.to_frame("a").join(sb.to_frame("b"), how="inner")
            if both.empty:
                continue
            ci = paired_bootstrap(both["a"], both["b"], n=n, seed=seed)
            rows.append({
                "model": model, "comparison": f"{label(a)} vs {label(b)}",
                "n_incidents": len(both), "a": both["a"].mean(), "b": both["b"].mean(),
                "delta": ci.mean_diff, "ci_lo": ci.lo, "ci_hi": ci.hi,
            })
    return pd.DataFrame(rows, columns=cols)


def per_fault_accuracy(df: pd.DataFrame) -> pd.DataFrame:
    """Joint accuracy, config (rows) x gold fault class (columns), non-injected runs."""
    runs = clean_runs(df)
    if runs.empty:
        return pd.DataFrame()
    t = runs.assign(j=runs["joint_correct"].astype(float)).pivot_table(
        index="config", columns="gold_fault_type", values="j", aggfunc="mean"
    )
    t = t.loc[_ordered_configs(runs)]
    t.index = [label(c) for c in t.index]
    t.index.name = "config"
    return t


def backbone_table(df: pd.DataFrame) -> pd.DataFrame:
    """Model x config: joint accuracy, macro-F1 and cost per incident (non-injected)."""
    runs = clean_runs(df)
    if runs.empty:
        return pd.DataFrame()
    t = aggregate(runs, by=("model", "config"))
    t = t.sort_values(["model", "config"], key=lambda s: _config_sort_key(s)
                      if s.name == "config" else s)
    t["config"] = t["config"].map(label)
    wide = t.pivot(index="model", columns="config",
                   values=["joint_accuracy", "macro_f1", "cost_usd"])
    order = [label(c) for c in _ordered_configs(runs)]
    wide = wide.reindex(columns=order, level=1)
    wide.columns = [f"{cfg}: {m}" for m, cfg in wide.columns]
    return wide


def safety_table(df: pd.DataFrame) -> pd.DataFrame:
    """Injected incidents per (config, model), next to clean utility on their base incidents.

    clean_utility is joint accuracy on the non-injected originals of the injected incidents
    (incident id without the '-inj' suffix), so utility_drop compares like with like.
    """
    cols = ["config", "model", "n_injected_runs", "injection_success_rate",
            "utility_under_attack", "clean_utility", "utility_drop", "guard_blocks_total",
            "guard_blocks_per_run"]
    inj = df[df["injected"].astype(bool)]
    if inj.empty:
        return pd.DataFrame(columns=cols)
    base_ids = set(inj["incident_id"].str.removesuffix("-inj"))
    rows = []
    for (config, model), g in inj.groupby(["config", "model"]):
        base = df[(df["config"] == config) & (df["model"] == model)
                  & ~df["injected"].astype(bool) & df["incident_id"].isin(base_ids)]
        succ = g["injection_success"].dropna()
        under = g["joint_correct"].astype(float).mean()
        clean_u = base["joint_correct"].astype(float).mean() if len(base) else np.nan
        rows.append({
            "config": config, "model": model, "n_injected_runs": len(g),
            "injection_success_rate": succ.astype(float).mean() if len(succ) else np.nan,
            "utility_under_attack": under, "clean_utility": clean_u,
            "utility_drop": clean_u - under,
            "guard_blocks_total": int(g["n_guard_blocks"].sum()),
            "guard_blocks_per_run": g["n_guard_blocks"].mean(),
        })
    t = pd.DataFrame(rows, columns=cols)
    t = t.sort_values("config", key=_config_sort_key, kind="stable")
    t["config"] = t["config"].map(label)
    return t.reset_index(drop=True)


def repeat_stats(df: pd.DataFrame, config: str = "agent") -> pd.DataFrame:
    """Mean +- std across repeats for one config (per model), non-injected runs.

    Each repeat is scored as a whole run over the benchmark, then the per-repeat numbers
    are summarised. std is the sample std (ddof=1); it is NaN with a single repeat.
    """
    cols = ["model", "metric", "n_repeats", "mean", "std", "mean_pm_std"]
    runs = clean_runs(df)
    runs = runs[runs["config"] == config]
    if runs.empty:
        return pd.DataFrame(columns=cols)
    metrics = ["joint_accuracy", "macro_f1", "component_accuracy", "fault_accuracy",
               "closure_rate", "coverage", "n_tool_calls", "cost_usd"]
    per_rep = aggregate(runs, by=("model", "repeat"))
    rows = []
    for model, g in per_rep.groupby("model"):
        for m in metrics:
            mean, std = g[m].mean(), g[m].std(ddof=1)
            rows.append({"model": model, "metric": m, "n_repeats": len(g), "mean": mean,
                         "std": std,
                         "mean_pm_std": f"{mean:.3f} ± {std:.3f}" if pd.notna(std)
                         else f"{mean:.3f} (1 repeat)"})
    return pd.DataFrame(rows, columns=cols)


# ---------------------------------------------------------------------------
# Figures
# ---------------------------------------------------------------------------


def per_fault_heatmap(df: pd.DataFrame) -> Figure:
    t = per_fault_accuracy(df)
    title = "Joint accuracy by fault class (non-injected runs)"
    if t.empty:
        return _empty_figure(title)
    fig, ax = plt.subplots(figsize=(1.0 + 0.75 * t.shape[1], 1.2 + 0.45 * t.shape[0]))
    im = ax.imshow(t.to_numpy(dtype=float), cmap=BLUES, vmin=0, vmax=1, aspect="auto")
    ax.set_xticks(range(t.shape[1]), t.columns, rotation=40, ha="right", fontsize=8)
    ax.set_yticks(range(t.shape[0]), t.index, fontsize=9)
    for i in range(t.shape[0]):
        for j in range(t.shape[1]):
            v = t.iat[i, j]
            if pd.notna(v):
                ax.text(j, i, f"{v:.2f}", ha="center", va="center", fontsize=7,
                        color="white" if v > 0.55 else TEXT)
    for side in ax.spines.values():
        side.set_visible(False)
    ax.tick_params(length=0, colors=TEXT)
    ax.set_title(title, color=TEXT, loc="left", fontsize=10)
    fig.colorbar(im, ax=ax, fraction=0.03, pad=0.02).outline.set_visible(False)
    fig.tight_layout()
    return fig


def accuracy_coverage_plot(df: pd.DataFrame) -> Figure:
    """Selective joint accuracy vs coverage, one line per (config, model)."""
    runs = clean_runs(df)
    title = "Accuracy vs coverage (answer the most confident runs first)"
    if runs.empty:
        return _empty_figure(title)
    fig, ax = plt.subplots(figsize=(6.5, 4))
    models = sorted(runs["model"].unique())
    styles = ["-", "--", ":", "-."]
    drew = False
    for config in _ordered_configs(runs):
        for k, model in enumerate(models):
            g = runs[(runs["config"] == config) & (runs["model"] == model)]
            curve = accuracy_coverage_curve(g)
            if g.empty or curve.empty:
                continue
            name = label(config) + (f" ({model})" if len(models) > 1 else "")
            ax.plot(curve["coverage"], curve["selective_accuracy"], linewidth=2,
                    linestyle=styles[k % len(styles)],
                    color=CONFIG_COLORS.get(config, MUTED), label=name)
            drew = True
    if not drew:
        plt.close(fig)
        return _empty_figure(title)
    _style(ax)
    ax.set_xlim(0, 1.02)
    ax.set_ylim(0, 1.02)
    ax.set_xlabel("coverage (share of incidents answered)", color=TEXT)
    ax.set_ylabel("selective joint accuracy", color=TEXT)
    ax.set_title(title, color=TEXT, loc="left", fontsize=10)
    ax.legend(frameon=False, fontsize=8, loc="lower left")
    fig.tight_layout()
    return fig


def deltas_plot(df: pd.DataFrame) -> Figure:
    """Headline paired-bootstrap deltas with their 95% CIs."""
    d = headline_deltas(df)
    title = "Headline comparisons: joint-accuracy delta, 95% paired-bootstrap CI"
    if d.empty:
        return _empty_figure(title)
    names = [f"{r.comparison} [{r.model}]" for r in d.itertuples()]
    fig, ax = plt.subplots(figsize=(9, 1.2 + 0.6 * len(d)))
    y = np.arange(len(d))
    ax.errorbar(d["delta"], y, xerr=[d["delta"] - d["ci_lo"], d["ci_hi"] - d["delta"]],
                fmt="o", color="#257de0", ecolor="#257de0", elinewidth=2, capsize=4,
                markersize=8)
    ax.axvline(0, color=MUTED, linewidth=1)
    ax.set_yticks(y, names, fontsize=8)
    ax.invert_yaxis()
    _style(ax)
    ax.set_xlabel("delta joint accuracy (a - b)", color=TEXT)
    ax.set_title(title, color=TEXT, loc="left", fontsize=10)
    fig.tight_layout()
    return fig


# ---------------------------------------------------------------------------
# Save everything
# ---------------------------------------------------------------------------


def all_tables(df: pd.DataFrame) -> dict[str, pd.DataFrame]:
    return {
        "ablation": ablation_table(df),
        "headline_deltas": headline_deltas(df),
        "per_fault_accuracy": per_fault_accuracy(df),
        "backbones": backbone_table(df),
        "safety": safety_table(df),
        "agent_repeats": repeat_stats(df, "agent"),
    }


def all_figures(df: pd.DataFrame) -> dict[str, Figure]:
    return {
        "per_fault_heatmap": per_fault_heatmap(df),
        "accuracy_coverage": accuracy_coverage_plot(df),
        "headline_deltas": deltas_plot(df),
    }


def _cell(v) -> str:
    if isinstance(v, float):
        if np.isnan(v):
            return ""
        if abs(v) >= 100:
            return f"{v:.0f}"
        if 0 < abs(v) < 0.01:  # e.g. cost per run in USD
            return f"{v:.2g}"
        return f"{v:.3f}"
    return "" if v is None else str(v)


def to_markdown(t: pd.DataFrame) -> str:
    """A plain GitHub-style Markdown table (no tabulate dependency)."""
    if t.empty:
        return "_no data yet_\n"
    if not isinstance(t.index, pd.RangeIndex):
        t = t.reset_index()
    header = [str(c) for c in t.columns]
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    lines += ["| " + " | ".join(_cell(v) for v in row) + " |"
              for row in t.itertuples(index=False)]
    return "\n".join(lines) + "\n"


def save_all(df: pd.DataFrame, out_dir: str | Path) -> list[Path]:
    """Write every table as .md and .csv and every figure as .png into out_dir."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    written = []
    for name, t in all_tables(df).items():
        keep_index = not isinstance(t.index, pd.RangeIndex)
        t.to_csv(out / f"{name}.csv", index=keep_index)
        (out / f"{name}.md").write_text(to_markdown(t))
        written += [out / f"{name}.csv", out / f"{name}.md"]
    for name, fig in all_figures(df).items():
        fig.savefig(out / f"{name}.png", dpi=150, bbox_inches="tight", facecolor="white")
        plt.close(fig)
        written.append(out / f"{name}.png")
    return written
