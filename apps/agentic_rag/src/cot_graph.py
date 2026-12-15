"""LangGraph variant of the Chain-of-Thought flow (``langgraph-oracledb``).

The classic CoT path in ``local_rag_agent`` calls Planner -> Researcher ->
Reasoner -> Synthesizer imperatively. This module expresses the same four
agents (``src/agents/agent_factory.py``) as a LangGraph ``StateGraph`` so a
run is checkpointed in Oracle AI Database via ``OracleSaver`` and can resume
by ``thread_id`` (= A2A task id) after a crash or pause. ``OracleStore``
keeps a cross-thread record of finished tasks per user.

A2A stays the external protocol; LangGraph is internal orchestration only.

Feature-flagged and degrading: ``AGENTIC_RAG_LANGGRAPH=1`` (or
``use_langgraph=True`` on ``LocalRAGAgent``) enables it. If ``langgraph`` /
``langgraph-oracledb`` are missing or the database is unreachable, the graph
still runs with an in-memory checkpointer, and if graph construction itself
fails the caller falls back to the classic CoT path.
"""
from __future__ import annotations

import logging
import os
from typing import Any, Callable, Dict, List, Optional, TypedDict

logger = logging.getLogger(__name__)

ENV_FLAG = "AGENTIC_RAG_LANGGRAPH"


def langgraph_enabled() -> bool:
    """Feature flag: off unless explicitly enabled (classic CoT is default)."""
    return os.getenv(ENV_FLAG, "0").strip().lower() in ("1", "true", "yes", "on")


class CotState(TypedDict, total=False):
    query: str
    context: List[Dict[str, Any]]
    recalled_memories: List[str]
    plan: str
    research_results: List[Dict[str, Any]]
    reasoning_steps: List[str]
    answer: str


def build_cot_graph(agents: Dict[str, Any], checkpointer=None, store=None):
    """Compile Planner -> Researcher -> Reasoner -> Synthesizer as a StateGraph.

    ``agents`` is the dict from ``create_agents()``. Raises ImportError if
    langgraph is not installed; callers degrade to the classic path.
    """
    from langgraph.graph import END, START, StateGraph

    from .agents.agent_factory import normalize_findings

    def planner(state: CotState) -> CotState:
        context = list(state.get("context") or [])
        for memory in state.get("recalled_memories") or []:
            context.append(
                {"content": f"Recalled from a prior task: {memory}",
                 "metadata": {"source": "oracle-agent-memory"}}
            )
        return {"plan": agents["planner"].plan(state["query"], context)}

    def researcher(state: CotState) -> CotState:
        steps = [s for s in (state.get("plan") or "").split("\n") if s.strip()]
        results = []
        researcher_agent = agents.get("researcher")
        for step in steps:
            findings: List[Dict[str, Any]] = []
            if researcher_agent is not None and state.get("context"):
                try:
                    findings = normalize_findings(researcher_agent.research(state["query"], step))
                except Exception as exc:
                    logger.warning("LangGraph researcher step failed: %s", exc)
            results.append({"step": step, "findings": findings})
        return {"research_results": results}

    def reasoner(state: CotState) -> CotState:
        reasoning = []
        for result in state.get("research_results") or []:
            findings = result.get("findings") or [
                {"content": "Using general knowledge",
                 "metadata": {"source": "General Knowledge"}}
            ]
            try:
                reasoning.append(
                    agents["reasoner"].reason(state["query"], result["step"], findings)
                )
            except Exception as exc:
                reasoning.append(f"Error in reasoning for this step: {exc}")
        return {"reasoning_steps": reasoning}

    def synthesizer(state: CotState) -> CotState:
        result = agents["synthesizer"].synthesize(
            state["query"], state.get("reasoning_steps") or []
        )
        answer = result.get("answer", result) if isinstance(result, dict) else result
        return {"answer": str(answer)}

    graph = StateGraph(CotState)
    graph.add_node("planner", planner)
    graph.add_node("researcher", researcher)
    graph.add_node("reasoner", reasoner)
    graph.add_node("synthesizer", synthesizer)
    graph.add_edge(START, "planner")
    graph.add_edge("planner", "researcher")
    graph.add_edge("researcher", "reasoner")
    graph.add_edge("reasoner", "synthesizer")
    graph.add_edge("synthesizer", END)
    return graph.compile(checkpointer=checkpointer, store=store)


def build_oracle_checkpointer(connection=None, config: Optional[Dict[str, Any]] = None):
    """OracleSaver checkpointer, or None if unavailable (never raises)."""
    try:
        from langgraph_oracledb.checkpoint.oracle import OracleSaver

        if connection is None:
            from .db_utils import get_db_connection, load_config

            connection = get_db_connection(config or load_config())
        saver = OracleSaver(connection)
        saver.setup()
        logger.info("LangGraph checkpointer: OracleSaver (Oracle AI Database)")
        return saver
    except Exception as exc:
        logger.warning("OracleSaver unavailable (%s); checkpoints not persisted", exc)
        return None


def build_oracle_store(connection=None, config: Optional[Dict[str, Any]] = None):
    """OracleStore for cross-thread task records, or None (never raises)."""
    try:
        from langgraph_oracledb.store.oracle import OracleStore

        if connection is None:
            from .db_utils import get_db_connection, load_config

            connection = get_db_connection(config or load_config())
        store = OracleStore(connection)
        store.setup()
        logger.info("LangGraph store: OracleStore (Oracle AI Database)")
        return store
    except Exception as exc:
        logger.warning("OracleStore unavailable (%s); cross-thread store off", exc)
        return None


def run_cot_graph(
    agents: Dict[str, Any],
    query: str,
    context: List[Dict[str, Any]],
    thread_id: str,
    recalled_memories: Optional[List[str]] = None,
    checkpointer=None,
    store=None,
    user_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Run the CoT graph for one task; checkpointed under ``thread_id``."""
    # "oracle" only for a real OracleSaver; any other saver (or the MemorySaver
    # fallback below) is not durable across restarts.
    checkpoint_backend = "oracle" if type(checkpointer).__name__ == "OracleSaver" else "memory"
    if checkpointer is None:
        try:
            from langgraph.checkpoint.memory import MemorySaver

            checkpointer = MemorySaver()
            logger.info("LangGraph checkpointer: in-memory (OracleSaver not configured)")
        except Exception:
            checkpointer = None
    app = build_cot_graph(agents, checkpointer=checkpointer, store=store)
    final = app.invoke(
        {"query": query, "context": context,
         "recalled_memories": recalled_memories or []},
        config={"configurable": {"thread_id": thread_id}},
    )
    if store is not None:
        try:
            store.put(
                ("agentic_rag", user_id or "agentic-rag-user"),
                thread_id,
                {"query": query, "answer": final.get("answer", "")[:2000]},
            )
        except Exception as exc:
            logger.warning("OracleStore put failed, continuing: %s", exc)
    return {
        "answer": final.get("answer", ""),
        "reasoning_steps": final.get("reasoning_steps", []),
        "context": context,
        "plan": final.get("plan", ""),
        "orchestration": "langgraph",
        "checkpoint_backend": checkpoint_backend,
        "thread_id": thread_id,
    }
