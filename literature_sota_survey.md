# Literature and State of the Art Survey

This survey reviews six papers published from 2024 through 2026 that are directly relevant to **LineageLens**, an evidence-grounded, lineage-aware Agentic RAG system for diagnosing data-pipeline incidents. Together, the papers cover adaptive tool use, graph-augmented retrieval, RAG evaluation, reproducible agent testing, ELT pipeline environments, and evidence-grounded root-cause analysis.

## Comparison of Selected Papers

| Paper | Year | Main contribution | Relevance to LineageLens | Main limitation |
|---|---:|---|---|---|
| [Exploring LLM-based Agents for Root Cause Analysis](https://arxiv.org/abs/2403.04123) | 2024 | Evaluates a ReAct-style RCA agent with retrieval and diagnostic tools on production incidents | Supports an agent that iteratively gathers logs, metrics, and other evidence | Evaluation data is proprietary and cloud-service focused |
| [From Local to Global: A Graph RAG Approach to Query-Focused Summarization](https://arxiv.org/abs/2404.16130) | 2024 | Builds an entity graph and community summaries to answer global questions over large text corpora | Provides the graph-retrieval foundation and an important comparison point | Its text-derived graph is different from a pipeline's native lineage DAG |
| [RAGChecker: A Fine-grained Framework for Diagnosing Retrieval-Augmented Generation](https://arxiv.org/abs/2408.08067) | 2024 | Separately evaluates retrieval and generation using claim-level metrics | Supplies metrics for evidence recall, context precision, faithfulness, and hallucination | Does not evaluate tool trajectories, causal paths, or operational safety |
| [AIOpsLab: A Holistic Framework to Evaluate AI Agents for Enabling Autonomous Clouds](https://arxiv.org/abs/2501.06706) | 2025 | Provides controlled environments, workload generation, fault injection, telemetry, and agent interfaces | Informs the executable test harness, tool permissions, and safety evaluation | Targets cloud microservices and requires more infrastructure than a lightweight pipeline benchmark |
| [ELT-Bench: An End-to-End Benchmark for Evaluating AI Agents on ELT Pipelines](https://arxiv.org/abs/2504.04808) | 2025 | Evaluates agents that construct complete ELT pipelines using databases, SQL, code, and orchestration tools | Supplies realistic pipeline schemas, tools, and workloads for fault injection | Measures pipeline construction rather than incident diagnosis |
| [Cloud-OpsBench: A Reproducible Benchmark for Agentic Root Cause Analysis in Cloud Systems](https://arxiv.org/abs/2603.00468) | 2026 | Introduces replayable, runtime-verified RCA cases and process-level evidence graphs | Directly motivates evidence-closure scoring and trajectory-level evaluation | Covers Kubernetes and microservices rather than data-pipeline faults |

## Paper Summaries

### 1. Exploring LLM-based Agents for Root Cause Analysis

**Authors:** Devjeet Roy, Xuchao Zhang, Rashi Bhave, Chetan Bansal, Pedro Las-Casas, Rodrigo Fonseca, and Saravan Rajmohan  
**Year:** 2024  
**Paper:** [arXiv:2403.04123](https://arxiv.org/abs/2403.04123)

Roy et al. study whether an LLM agent can improve root-cause analysis by dynamically collecting evidence instead of relying only on an initial incident description. The authors evaluate a ReAct-style agent equipped with retrieval tools on out-of-distribution Microsoft production incidents. The agent performs competitively with strong retrieval and reasoning baselines while producing substantially more factually accurate diagnoses. A case study also connects the agent to external diagnostic services used by an engineering team. Interestingly, adding human incident discussions as extra context does not produce a significant improvement, suggesting that more text is not automatically more useful than targeted evidence acquisition.

This paper provides the strongest architectural justification for LineageLens's planner-executor investigation loop. The project extends its approach with data-pipeline-specific tools such as lineage traversal, schema-difference inspection, and bounded read-only SQL. Its main limitation is reproducibility: the production incident corpus is proprietary and represents cloud services rather than data pipelines.

### 2. From Local to Global: A Graph RAG Approach to Query-Focused Summarization

**Authors:** Darren Edge et al.  
**Year:** 2024, revised 2025  
**Paper:** [arXiv:2404.16130](https://arxiv.org/abs/2404.16130)  
**Code:** [microsoft/graphrag](https://github.com/microsoft/graphrag)

Edge et al. introduce GraphRAG to address global questions that conventional chunk-based RAG handles poorly. Their method extracts entities and relationships from source documents, organizes the resulting knowledge graph into communities, creates summaries for those communities, and combines partial responses when answering a query. On global sensemaking questions over corpora of roughly one million tokens, the method improves answer comprehensiveness and diversity over conventional RAG.

The paper is relevant because it demonstrates that graph structure can improve retrieval and context assembly. However, LineageLens should not reproduce this method unchanged. A data pipeline already has an authoritative lineage DAG containing tasks, tables, models, and dependencies. The more appropriate adaptation is to traverse that native graph and rerank evidence using graph distance and temporal relevance. Microsoft GraphRAG remains a useful baseline or optional method for summarizing large collections of postmortems, but it is not required for pipeline-level diagnosis.

### 3. RAGChecker: A Fine-grained Framework for Diagnosing Retrieval-Augmented Generation

**Authors:** Dongyu Ru et al.  
**Year:** 2024  
**Paper:** [arXiv:2408.08067](https://arxiv.org/abs/2408.08067)  
**Code:** [amazon-science/RAGChecker](https://github.com/amazon-science/RAGChecker)

RAGChecker is an evaluation framework designed to identify where a RAG system fails. Instead of reporting only a single answer-quality score, it provides separate metrics for the retriever and generator, including claim recall, context precision, context utilization, noise sensitivity, hallucination, and faithfulness. The authors evaluate eight RAG systems and report that the framework's measurements correlate more strongly with human judgments than competing automatic metrics.

LineageLens can use this claim-level approach to distinguish missing evidence from incorrect reasoning. For example, low evidence recall would indicate that the retriever or lineage expansion failed, whereas low faithfulness with adequate evidence would indicate a generation problem. RAGChecker alone is not sufficient for this project because incident investigation also requires evaluation of tool selection, argument validity, causal-path coverage, repeated actions, latency, cost, and safety.

### 4. AIOpsLab: A Holistic Framework to Evaluate AI Agents for Enabling Autonomous Clouds

**Authors:** Yinfang Chen et al.  
**Year:** 2025  
**Paper:** [arXiv:2501.06706](https://arxiv.org/abs/2501.06706)  
**Code:** [microsoft/AIOpsLab](https://github.com/microsoft/AIOpsLab)

AIOpsLab presents a framework for developing and evaluating operational AI agents in controlled cloud environments. It integrates microservice deployment, workload generation, fault injection, telemetry collection, orchestration, agent interfaces, and evaluation. This design supports repeatable experiments across the incident lifecycle and makes it possible to test an agent against actual system behavior rather than static text alone.

The paper informs LineageLens's experimental design: incidents should be produced in an executable environment, diagnostic evidence should be collected through typed interfaces, and permissions should be constrained. The project can implement the same principles more economically with dbt and DuckDB. Its benchmark should inject pipeline-specific faults, expose read-only diagnostic tools, and verify each hidden reference fix by rerunning the pipeline and checking assertions. AIOpsLab's principal mismatch is its focus on microservices and Kubernetes-scale infrastructure.

### 5. ELT-Bench: An End-to-End Benchmark for Evaluating AI Agents on ELT Pipelines

**Authors:** Tengjun Jin, Yuxuan Zhu, and Daniel Kang  
**Year:** 2025  
**Paper:** [arXiv:2504.04808](https://arxiv.org/abs/2504.04808)  
**Code:** [uiuc-kang-lab/ELT-Bench](https://github.com/uiuc-kang-lab/ELT-Bench)

ELT-Bench evaluates whether AI agents can construct realistic end-to-end ELT pipelines. Its benchmark contains 100 pipelines, 835 source tables, and 203 data models across multiple domains. Agents must interact with databases and data tools, write SQL and code, and orchestrate pipeline stages. In the reported experiments, the strongest evaluated configuration correctly generates only 3.9% of data models, while averaging 89.3 steps and a cost of $4.30 per pipeline. These results show that realistic data-engineering tasks remain difficult even for capable tool-using models.

This is the closest selected paper to the project's application domain. Its schemas, workloads, and transformation tasks can guide the construction of realistic incidents involving schema drift, broken joins, duplicates, null spikes, stale incremental state, and configuration errors. However, ELT-Bench evaluates pipeline creation rather than RCA. LineageLens must add failed-run inputs, hidden root-cause labels, evidence annotations, injected faults, and executable diagnostic grading.

### 6. Cloud-OpsBench: A Reproducible Benchmark for Agentic Root Cause Analysis in Cloud Systems

**Authors:** Yilun Wang et al.  
**Year:** 2026  
**Paper:** [arXiv:2603.00468](https://arxiv.org/abs/2603.00468)  
**Code:** [LLM4Ops/Cloud-OpsBench](https://github.com/LLM4Ops/Cloud-OpsBench)

Cloud-OpsBench introduces a reproducible benchmark for interactive and evidence-grounded RCA. Its current version contains 754 runtime-verified cases across 57 fault types on two microservice workloads. Incidents are replayed from state snapshots through standard diagnostic interfaces, and evidence graphs record the observations needed to support each diagnosis. Across ten evaluated LLM agents, the strongest joint RCA accuracy reaches 0.76 and 0.68 on the two workloads, while evidence-closure rates reach only 0.38 and 0.15. This gap demonstrates that a correct final answer can still be weakly supported by the agent's actual investigation.

This result directly motivates the evidence-closure critic in LineageLens. The system should not finalize a diagnosis until it confirms the symptom, identifies a candidate component, establishes a causal connection, tests a plausible alternative, and cites reproducible evidence. Cloud-OpsBench also provides a model for scoring investigation trajectories rather than evaluating prose alone. Its main limitation is domain mismatch: its faults arise in Kubernetes and microservices, not data pipelines.

## State of the Art Synthesis and Research Gap

The literature shows a clear progression from static LLM diagnosis toward interactive, tool-using agents evaluated in reproducible environments. Roy et al. establish that adaptive evidence acquisition improves factual RCA. AIOpsLab and Cloud-OpsBench show how controlled fault injection, diagnostic interfaces, and trajectory-level evidence can make agent evaluation more rigorous. ELT-Bench demonstrates both the complexity of realistic data-engineering workflows and the current weakness of general-purpose agents in that domain. GraphRAG and RAGChecker contribute complementary techniques for structured retrieval and claim-level evaluation.

However, none of these papers provides an end-to-end benchmark and method for **lineage-aware, evidence-grounded diagnosis of data-pipeline incidents**. Existing RCA benchmarks focus on cloud services and microservices, while the main pipeline benchmark focuses on construction rather than incident investigation. This leaves four specific research gaps:

1. Native pipeline lineage is not fully used to constrain evidence retrieval and tool selection.
2. Pipeline-specific faults such as schema drift, bad joins, late partitions, duplication, and stale incremental state are underrepresented in agentic RCA benchmarks.
3. Final-answer accuracy is often emphasized more than causal evidence acquisition and counterevidence testing.
4. Accuracy, evidence quality, safety, latency, and cost are rarely compared together under one fixed pipeline-agent architecture.

LineageLens addresses these gaps through topology-aware hybrid retrieval over a native pipeline DAG, adaptive read-only diagnostic tools, an evidence-closure critic, and at least 60 executable dbt/DuckDB incident cases. The proposed evaluation compares flat dense RAG, hybrid RAG, lineage-aware retrieval, and a full tool-using agent while keeping the model interface, tools, prompts, and test incidents fixed.

## References

1. Roy, D., et al. (2024). [Exploring LLM-based Agents for Root Cause Analysis](https://arxiv.org/abs/2403.04123).
2. Edge, D., et al. (2024). [From Local to Global: A Graph RAG Approach to Query-Focused Summarization](https://arxiv.org/abs/2404.16130).
3. Ru, D., et al. (2024). [RAGChecker: A Fine-grained Framework for Diagnosing Retrieval-Augmented Generation](https://arxiv.org/abs/2408.08067).
4. Chen, Y., et al. (2025). [AIOpsLab: A Holistic Framework to Evaluate AI Agents for Enabling Autonomous Clouds](https://arxiv.org/abs/2501.06706).
5. Jin, T., Zhu, Y., and Kang, D. (2025). [ELT-Bench: An End-to-End Benchmark for Evaluating AI Agents on ELT Pipelines](https://arxiv.org/abs/2504.04808).
6. Wang, Y., et al. (2026). [Cloud-OpsBench: A Reproducible Benchmark for Agentic Root Cause Analysis in Cloud Systems](https://arxiv.org/abs/2603.00468).
