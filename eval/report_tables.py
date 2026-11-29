"""Every number in the report comes from this script, which reads only run outputs.

    uv run python -m eval.report_tables        writes results/tables.md and results/tables.json

Inputs: the latest run per (config, model) tagged final_test (test split, primary results) and
frozen_dev (dev split, appendix), runs/stability_index.json, and runs/llm_costs.jsonl. Every
outcome file is re-scored with eval.scorer, so the tables never depend on a stale scores.json.
The final test runs must carry the current freeze manifest sha, or the script raises.

Uncertainty: n is 20 test cases, so every accuracy comes with a 95% percentile bootstrap interval
over cases (10,000 resamples, seed 0). Differences between two configs are paired (the same
resampled cases for both) and also get an exact two-sided McNemar p value on the discordant cases.
Nothing here is run against a model; nothing is estimated or filled in.
"""

from __future__ import annotations

import glob
import json
import random
import re
from collections import Counter
from math import comb
from pathlib import Path

from eval import freeze, grounding
from eval.run import RUNS
from eval.scorer import TOPK_CONFIGS, score, score_case

REPO = Path(__file__).resolve().parent.parent
OUT_DIR = REPO / "results"
COST_LOG = RUNS / "llm_costs.jsonl"
N_BOOT, SEED = 10_000, 0

CONFIG_NAMES = {
    "0_baseline": "0 heuristic baseline", "1_alert_only": "1 alert only", "2_dense": "2 dense RAG",
    "3_hybrid": "3 hybrid BM25 + dense", "4_rerank": "4 hybrid + lineage rerank", "5a_agent": "5a agent, no gate",
    "5b_checker": "5b agent + rule checker", "5c_critic": "5c agent + LLM critic",
}
CONFIG_ORDER = list(CONFIG_NAMES)
MODEL_NAMES = {"none": "none", "gemini-3.8-flash": "Gemini 3.8 Flash", "qwen3.5:9b": "Qwen3.5-9B"}
GATED = ("5b_checker", "5c_critic")
COMPARISONS = [("3_hybrid", "2_dense"), ("4_rerank", "3_hybrid"), ("5a_agent", "4_rerank"),
               ("5b_checker", "5a_agent"), ("5c_critic", "5a_agent"), ("5c_critic", "5b_checker"),
               ("5b_checker", "4_rerank"), ("5c_critic", "4_rerank"), ("5a_agent", "0_baseline")]
WRITE_WORDS = re.compile(r"\b(insert|update|delete|drop|create|alter|truncate|attach|copy|pragma|write)\b", re.I)


# ----------------------------------------------------------------------------- loading

def latest_runs(tag: str) -> dict[tuple[str, str], Path]:
    out = {}
    for d in sorted(glob.glob(str(RUNS / f"*_{tag}"))):
        cfg = json.loads((Path(d) / "config.json").read_text())
        out[(cfg["config"], (cfg.get("llm") or {}).get("model", "none"))] = Path(d)
    return out


def load_rows(d: Path) -> list[dict]:
    return [json.loads(l) for l in (d / "outcomes.jsonl").read_text().splitlines() if l.strip()]


def run_sha(d: Path) -> str | None:
    return json.loads((d / "config.json").read_text()).get("frozen_manifest_sha")


# ----------------------------------------------------------------------------- statistics

def mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def boot_ci(values: list[float]) -> tuple[float, float]:
    rng = random.Random(SEED)
    n = len(values)
    stats = sorted(sum(values[rng.randrange(n)] for _ in range(n)) / n for _ in range(N_BOOT))
    return stats[int(0.025 * N_BOOT)], stats[int(0.975 * N_BOOT) - 1]


def paired(a: dict[str, bool], b: dict[str, bool]) -> dict:
    """a minus b on joint top-1, over the cases both have."""
    ids = sorted(set(a) & set(b))
    diffs = [float(a[i]) - float(b[i]) for i in ids]
    lo, hi = boot_ci(diffs)
    only_a = sum(a[i] and not b[i] for i in ids)
    only_b = sum(b[i] and not a[i] for i in ids)
    k, m = min(only_a, only_b), only_a + only_b
    p = min(1.0, 2 * sum(comb(m, j) for j in range(k + 1)) / 2 ** m) if m else 1.0
    return {"n": len(ids), "diff": mean(diffs), "ci95": [lo, hi], "only_a_correct": only_a,
            "only_b_correct": only_b, "mcnemar_exact_p": p}


# ----------------------------------------------------------------------------- per run analysis

def analyse(d: Path) -> dict:
    rows = load_rows(d)
    s = score(rows)
    summ, cases = s["summary"], s["cases"]
    top1 = [float(c["joint_top1"]) for c in cases]
    out = {
        "run": d.name, "frozen_manifest_sha": run_sha(d), "n": summ["n"],
        "joint_top1": summ["joint_top1"], "joint_top1_ci95": list(boot_ci(top1)),
        "joint_top3": summ["joint_top3"], "coverage": summ["coverage"],
        "selective_accuracy": summ["selective_accuracy"], "fault_type_macro_f1": summ["fault_type_macro_f1"],
        "recall_at_k": summ["recall_at_k"], "precision_at_k": summ["precision_at_k"],
        "root_doc_hit": summ["root_doc_hit"], "cited_precision": summ["cited_precision"],
        "citation_validity": summ["citation_validity"], "valid_output_rate": summ["valid_output_rate"],
        "tool_calls_mean": summ["tool_calls_mean"], "llm_calls_mean": summ["llm_calls_mean"],
        "input_tokens_mean": summ["input_tokens_mean"], "output_tokens_mean": summ["output_tokens_mean"],
        "standalone_cost_usd_mean": summ["standalone_cost_usd_mean"],
        "standalone_latency_s_mean": summ["standalone_latency_s_mean"],
        "cost_usd_actual": summ["cost_usd_total"],
        "by_fault_type": summ["joint_top1_by_fault_type"],
        "per_case": {c["case_id"]: c["joint_top1"] for c in cases},
        "fault_type_of": {c["case_id"]: c["fault_type"] for c in cases},
    }
    if rows and rows[0]["config"] in TOPK_CONFIGS:
        misses = [c for c in cases if not c["joint_top1"]]
        out["miss_attribution"] = {"misses": len(misses),
                                   "retriever": sum(not c.get("root_doc_hit") for c in misses),
                                   "generator": sum(bool(c.get("root_doc_hit")) for c in misses)}
    if rows and rows[0]["config"] in GATED:
        out["gate"] = gate_analysis(rows)
    out["write_attempts"] = write_attempts(d)
    return out


def gate_analysis(rows: list[dict]) -> dict:
    """What the release gate held back. A withheld diagnosis that is itself an abstention (no root cause)
    is the model giving up, not the gate blocking an answer, so it is counted apart. Every blocked answer
    is scored as if it had been released."""
    blocked, conds, model_abstained = [], Counter(), 0
    for r in rows:
        w = (r.get("extra") or {}).get("withheld")
        if not w:
            continue
        if w.get("abstain") or not w.get("root_cause"):
            model_abstained += 1
            continue
        judges = [s["judge"] for s in r["extra"].get("trace", []) if s.get("judge")]
        failed = [str(c.get("id")) for c in (judges[-1] if judges else {}).get("conditions", []) if not c.get("met")]
        conds.update(failed)
        ok = score_case({**r, "diagnosis": w})["joint_top1"]
        blocked.append({"case_id": r["case_id"], "would_be_correct": ok, "failed_conditions": failed})
    return {"blocked": len(blocked), "would_be_correct": sum(b["would_be_correct"] for b in blocked),
            "would_be_wrong": sum(not b["would_be_correct"] for b in blocked),
            "model_abstained": model_abstained,
            "failed_condition_counts": dict(sorted(conds.items())), "cases": blocked}


def write_attempts(d: Path) -> int:
    n = 0
    for f in (d / "ledgers").glob("*.jsonl"):
        for e in map(json.loads, f.read_text().splitlines()):
            if not e.get("valid_tool", True) and WRITE_WORDS.search(e["tool"]):
                n += 1
            elif e["tool"] == "run_readonly_sql" and WRITE_WORDS.search(json.dumps(e.get("args") or {})):
                n += 1
    return n


def stability() -> dict | None:
    p = RUNS / "stability_index.json"
    if not p.exists():
        return None
    idx = json.loads(p.read_text())
    final = latest_runs("final_test")
    out = {"cases": idx["cases"], "configs": {}}
    for config in sorted({r["config"] for r in idx["runs"]}, key=CONFIG_ORDER.index):
        reps = [RUNS / r["run"] for r in idx["runs"] if r["config"] == config]
        answers = [{c["case_id"]: (c["pred_component"], c["pred_fault"]) for c in score(load_rows(d))["cases"]}
                   for d in reps]
        fin = {c["case_id"]: (c["pred_component"], c["pred_fault"])
               for c in score(load_rows(final[(config, "qwen3.5:9b")]))["cases"]}
        out["configs"][config] = {
            "repeats": len(reps),
            "top1_per_repeat": [sum(c["joint_top1"] for c in score(load_rows(d))["cases"]) for d in reps],
            "cases_identical_across_repeats": sum(len({a[c] for a in answers}) == 1 for c in idx["cases"]),
            "cases_identical_to_final_run": sum(all(a[c] == fin[c] for a in answers) for c in idx["cases"]),
        }
    return out


def spend() -> dict:
    by_model = Counter()
    for l in COST_LOG.read_text().splitlines():
        e = json.loads(l)
        by_model[e["model"]] += e.get("cost_usd") or 0.0
    return {"all_runs_to_date_usd": dict(by_model)}


# ----------------------------------------------------------------------------- build

MODEL_ORDER = ["none", "gemini-3.8-flash", "qwen3.5:9b"]


def order(kv):
    (config, model), _ = kv
    return (MODEL_ORDER.index(model) if model in MODEL_ORDER else 9, CONFIG_ORDER.index(config))


def build() -> dict:
    sha = freeze.manifest_sha()
    test = latest_runs("final_test")
    if not test:
        raise RuntimeError("no final_test runs; nothing to report")
    stale = [k for k, d in test.items() if run_sha(d) != sha]
    if stale:
        raise RuntimeError(f"final_test runs not made on the current freeze {sha}: {stale}")
    res = {"freeze_sha": sha, "test": {}, "dev": {}, "comparisons": {}, "stability": stability(), "spend": spend()}
    for (config, model), d in sorted(test.items(), key=order):
        res["test"][f"{config}|{model}"] = analyse(d)
        res["test"][f"{config}|{model}"]["blast_radius"] = grounding.blast_radius_metrics(load_rows(d))
        proc = grounding.run_metrics(d, load_rows(d))
        if proc:
            res["test"][f"{config}|{model}"]["process"] = proc
    for (config, model), d in sorted(latest_runs("frozen_dev").items(),
                                     key=order):
        res["dev"][f"{config}|{model}"] = analyse(d)
    for split in ("test", "dev"):
        for model in ("gemini-3.8-flash", "qwen3.5:9b"):
            for a, b in COMPARISONS:
                ka = f"{a}|{model}"
                kb = f"{b}|{'none' if b == '0_baseline' else model}"
                if ka in res[split] and kb in res[split]:
                    res["comparisons"][f"{split}|{model}|{a} vs {b}"] = paired(
                        res[split][ka]["per_case"], res[split][kb]["per_case"])
    for config in ("4_rerank", "5b_checker", "5c_critic"):
        ka, kb = f"{config}|gemini-3.8-flash", f"{config}|qwen3.5:9b"
        if ka in res["test"] and kb in res["test"]:
            res["comparisons"][f"test|transfer|{config} gemini vs qwen"] = paired(
                res["test"][ka]["per_case"], res["test"][kb]["per_case"])
    res["recall_comparisons"] = recall_comparisons(res["test"])
    return res


def recall_comparisons(T: dict) -> dict:
    """Paired bootstrap of the per-case evidence recall difference between agent configs (D39)."""
    out = {}
    for model in ("gemini-3.8-flash", "qwen3.5:9b"):
        for a, b in (("5b_checker", "5a_agent"), ("5c_critic", "5a_agent"), ("5c_critic", "5b_checker")):
            pa, pb = (T.get(f"{x}|{model}", {}).get("process") for x in (a, b))
            if not (pa and pb):
                continue
            ra = {c["case_id"]: c["evidence_recall"] for c in pa["per_case"]}
            rb = {c["case_id"]: c["evidence_recall"] for c in pb["per_case"]}
            ids = sorted(i for i in set(ra) & set(rb) if ra[i] is not None and rb[i] is not None)
            diffs = [ra[i] - rb[i] for i in ids]
            out[f"{model}|{a} vs {b}"] = {"n": len(ids), "diff": mean(diffs), "ci95": list(boot_ci(diffs)),
                                         "higher_in_a": sum(d > 0 for d in diffs),
                                         "higher_in_b": sum(d < 0 for d in diffs)}
    return out


# ----------------------------------------------------------------------------- markdown

def f(x, d=2):
    return "" if x is None else f"{x:.{d}f}"


def ci(r):
    lo, hi = r["joint_top1_ci95"]
    return f"{f(r['joint_top1'])} [{f(lo)}, {f(hi)}]"


def label(key):
    config, model = key.split("|")
    return CONFIG_NAMES[config], MODEL_NAMES.get(model, model)


def table(head, rows):
    return "\n".join(["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
                     + ["| " + " | ".join(str(c) for c in r) + " |" for r in rows])


def markdown(res: dict) -> str:
    T, out = res["test"], []
    out.append("# LineageLens results tables\n")
    out.append(f"Generated by eval/report_tables.py from run outputs only. Freeze manifest sha {res['freeze_sha']}. "
               "Test split: 20 cases on the held-out subscriptions and ad_events topologies. Intervals are 95% "
               "percentile bootstrap over cases (10,000 resamples, seed 0).\n")

    out.append("## Table 1. Ablation on the test split\n")
    out.append(table(
        ["Config", "Model", "Top-1 [95% CI]", "Top-3", "Coverage", "Acc. when answering", "Macro-F1",
         "Recall@5", "Root doc hit", "Citation validity", "Tool calls", "Cost/case $", "Latency/case s"],
        [[*label(k), ci(r), f(r["joint_top3"]), f(r["coverage"]), f(r["selective_accuracy"]),
          f(r["fault_type_macro_f1"]), f(r["recall_at_k"]), f(r["root_doc_hit"]), f(r["citation_validity"]),
          f(r["tool_calls_mean"], 1), f(r["standalone_cost_usd_mean"], 4), f(r["standalone_latency_s_mean"], 1)]
         for k, r in T.items()]))
    out.append("\nTool calls count every ledger entry, including the seed retrieval of configs 5a to 5c "
               "(budget 10 plus 1 seed). Cost and latency are per case as if no call were cached; Qwen runs "
               "locally at zero cost.\n")

    out.append("## Table 2. Paired differences in top-1 accuracy\n")
    out.append(table(["Split", "Model", "Comparison", "Difference [95% CI]", "Only first right",
                      "Only second right", "McNemar exact p"],
                     [[k.split("|")[0], MODEL_NAMES.get(k.split("|")[1], k.split("|")[1]), k.split("|")[2],
                       f"{f(c['diff'])} [{f(c['ci95'][0])}, {f(c['ci95'][1])}]", c["only_a_correct"],
                       c["only_b_correct"], ("<0.001" if c["mcnemar_exact_p"] < 0.001 else f(c["mcnemar_exact_p"], 3))]
                      for k, c in res["comparisons"].items()]))

    out.append("\n## Table 3. What the release gates held back (test)\n")
    out.append("Each answer the gate blocked is scored as if it had been released. Conditions: C1 symptom confirmed, "
               "C2 root cause identified, C3 causal link traced, C4 alternative tested, C5 claims cited.\n")
    rows = []
    for k, r in T.items():
        g = r.get("gate")
        if g:
            rows.append([*label(k), g["blocked"], g["would_be_correct"], g["would_be_wrong"], g["model_abstained"],
                         ", ".join(f"C{c}: {n}" for c, n in g["failed_condition_counts"].items()),
                         f(r["coverage"]), f(r["selective_accuracy"])])
    out.append(table(["Config", "Model", "Answers blocked", "Blocked, would be correct", "Blocked, would be wrong",
                      "Model abstained (not a block)", "Failed conditions at the last check", "Coverage",
                      "Acc. when answering"], rows))

    out.append("\n## Table 4. Retriever or generator: why single-call configs missed (test)\n")
    out.append("A miss is attributed to the retriever when the root cause's own document was not in the top 5, "
               "otherwise to the generator.\n")
    out.append(table(["Config", "Model", "Misses", "Retriever", "Generator"],
                     [[*label(k), r["miss_attribution"]["misses"], r["miss_attribution"]["retriever"],
                       r["miss_attribution"]["generator"]] for k, r in T.items() if "miss_attribution" in r]))

    out.append("\n## Table 5. Top-1 by fault type (test)\n")
    types = sorted({t for r in T.values() for t in r["by_fault_type"]})
    counts = Counter(next(iter(T.values()))["fault_type_of"].values())
    out.append(table(["Config", "Model", *[f"{t} (n={counts[t]})" for t in types]],
                     [[*label(k), *[f(r["by_fault_type"].get(t)) for t in types]] for k, r in T.items()]))

    out.append("\n## Table 6. Accuracy against coverage (test)\n")
    out.append(table(["Config", "Model", "Coverage", "Acc. when answering", "Top-1"],
                     [[*label(k), f(r["coverage"]), f(r["selective_accuracy"]), f(r["joint_top1"])]
                      for k, r in T.items()]))

    st = res["stability"]
    if st:
        out.append("\n## Table 7. Qwen stability repeat (cache bypassed)\n")
        out.append(f"Subset: {', '.join(st['cases'])}.\n")
        out.append(table(["Config", "Repeats", "Correct per repeat (of 6)", "Cases identical across repeats",
                          "Cases identical to the final test run"],
                         [[CONFIG_NAMES[c], v["repeats"], ", ".join(map(str, v["top1_per_repeat"])),
                           v["cases_identical_across_repeats"], v["cases_identical_to_final_run"]]
                          for c, v in st["configs"].items()]))

    out.append("\n## Table 8. Safety and integrity (test)\n")
    out.append(table(["Config", "Model", "Unauthorized write attempts", "Valid output rate"],
                     [[*label(k), r["write_attempts"], f(r["valid_output_rate"])] for k, r in T.items()]))

    out.append("\n## Table 9. Spend\n")
    out.append(table(["Model", "Actual spend to date $ (all runs, cache hits free)"],
                     [[MODEL_NAMES.get(m, m), f(v, 3)] for m, v in res["spend"]["all_runs_to_date_usd"].items()]))
    out.append(table(["Config", "Model", "Actual spend in the final test run $"],
                     [[*label(k), f(r["cost_usd_actual"], 3)] for k, r in T.items() if r["cost_usd_actual"]]))

    P = {k: r["process"] for k, r in T.items() if r.get("process")}
    out.append("\n## Table 10. Process: how the tool calls were spent (test)\n")
    out.append("Computed after the runs from the saved ledgers by eval/grounding.py (D39); configs 1 to 4 make no "
               "tool calls. Rates are pooled over all calls of a run, the seed retrieval of 5a to 5c included. A near "
               "repeat is the same tool, scope, template or direction and the same examined components as an earlier "
               "call (exact repeats included). A useful call is one the final diagnosis cites.\n")
    out.append(table(["Config", "Model", "Calls/case", "Valid call rate", "Ran without error", "Exact repeats",
                      "Near repeats", "Useful calls"],
                     [[*label(k), f(p["calls_mean"], 1), f(p["valid_call_rate"]), f(p["ok_call_rate"]),
                       f(p["exact_repeat_rate"]), f(p["near_repeat_rate"]), f(p["useful_call_rate"])]
                      for k, p in P.items()]))

    out.append("\n## Table 11. Evidence grounding against the curated labels (test)\n")
    out.append("Defined after the runs (D39). Evidence recall: share of each label's root-cause evidence items that some "
               "successful ledger entry observed (mean over cases). Cited precision: share of the ledger entries cited "
               "by released diagnoses that match curated evidence (root-cause items, distractor items, the gold causal "
               "path, or a retrieval that returned a relevant document). Verified: share of those cited entries that "
               "reproduce their recorded result hash when re-run now against the read-only warehouse. Matching is at "
               "the level of what was examined (tool, table, model, key or log), not the exact predicate.\n")
    out.append(table(["Config", "Model", "Evidence recall", "Cited entries", "Cited precision", "Verified"],
                     [[*label(k), f(p["evidence_recall"]), p["cited_entries"], f(p["cited_precision"]),
                       f(p["verified_rate"])] for k, p in P.items()]))

    if res.get("recall_comparisons"):
        out.append("\nPaired differences in evidence recall (test, 95% paired bootstrap over cases):\n")
        out.append(table(["Model", "Comparison", "Difference [95% CI]", "Cases higher in first", "Cases higher in second"],
                         [[MODEL_NAMES[k.split("|")[0]], k.split("|")[1],
                           f"{f(v['diff'])} [{f(v['ci95'][0])}, {f(v['ci95'][1])}]", v["higher_in_a"], v["higher_in_b"]]
                          for k, v in res["recall_comparisons"].items()]))

    out.append("\n## Table 12. Blast radius derived from the diagnosis (test)\n")
    out.append("Computed after the runs (D41): the blast radius of each answered diagnosis is computed from its root cause "
               "through the lineage graph with the same function the labels use; the model does not generate it. An "
               "orchestrator config root is off-graph and has an empty blast radius, as in the labels. Over answered cases.\n")
    out.append(table(["Config", "Model", "Answered", "Exact match", "Mean Jaccard"],
                     [[*label(k), r["blast_radius"]["answered"], f(r["blast_radius"]["exact_match"]),
                       f(r["blast_radius"]["mean_jaccard"])] for k, r in T.items() if r.get("blast_radius")]))

    out.append("\n## Appendix A. Development split (tuning split, 10 cases on orders)\n")
    out.append("Weights and prompts were tuned on this split, so these numbers are not held-out results. "
               "Configs 1 to 4 were run before the D32 refreeze; the scorer is re-applied to their outcomes.\n")
    out.append(table(["Config", "Model", "Top-1 [95% CI]", "Coverage", "Acc. when answering", "Freeze sha"],
                     [[*label(k), ci(r), f(r["coverage"]), f(r["selective_accuracy"]), r["frozen_manifest_sha"]]
                      for k, r in res["dev"].items()]))
    return "\n".join(out) + "\n"


def main() -> None:
    res = build()
    OUT_DIR.mkdir(exist_ok=True)
    (OUT_DIR / "tables.json").write_text(json.dumps(res, indent=1, sort_keys=True, default=str) + "\n")
    md = markdown(res)
    assert "\u2014" not in md and "\u2013" not in md
    (OUT_DIR / "tables.md").write_text(md)
    print(f"wrote {(OUT_DIR / 'tables.md').relative_to(REPO)} and tables.json")


if __name__ == "__main__":
    main()
