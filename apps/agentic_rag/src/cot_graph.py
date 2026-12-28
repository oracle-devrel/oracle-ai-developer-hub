"""LangGraph variant of the Chain-of-Thought flow (``langgraph-oracledb``).

The classic CoT path in ``local_rag_agent`` calls Planner -> Researcher ->
Reasoner -> Synthesizer imperatively. This module expresses the same four
agents (``src/agents/agent_factory.py``) as a LangGraph ``StateGraph`` so a
run is checkpointed in Oracle AI Database via ``OracleSaver`` under
``thread_id`` (= A2A task id). ``OracleStore`` keeps a cross-thread record of
finished tasks per user. Checkpoints remain available while the process runs
and across restarts for callers that explicitly inspect or continue a thread;
the service does not automatically replay or resume a task after a crash or
restart.

A2A stays the external protocol; LangGraph is internal orchestration only.

Feature-flagged and degrading: ``AGENTIC_RAG_LANGGRAPH=1`` (or
``use_langgraph=True`` on ``LocalRAGAgent``) enables it. If ``langgraph`` /
``langgraph-oracledb`` are missing or the database is unreachable, the graph
still runs with an in-memory checkpointer, and if graph construction itself
fails the caller falls back to the classic CoT path.

Persistence lifetime: the application owns one shared connection pool and one
``OracleSaver``/``OracleStore`` pair created lazily by
``get_graph_persistence()``; schema ``setup()`` runs once. Each
checkpoint/store operation acquires its own pooled connection, so concurrent
requests do not share sessions or transactions. Call
``close_graph_persistence()`` at shutdown to release the pool.
"""
from __future__ import annotations

import logging
import os
import threading
from typing import Any, Dict, List, Optional, TypedDict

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

    from .agents.agent_factory import memory_context, normalize_findings
    from .agents.plan import plan_steps

    def planner(state: CotState) -> CotState:
        context = list(state.get("context") or [])
        context += memory_context(state.get("recalled_memories") or [])
        return {"plan": agents["planner"].plan(state["query"], context)}

    def researcher(state: CotState) -> CotState:
        steps = plan_steps(state.get("plan") or "")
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
        memories = memory_context(state.get("recalled_memories") or [])
        for result in state.get("research_results") or []:
            findings = (result.get("findings") or []) + memories or [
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
        memories = memory_context(state.get("recalled_memories") or [])
        result = agents["synthesizer"].synthesize(
            state["query"],
            [item["content"] for item in memories] + (state.get("reasoning_steps") or []),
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


def _create_oracle_pool(config: Optional[Dict[str, Any]] = None):
    """Create one connection pool for graph persistence (caller closes it)."""
    import oracledb

    if config is None:
        from .db_utils import load_config

        config = load_config()

    username = config.get("ORACLE_DB_USERNAME", "ADMIN")
    password = config.get("ORACLE_DB_PASSWORD", "")
    dsn = config.get("ORACLE_DB_DSN", "")
    if not password or not dsn:
        raise ValueError("Oracle DB credentials not found in config.yaml.")

    pool_min = int(config.get("ORACLE_DB_POOL_MIN", os.getenv("ORACLE_DB_POOL_MIN", 1)))
    pool_max = int(config.get("ORACLE_DB_POOL_MAX", os.getenv("ORACLE_DB_POOL_MAX", 8)))
    kwargs: Dict[str, Any] = {
        "user": username,
        "password": password,
        "dsn": dsn,
        "min": pool_min,
        "max": max(pool_min, pool_max),
    }
    wallet_path = config.get("ORACLE_DB_WALLET_LOCATION")
    if wallet_path:
        kwargs.update(
            config_dir=wallet_path,
            wallet_location=wallet_path,
            wallet_password=config.get("ORACLE_DB_WALLET_PASSWORD"),
        )
    return oracledb.create_pool(**kwargs)


def _new_oracle_saver(connection):
    from langgraph_oracledb.checkpoint.oracle import OracleSaver

    return OracleSaver(connection)


def _new_oracle_store(connection):
    from langgraph_oracledb.store.oracle import OracleStore

    return OracleStore(connection)


def _close_quietly(obj, label: str) -> None:
    if obj is None:
        return
    close = getattr(obj, "close", None)
    if not callable(close):
        return
    try:
        close()
    except Exception as exc:  # pragma: no cover - defensive shutdown path
        logger.warning("Error closing %s: %s", label, exc)


class GraphPersistence:
    """Shared Oracle checkpoint/store handles backed by one connection pool.

    The pool is passed to both ``OracleSaver`` and ``OracleStore``. Each
    operation acquires its own pooled connection, so concurrent requests never
    share a session or commit each other's transaction. ``close()`` is
    idempotent and releases the pool.
    """

    def __init__(self, checkpointer=None, store=None, pool=None):
        self.checkpointer = checkpointer
        self.store = store
        self._pool = pool
        self._closed = False
        self._lock = threading.Lock()

    @property
    def closed(self) -> bool:
        return self._closed

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            checkpointer, store, pool = self.checkpointer, self.store, self._pool
            self.checkpointer = None
            self.store = None
            self._pool = None
        _close_quietly(store, "OracleStore")
        _close_quietly(checkpointer, "OracleSaver")
        _close_quietly(pool, "Oracle connection pool")


_graph_persistence_lock = threading.RLock()
_graph_persistence: Optional[GraphPersistence] = None


def _build_graph_persistence(config: Optional[Dict[str, Any]]) -> GraphPersistence:
    pool = None
    try:
        try:
            pool = _create_oracle_pool(config)
        except Exception as exc:
            logger.warning(
                "Oracle graph persistence unavailable (%s); using in-memory checkpoints",
                exc,
            )
            return GraphPersistence()

        checkpointer = None
        try:
            checkpointer = _new_oracle_saver(pool)
            checkpointer.setup()
            logger.info("LangGraph checkpointer: OracleSaver (Oracle AI Database)")
        except Exception as exc:
            logger.warning("OracleSaver unavailable (%s); checkpoints not persisted", exc)
            checkpointer = None

        store = None
        try:
            store = _new_oracle_store(pool)
            store.setup()
            logger.info("LangGraph store: OracleStore (Oracle AI Database)")
        except Exception as exc:
            logger.warning("OracleStore unavailable (%s); cross-thread store off", exc)
            store = None

        if checkpointer is None and store is None:
            _close_quietly(pool, "Oracle connection pool")
            pool = None

        return GraphPersistence(checkpointer, store, pool)
    except Exception as exc:
        logger.warning(
            "LangGraph Oracle persistence init failed (%s); using in-memory checkpoints",
            exc,
        )
        _close_quietly(pool, "Oracle connection pool")
        return GraphPersistence()


def get_graph_persistence(config: Optional[Dict[str, Any]] = None) -> GraphPersistence:
    """Process-wide GraphPersistence, built lazily once (never raises).

    A failed build is cached as an unavailable persistence (no Oracle handles)
    so request paths degrade to the in-memory checkpointer without retrying
    connections on every request. Call ``close_graph_persistence()`` to reset
    the singleton (and release the pool) before building a new one.
    """
    global _graph_persistence
    with _graph_persistence_lock:
        if _graph_persistence is not None and not _graph_persistence.closed:
            return _graph_persistence
        _graph_persistence = _build_graph_persistence(config)
        return _graph_persistence


def close_graph_persistence() -> None:
    """Explicit shutdown: close Oracle handles/pool and reset the singleton."""
    global _graph_persistence
    with _graph_persistence_lock:
        persistence = _graph_persistence
        _graph_persistence = None
    if persistence is not None:
        persistence.close()


def build_oracle_checkpointer(connection=None, config: Optional[Dict[str, Any]] = None):
    """OracleSaver checkpointer, or None if unavailable (never raises).

    With an existing ``connection`` the saver uses it directly and the caller
    retains ownership of that connection. With ``connection=None`` this returns
    the shared managed checkpointer (one pool, one schema setup); close it via
    ``close_graph_persistence()``.
    """
    if connection is None:
        return get_graph_persistence(config).checkpointer
    try:
        saver = _new_oracle_saver(connection)
        saver.setup()
        logger.info("LangGraph checkpointer: OracleSaver (Oracle AI Database)")
        return saver
    except Exception as exc:
        logger.warning("OracleSaver unavailable (%s); checkpoints not persisted", exc)
        return None


def build_oracle_store(connection=None, config: Optional[Dict[str, Any]] = None):
    """OracleStore for cross-thread task records, or None (never raises).

    With an existing ``connection`` the store uses it directly and the caller
    retains ownership of that connection. With ``connection=None`` this returns
    the shared managed store (one pool, one schema setup); close it via
    ``close_graph_persistence()``.
    """
    if connection is None:
        return get_graph_persistence(config).store
    try:
        store = _new_oracle_store(connection)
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
    """Run the CoT graph for one task; checkpointed under ``thread_id``.

    A call starts a fresh graph invocation; persisted checkpoints are kept for
    explicit inspection/resumption by callers, not automatic replay.
    """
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
        "steps": [result["step"] for result in final.get("research_results") or []],
        "orchestration": "langgraph",
        "checkpoint_backend": checkpoint_backend,
        "thread_id": thread_id,
    }
