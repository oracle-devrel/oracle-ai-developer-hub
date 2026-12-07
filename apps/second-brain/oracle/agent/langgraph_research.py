"""Opt-in research workflow with Oracle embeddings and metadata-only checkpoints."""

import fcntl
import os
import re
import tempfile
from contextlib import contextmanager
from pathlib import Path
from time import monotonic
from typing import TypedDict

import research_agent as research
from content import EMBED_MODEL
from conversation import last_completed_sequence, recent_turns, record_exchange
from langchain_oracledb.embeddings import OracleEmbeddings
from langgraph.graph import END, START, StateGraph


class ResearchIncomplete(RuntimeError):
    """A turn ended before its answer could be saved."""


class TurnState(TypedDict, total=False):
    turn: research.ResearchTurn
    result: tuple


class CheckpointState(TypedDict, total=False):
    committed_sequence: int
    last_completed_sequence: int


@contextmanager
def thread_lock(thread_id):
    """Keep simultaneous local CLI processes from writing the same conversation."""
    if not re.fullmatch(r"sess-[a-f0-9]{10}", thread_id):
        raise ValueError("Pass a session ID printed by ask.py, such as sess-0123456789.")
    lock_dir = Path(tempfile.gettempdir()) / f"second-brain-threads-{os.getuid()}"
    lock_dir.mkdir(mode=0o700, exist_ok=True)
    with (lock_dir / f"{thread_id}.lock").open("a") as lock_file:
        try:
            fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("This thread is open in another local process.") from None
        yield


def _checkpoint_graph(saver):
    def complete(state: CheckpointState):
        return {"last_completed_sequence": state["committed_sequence"]}

    graph = StateGraph(CheckpointState)
    graph.add_node("complete_turn", complete)
    graph.add_edge(START, "complete_turn")
    graph.add_edge("complete_turn", END)
    return graph.compile(checkpointer=saver)


def _oracle_saver(conn):
    from langgraph_oracledb.checkpoint.oracle import OracleSaver

    return OracleSaver(conn)


def _require_memory_backend():
    if research.MEMORY_BACKEND != "oamp":
        raise ValueError(
            "LangGraph mode requires Oracle AI Agent Memory. Install the optional requirements "
            "and select MEMORY_BACKEND=oamp."
        )
    try:
        from oracleagentmemory.core import OracleAgentMemory  # noqa: F401
    except ImportError:
        raise ValueError("Install requirements-langgraph.txt to enable Oracle AI Agent Memory.") from None


def _turn_graph(client, conn, embedder, remaining):
    def model(state: TurnState):
        turn = state["turn"]
        research.research_model_step(client, turn, timeout=min(60.0, remaining()))
        return {"turn": turn}

    def tools(state: TurnState):
        turn = state["turn"]
        research.research_tool_step(conn, turn, embedder=embedder, check_budget=remaining)
        return {"turn": turn}

    def verify(state: TurnState):
        turn = state["turn"]
        if turn.status == "stopped" or not turn.answer:
            raise ResearchIncomplete("The research turn ended without a final answer. Resubmit to retry.")
        return {"result": research.finish_research(client.with_options(timeout=min(60.0, remaining())), turn)}

    graph = StateGraph(TurnState)
    graph.add_node("model", model)
    graph.add_node("tools", tools)
    graph.add_node("verify", verify)
    graph.add_edge(START, "model")
    graph.add_conditional_edges(
        "model", lambda state: state["turn"].status,
        {"model": "model", "tools": "tools", "complete": "verify", "stopped": "verify"},
    )
    graph.add_edge("tools", "model")
    graph.add_edge("verify", END)
    return graph.compile(checkpointer=False)


class LangGraphResearch:
    def __init__(self, client, conn, thread_id, *, resume=False):
        _require_memory_backend()
        self.client = client.with_options(max_retries=0)
        self.conn = conn
        self.thread_id = thread_id
        self.config = {"configurable": {"thread_id": f"second-brain:{thread_id}"}}
        self.max_turns = int(os.environ.get("RESEARCH_MAX_TURNS", "20"))
        if self.max_turns < 1:
            raise ValueError("RESEARCH_MAX_TURNS must be a positive integer.")
        conn.call_timeout = 30_000
        completed = last_completed_sequence(conn, thread_id) if resume else None
        if resume and completed is None:
            raise ValueError("No completed conversation was found for that thread ID.")
        self.embedder = OracleEmbeddings(conn=conn, params={"provider": "database", "model": EMBED_MODEL})
        try:
            if len(self.embedder.embed_query("Second Brain readiness check")) != 384:
                raise ValueError("Unexpected MINILM embedding dimensions.")
        except Exception:
            raise ValueError(
                "Could not embed with MINILM. Run the Second Brain database quickstart and check model access."
            ) from None
        try:
            saver = _oracle_saver(conn)
            saver.setup()
        except ImportError:
            raise ValueError("Install requirements-langgraph.txt to enable Oracle checkpoints.") from None
        except Exception:
            raise ValueError(
                "Could not initialize Oracle checkpoints. Check connectivity, CREATE TABLE privileges, "
                "and tablespace quota."
            ) from None
        self.checkpoint = _checkpoint_graph(saver)
        if resume:
            saved = self.checkpoint.get_state(self.config).values.get("last_completed_sequence")
            if saved != completed:
                self._save_checkpoint(completed)
                print("Recovered the conversation from its saved turns.")

    def _save_checkpoint(self, seq):
        self.checkpoint.invoke({"committed_sequence": int(seq)}, self.config, durability="sync")

    def ask(self, question):
        deadline = monotonic() + 180

        def remaining():
            seconds = deadline - monotonic()
            if seconds <= 0:
                raise ResearchIncomplete("The research turn timed out. Resubmit to retry.")
            return seconds

        history = recent_turns(self.conn, self.thread_id, 12)
        turn = research.prepare_research(self.conn, question, history)
        graph = _turn_graph(self.client, self.conn, self.embedder, remaining)
        state = graph.invoke({"turn": turn}, {"recursion_limit": 2 * self.max_turns + 5})
        answer, sources, flagged = state["result"]
        remaining()
        seq, visibility = record_exchange(self.conn, self.thread_id, question, answer)
        try:
            self._save_checkpoint(seq)
        except Exception:
            self.conn.rollback()
            print("The conversation was saved. The checkpoint will be repaired on restart.")
        if visibility == "content" and state["turn"].verification_available:
            try:
                research.remember_research(
                    self.client, self.conn, question, answer, sources, state["turn"].searched, flagged
                )
            except Exception:
                self.conn.rollback()
                print("The conversation was saved. Durable memory could not be updated.")
        return answer, sources
