# LineageLens: speaker script (9 minutes, 2 speakers)

**Speakers:** Anurag (A) and Nikhil (N)
**Split:** Anurag covers the problem, the landscape and the negative results. Nikhil covers the build, the experiments and the close.
**Pace:** about 1,300 spoken words, which comes to roughly 9 minutes at a natural pace (about 145 words a minute). Do one timed run-through. Each slide has a target time. If you're running long, the lines in *[optional]* can be dropped.

| Slide | Speaker | Target | Running total |
|---|---|---|---|
| 1 Title | N → A | 0:20 | 0:20 |
| 2 The 3 a.m. scenario | A | 0:55 | 1:15 |
| 3 Problem & constraints | A | 0:50 | 2:05 |
| 4 State of the art | A | 0:40 | 2:45 |
| 5 Our insight & baselines | A | 0:40 | 3:25 |
| 6 Benchmark | N | 0:50 | 4:15 |
| 7 Agent | N | 0:55 | 5:10 |
| 8 Ablations | N | 1:00 | 6:10 |
| 9 Trade-offs & qualitative | N | 1:00 | 7:10 |
| 10 What didn't hold | A | 0:50 | 8:00 |
| 11 Lessons & takeaways | N | 0:50 | 8:50 |

---

## Slide 1: Title (0:20)

**N:** Hi everyone, I'm Nikhil.

**A:** And I'm Anurag.

**N:** Our project is LineageLens. It's an AI agent that figures out *why* a data pipeline broke, and it backs up its answer with evidence you can check yourself. Anurag's going to start with the problem.

---

## Slide 2: The 3 a.m. scenario (0:55)

**A:** So picture this. You're the on-call data engineer, it's 3 a.m., and an alert goes off saying the revenue table only has a fraction of its usual rows. The problem is, that alert fires where the damage *shows up*, not where it *started*. The real cause might be four steps upstream, like a raw table that got bad data, or someone changed a config.

To find it, you're bouncing between run logs, the dependency graph, what changed since yesterday, and the data itself. And every time you look at something, it changes what you look at next.

That's really the key point for us. This isn't "search a document and find the answer." It's *gathering evidence*, step by step. And that's exactly where standard retrieval-based systems struggle.

---

## Slide 3: Problem and constraints (0:50)

**A:** So here's the task we set. The input is just the alert, plus read-only access to the pipeline. The output is one structured diagnosis: which component broke, what kind of fault it was, the path from the cause to the symptom, and, most importantly, a list of claims where every claim points to an evidence ID you can replay.

We only count it as correct if it gets both the component *and* the fault type right, out of thirteen fault classes.

And we had four constraints. **Safety**: it can only read, never write, because logs can contain malicious instructions. **Grounding**: no evidence, no answer. **Cost**: it has to be cheap enough to run on every single alert. And **latency**: it should be faster than an engineer doing first triage.

---

## Slide 4: State of the art (0:40)

**A:** So how well does existing work do? Honestly, not great. On OpenRCA, the best model got about eleven percent on root-cause analysis, and that's *with* an agent around it. On ELT-Bench, the best agent built only about four percent of data models correctly. And RCACopilot shows that rare fault types are where accuracy really falls apart.

So there are clear gaps. Most of this work targets microservices, not data pipelines. Plain RAG retrieves text once and can't go fetch what's missing. Nothing checks whether a diagnosis is actually grounded. And agents that read logs can be manipulated.

---

## Slide 5: Our insight and the baselines (0:40)

**A:** But data pipelines have one big advantage: they already publish their own dependency graph. dbt writes out the exact lineage, from sources through staging to the final tables. You don't have to guess it.

So our question was: does using that graph actually help? And we tested it in two different ways. One is as a *ranking signal* inside RAG, which is baseline four here. The other is as a *tool* our agent can call. We also compared against plain dense and hybrid RAG, and a hand-written rule heuristic, which turned out to be a really tough baseline.

Nikhil will walk you through what we built.

---

## Slide 6: The benchmark (0:50)

**N:** Thanks. So first we needed incidents to test on, and we wanted them to be *real*, not just text descriptions. Every incident is an actual dbt and DuckDB pipeline run. Day one runs clean. Then we inject one of thirteen faults, plus two harmless "distractor" changes elsewhere in the pipeline. Day two runs and the monitors fire an alert. Then we re-run day two *without* the fault, and the alert has to go away. That proves the fault really caused it.

*[optional]* We added the distractors because without them, a simple "what changed upstream" rule already scored eighty-five percent. The benchmark was too easy.

That gives us a hundred incidents. We tuned only on one pipeline, then froze everything and tested once on sixty-six incidents from two pipelines we'd never touched.

---

## Slide 7: The agent (0:55)

**N:** Here's the agent. A planner, which is the LLM, picks one tool call at a time. An executor runs it, and every result goes into an evidence ledger with a hashed ID. When the planner thinks it's done, a **critic** checks five conditions. Was the symptom confirmed? Was the candidate actually inspected? Does the causal path follow the real lineage graph? Was at least one alternative ruled out? Does every claim cite the ledger? If anything fails, it sends back specific feedback and the agent keeps going.

A few design choices, and why. All six tools are read-only, and SQL only comes from approved templates. That's our safety story. The critic is plain rules, not another LLM, so it's deterministic and free. And we used Claude Haiku 5.5, the cheapest current Claude model, at under half a cent per incident.

---

## Slide 8: Ablations (1:00)

**N:** So, does it work? On the sixty-six test incidents, the agent gets about eighty-four percent joint accuracy. The best RAG baseline gets forty-two. That's a forty-one-point gap, and the confidence interval is well clear of zero.

Then we started removing pieces. Take away *only* the lineage tool, with the same prompt and same critic, and accuracy drops twenty-six points. The agent gives up on thirty-five percent of incidents instead of two.

But using lineage to *rerank* retrieved text in RAG? Basically nothing. Minus three points, and the interval includes zero.

And the critic is interesting. Removing it barely changes accuracy. But without it, more than a quarter of the answers aren't grounded: claims with no evidence, or paths that don't follow the graph. With the critic, every single answer is grounded.

---

## Slide 9: Trade-offs and a qualitative example (1:00)

**N:** On the left are the trade-offs. We ran the same frozen agent on four models. Haiku 5.5 is the cheapest and fastest, at less than half a cent and about seventeen seconds. Sonnet gets ninety-five percent. And Gemini 3.8 Flash, which we added after freezing, actually solved all sixty-six. But it's about five times slower than Haiku 5.5 and about nine times more expensive. Without the lineage tool, the agent gets slower *and* worse. On prompt injection, the agent fell for one out of fifteen, compared to five for RAG.

On the right is a real example. Row counts dropped eighty-seven percent. RAG basically says "go check the config", which is right, but it *can't* check. The agent follows the lineage, finds that a config variable dropped "completed" trips, and uses SQL to rule out the extract. The critic even rejects its first draft because the path was wrong, and *then* it gets it right.

Anurag's going to cover what didn't work.

---

## Slide 10: What didn't hold (0:50)

**A:** And honestly, some of our biggest lessons came from things that didn't work.

Our proposal bet on lineage reranking, and it didn't help. Our read on why: reordering text doesn't help when the proof lives in the *data*, and RAG never queries the data.

We expected the critic to boost accuracy. It didn't. It catches ungrounded answers, not wrong ones.

Our lead over the heuristic is borderline, about eleven points, with an interval that touches zero. In fairness, we wrote that heuristic knowing how the faults were injected.

And on injection, we missed our five-percent target with six-point-seven. Although that one "success" still had the correct root cause.

Haiku also had two weak spots: join fan-out and upstream dependency failures. From the symptoms alone they look like other faults. Interestingly, Gemini solved both.

---

## Slide 11: Lessons and takeaways (0:50)

**N:** We also hit a bunch of failures while building it, and every one of them was found by reading individual traces, not by looking at averages.

The biggest one: at first the agent was abstaining on sixty-five percent of dev incidents. When we read the traces, the critic was just saying "condition c3 missing", and the model had no idea what to do with that. Once we made the feedback explain *how* to fix it, dev accuracy jumped from thirty-two to eighty-five percent. We also found that our "repeats" were actually cache hits, and that the benchmark was too easy until we added distractors.

So, to wrap up. Gathering evidence beats retrieving it, by forty-one points. Lineage pays off as a tool, not as a ranking signal. A rule-based critic makes every answer grounded, for free. And the backbone matters too.

**A:** Thanks, we're happy to take questions.

---

## Delivery tips

- **Handoffs:** each section ends with a handoff line ("Nikhil will walk you through…"). Keep them; they're your transitions.
- **Numbers to land clearly:** 84 vs 42 (slide 8), +26 for the lineage tool, −3 for reranking, 32% → 85% from the critic fix. Pause briefly after each one.
- **If you're short on time:** drop the *[optional]* line on slide 6, and on slide 9 skip the injection sentence. The numbers are on the slide.
- **Likely questions:**
  - *Why is Gemini at 100%?* Same frozen agent, more tool calls (8 vs 6.5). We checked the traces: it used only the read-only tools and had no access to gold labels. One run, added after the freeze.
  - *Is the benchmark realistic?* It's synthetic, three pipelines that we built ourselves. That's the main limitation. But every incident actually runs, and each one is validated by removing the fault.
  - *Why not an LLM judge as the critic?* It would be non-deterministic, cost money, and need its own evaluation. Rules map directly onto the closure conditions we report.
