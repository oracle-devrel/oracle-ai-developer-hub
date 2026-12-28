"""Regression tests for the agentic_rag CoT / API / A2A fixes.

Covers: researcher findings reaching the Reasoner (classic CoT), the
``POST /query`` response fields, ``AGENT_ENDPOINTS`` config loading, the
``collection`` parameter of A2A ``agent.query`` and the LangGraph
``checkpoint_backend`` report.

No Oracle DB, Ollama, ChromaDB or network: LLMs, vector stores and agents
are fakes, and heavy app modules are stubbed (see ``_isolated_src``).
"""
import asyncio
import contextlib
import importlib
import sys
import types
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

_APP_ROOT = Path(__file__).resolve().parent.parent
if str(_APP_ROOT) not in sys.path:
    sys.path.insert(0, str(_APP_ROOT))

# Same agent_reasoning stub as test_agent_memory_langgraph / test_smoke_reasoning.
try:
    import agent_reasoning  # noqa: F401
except ImportError:
    _ar = types.ModuleType("agent_reasoning")
    _ar.ReasoningEnsemble = MagicMock()
    _ar_agents = types.ModuleType("agent_reasoning.agents")
    _ar_agents.AGENT_MAP = {}
    sys.modules["agent_reasoning"] = _ar
    sys.modules["agent_reasoning.agents"] = _ar_agents


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------
@contextlib.contextmanager
def _isolated_src(stubs):
    """Install ``stubs`` (module name -> module or None) and restore afterwards.

    Modules under ``src`` imported while the stubs are active (``src.main``,
    ``src.local_rag_agent``, ...) are dropped on exit so they cannot leak
    stubbed dependencies into other tests.
    """
    saved = {k: v for k, v in sys.modules.items() if k == "src" or k.startswith("src.")}
    saved_extra = {name: sys.modules.get(name, "__missing__")
                   for name in stubs if not name.startswith("src.")}
    pkg = importlib.import_module("src")
    saved_attrs = {k.split(".", 1)[1]: getattr(pkg, k.split(".", 1)[1])
                   for k in saved if k != "src" and hasattr(pkg, k.split(".", 1)[1])}
    for name, module in stubs.items():
        sys.modules[name] = module
        if module is not None and name.startswith("src."):
            sys.modules.pop(name, None)
            sys.modules[name] = module
    try:
        yield
    finally:
        for key in [k for k in sys.modules if k.startswith("src.")]:
            if key not in saved:
                del sys.modules[key]
                if hasattr(pkg, key.split(".", 1)[1]):
                    delattr(pkg, key.split(".", 1)[1])
        for key, module in saved.items():
            sys.modules[key] = module
        for attr, value in saved_attrs.items():
            setattr(pkg, attr, value)
        for name, module in saved_extra.items():
            if module == "__missing__":
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = module


def _module(name, **attrs):
    mod = types.ModuleType(name)
    for key, value in attrs.items():
        setattr(mod, key, value)
    return mod


class FakeStore:
    """Vector store with the query surface used by the agents."""

    def __init__(self):
        self.calls = []

    def _query(self, collection, query):
        self.calls.append((collection, query))
        return [{"content": f"{collection} doc", "metadata": {"source": collection},
                 "score": 1.0}]

    def query_pdf_collection(self, query, n_results=3):
        return self._query("pdf", query)

    def query_web_collection(self, query, n_results=3):
        return self._query("web", query)

    def query_repo_collection(self, query, n_results=3):
        return self._query("repo", query)


class PromptLLM:
    """LangChain-style fake LLM keyed on the agent prompt; records prompts."""

    def __init__(self):
        self.prompts = []

    def invoke(self, messages):
        text = "\n".join(m.content for m in messages)
        self.prompts.append(text)
        if "break down this problem" in text:
            content = "1. first step\n2. second step"
        elif "Extract and summarize" in text:
            content = "RESEARCH-SUMMARY-7f3a"
        elif "Analyze the information" in text:
            content = "a conclusion"
        else:
            content = "the final answer"
        return SimpleNamespace(content=content)


def _fake_agents():
    return {
        "planner": SimpleNamespace(plan=lambda q, ctx=None: "1. a\n2. b"),
        "researcher": SimpleNamespace(
            research=lambda q, step: [{"content": f"finding {step}",
                                       "metadata": {"source": "fake"}}]
        ),
        "reasoner": SimpleNamespace(reason=lambda q, step, ctx: f"c: {ctx[0]['content']}"),
        "synthesizer": SimpleNamespace(synthesize=lambda q, steps: "; ".join(steps)),
    }


# --------------------------------------------------------------------------
# (a) classic CoT forwards researcher findings to the reasoner
# --------------------------------------------------------------------------
def test_classic_cot_passes_research_findings_to_reasoner():
    pytest.importorskip("langchain_core")
    stubs = {
        "src.store": _module("src.store", VectorStore=object),
        # Make the optional Oracle store import fail like a missing dependency.
        "src.OraDBVectorStore": None,
    }
    with _isolated_src(stubs):
        from src.agents.agent_factory import create_agents
        from src.local_rag_agent import LocalRAGAgent
        import src.local_rag_agent as lra

        lra.OllamaModelHandler = lambda *a, **k: SimpleNamespace()
        store, llm = FakeStore(), PromptLLM()
        agent = LocalRAGAgent(vector_store=store, use_cot=True,
                              agent_memory=False, use_langgraph=False)
        agent.agents = create_agents(llm, store)

        result = agent.process_query("what is x?")

    reasoner_prompts = [p for p in llm.prompts if "Analyze the information" in p]
    assert len(reasoner_prompts) == 2  # one per plan step
    for prompt in reasoner_prompts:
        assert "RESEARCH-SUMMARY-7f3a" in prompt
        assert "Using general knowledge" not in prompt
    assert result["orchestration"] == "classic"
    # Researcher searched PDF + Web + Repository for each step.
    assert {c for c, q in store.calls if q == "what is x?"} == {"pdf", "web", "repo"}


# --------------------------------------------------------------------------
# (b) POST /query exposes the orchestration fields
# --------------------------------------------------------------------------
def test_post_query_returns_orchestration_fields(monkeypatch):
    testclient = pytest.importorskip("fastapi.testclient")
    from fastapi import APIRouter
    import fastapi.dependencies.utils as fastapi_utils

    # The upload routes declare UploadFile; they are not exercised here, so do
    # not require python-multipart just to import the app.
    monkeypatch.setattr(fastapi_utils, "ensure_multipart_is_installed",
                        lambda: None, raising=False)
    monkeypatch.setenv("AGENTIC_RAG_AGENT_MEMORY", "0")  # never touch Oracle
    seen = {}

    class FakeLocalRAGAgent:
        def __init__(self, *args, **kwargs):
            self.use_langgraph = None

        def process_query(self, query, task_id=None, user_id=None):
            seen.update(task_id=task_id, user_id=user_id,
                        use_langgraph=self.use_langgraph)
            return {
                "answer": "final",
                "reasoning_steps": ["step one", "step two"],
                "context": [{"content": "c", "metadata": {}}],
                "plan": "1. a\n2. b",
                "recalled_memories": ["earlier task"],
                "orchestration": "langgraph",
                "checkpoint_backend": "memory",
                "thread_id": task_id,
                "memory_thread_id": task_id,
            }

    stubs = {
        "dotenv": _module("dotenv", load_dotenv=lambda *a, **k: None),
        "src.pdf_processor": _module("src.pdf_processor", PDFProcessor=lambda: None),
        "src.store": _module("src.store", VectorStore=lambda *a, **k: FakeStore()),
        "src.local_rag_agent": _module("src.local_rag_agent",
                                       LocalRAGAgent=FakeLocalRAGAgent),
        "src.OraDBVectorStore": None,
        "src.OraDBEventLogger": None,
        "src.file_handler": None,
        "src.file_routes": None,
        "src.reasoning.rag_ensemble": None,
        "src.openai_compat": _module("src.openai_compat", router=APIRouter(),
                                     init_openai_compat=lambda **k: None),
        "src.settings": _module("src.settings", router=APIRouter(),
                                get_current_model=lambda: "gemma3:270m",
                                register_model_change_callback=lambda cb: None),
    }
    # a2a_handler needs rag_ensemble at import; provide a light stand-in.
    stubs["src.reasoning.rag_ensemble"] = _module(
        "src.reasoning.rag_ensemble", RAGReasoningEnsemble=MagicMock())
    with _isolated_src(stubs):
        import src.main as main

        client = testclient.TestClient(main.app)
        resp = client.post("/query", json={
            "query": "q", "use_cot": True, "use_langgraph": True,
            "task_id": "task-42", "user_id": "nacho",
        })

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["answer"] == "final"
    assert body["orchestration"] == "langgraph"
    assert body["checkpoint_backend"] == "memory"
    assert body["task_id"] == "task-42"
    assert body["memory_thread_id"] == "task-42"
    assert body["recalled_memories"] == ["earlier task"]
    assert body["plan"] == "1. a\n2. b"
    assert body["reasoning_steps"] == ["step one", "step two"]
    assert body["reasoning"] == "step one\n\nstep two"
    assert seen == {"task_id": "task-42", "user_id": "nacho", "use_langgraph": True}


# --------------------------------------------------------------------------
# (c) agent endpoint config
# --------------------------------------------------------------------------
def _handler():
    from src.a2a_handler import A2AHandler

    return A2AHandler(SimpleNamespace(agent_memory=None), vector_store=None)


def test_agent_endpoints_nested_config_is_read(tmp_path, monkeypatch):
    monkeypatch.delenv("A2A_BASE_URL", raising=False)
    monkeypatch.chdir(tmp_path)
    (tmp_path / "config.yaml").write_text(
        "AGENT_ENDPOINTS:\n"
        "  planner_url: http://planner:8001\n"
        "  researcher_url: http://researcher:8002\n"
        "  reasoner_url: http://reasoner:8003\n"
        "PLANNER_URL: http://legacy-planner:9\n"  # nested form wins
    )
    endpoints = _handler().agent_endpoints
    assert endpoints == {
        "planner_url": "http://planner:8001",
        "researcher_url": "http://researcher:8002",
        "reasoner_url": "http://reasoner:8003",
        "synthesizer_url": "http://localhost:8000",  # falls back to default
    }


def test_agent_endpoints_legacy_flat_keys_still_work(tmp_path, monkeypatch):
    monkeypatch.setenv("A2A_BASE_URL", "http://base:1")
    monkeypatch.chdir(tmp_path)
    (tmp_path / "config.yaml").write_text(
        "PLANNER_URL: http://legacy-planner:9\n"
        "SYNTHESIZER_URL: http://legacy-synth:10\n"
    )
    endpoints = _handler().agent_endpoints
    assert endpoints["planner_url"] == "http://legacy-planner:9"
    assert endpoints["synthesizer_url"] == "http://legacy-synth:10"
    assert endpoints["researcher_url"] == "http://base:1"
    assert endpoints["reasoner_url"] == "http://base:1"


# --------------------------------------------------------------------------
# (d) agent.query researcher honours `collection`
# --------------------------------------------------------------------------
def _researcher_query(**params):
    from src.a2a_handler import A2AHandler

    store = FakeStore()
    handler = A2AHandler(SimpleNamespace(agent_memory=None), vector_store=store)
    handler._call_ollama_api = lambda model, prompt, system_prompt=None: "summary"
    result = asyncio.run(handler.handle_agent_query(
        {"agent_id": "researcher_agent_v1", "query": "q", "step": "the step", **params}
    ))
    return store, result


def test_agent_query_researcher_defaults_to_pdf():
    store, result = _researcher_query()
    assert store.calls == [("pdf", "the step")]
    assert result["findings"][0]["metadata"] == {"source": "pdf"}


@pytest.mark.parametrize("collection,expected", [("Web", "web"), ("Repository", "repo")])
def test_agent_query_researcher_honours_collection(collection, expected):
    store, result = _researcher_query(collection=collection)
    assert store.calls == [(expected, "the step")]
    assert result["findings"][0]["content"] == f"{expected} doc"


def test_agent_query_researcher_general_collection_skips_retrieval():
    store, result = _researcher_query(collection="General")
    assert store.calls == []
    assert result["findings"] == []


def test_agent_query_synthesizer_numbers_sources_in_client_order():
    """The web UI renders [n] as the n-th source it sent, so numbering must follow that order."""
    from src.a2a_handler import A2AHandler

    prompts = []
    handler = A2AHandler(SimpleNamespace(agent_memory=None), vector_store=FakeStore())

    def fake_ollama(model, prompt, system_prompt=None):
        prompts.append(prompt)
        return "a [2]"

    handler._call_ollama_api = fake_ollama
    result = asyncio.run(handler.handle_agent_query({
        "agent_id": "synthesizer_agent_v1",
        "query": "q",
        "reasoning_steps": ["s"],
        "context": [
            {"content": "first chunk", "metadata": {"source": "a.pdf"}},
            {"content": "second chunk", "metadata": {}},
        ],
    }))
    assert result["answer"] == "a [2]"
    assert "[1] (a.pdf) first chunk\n[2] second chunk" in prompts[0]


# --------------------------------------------------------------------------
# (e) LangGraph reports the checkpoint backend
# --------------------------------------------------------------------------
def test_langgraph_reports_memory_checkpoint_backend_without_oracle():
    pytest.importorskip("langgraph")
    from src.cot_graph import run_cot_graph

    result = run_cot_graph(_fake_agents(), "q", context=[{"content": "c"}],
                           thread_id="task-cp")
    assert result["orchestration"] == "langgraph"
    assert result["checkpoint_backend"] == "memory"
    # Findings reach the reasoner here too (shared normaliser).
    assert result["reasoning_steps"] == ["c: finding a", "c: finding b"]


def test_langgraph_non_oracle_saver_is_reported_as_memory():
    pytest.importorskip("langgraph")
    from langgraph.checkpoint.memory import MemorySaver
    from src.cot_graph import run_cot_graph

    result = run_cot_graph(_fake_agents(), "q", context=[], thread_id="task-cp2",
                           checkpointer=MemorySaver())
    assert result["checkpoint_backend"] == "memory"
