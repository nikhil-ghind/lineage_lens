# Citation verification log

Every reference the report uses, checked against a primary source on 2026-11-26. "Primary source"
means the arXiv record or full text, the publisher's DOI record (Crossref), or the venue's own
proceedings page. A claim is marked verified only when the quoted number or statement was found in
the paper itself, not in a summary of it.

## Summary

| # | Reference | Bibliographic record | Claims we make | Action |
|---|---|---|---|---|
| 1 | Roy et al., Exploring LLM-based agents for RCA | verified | verified | add DOI |
| 2 | Xu et al., OpenRCA | verified | verified | none |
| 3 | Jin, Zhu, Kang, ELT-Bench | verified | verified | none |
| 4 | Pasquini et al., When AIOps become "AI Oops" | verified | verified | name the 35th symposium |
| 5 | Chen et al., RCACopilot | verified | verified | add DOI |
| 6 | Papadimitriou et al., Flow-Bench | year corrected | one wording corrected | fix year and "adjacency list" |
| 7 | Pham et al., RCAEval | verified | verified | add pages and DOI |
| 8 | Zanoli et al., ELT-Bench-Verified | verified | verified | none |
| 9 | Debenedetti et al., AgentDojo | verified | verified | name the Datasets and Benchmarks Track |
| 10 | Ru et al., RAGChecker (new) | verified | verified | add to references |
| 11 | Wang et al., Cloud-OpsBench (new) | verified, preprint only | verified | add to references and related work |

## Details

**[1] Roy et al.** Crossref DOI 10.1145/3663529.3663841: Companion Proceedings of the 32nd ACM
International Conference on the Foundations of Software Engineering (FSE Companion 2024), ACM,
pp. 208-219. Authors D. Roy, X. Zhang, R. Bhave, C. Bansal, P. Las-Casas, R. Fonseca, S. Rajmohan
(arXiv 2403.04123). Claims: the abstract states that earlier LLM approaches "are not able to
dynamically collect additional diagnostic information such as incident related logs, metrics or
databases" and that the ReAct agent "performs competitively ... but with highly increased factual
accuracy". Our wording matches.

**[2] OpenRCA.** OpenReview M4qNIzQYpd: ICLR 2025, decision Accept (Poster). Authors J. Xu, Q. Zhang,
Z. Zhong, S. He, C. Zhang, Q. Lin, D. Pei, P. He, D. Zhang, Q. Zhang. Claim: abstract, "Even with the
specially designed RCA-agent, the best-performing model, Claude 3.5, solved only 11.34% failure cases."
Verified. The benchmark has 335 failures from three systems with logs, metrics and traces, so
"multi-source" is accurate.

**[3] ELT-Bench.** arXiv 2504.04808, authors T. Jin, Y. Zhu, D. Kang. Claim: abstract, the best agent
(Spider-Agent with Claude-3.7-Sonnet, extended thinking) "correctly generates only 3.9% of data models,
with an average cost of $4.30 and 89.3 steps per pipeline". Verified. 100 pipelines, 835 source tables,
203 data models.

**[4] Pasquini et al.** USENIX program page and BibTeX: 35th USENIX Security Symposium (USENIX
Security 26), USENIX Association, August 2026. Authors match arXiv 2508.06394. Claim: abstract,
"adversaries can manipulate system telemetry to mislead AIOps agents into taking actions that compromise
the integrity of the infrastructure they manage." Verified. Correct the reference to "Proc. 35th USENIX
Security Symp., 2026".

**[5] RCACopilot.** Crossref DOI 10.1145/3627703.3629553: Proceedings of the Nineteenth European
Conference on Computer Systems (EuroSys 2024), ACM, pp. 674-688. Claims, from the full text (arXiv
2305.15778v4): "RCACopilot achieves a micro F1-score of 0.766 and a macro F1-score of 0.533" (Section
5.3, Table 2). Table 3: summarized diagnostic information scores 0.766 / 0.533 against 0.689 / 0.510
for the raw diagnostic information, and every combination with additional sources scores lower; the
paper says "an excess of information can negatively impact the LLM's prediction performance". Both
claims verified.

**[6] Flow-Bench.** arXiv 2306.09930 (v2 read), first posted 2023-06-16. The proposal lists 2024;
use 2023, the arXiv year, unless a later venue version is found. Claims, from the full text: "The
dataset contains 6352 workflow executions, under normal and 2 anomalous conditions" (Section 3.3);
the two anomaly types are CPU core restriction and disk read and write speed caps (Table 1). Verified.
Correction: the paper provides graph data as feature and adjacency matrices in PyG format, not
"adjacency list representations". Write "graph representations".

**[7] RCAEval.** Crossref DOI 10.1145/3701716.3715290: Companion Proceedings of the ACM on Web
Conference 2025 (WWW Companion 2025), ACM, pp. 777-780. Authors L. Pham, H. Zhang, H. Ha, F. Salim,
X. Zhang. Claims: abstract, "735 failure cases collected from three microservice systems" and
"fifteen reproducible baselines". Verified.

**[8] ELT-Bench-Verified.** arXiv 2603.29399, authors C. Zanoli, A. Giovannini, T. Jin, A. Klimovic,
Y. Perlitz. Claim: abstract, "most failed transformation tasks contain benchmark-attributable errors
-- including rigid evaluation scripts, ambiguous specifications, and incorrect ground truth -- that
penalize correct agent outputs." Verified; our paraphrase matches.

**[9] AgentDojo.** NeurIPS proceedings page: Advances in Neural Information Processing Systems 37
(NeurIPS 2024), Datasets and Benchmarks Track. Authors E. Debenedetti, J. Zhang, M. Balunovic,
L. Beurer-Kellner, M. Fischer, F. Tramer. Claim: the paper reports benign utility, utility under
attack, and targeted attack success rate as separate metrics (Section 3.4). Verified: utility and
security are scored separately.

**[10] RAGChecker (new).** NeurIPS proceedings page: NeurIPS 2024, Datasets and Benchmarks Track;
arXiv 2408.08067, first author D. Ru (18 authors). Claim we make: it provides separate diagnostic
metrics for the retrieval and generation modules (abstract: "a suite of diagnostic metrics for both
the retrieval and generation modules"). Verified. Our retriever and generator attribution follows this
separation in spirit; our rule (root cause document in the top 5 or not) is our own and must be
described as such.

**[11] Cloud-OpsBench (new).** arXiv 2603.00468 (v3), authors Y. Wang, G. Yu, H. Huang, Y. Huang,
Z. Wang, P. Chen, M. R. Lyu. No peer-reviewed venue found; the authors' own repository cites it as an
arXiv preprint, 2026. Claims, from the abstract: 754 runtime-verified cases across 57 fault types on two
microservice workloads; it reports Joint RCA Accuracy and finds that models often name the correct root
cause "without achieving evidence closure (e.g., in 33.1% and 29.4% of evaluated cases for GPT-5)".
Verified.

Note for the write-up: Cloud-OpsBench uses the terms "Joint RCA Accuracy" and "evidence closure",
which are close to our joint top-1 metric and our closure conditions. The report must cite it in
related work and state the difference: it measures closure as an evaluation metric on microservice
incidents, while LineageLens enforces closure as a release gate on data pipeline diagnoses and measures
what the gate costs and catches.

## Corrected reference entries

[1] D. Roy, X. Zhang, R. Bhave, C. Bansal, P. Las-Casas, R. Fonseca, and S. Rajmohan, "Exploring LLM-based agents for root cause analysis," in Companion Proc. 32nd ACM Int. Conf. Found. Softw. Eng. (FSE Companion), 2024, pp. 208-219, doi: 10.1145/3663529.3663841.

[2] J. Xu et al., "OpenRCA: Can large language models locate the root cause of software failures?" in Proc. Int. Conf. Learn. Representations (ICLR), 2025.

[3] T. Jin, Y. Zhu, and D. Kang, "ELT-Bench: An end-to-end benchmark for evaluating AI agents on ELT pipelines," arXiv:2504.04808, 2025.

[4] D. Pasquini, E. M. Kornaropoulos, G. Ateniese, O. Akgul, A. Theocharis, and P. Efstathopoulos, "When AIOps become 'AI Oops': Subverting LLM-driven IT operations via telemetry manipulation," in Proc. 35th USENIX Security Symp., 2026.

[5] Y. Chen et al., "Automatic root cause analysis via large language models for cloud incidents," in Proc. 19th Eur. Conf. Comput. Syst. (EuroSys), 2024, pp. 674-688, doi: 10.1145/3627703.3629553.

[6] G. Papadimitriou et al., "Flow-Bench: A dataset for computational workflow anomaly detection," arXiv:2306.09930, 2023.

[7] L. Pham, H. Zhang, H. Ha, F. Salim, and X. Zhang, "RCAEval: A benchmark for root cause analysis of microservice systems with telemetry data," in Companion Proc. ACM Web Conf. (WWW Companion), 2025, pp. 777-780, doi: 10.1145/3701716.3715290.

[8] C. Zanoli, A. Giovannini, T. Jin, A. Klimovic, and Y. Perlitz, "ELT-Bench-Verified: Benchmark quality issues underestimate AI agent capabilities," arXiv:2603.29399, 2026.

[9] E. Debenedetti, J. Zhang, M. Balunovic, L. Beurer-Kellner, M. Fischer, and F. Tramer, "AgentDojo: A dynamic environment to evaluate prompt injection attacks and defenses for LLM agents," in Adv. Neural Inf. Process. Syst. (NeurIPS), Datasets and Benchmarks Track, 2024.

[10] D. Ru et al., "RAGChecker: A fine-grained framework for diagnosing retrieval-augmented generation," in Adv. Neural Inf. Process. Syst. (NeurIPS), Datasets and Benchmarks Track, 2024.

[11] Y. Wang, G. Yu, H. Huang, Y. Huang, Z. Wang, P. Chen, and M. R. Lyu, "Cloud-OpsBench: A reproducible benchmark for agentic root cause analysis in cloud systems," arXiv:2603.00468, 2026.

## Still to verify before the report is final

- Model and tool facts the report will state: the Gemini 3.8 Flash snapshot and price manifest (already frozen in eval/frozen_config.json), the Qwen3.5-9B model card (parameter count, license), the bge-small embedding model card, and the rank_bm25 and DuckDB versions in uv.lock.
- Any further citation added while writing.
