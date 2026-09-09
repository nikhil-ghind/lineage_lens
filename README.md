# Evidence-Grounded, Lineage-Aware Agentic RAG for Data-Pipeline Incident Diagnosis

## Team Members

- Anurag Bodapally
- Nikhil Hiro Ghind

## Abstract

Data-pipeline incident diagnosis requires investigators to gather evidence iteratively from failed runs, logs, lineage graphs, schema and configuration changes, warehouse queries, runbooks, and prior incidents. This project proposes a read-only, evidence-grounded agentic retrieval-augmented generation system for diagnosing pipeline failures. The system uses a Planner-Executor-Critic architecture, hybrid lexical and semantic retrieval, direct traversal of the native pipeline lineage graph, and typed diagnostic tools. A topology-aware retrieval method prioritizes evidence using semantic relevance, lexical similarity, graph proximity, and temporal relevance, while an evidence-closure critic verifies that each diagnosis is supported by reproducible evidence and that plausible alternatives have been considered. The system will be evaluated on at least 60 executable dbt and DuckDB pipeline incidents and compared across multiple language-model backbones. Evaluation will measure root-cause accuracy, evidence quality, tool-use efficiency, safety, latency, and cost.

## Selected Track

**LLMs + AI Agent System Evaluation First**

- **Domain:** Data engineering and AIOps
- **Vertical use case:** Data-pipeline incident diagnosis and IT triage
- **Primary capability:** Agentic RAG
- **Additional capabilities:** Hybrid retrieval, lineage-aware graph retrieval, and a Planner-Executor-Critic tool-using agent
