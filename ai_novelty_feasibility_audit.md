# D. AI Novelty and Feasibility Audit

## AI Critique Summary

### Overall Evaluation

**Verdict: Proceed, with a tightly defined diagnosis-first scope.**

LineageLens is a strong graduate-level project when presented as an evaluated research system for evidence-grounded data-pipeline incident diagnosis. The broad idea of using an LLM to read logs and suggest a root cause is not novel. Agentic root-cause analysis, GraphRAG, and multi-agent RCA are also active research areas with several recent systems. The project's defensible novelty therefore cannot rest on simply combining an LLM, RAG, a graph, and tools.

The strongest contribution is the use of **native data-pipeline lineage to control evidence acquisition**, combined with an **evidence-closure critic** and a **reproducible suite of executable pipeline incidents**. This is a more specific and testable contribution than a generic incident chatbot.

### Novelty Assessment

Recent research has already explored important parts of the proposed system:

- [Exploring LLM-based Agents for Root Cause Analysis](https://arxiv.org/abs/2403.04123) evaluates a ReAct-style RCA agent with retrieval and diagnostic tools.
- [From Local to Global](https://arxiv.org/abs/2404.16130) introduces GraphRAG for graph-based retrieval and summarization over text collections.
- [GALA](https://arxiv.org/abs/2508.12472) combines graph augmentation and multiple LLM agents for automated RCA.
- [ELT-Bench](https://arxiv.org/abs/2504.04808) evaluates agents on realistic end-to-end ELT pipeline construction.
- [Cloud-OpsBench](https://arxiv.org/abs/2603.00468) evaluates interactive RCA agents using replayable incidents and process-level evidence graphs.

These papers create a novelty risk for broad claims such as "the first graph-based multi-agent RCA system" or "a novel LLM agent that diagnoses incidents." Such claims would be difficult to defend. However, the literature does not provide a complete system and benchmark for lineage-aware, evidence-grounded diagnosis of data-pipeline failures such as schema drift, bad joins, duplicate deliveries, late partitions, null spikes, stale incremental state, and data-quality violations.

The following contributions remain specific and defensible:

1. **Pipeline-specific lineage semantics:** Represent tasks, tables, models, sources, schemas, freshness checks, data-quality tests, and downstream consumers as diagnostic entities and dependencies.
2. **Lineage-constrained evidence acquisition:** Use graph distance, temporal overlap, lexical relevance, and semantic similarity to prioritize evidence near a failed pipeline node.
3. **Evidence closure and counterevidence:** Require the agent to confirm the symptom, identify the candidate cause, establish a causal path, test at least one plausible alternative, and cite reproducible evidence before finalizing a diagnosis.
4. **Executable incident benchmark:** Build at least 60 dbt/DuckDB incidents with hidden root-cause labels, reference fixes, and automated assertions that verify both the failure and the repair.
5. **Unified accuracy-safety-cost evaluation:** Compare three LLM backbones under the same agent architecture, tools, prompts, retrieval corpus, and test cases.

### Red Ocean and Oversaturation Risks

| Risk area | Why it is oversaturated or weak | How LineageLens should differentiate itself |
|---|---|---|
| General log-analysis chatbot | Many commercial and research systems already summarize logs and propose likely causes | Require structured evidence IDs, causal paths, read-only verification, and abstention when evidence is incomplete |
| Basic vector RAG | Vector retrieval with a chat interface is now a standard implementation pattern | Compare dense RAG against BM25 plus dense retrieval and lineage-aware reranking |
| Generic Agentic RAG | Planner and tool-calling loops are common and are not sufficient as a research contribution | Study how pipeline topology changes tool selection, evidence recall, and RCA accuracy |
| Generic GraphRAG | Microsoft GraphRAG targets entity graphs and global text summarization | Query the pipeline's authoritative lineage DAG directly and describe the method as lineage-aware or topology-aware RAG |
| Generic multi-agent RCA | Recent systems such as GALA already use graphs and multiple agents for RCA | Make the evidence-closure protocol and pipeline-specific benchmark the contribution, not the number of agents |
| Fine-tuning as the main novelty | LoRA is a standard training technique and may only teach formatting or memorized tool patterns | Treat LoRA as a controlled additional experiment after strong zero-shot and few-shot baselines work |
| Autonomous remediation | It introduces safety risk and makes correct evaluation substantially harder | Keep the core system read-only and produce evidence-backed recommendations requiring human approval |
| UI-focused project | A polished interface does not establish a research contribution | Use the UI to expose hypotheses, evidence, tool traces, uncertainty, and evaluation results |

### Feasibility Assessment

**Core feasibility: High.** A diagnosis-only system can be completed within a semester using dbt, DuckDB, a lightweight lineage graph, hybrid retrieval, and typed read-only diagnostic tools. The system can be evaluated without deploying a production warehouse or Kubernetes cluster.

**Data feasibility: Moderate to high.** Public resources provide useful workflow graphs, cloud RCA cases, telemetry, and ELT workloads, but no single public benchmark fully covers interactive data-pipeline diagnosis. The gap can be addressed by generating controlled pipeline incidents and verifying each case through execution. Near-duplicate parameterizations must not be randomly split across training and testing; complete fault templates, topologies, or schema variants should be held out to prevent leakage.

**Model-comparison feasibility: High.** The same frozen agent scaffold can be evaluated with three models, including one open-weight model. The experiment should keep the prompt, tool schemas, retrieved evidence, step limit, token budget, and test incidents constant. Exact model identifiers and dated price configurations should be recorded because provider aliases and prices may change.

**Fine-tuning feasibility: Moderate.** LoRA or QLoRA on an open-weight model is possible if high-quality tool-use trajectories are available. It should remain a stretch goal because dataset preparation, training, and leakage-safe evaluation add significant schedule risk.

**Autonomous-remediation feasibility: Low for the core project.** Safe production changes would require stronger permissions, rollback mechanisms, environment isolation, and executable repair evaluation. The initial system should recommend actions but never modify production resources.

### Recommended Scope

The semester deliverable should include:

- At least 60 hidden, executable pipeline incidents.
- Hybrid BM25 and dense retrieval over runbooks and validated incident records.
- Direct traversal of a pipeline lineage DAG.
- A Planner-Executor-Critic investigation loop.
- At least two typed tools; six read-only diagnostic tools are planned.
- Flat-RAG, hybrid-RAG, lineage-aware, and full-agent ablations.
- A comparison of three LLM backbones, including an open-weight model.
- Evaluation of root-cause accuracy, evidence quality, tool behavior, safety, latency, token use, and cost.
- Prompt-injection cases embedded in logs, runbooks, incident notes, and table values.
- A small UI showing hypotheses, retrieved evidence, tool calls, confidence, and the final diagnosis.

Fine-tuning, long-term memory, Kubernetes fault injection, and autonomous remediation should be treated as optional extensions rather than simultaneous core requirements.

### Final AI Critique

> The project is sufficiently novel and feasible if it is framed as a lineage-aware, evidence-grounded investigation system rather than a general LLM incident chatbot. Its research value comes from testing whether native pipeline topology and evidence-closure checks improve diagnosis on unseen pipeline failures. The most important artifact is not the chat interface; it is the reproducible incident suite and the controlled evaluation showing when lineage-aware evidence acquisition improves accuracy, grounding, safety, and cost. The project should remain read-only, use leakage-safe evaluation splits, and treat fine-tuning and autonomous remediation as stretch goals.

### Recommended Contribution Statement

> We propose LineageLens, an evidence-grounded Agentic RAG system that uses native data-pipeline lineage, hybrid retrieval, and typed diagnostic tools to investigate pipeline failures. Unlike generic log-analysis assistants, LineageLens requires causal evidence closure before producing a diagnosis and is evaluated on at least 60 executable dbt/DuckDB incidents using accuracy, grounding, safety, latency, and cost metrics.
