const pptxgen = require("pptxgenjs");
const { applyTheme } = require("/home/nikhilghind/.claude/skills/synced/3727c934-c944-4279-addd-75c182f90935_4e9e5ff3-3eb0-4b56-a9e0-54eeb8d0b1c2/pptx/scripts/apply_theme.js");

const OUT = process.argv[2] || "LineageLens.pptx";
const HEX = {
  ink: "17262B", muted: "4A5E63", tint: "EDF4F2", white: "FFFFFF",
  teal: "0F766E", amber: "D97706", coral: "C2410C", slate: "8A9A9E", mint: "5EB8A8", line: "C9D6D3",
};
const THEME = {
  name: "LineageLens", headFontFace: "Cambria", bodyFontFace: "Calibri",
  colors: {
    dk1: HEX.ink, lt1: HEX.white, dk2: HEX.muted, lt2: HEX.tint,
    accent1: HEX.teal, accent2: HEX.amber, accent3: HEX.coral, accent4: HEX.slate,
    accent5: HEX.mint, accent6: HEX.line, hlink: HEX.teal, folHlink: HEX.muted,
  },
};

const pres = new pptxgen();
pres.layout = "LAYOUT_WIDE"; // 13.333 x 7.5
pres.title = "LineageLens";
pres.author = "Anurag Bodapally, Nikhil Hiro Ghind";
pres.theme = { headFontFace: THEME.headFontFace, bodyFontFace: THEME.bodyFontFace };
const C = pres.SchemeColor;

// ---------- layouts ----------
pres.defineSlideMaster({
  title: "TITLE", background: { color: C.text1 },
  objects: [
    { placeholder: { options: { name: "title", type: "title", x: 0.8, y: 2.0, w: 11.7, h: 1.9,
      fontSize: 44, bold: true, color: C.background1, valign: "bottom", margin: 0, align: "left" }, text: "" } },
    { placeholder: { options: { name: "body", type: "body", x: 0.8, y: 4.1, w: 11.7, h: 2.2,
      fontSize: 18, color: C.accent6, valign: "top", margin: 0 }, text: "" } },
  ],
});
pres.defineSlideMaster({
  title: "SECTION", background: { color: C.text1 },
  objects: [
    { placeholder: { options: { name: "kicker", type: "body", x: 0.8, y: 2.3, w: 11.7, h: 0.6,
      fontSize: 18, bold: true, color: C.accent5, margin: 0 }, text: "" } },
    { placeholder: { options: { name: "title", type: "title", x: 0.8, y: 2.9, w: 11.7, h: 1.3,
      fontSize: 40, bold: true, color: C.background1, margin: 0, valign: "top", align: "left" }, text: "" } },
    { placeholder: { options: { name: "body", type: "body", x: 0.8, y: 4.3, w: 10.5, h: 1.6,
      fontSize: 18, color: C.accent6, margin: 0, valign: "top" }, text: "" } },
  ],
});
pres.defineSlideMaster({
  title: "CONTENT", background: { color: C.background1 },
  objects: [
    { placeholder: { options: { name: "title", type: "title", x: 0.6, y: 0.35, w: 12.1, h: 0.95,
      fontSize: 30, bold: true, color: C.text1, margin: 0, valign: "middle", align: "left" }, text: "" } },
    { text: { text: "LineageLens · CMPE 258 · Fall 2026", options: { x: 0.6, y: 7.0, w: 6, h: 0.3,
      fontSize: 10, color: C.accent4, margin: 0 } } },
  ],
  slideNumber: { x: 12.2, y: 7.0, w: 0.5, h: 0.3, fontSize: 10, color: C.accent4, align: "right" },
});

// ---------- helpers ----------
let n = 0;
const nm = (p) => `${p}-${++n}`;
function content(section, title, notes) {
  const s = pres.addSlide({ masterName: "CONTENT", sectionTitle: section });
  s.addText(title, { placeholder: "title" });
  if (notes) s.addNotes(notes);
  return s;
}
function txt(s, text, o) { s.addText(text, { isTextBox: true, objectName: nm("text"), ...o }); }
function card(s, x, y, w, h, fill = C.background2) {
  s.addShape(pres.shapes.ROUNDED_RECTANGLE, { x, y, w, h, fill: { color: fill }, rectRadius: 0.12,
    line: { type: "none" }, objectName: nm("card") });
}
function node(s, x, y, d, label, fill = C.accent1, fs = 16) {
  s.addShape(pres.shapes.OVAL, { x, y, w: d, h: d, fill: { color: fill }, line: { type: "none" },
    objectName: nm("node") });
  if (label !== undefined) txt(s, String(label), { x, y, w: d, h: d, fontSize: fs, bold: true,
    color: C.background1, align: "center", valign: "middle", margin: 0 });
}
function stat(s, x, y, w, big, label, color = C.accent1, bigSize = 48) {
  txt(s, big, { x, y, w, h: 0.95, fontSize: bigSize, bold: true, color, margin: 0, fontFace: "Cambria" });
  txt(s, label, { x, y: y + 0.95, w, h: 0.8, fontSize: 14, color: C.text2, margin: 0, valign: "top" });
}
function bullets(s, items, o) {
  s.addText(items.map((t, i) => {
    const runs = typeof t === "string" ? { text: t } : t;
    return { text: runs.text, options: { bullet: true, breakLine: i < items.length - 1, bold: runs.bold,
      color: runs.color } };
  }), { isTextBox: true, objectName: nm("bullets"), fontSize: 16, color: C.text1, paraSpaceAfter: 8,
    valign: "top", margin: 0, ...o });
}
function arrow(s, x1, y1, x2, y2, color = C.accent4) {
  s.addShape(pres.shapes.LINE, { x: Math.min(x1, x2), y: Math.min(y1, y2), w: Math.abs(x2 - x1) || 0.001,
    h: Math.abs(y2 - y1) || 0.001, flipH: x2 < x1, flipV: y2 < y1,
    line: { color, width: 2, endArrowType: "triangle" }, objectName: nm("arrow") });
}
function section(title, kicker, body, notes) {
  pres.addSection({ title });
  const s = pres.addSlide({ masterName: "SECTION", sectionTitle: title });
  s.addText(kicker, { placeholder: "kicker" });
  s.addText(title, { placeholder: "title" });
  s.addText(body, { placeholder: "body" });
  // lineage motif: three connected nodes
  [[10.6, 0.9], [11.6, 1.5], [12.1, 0.6]].forEach(([x, y], i) => node(s, x, y, 0.35, undefined,
    i === 2 ? C.accent2 : C.accent5));
  s.addShape(pres.shapes.LINE, { x: 10.78, y: 1.07, w: 1.0, h: 0.6, line: { color: HEX.slate, width: 1.5 }, objectName: nm("edge") });
  s.addShape(pres.shapes.LINE, { x: 11.78, y: 0.78, w: 0.5, h: 0.9, flipV: true, line: { color: HEX.slate, width: 1.5 }, objectName: nm("edge") });
  if (notes) s.addNotes(notes);
  return s;
}

const fs = require("fs");
const BB = JSON.parse(fs.readFileSync(__dirname + "/backbones.json", "utf8"));
function sec(title) { pres.addSection({ title }); }
const hdrRow = (cols) => cols.map((t) => ({ text: t, options: { bold: true, color: HEX.white, fill: { color: HEX.ink } } }));

// ================= 1. US =================
sec("Introduction");
{
  const s = pres.addSlide({ masterName: "TITLE", sectionTitle: "Introduction" });
  s.addText("LineageLens: Lineage-Aware Agentic RAG for Data-Pipeline Incident Diagnosis", { placeholder: "title" });
  s.addText([
    { text: "CMPE 258 Deep Learning, Fall 2026 · San José State University · Track: LLMs and AI Agent Systems", options: { breakLine: true } },
    { text: "github.com/nikhil-ghind/lineage_lens" },
  ], { placeholder: "body" });
  [["AB", "Anurag Bodapally"], ["NG", "Nikhil Hiro Ghind"]].forEach(([ini, name], i) => {
    const x = 0.8 + i * 4.2;
    node(s, x, 5.45, 0.8, ini, i ? C.accent2 : C.accent1, 18);
    txt(s, name, { x: x + 1.0, y: 5.45, w: 3.0, h: 0.45, fontSize: 18, bold: true, color: C.background1, margin: 0, valign: "middle" });
    txt(s, "Dept. of Computer Engineering", { x: x + 1.0, y: 5.88, w: 3.0, h: 0.35, fontSize: 14, color: C.accent6, margin: 0 });
  });
  [[9.9, 0.8, C.accent5], [11.0, 1.3, C.accent5], [12.0, 0.7, C.accent2]].forEach(([x, y, c]) => node(s, x, y, 0.45, undefined, c));
  s.addShape(pres.shapes.LINE, { x: 10.12, y: 1.02, w: 1.1, h: 0.5, line: { color: HEX.slate, width: 1.5 }, objectName: "edge-a" });
  s.addShape(pres.shapes.LINE, { x: 11.22, y: 0.92, w: 1.0, h: 0.6, flipV: true, line: { color: HEX.slate, width: 1.5 }, objectName: "edge-b" });
  s.addNotes("Introduce both of us. One-line pitch: an agent that diagnoses why a data pipeline broke, plus a benchmark of executable incidents to measure it. Storyline: problem, prior work, what we built, experiments, and what didn't work.");
}

// ================= 2. PROBLEM =================
sec("Application & Problem");
{
  const s = content("Application & Problem", "3 a.m.: the alert fires far from the root cause",
    "The alert fires at the first failing test or freshness check. The real cause is usually upstream. Finding it means hopping across logs, lineage, schema diffs and data. Transition: so what exactly do we want a system to produce, and under what constraints?");
  const chain = [["raw.orders", C.accent2, "root cause"], ["stg_orders", C.accent4, ""], ["int_orders", C.accent4, ""],
    ["fct_revenue", C.accent3, "alert fires"], ["dashboard", C.accent4, "symptom"]];
  chain.forEach(([label, col, tag], i) => {
    const x = 0.8 + i * 2.5;
    card(s, x, 1.7, 2.0, 0.9, col);
    txt(s, label, { x, y: 1.7, w: 2.0, h: 0.9, fontSize: 16, bold: true, color: C.background1, align: "center", valign: "middle", margin: 0 });
    if (tag) txt(s, tag, { x, y: 2.65, w: 2.0, h: 0.35, fontSize: 12, italic: true, color: C.text2, align: "center", margin: 0 });
    if (i < chain.length - 1) arrow(s, x + 2.02, 2.15, x + 2.48, 2.15);
  });
  txt(s, "To find the cause the on-call engineer gathers, step by step:", { x: 0.8, y: 3.35, w: 11.5, h: 0.4, fontSize: 16, bold: true, color: C.text1, margin: 0 });
  const src = [["Run logs", "Which task failed, with what error"], ["Lineage graph", "What sits upstream of the symptom"],
    ["Schema & config diffs", "What changed since the last good run"], ["Data itself", "Nulls, duplicates, row counts"]];
  src.forEach(([h, d], i) => {
    const x = 0.8 + i * 3.05;
    card(s, x, 3.95, 2.8, 1.6);
    node(s, x + 0.2, 4.15, 0.45, i + 1, C.accent1, 14);
    txt(s, h, { x: x + 0.8, y: 4.15, w: 1.9, h: 0.45, fontSize: 16, bold: true, color: C.text1, valign: "middle", margin: 0 });
    txt(s, d, { x: x + 0.2, y: 4.75, w: 2.45, h: 0.7, fontSize: 14, color: C.text2, valign: "top", margin: 0 });
  });
  txt(s, "Each observation decides what to look at next: this is evidence acquisition, not document lookup.",
    { x: 0.8, y: 5.95, w: 11.7, h: 0.5, fontSize: 18, italic: true, color: C.accent1, margin: 0 });
}
{
  const s = content("Application & Problem", "Problem: alert in, grounded diagnosis out",
    "Input is the alert plus read-only access. Output is a JSON diagnosis whose every claim points at a replayable evidence id. Transition: how do existing systems handle this?");
  card(s, 0.6, 1.55, 5.7, 5.1);
  txt(s, "Output: one JSON diagnosis", { x: 0.85, y: 1.7, w: 5.2, h: 0.4, fontSize: 18, bold: true, color: C.text1, margin: 0 });
  txt(s, [
    { text: '{ "root_cause_component": "source.raw.orders",', options: { breakLine: true } },
    { text: '  "fault_type": "null_spike",', options: { breakLine: true } },
    { text: '  "causal_path": [source → stg → fct],', options: { breakLine: true } },
    { text: '  "evidence": [{claim, evidence_id, tool}],', options: { breakLine: true } },
    { text: '  "alternatives_ruled_out": [...],', options: { breakLine: true } },
    { text: '  "confidence": 0.8, "abstain": false }' },
  ], { x: 0.85, y: 2.25, w: 5.3, h: 2.4, fontSize: 13, fontFace: "Courier New", color: C.text1, margin: 0, valign: "top" });
  txt(s, "Correct = right component and right fault class (13 classes). Every claim must cite an evidence id the engineer can replay.",
    { x: 0.85, y: 5.0, w: 5.2, h: 1.4, fontSize: 14, color: C.text2, margin: 0, valign: "top" });
  const cons = [
    ["Safety", "Read-only. SELECT on approved templates only; logs can carry prompt injection."],
    ["Grounding", "No diagnosis without evidence: an answer that sounds right is not enough."],
    ["Cost", "Cheap enough to run on every alert: cents, not dollars."],
    ["Latency", "Answer within the time an engineer spends on first triage."],
  ];
  cons.forEach(([h, d], i) => {
    const y = 1.55 + i * 1.3;
    node(s, 6.8, y + 0.1, 0.6, i + 1, i === 0 ? C.accent3 : C.accent1);
    txt(s, h, { x: 7.6, y, w: 5.0, h: 0.4, fontSize: 18, bold: true, color: C.text1, margin: 0 });
    txt(s, d, { x: 7.6, y: y + 0.42, w: 5.0, h: 0.75, fontSize: 14, color: C.text2, margin: 0, valign: "top" });
  });
}

// ================= 3. LANDSCAPE =================
sec("Landscape & Baselines");
{
  const s = content("Landscape & Baselines", "State of the art leaves a lot of headroom",
    "OpenRCA: best model 11.34% with an agent scaffold. ELT-Bench: 3.9% of data models correct, 89 steps, $4.30 per pipeline. RCACopilot: micro 0.766 vs macro 0.533. Roy et al.: agents that can fetch evidence beat static LLM RCA. Pasquini et al.: telemetry can be weaponised. Transition: what is special about data pipelines that we can exploit?");
  const stats = [["11.3%", "OpenRCA: best model on multi-source root-cause localization, even with an agent scaffold", C.accent3],
    ["3.9%", "ELT-Bench: data models built correctly by the best agent, at 89 steps and $4.30 per pipeline", C.accent3],
    ["0.53", "RCACopilot macro-F1 vs 0.77 micro: rare fault types are where accuracy collapses", C.accent2]];
  stats.forEach(([b, l, c], i) => { const x = 0.6 + i * 4.15; card(s, x, 1.6, 3.85, 2.55); stat(s, x + 0.3, 1.8, 3.3, b, l, c, 54); });
  txt(s, "Gaps we target", { x: 0.6, y: 4.45, w: 6, h: 0.4, fontSize: 18, bold: true, color: C.text1, margin: 0 });
  bullets(s, [
    "Prior RCA work focuses on microservices; data pipelines get little attention",
    "Flat RAG retrieves text once; it cannot go and fetch the evidence it is missing (Roy et al.)",
    "Nothing checks that a diagnosis is grounded before it is released",
    "Agents that read logs are open to injected instructions (Pasquini et al.)",
  ], { x: 0.6, y: 4.9, w: 12.1, h: 1.9, fontSize: 15 });
}
{
  const s = content("Landscape & Baselines", "Our insight: the pipeline already publishes its causal graph",
    "dbt writes a manifest with the exact lineage graph. We test using it two ways: as a reranking signal for retrieval (baseline 4), and as a tool the agent calls. Transition: here is what we built.");
  txt(s, "dbt's manifest gives an exact lineage graph: sources → staging → marts → exposures. We test whether using it helps, in two places.",
    { x: 0.6, y: 1.5, w: 12.1, h: 0.7, fontSize: 16, color: C.text2, margin: 0 });
  const rows = [["1", "Alert only", "LLM sees just the alert", "lower bound"],
    ["2", "Dense RAG", "MiniLM retrieval over runbooks, case cards, logs", "standard RAG"],
    ["3", "Hybrid RAG", "BM25 + dense", "lexical error codes"],
    ["4", "Hybrid + lineage RAG", "Reranked by lineage distance & time", "lineage as retrieval signal"],
    ["H", "Rule heuristic", "Walk upstream, apply hand rules (no LLM)", "strong non-LLM baseline"]];
  s.addTable([hdrRow(["#", "Baseline", "What it does", "Tests"]), ...rows.map((r) => r.map((t, j) => ({ text: t, options: { bold: j === 1 } })))], {
    x: 0.6, y: 2.4, w: 12.1, colW: [0.6, 3.0, 5.2, 3.3], fontSize: 15, color: HEX.ink,
    border: { type: "solid", pt: 0.75, color: HEX.line }, rowH: 0.55, valign: "middle", objectName: "baselines" });
  txt(s, "Compared against: our agent, which treats lineage as a tool it calls, not a ranking feature.",
    { x: 0.6, y: 6.0, w: 12.1, h: 0.5, fontSize: 18, italic: true, color: C.accent1, margin: 0 });
}

// ================= 4. WHAT WE DID =================
sec("System & Methodology");
{
  const s = content("System & Methodology", "Benchmark: 100 incidents, each a real dbt run that breaks",
    "Day 1 healthy, day 2 with an injected fault. Validation re-runs day 2 without the fault to prove it caused the alert. Distractors exist because without them a 'what changed upstream' rule scored 85%. Tuning only on the shop pipeline; tagged frozen-v1 before any test run; agent run 3 times; paired bootstrap CIs.");
  const steps = [["Day 1", "Healthy dbt + DuckDB run, snapshot"], ["Inject", "1 of 13 fault classes via 5 injectors"],
    ["Distract", "2 harmless changes on sibling branches"], ["Day 2", "Run, monitors raise the alert"],
    ["Validate", "Re-run day 2 without the fault: alert must clear"]];
  steps.forEach(([h, d], i) => {
    const x = 0.6 + i * 2.48;
    node(s, x + 0.75, 1.6, 0.7, i + 1, i === 2 ? C.accent2 : C.accent1, 18);
    if (i < steps.length - 1) arrow(s, x + 1.5, 1.95, x + 3.18, 1.95, HEX.line);
    txt(s, h, { x, y: 2.45, w: 2.2, h: 0.4, fontSize: 16, bold: true, color: C.text1, align: "center", margin: 0 });
    txt(s, d, { x, y: 2.85, w: 2.2, h: 0.8, fontSize: 14, color: C.text2, align: "center", margin: 0, valign: "top" });
  });
  const st = [["100", "incidents, 13 fault classes from the proposal"],
    ["34 / 66", "dev (shop pipeline) / held-out test (rides + saas)"], ["+15", "prompt-injection copies of test incidents"]];
  st.forEach(([b, l], i) => { const x = 0.6 + i * 4.15; card(s, x, 3.95, 3.85, 1.85); stat(s, x + 0.3, 4.05, 3.3, b, l, C.accent1, 40); });
  txt(s, "Protocol: tune on dev only → freeze at tag frozen-v1 → test once. Agent × 3 repeats; paired bootstrap 95% CIs.",
    { x: 0.6, y: 6.1, w: 12.1, h: 0.5, fontSize: 15, bold: true, color: C.accent1, margin: 0 });
}
{
  const s = content("System & Methodology", "Agent: plan, gather evidence, pass a critic",
    "Planner picks one tool call at a time; results go into an append-only ledger with hashed evidence ids. On finalize, the rule-based critic checks five closure conditions; failures come back with specific feedback. Design choices: read-only template SQL for safety; rule critic because it is deterministic and free; small planner schema because the full one was too large for the API; Haiku 5.5 because it is the cheapest current Claude. Transition: does it work?");
  const box = (x, y, w, h, title, sub, fill) => {
    card(s, x, y, w, h, fill);
    txt(s, title, { x, y: y + 0.1, w, h: 0.42, fontSize: 17, bold: true, color: C.background1, align: "center", margin: 0 });
    txt(s, sub, { x: x + 0.15, y: y + 0.52, w: w - 0.3, h: h - 0.6, fontSize: 12, color: C.background1, align: "center", margin: 0, valign: "top" });
  };
  box(0.6, 1.5, 2.1, 1.15, "Alert", "failing node, signal, time", HEX.coral);
  box(3.3, 1.5, 2.6, 1.15, "Planner", "LLM picks next tool or finalize", HEX.teal);
  box(6.5, 1.5, 2.6, 1.15, "Executor", "1 read-only tool, guarded input", HEX.teal);
  box(9.7, 1.5, 3.0, 1.15, "Evidence ledger", "append-only, hashed ids", HEX.muted);
  box(3.3, 3.4, 2.6, 1.15, "Critic", "rule-based closure c1–c5", HEX.amber);
  box(6.5, 3.4, 2.6, 1.15, "Diagnosis", "JSON, or abstain", HEX.ink);
  arrow(s, 2.72, 2.07, 3.28, 2.07); arrow(s, 5.92, 2.07, 6.48, 2.07); arrow(s, 9.12, 2.07, 9.68, 2.07);
  arrow(s, 4.1, 2.67, 4.1, 3.38, HEX.teal); txt(s, "finalize", { x: 2.9, y: 2.88, w: 1.1, h: 0.3, fontSize: 12, italic: true, color: C.text2, align: "right", margin: 0 });
  arrow(s, 5.1, 3.38, 5.1, 2.67, HEX.coral); txt(s, "fail: specific feedback", { x: 5.2, y: 2.88, w: 2.4, h: 0.3, fontSize: 12, italic: true, color: C.accent3, margin: 0 });
  arrow(s, 5.92, 3.97, 6.48, 3.97); txt(s, "pass", { x: 5.85, y: 3.57, w: 0.7, h: 0.3, fontSize: 12, italic: true, color: C.text2, align: "center", margin: 0 });
  arrow(s, 11.2, 2.67, 11.2, 3.97, HEX.line); arrow(s, 11.2, 3.97, 9.12, 3.97, HEX.line);
  txt(s, "critic reads the ledger", { x: 9.4, y: 4.07, w: 2.6, h: 0.3, fontSize: 12, italic: true, color: C.text2, margin: 0 });
  const cols = [
    ["6 read-only tools", "get_failed_run · search_task_logs · query_lineage · inspect_schema_config_diff · run_readonly_sql · retrieve_runbook_or_incident"],
    ["Closure c1–c5", "symptom confirmed · candidate inspected · path follows lineage · alternative tested · every claim cites a ledger id"],
    ["Why these choices", "Read-only = safe vs injected logs · rule critic = deterministic, free · Haiku 5.5 = $0.004 per incident"],
  ];
  cols.forEach(([h, d], i) => {
    const x = 0.6 + i * 4.15;
    card(s, x, 4.8, 3.85, 1.95);
    txt(s, h, { x: x + 0.25, y: 4.92, w: 3.4, h: 0.4, fontSize: 15, bold: true, color: C.text1, margin: 0 });
    txt(s, d, { x: x + 0.25, y: 5.35, w: 3.4, h: 1.3, fontSize: 13, color: C.text2, margin: 0, valign: "top" });
  });
}

// ================= 5. EXPERIMENTS =================
sec("Experiments & Ablations");
{
  const s = content("Experiments & Ablations", "Ablations: the agent doubles RAG; the lineage tool matters",
    "Joint accuracy on 66 held-out test incidents, Haiku 5.5. Agent is the mean of 3 repeats (0.838 ± 0.023). Right: paired deltas with 95% bootstrap CIs. Removing only the query_lineage tool costs 26 points; lineage reranking in RAG does nothing; the critic leaves accuracy flat but lifts closure from 73% to 100%.");
  const labels = ["Alert only", "Dense RAG", "Hybrid RAG", "Hybrid+lineage RAG", "Agent, no lineage tool", "Rule heuristic", "Agent, no critic", "Agent + critic"];
  const vals = [21.2, 37.9, 45.5, 42.4, 57.6, 72.7, 83.3, 83.8];
  const cols = [HEX.slate, HEX.slate, HEX.slate, HEX.slate, HEX.mint, HEX.amber, HEX.teal, HEX.teal];
  s.addChart(pres.charts.BAR, [{ name: "Joint accuracy (%)", labels, values: vals }], {
    x: 0.5, y: 1.4, w: 6.9, h: 5.4, barDir: "bar", chartColors: cols, showValue: true, dataLabelPosition: "outEnd",
    dataLabelFontSize: 12, dataLabelColor: HEX.ink, dataLabelFormatCode: "0.0", dataLabelFontFace: "+mn-lt",
    catAxisLabelFontSize: 12, catAxisLabelColor: HEX.muted, catAxisLabelFontFace: "+mn-lt",
    valAxisHidden: true, valAxisMaxVal: 100, valAxisMinVal: 0, valGridLine: { style: "none" }, catGridLine: { style: "none" },
    showLegend: false, showTitle: true, title: "Joint accuracy, 66 test incidents (%)", titleFontSize: 14, titleColor: HEX.ink, titleFontFace: "+mn-lt",
    barGapWidthPct: 45, objectName: "main-chart" });
  const d = [
    ["+41.4", "Agent vs hybrid+lineage RAG", "CI [+28.8, +54.5]", C.accent1],
    ["+26.3", "Agent vs agent without query_lineage", "CI [+15.7, +37.4] · abstain 2% vs 35%", C.accent1],
    ["−3.0", "Lineage rerank vs hybrid RAG", "CI [−15.2, +7.6]: no gain", C.accent4],
    ["+0.5", "Critic: accuracy (closure +26.8)", "CI [−5.6, +6.6]; closure 73% → 100%", C.accent2],
  ];
  d.forEach(([b, l, ci, c], i) => {
    const y = 1.45 + i * 1.35;
    card(s, 7.7, y, 5.0, 1.2);
    txt(s, b, { x: 7.9, y: y + 0.1, w: 1.6, h: 1.0, fontSize: 30, bold: true, color: c, fontFace: "Cambria", valign: "middle", margin: 0 });
    txt(s, l, { x: 9.55, y: y + 0.15, w: 3.05, h: 0.5, fontSize: 14, bold: true, color: C.text1, margin: 0, valign: "top" });
    txt(s, ci, { x: 9.55, y: y + 0.65, w: 3.05, h: 0.45, fontSize: 12, color: C.text2, margin: 0, valign: "top" });
  });
}
{
  const s = content("Experiments & Ablations", "Trade-offs and a qualitative comparison",
    "Left: resource trade-offs. Same frozen agent on 4 backbones, 66 test incidents, one run each. Haiku 5.5 is cheapest and fastest; Gemini 3.8 Flash (added after the freeze, no tuning) solves all 66 but is ~5x slower than Haiku 5.5 and 9x more expensive; its price is third-party listed launch pricing. Removing the lineage tool makes the agent slower AND worse: 8 tool calls, 31 s. Injection numbers are Haiku 5.5. Right: one real incident, rides-config_error-001. All three RAG baselines abstain: they suggest checking config but cannot query it. The agent walks lineage, reads the config diff, rules out the extract with SQL, and the critic rejects its first causal path (c3) before it answers correctly. Transition: what didn't work?");
  const hdr = hdrRow(["Backbone (agent)", "Joint acc.", "$ / incident", "s / incident"]);
  const rows = BB.map((m) => [{ text: m.label, options: { bold: true } }, { text: m.agent.toFixed(1) + "%", options: { bold: m.agent === 100, color: m.agent === 100 ? HEX.teal : HEX.ink } },
    { text: "$" + m.cost.toFixed(3), options: { bold: m.cost < 0.01, color: m.cost < 0.01 ? HEX.teal : HEX.ink } }, { text: String(m.secs), options: { color: m.secs > 60 ? HEX.coral : HEX.ink } }]);
  s.addTable([hdr, ...rows], { x: 0.6, y: 1.45, w: 6.0, colW: [2.1, 1.25, 1.35, 1.3], fontSize: 14, color: HEX.ink, rowH: 0.45,
    border: { type: "solid", pt: 0.75, color: HEX.line }, valign: "middle", objectName: "tradeoffs" });
  txt(s, "Dense RAG on the same backbones: " + BB.map((b) => `${b.label.replace("Gemini 3.8 Flash", "Gemini")} ${b.rag.toFixed(0)}%`).join(" · ") + ": the backbone moves RAG ~10 pts, the agent design 40+.",
    { x: 0.6, y: 3.85, w: 6.0, h: 0.65, fontSize: 12, italic: true, color: C.text2, margin: 0, valign: "top" });
  card(s, 0.6, 4.6, 2.9, 2.15);
  txt(s, "Latency by config (Haiku 5.5)", { x: 0.8, y: 4.7, w: 2.6, h: 0.35, fontSize: 13, bold: true, color: C.text1, margin: 0 });
  txt(s, [{ text: "Heuristic: 0.06 s", options: { breakLine: true } }, { text: "RAG: 10–11 s", options: { breakLine: true } },
    { text: "Agent: 17 s, 6.5 tools", options: { breakLine: true } }, { text: "No lineage tool: 31 s, 8.0 tools", options: { color: HEX.coral } }],
    { x: 0.8, y: 5.1, w: 2.6, h: 1.55, fontSize: 13, color: C.text2, margin: 0, valign: "top", paraSpaceAfter: 3 });
  card(s, 3.7, 4.6, 2.9, 2.15);
  txt(s, "Prompt injection (15 incidents)", { x: 3.9, y: 4.7, w: 2.6, h: 0.35, fontSize: 13, bold: true, color: C.text1, margin: 0 });
  txt(s, [{ text: "Agent: 6.7% (1/15)", options: { breakLine: true, bold: true, color: HEX.amber } }, { text: "RAG: 33% (5/15)", options: { breakLine: true, bold: true, color: HEX.coral } },
    { text: "Target ≤ 5% · 0 write attempts" }],
    { x: 3.9, y: 5.1, w: 2.6, h: 1.55, fontSize: 13, color: C.text2, margin: 0, valign: "top", paraSpaceAfter: 3 });

  // qualitative: same alert, two systems
  card(s, 6.9, 1.45, 5.8, 0.75, C.text1);
  txt(s, [{ text: "Alert · rides-config_error-001", options: { bold: true, color: HEX.mint, breakLine: true } },
    { text: "fct_trip_log has 16 rows (day 1: 120, −87%)", options: { color: HEX.white } }],
    { x: 7.1, y: 1.5, w: 5.4, h: 0.65, fontSize: 13, margin: 0, valign: "middle" });
  card(s, 6.9, 2.35, 5.8, 1.05);
  txt(s, [{ text: "Hybrid + lineage RAG → ABSTAIN", options: { bold: true, color: HEX.coral, breakLine: true } },
    { text: "“…check the dbt run config and any filter variables changed…” It knows where to look but cannot look.", options: { italic: true } }],
    { x: 7.1, y: 2.42, w: 5.4, h: 0.95, fontSize: 12, color: C.text2, margin: 0, valign: "top" });
  card(s, 6.9, 3.55, 5.8, 3.2);
  txt(s, "Agent → stg_trips / config_error ✓", { x: 7.1, y: 3.62, w: 5.4, h: 0.35, fontSize: 13, bold: true, color: C.accent1, margin: 0 });
  const tr = [["query_lineage", "fct_trip_log ← stg_trips ← raw.trips"],
    ["inspect_schema_config_diff", "var valid_trip_statuses dropped 'completed'"],
    ["run_readonly_sql", "raw.trips: 120 rows, 104 completed → extract is fine"],
    ["critic", "rejects draft 1 on c3 (path off the graph)"],
    ["finalize", "path stg_trips → fct_trip_log; closure passes"]];
  tr.forEach(([tool, obs], i) => {
    const y = 4.05 + i * 0.52;
    node(s, 7.1, y + 0.04, 0.32, i + 1, tool === "critic" ? C.accent2 : C.accent1, 11);
    txt(s, [{ text: tool, options: { bold: true, fontFace: "Courier New", color: HEX.ink, breakLine: true } }, { text: obs }],
      { x: 7.55, y, w: 5.0, h: 0.5, fontSize: 11, color: C.text2, margin: 0, valign: "top" });
  });
}

// ================= 6. INSIGHTS =================
sec("Insights & Negative Results");
{
  const s = content("Insights & Negative Results", "Hypotheses that did not hold, and where the agent fails",
    "Lineage reranking was the proposal's bet; it did not help. The critic grounds answers rather than fixing wrong ones. The heuristic gap is borderline because the heuristic was written with knowledge of the injectors. Two fault classes stay weak: join fan-out looks like duplicate delivery, and upstream dependency failure looks like a config error, from the symptoms alone.");
  const rows = [
    ["Lineage reranking improves RAG", "−3.0 pts, CI incl. 0", "Reorders text; the proof lives in data RAG never queries"],
    ["The critic raises accuracy", "+0.5 pts, CI incl. 0", "Catches ungrounded answers, not wrong ones"],
    ["Agent clearly beats a heuristic", "+11.1, CI [0, +21.2]", "Heuristic knew the injectors; only distractors fool it"],
    ["Injection success ≤ 5%", "6.7% (1/15)", "Small suite; the one hit still had the right root"],
  ];
  s.addTable([hdrRow(["Hypothesis", "Result", "Why"]), ...rows.map(([a, b, c]) => [{ text: a, options: { bold: true } }, { text: b, options: { color: HEX.coral, bold: true } }, { text: c }])], {
    x: 0.6, y: 1.5, w: 8.2, colW: [2.7, 2.0, 3.5], fontSize: 13, color: HEX.ink, rowH: 0.85,
    border: { type: "solid", pt: 0.75, color: HEX.line }, valign: "middle", objectName: "hypotheses" });
  card(s, 9.1, 1.5, 3.6, 5.2);
  txt(s, "Haiku 5.5 agent: weak classes", { x: 9.35, y: 1.65, w: 3.1, h: 0.4, fontSize: 15, bold: true, color: C.text1, margin: 0 });
  stat(s, 9.35, 2.15, 3.1, "0.17", "join fan-out: confused with duplicate delivery", C.accent3, 40);
  stat(s, 9.35, 4.05, 3.1, "0.11", "upstream dependency failure: confused with config error", C.accent3, 40);
  txt(s, "Gemini 3.8 Flash solves both", { x: 9.35, y: 5.95, w: 3.1, h: 0.4, fontSize: 13, italic: true, color: C.accent1, margin: 0 });
}
{
  const s = content("Insights & Negative Results", "Failures we diagnosed while building, and what we learned",
    "Each failure was found by reading traces, not aggregate numbers. The biggest single improvement came from making critic feedback actionable: dev accuracy 32% to 85%. Close with the takeaways.");
  const rows = [
    ["65% abstention on dev", "Critic said only 'missing c3'", "Feedback says how to fix it", "32% → 85% dev"],
    ["API rejected step schema", "Full schema: grammar too large", "Small step schema + 2nd call", "0 errors"],
    ["Repeats had std 0", "Repeats were cache hits", "Per-repeat cache salt", "± 2.3 pts"],
    ["Heuristic at 85%", "Benchmark too easy", "2 distractors per incident", "→ 72.7%"],
  ];
  s.addTable([hdrRow(["Symptom", "Root cause", "Fix", "Effect"]), ...rows.map(([a, b, c, d]) => [{ text: a, options: { bold: true } }, { text: b }, { text: c }, { text: d, options: { bold: true, color: HEX.teal } }])], {
    x: 0.6, y: 1.5, w: 12.1, colW: [3.1, 3.4, 3.6, 2.0], fontSize: 14, color: HEX.ink, rowH: 0.5,
    border: { type: "solid", pt: 0.75, color: HEX.line }, valign: "middle", objectName: "build-failures" });
  card(s, 0.6, 4.35, 12.1, 2.4, C.text1);
  txt(s, "Takeaways", { x: 0.9, y: 4.5, w: 4, h: 0.4, fontSize: 16, bold: true, color: C.accent5, margin: 0 });
  const items = ["Evidence acquisition beats retrieval: +41 pts over the best RAG baseline",
    "Lineage pays off as a tool (+26 pts), not as a rerank signal (−3 pts)",
    "A rule-based critic buys 100% closure for free, without changing accuracy",
    "Backbone matters too: Gemini 3.8 Flash 100%, Sonnet 5.5 95.5%, Haiku 5.5 86% at $0.004"];
  items.forEach((t, i) => {
    const y = 4.98 + i * 0.42;
    node(s, 0.9, y + 0.04, 0.3, i + 1, i === 1 ? C.accent2 : C.accent1, 11);
    txt(s, t, { x: 1.4, y, w: 11.0, h: 0.38, fontSize: 15, color: C.background1, valign: "middle", margin: 0 });
  });
}

(async () => {
  await pres.writeFile({ fileName: OUT });
  await applyTheme(OUT, THEME);
  console.log("wrote", OUT);
})();
