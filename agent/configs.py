"""Ablation configurations 1 to 4: one model call each, differing only in retrieval.

  1 alert_only   no retrieval                      (floor)
  2 dense        dense retrieval                   (value of retrieval)
  3 hybrid       dense + BM25                      (value of lexical signals)
  4 rerank       hybrid + lineage + temporal       (contribution 1)

Configs 5a to 5c (agent loop) are built in Phase 6.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field

from pydantic import ValidationError

from agent.prompts import SYSTEM, user_prompt
from agent.schemas import Diagnosis, diagnosis_json_schema
from retrieval.hybrid import Retriever, load_weights
from retrieval.query import query_from_alert
from tools.env import CaseEnv

SINGLE_CALL = {"1_alert_only": None, "2_dense": "dense", "3_hybrid": "hybrid", "4_rerank": "rerank"}
K = 5
OFF_GRAPH_SLOTS = 2


@dataclass
class Outcome:
    case_id: str
    config: str
    diagnosis: dict | None
    valid: bool
    error: str | None
    retrieved: list[str] = field(default_factory=list)
    input_tokens: int | None = None
    output_tokens: int | None = None
    thinking_tokens: int | None = None
    latency_s: float | None = None
    cost_usd: float | None = None
    standalone_cost_usd: float | None = None
    standalone_latency_s: float | None = None
    cached: bool = False
    request_hash: str | None = None
    model_version: str | None = None
    llm_calls: int = 0
    tool_calls: int = 0
    extra: dict = field(default_factory=dict)


def make_retriever(config: str, env: CaseEnv, case_id: str, weights=None) -> Retriever | None:
    """weights=None uses the tuned weights in retrieval/weights.json; tuning passes explicit ones."""
    mode = SINGLE_CALL[config]
    if mode is None:
        return None
    if weights is None and mode != "dense":
        weights = load_weights(mode)
    return Retriever(mode, weights, env=env, exclude_case=case_id, off_graph_slots=OFF_GRAPH_SLOTS)


def parse_diagnosis(text: str) -> tuple[dict | None, str | None]:
    try:
        return Diagnosis.model_validate(json.loads(text)).model_dump(), None
    except (json.JSONDecodeError, ValidationError) as e:
        return None, f"{type(e).__name__}: {str(e)[:300]}"


def run_single_call(config: str, env: CaseEnv, case_id: str, llm, weights=None) -> Outcome:
    retriever = make_retriever(config, env, case_id, weights)
    docs = retriever.search(query_from_alert(env.alert), K) if retriever else None
    messages = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user_prompt(env.alert, docs)}]
    t0 = time.perf_counter()
    resp = llm.chat(messages, json_schema=diagnosis_json_schema())
    diag, err = parse_diagnosis(resp.text)
    return Outcome(
        case_id=case_id, config=config, diagnosis=diag, valid=diag is not None, error=err,
        retrieved=[d["doc_id"] for d in docs or []],
        input_tokens=resp.input_tokens, output_tokens=resp.output_tokens, thinking_tokens=resp.thinking_tokens,
        latency_s=resp.latency_s if not resp.cached else round(time.perf_counter() - t0, 3),
        cost_usd=resp.cost_usd, standalone_cost_usd=resp.standalone_cost_usd, standalone_latency_s=resp.latency_s,
        cached=resp.cached, request_hash=resp.request_hash,
        model_version=resp.model_version, llm_calls=1,
    )
