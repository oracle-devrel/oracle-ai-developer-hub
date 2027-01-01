"""Unit tests for Oracle AI Agent Memory + LangGraph CoT variant.

No Oracle DB, Ollama or network required: the memory client and the CoT
agents are fakes, LangGraph runs with its in-memory checkpointer. Live
OracleSaver/OracleStore/oracleagentmemory behaviour is exercised in the
companion notebook against a real database.

Designed to run in CI with only pytest + the app requirements; tests that
need langgraph/oracleagentmemory skip cleanly when they are absent.
"""
import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

_APP_ROOT = Path(__file__).resolve().parent.parent
if str(_APP_ROOT) not in sys.path:
    sys.path.insert(0, str(_APP_ROOT))

# Stub agent_reasoning (same pattern as test_smoke_reasoning) so the A2A
# handler imports without the full reasoning stack installed.
import types
from unittest.mock import MagicMock

try:
    import agent_reasoning  # noqa: F401
except ImportError:
    _ar = types.ModuleType("agent_reasoning")
    _ar.ReasoningEnsemble = MagicMock()
    _ar_agents = types.ModuleType("agent_reasoning.agents")
    _ar_agents.AGENT_MAP = {}
    sys.modules["agent_reasoning"] = _ar
    sys.modules["agent_reasoning.agents"] = _ar_agents

from src.agent_memory import AgentMemory, agent_memory_enabled, build_agent_memory
from src.cot_graph import langgraph_enabled, run_cot_graph


# --------------------------------------------------------------------------
# Fakes
# --------------------------------------------------------------------------
class FakeThread:
    def __init__(self, thread_id, user_id):
        self.thread_id = thread_id
        self.user_id = user_id
        self.messages = []
        self.memories = []

    def add_messages(self, messages, **kwargs):
        self.messages.extend(messages)
        return [f"msg-{i}" for i in range(len(messages))]

    def add_memory(self, content, **kwargs):
        self.memories.append((content, kwargs))
        return "mem-1"


class FakeMemoryClient:
    """Mimics the oracleagentmemory surface AgentMemory uses."""

    def __init__(self, search_results=None):
        self.threads = {}
        self.search_calls = []
        self._search_results = search_results or []

    def create_thread(self, thread_id=None, user_id=None, metadata=None):
        if thread_id in self.threads:
            raise ValueError("thread exists")
        thread = FakeThread(thread_id, user_id)
        self.threads[thread_id] = thread
        return thread

    def get_thread(self, thread_id):
        return self.threads[thread_id]

    def search(self, query, scope=None, max_results=None, record_types=None):
        self.search_calls.append((query, scope, max_results, record_types))
        return self._search_results


def fake_agents():
    return {
        "planner": SimpleNamespace(
            plan=lambda q, ctx=None: "1. step one\n2. step two"
        ),
        "researcher": SimpleNamespace(
            research=lambda q, step: [
                {"content": f"finding for {step}", "metadata": {"source": "fake"}}
            ]
        ),
        "reasoner": SimpleNamespace(
            reason=lambda q, step, ctx: f"conclusion: {ctx[0]['content']}"
        ),
        "synthesizer": SimpleNamespace(
            synthesize=lambda q, steps: "final answer from " + "; ".join(steps)
        ),
    }


# --------------------------------------------------------------------------
# Agent Memory wrapper
# --------------------------------------------------------------------------
def test_record_task_creates_one_thread_per_task():
    client = FakeMemoryClient()
    memory = AgentMemory(client)
    thread_id = memory.record_task(
        "task-123", "How are chunks stored?", "As vectors via OracleVS.",
        user_id="nacho",
        turns=[{"agent": "planner", "content": "1. look it up"}],
    )
    assert thread_id == "task-123"
    thread = client.threads["task-123"]
    assert thread.user_id == "nacho"
    assert [m["role"] for m in thread.messages] == ["user", "assistant", "assistant"]
    assert thread.memories and "OracleVS" in thread.memories[0][0]
    assert thread.memories[0][1]["memory_type"] == "fact"


def test_record_task_reuses_existing_thread():
    client = FakeMemoryClient()
    memory = AgentMemory(client)
    memory.record_task("task-1", "q1", "a1")
    # Second turn of same task: create_thread raises, get_thread path used.
    assert memory.record_task("task-1", "q2", "a2") == "task-1"
    assert len(client.threads) == 1
    assert len(client.threads["task-1"].messages) == 4


def test_reused_task_cannot_append_to_another_users_thread():
    client = FakeMemoryClient()
    memory = AgentMemory(client)
    memory.record_task("same-id", "q1", "a1", user_id="alice")
    assert memory.record_task("same-id", "q2", "a2", user_id="bob") is None
    thread = client.threads["same-id"]
    assert [m["content"] for m in thread.messages] == ["q1", "a1"]
    assert len(thread.memories) == 1


def test_a2a_agent_records_one_response_and_isolates_anonymous_calls():
    from src.a2a_handler import A2AHandler

    client = FakeMemoryClient()
    handler = A2AHandler(SimpleNamespace(agent_memory=AgentMemory(client)), vector_store=None)
    handler._call_ollama_api = lambda *args: "result"
    owners = set()
    for task in ("first", "second"):
        result = asyncio.run(handler.handle_agent_query(
            {"agent_id": "reasoner_agent_v1", "query": "q", "task_id": task}
        ))
        thread = client.threads[result["memory_thread_id"]]
        owners.add(thread.user_id)
        assert [m["content"] for m in thread.messages] == ["q", "result"]
        assert thread.memories == []  # working notes must not be recalled as facts
    assert len(owners) == 2


def test_a2a_synthesizer_recalls_earlier_tasks_and_records_the_answer():
    from src.a2a_handler import A2AHandler

    client = FakeMemoryClient([{"content": "Q: We raised the limit to 900.\nA: Turn on pooling."}])
    handler = A2AHandler(SimpleNamespace(agent_memory=AgentMemory(client)), vector_store=None)
    prompts = []
    handler._call_ollama_api = lambda model, prompt, system=None: prompts.append(prompt) or "done"
    result = asyncio.run(handler.handle_agent_query(
        {"agent_id": "synthesizer_agent_v1", "query": "q", "task_id": "t", "user_id": "dana"}
    ))
    assert "this user said: We raised the limit to 900." in prompts[0]
    assert "may not have been done: Turn on pooling." in prompts[0]
    assert len(client.threads[result["memory_thread_id"]].memories) == 1


def test_recall_scopes_search_to_user():
    pytest.importorskip("oracleagentmemory")
    client = FakeMemoryClient(
        search_results=[SimpleNamespace(content="prior fact"), {"content": "older"}]
    )
    memory = AgentMemory(client)
    assert memory.recall("chunks?", user_id="nacho") == ["prior fact", "older"]
    query, scope, _, record_types = client.search_calls[0]
    assert record_types == ["fact"]  # not the plan or reasoning messages
    assert query == "chunks?"
    assert scope.user_id == "nacho"


def test_memory_failures_degrade_to_empty():
    class BrokenClient:
        def search(self, *a, **k):
            raise RuntimeError("db down")

        def create_thread(self, **k):
            raise RuntimeError("db down")

        def get_thread(self, thread_id):
            raise RuntimeError("db down")

    memory = AgentMemory(BrokenClient())
    assert memory.recall("q") == []
    assert memory.record_task("t", "q", "a") is None


def test_feature_flags(monkeypatch):
    monkeypatch.setenv("AGENTIC_RAG_AGENT_MEMORY", "0")
    assert agent_memory_enabled() is False
    assert build_agent_memory() is None
    monkeypatch.setenv("AGENTIC_RAG_AGENT_MEMORY", "1")
    assert agent_memory_enabled() is True
    monkeypatch.delenv("AGENTIC_RAG_LANGGRAPH", raising=False)
    assert langgraph_enabled() is False
    monkeypatch.setenv("AGENTIC_RAG_LANGGRAPH", "1")
    assert langgraph_enabled() is True


def test_build_agent_memory_without_config_returns_none(monkeypatch):
    monkeypatch.setenv("AGENTIC_RAG_AGENT_MEMORY", "1")
    # Empty config -> get_db_connection raises -> graceful None, no exception.
    assert build_agent_memory(config={}) is None


# --------------------------------------------------------------------------
# LangGraph CoT variant
# --------------------------------------------------------------------------
def test_langgraph_cot_runs_all_four_agents():
    pytest.importorskip("langgraph")
    result = run_cot_graph(
        fake_agents(), "How are chunks stored?",
        context=[{"content": "chunk", "metadata": {}}],
        thread_id="task-lg-1",
        recalled_memories=["prior task used OracleVS"],
    )
    assert result["orchestration"] == "langgraph"
    assert result["thread_id"] == "task-lg-1"
    assert result["plan"].startswith("1. step one")
    assert len(result["reasoning_steps"]) == 2
    assert "finding for step one" in result["answer"]
    # The plan ignores the memory, but the Synthesizer still receives it.
    assert "prior task used OracleVS" in result["answer"]


def test_recalled_task_reaches_every_step_and_is_not_presented_as_done():
    pytest.importorskip("langgraph")
    seen = []
    agents = fake_agents()
    agents["reasoner"].reason = lambda q, step, ctx: seen.append(ctx) or "conclusion"
    run_cot_graph(
        agents, "What did we change?", context=[{"content": "chunk", "metadata": {}}],
        thread_id="task-lg-2",
        recalled_memories=["Q: We raised the limit to 900.\nA: Turn on pooling."],
    )
    assert len(seen) == 2
    for context in seen:
        assert context[-1]["content"] == (
            "In an earlier task this user said: We raised the limit to 900.\n"
            "We then suggested, but it may not have been done: Turn on pooling."
        )


def test_langgraph_checkpoint_can_be_read_by_thread_id():
    pytest.importorskip("langgraph")
    from langgraph.checkpoint.memory import MemorySaver

    from src.cot_graph import build_cot_graph

    saver = MemorySaver()
    app = build_cot_graph(fake_agents(), checkpointer=saver)
    config = {"configurable": {"thread_id": "task-resume"}}
    final = app.invoke({"query": "q", "context": []}, config=config)
    assert final["answer"]
    # State is retrievable afterwards under the same thread id.
    state = app.get_state(config)
    assert state.values["answer"] == final["answer"]
    assert state.values["plan"] == final["plan"]


def test_langgraph_store_records_finished_task():
    pytest.importorskip("langgraph")
    puts = []

    class FakeStore:
        def put(self, namespace, key, value):
            puts.append((namespace, key, value))

    run_cot_graph(
        fake_agents(), "q", context=[], thread_id="task-store",
        store=FakeStore(), user_id="nacho",
    )
    assert puts[0][0] == ("agentic_rag", "nacho")
    assert puts[0][1] == "task-store"
    assert "final answer" in puts[0][2]["answer"]


# --------------------------------------------------------------------------
# A2A handler integration (task id threading, memory recording)
# --------------------------------------------------------------------------
def test_a2a_document_query_threads_task_id_and_records_memory():
    from src.a2a_handler import A2AHandler

    client = FakeMemoryClient()
    memory = AgentMemory(client)
    seen = {}

    class FakeRagAgent:
        agent_memory = memory

        async def query(self, query, collection=None, use_cot=False,
                        max_results=3, task_id=None, user_id=None,
                        use_langgraph=None):
            seen.update(task_id=task_id, user_id=user_id,
                        use_langgraph=use_langgraph)
            thread_id = memory.record_task(task_id, query, "answer",
                                           user_id=user_id)
            return {"answer": "answer", "memory_thread_id": thread_id}

    handler = A2AHandler(FakeRagAgent(), vector_store=None, agent_memory=memory)
    result = asyncio.run(handler.handle_document_query(
        {"query": "q", "use_cot": True, "use_langgraph": True,
         "task_id": "task-a2a-1", "user_id": "nacho"}
    ))
    assert seen == {"task_id": "task-a2a-1", "user_id": "nacho",
                    "use_langgraph": True}
    assert result["task_id"] == "task-a2a-1"
    assert result["memory_thread_id"] == "task-a2a-1"
    assert "task-a2a-1" in client.threads


def test_a2a_document_query_generates_task_id_when_absent():
    from src.a2a_handler import A2AHandler

    class FakeRagAgent:
        agent_memory = None

        async def query(self, query, **kwargs):
            return {"answer": "ok"}

    handler = A2AHandler(FakeRagAgent(), vector_store=None)
    result = asyncio.run(handler.handle_document_query({"query": "q"}))
    assert result["task_id"].startswith("task-")
    assert result["answer"] == "ok"
