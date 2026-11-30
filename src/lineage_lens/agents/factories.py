"""Real factories that wire tools, retrievers and the critic into the diagnosers.

`scripts/run.py` calls `make_diagnoser(config, exp)`. Tests can pass `encoder=` and
`knowledge_dir=` to stay offline and fast.

- Tools: the `tools.TOOLS` registry.
- Agent tool context: `tools.make_context(ws, graph, retriever)`; the agent's retriever
  covers only the global knowledge (runbooks + dev case cards), since the agent reads
  incident data through the other tools.
- RAG retriever (A10): this incident's chunks + global knowledge in a `HybridRetriever`,
  with the mode and weights from the experiment yaml.
- Encoder: MiniLM when sentence-transformers is importable, else hashing.
  `LL_ENCODER=hashing` (or `minilm`) forces one.
"""

from __future__ import annotations

import importlib.util
import os
from collections.abc import Callable
from functools import cache
from pathlib import Path
from typing import Any

from lineage_lens.agents.common import Budgets, default_graph_loader
from lineage_lens.agents.critic import check_closure
from lineage_lens.agents.heuristic import HeuristicDiagnoser
from lineage_lens.agents.loop import AgentDiagnoser, Critic
from lineage_lens.agents.rag import AlertOnlyDiagnoser, RAGDiagnoser
from lineage_lens.retrieval.chunker import chunks_from_workspace
from lineage_lens.retrieval.encoders import Encoder, HashingEncoder, MiniLMEncoder
from lineage_lens.retrieval.hybrid import HybridRetriever
from lineage_lens.retrieval.knowledge import load_knowledge
from lineage_lens.schemas import Chunk, Diagnoser, Retriever, Tool, ToolContext, Workspace
from lineage_lens.tools import TOOLS, make_context

REPO_ROOT = Path(__file__).resolve().parents[3]
KNOWLEDGE_DIR = REPO_ROOT / "knowledge"

CONFIGS = ("alert_only", "dense_rag", "hybrid_rag", "hybrid_lineage_rag",
           "agent_no_critic", "agent", "heuristic", "agent_no_lineage")
RAG_MODES = {"dense_rag": "dense", "hybrid_rag": "hybrid", "hybrid_lineage_rag": "hybrid_lineage"}
WEIGHT_KEYS = ("w_dense", "w_bm25", "w_lineage", "w_incident_day")
AGENT_KB_MODE = "hybrid"   # global docs carry no lineage tags, so lineage reranking is moot


# ---------------------------------------------------------------------------
# Building blocks
# ---------------------------------------------------------------------------


@cache
def _encoder_instance(kind: str) -> Encoder:
    return MiniLMEncoder() if kind == "minilm" else HashingEncoder()


def make_encoder() -> Encoder:
    """MiniLM if sentence-transformers is importable, else hashing; LL_ENCODER overrides."""
    kind = os.environ.get("LL_ENCODER", "").strip().lower()
    if kind not in ("hashing", "minilm"):
        kind = "minilm" if importlib.util.find_spec("sentence_transformers") else "hashing"
    return _encoder_instance(kind)


@cache
def _knowledge(knowledge_dir: Path) -> tuple[Chunk, ...]:
    return tuple(load_knowledge(knowledge_dir, "dev")) if knowledge_dir.is_dir() else ()


def global_knowledge(knowledge_dir: Path | None = None) -> list[Chunk]:
    """Runbooks + dev-split case cards (never test-split cards)."""
    return list(_knowledge(Path(knowledge_dir or KNOWLEDGE_DIR).resolve()))


def make_tools() -> dict[str, Tool]:
    return dict(TOOLS)


def make_critic() -> Critic:
    return check_closure


def _weights(retrieval_cfg: dict[str, Any] | None) -> tuple[dict[str, float], float]:
    cfg = retrieval_cfg or {}
    weights = {k: float(cfg[k]) for k in WEIGHT_KEYS if k in cfg}
    return weights, float(cfg.get("off_graph_share", 0.2))


def make_tool_context_factory(
    retrieval_cfg: dict[str, Any] | None = None, *, encoder: Encoder | None = None,
    knowledge_dir: Path | None = None,
) -> Callable[[Workspace], ToolContext]:
    """Return `workspace -> ToolContext` (read-only DuckDB, graph, global-knowledge retriever)."""
    weights, share = _weights(retrieval_cfg)

    def make_ctx(workspace: Workspace) -> ToolContext:
        graph = default_graph_loader(workspace)
        retriever = HybridRetriever(
            global_knowledge(knowledge_dir), graph, encoder or make_encoder(),
            mode=AGENT_KB_MODE, weights=weights, off_graph_share=share,
        )
        return make_context(workspace, graph, retriever)

    return make_ctx


def make_tool_context(workspace: Workspace) -> ToolContext:
    return make_tool_context_factory()(workspace)


def make_retriever_factory(
    mode: str, retrieval_cfg: dict[str, Any] | None = None, *, encoder: Encoder | None = None,
    knowledge_dir: Path | None = None,
) -> Callable[[Workspace, Any], Retriever]:
    """Return `(workspace, graph) -> Retriever` over incident chunks + global knowledge.

    `mode` is a RAG config name (`dense_rag`, ...) or a retriever mode (`dense`, ...).
    """
    rmode = RAG_MODES.get(mode, mode)
    if rmode not in RAG_MODES.values():
        raise ValueError(f"unknown RAG mode {mode!r}")
    weights, share = _weights(retrieval_cfg)

    def factory(workspace: Workspace, graph: Any) -> Retriever:
        chunks = chunks_from_workspace(workspace, graph) + global_knowledge(knowledge_dir)
        return HybridRetriever(chunks, graph, encoder or make_encoder(), mode=rmode,  # type: ignore[arg-type]
                               weights=weights, off_graph_share=share)

    return factory


# ---------------------------------------------------------------------------
# Diagnosers
# ---------------------------------------------------------------------------


def make_diagnoser(
    config: str, exp: dict[str, Any] | None = None, *, fewshot: list[str] | None = None,
    encoder: Encoder | None = None, knowledge_dir: Path | None = None,
) -> Diagnoser:
    """Build any of the 7 experiment configs from an experiment yaml dict."""
    exp = exp or {}
    budgets = Budgets.from_config(exp.get("budgets"), exp.get("llm"))
    retrieval = exp.get("retrieval", {}) or {}
    if config == "alert_only":
        return AlertOnlyDiagnoser(budgets=budgets)
    if config in RAG_MODES:
        factory = make_retriever_factory(config, retrieval, encoder=encoder,
                                         knowledge_dir=knowledge_dir)
        return RAGDiagnoser(config, factory, k=int(retrieval.get("k", 8)),  # type: ignore[arg-type]
                            budgets=budgets)
    if config in ("agent", "agent_no_critic", "agent_no_lineage"):
        tools = make_tools()
        if config == "agent_no_lineage":  # ablation: same prompt and critic, no lineage tool
            tools.pop("query_lineage")
        return AgentDiagnoser(
            config,  # type: ignore[arg-type]
            tools=tools,
            make_ctx=make_tool_context_factory(retrieval, encoder=encoder,
                                               knowledge_dir=knowledge_dir),
            critic=None if config == "agent_no_critic" else make_critic(),
            budgets=budgets, fewshot=fewshot,
        )
    if config == "heuristic":
        return HeuristicDiagnoser()
    raise ValueError(f"unknown config {config!r}; expected one of {CONFIGS}")
