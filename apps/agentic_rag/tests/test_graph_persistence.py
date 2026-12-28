"""Focused lifecycle tests for shared LangGraph Oracle persistence.

No Oracle DB, Ollama or network: the pool/checkpointer/store factories are
fakes, so these tests exercise process-wide setup-once, fallback, explicit
close, existing-connection ownership, and per-request isolation in
``LocalRAGAgent.query``.
"""
from __future__ import annotations

import asyncio
import contextlib
import importlib
import sys
import threading
import types
from pathlib import Path
from types import SimpleNamespace

import pytest

_APP_ROOT = Path(__file__).resolve().parent.parent
if str(_APP_ROOT) not in sys.path:
    sys.path.insert(0, str(_APP_ROOT))

from src import cot_graph as cg  # noqa: E402


class FakePool:
    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.close_calls = 0

    def close(self):
        self.close_calls += 1


class FakeSaver:
    def __init__(self, connection):
        self.conn = connection
        self.setup_calls = 0
        self.close_calls = 0

    def setup(self):
        self.setup_calls += 1

    def close(self):
        self.close_calls += 1


class FakeStore:
    def __init__(self, connection):
        self.conn = connection
        self.setup_calls = 0
        self.close_calls = 0

    def setup(self):
        self.setup_calls += 1

    def close(self):
        self.close_calls += 1


@pytest.fixture(autouse=True)
def _reset_graph_persistence():
    cg.close_graph_persistence()
    yield
    cg.close_graph_persistence()


def _install_factories(monkeypatch, *, pool_error=None, saver_error=None, store_error=None):
    state = {"pools": [], "savers": [], "stores": []}

    def make_pool(config):
        if pool_error:
            raise pool_error
        pool = FakePool(config=config)
        state["pools"].append(pool)
        return pool

    def make_saver(connection):
        if saver_error:
            raise saver_error
        saver = FakeSaver(connection)
        state["savers"].append(saver)
        return saver

    def make_store(connection):
        if store_error:
            raise store_error
        store = FakeStore(connection)
        state["stores"].append(store)
        return store

    monkeypatch.setattr(cg, "_create_oracle_pool", make_pool)
    monkeypatch.setattr(cg, "_new_oracle_saver", make_saver)
    monkeypatch.setattr(cg, "_new_oracle_store", make_store)
    return state


def test_shared_persistence_creates_one_pool_and_setup_once(monkeypatch):
    state = _install_factories(monkeypatch)
    cfg = {"ORACLE_DB_USERNAME": "u"}

    first = cg.get_graph_persistence(cfg)
    second = cg.get_graph_persistence({"ignored": True})

    assert first is second
    assert len(state["pools"]) == 1
    pool = state["pools"][0]
    saver = state["savers"][0]
    store = state["stores"][0]
    assert saver.conn is pool and store.conn is pool  # one shared pool, not raw conns
    assert saver.setup_calls == 1 and store.setup_calls == 1
    assert first.checkpointer is saver and first.store is store
    assert pool.kwargs["config"] is cfg


def test_failed_init_degrades_lazily_and_is_not_retried(monkeypatch):
    calls = 0

    def unavailable(config):
        nonlocal calls
        calls += 1
        raise RuntimeError("db down")

    monkeypatch.setattr(cg, "_create_oracle_pool", unavailable)

    first = cg.get_graph_persistence({})
    second = cg.get_graph_persistence({})

    assert first is second
    assert first.checkpointer is None and first.store is None
    assert calls == 1  # request path must not reconnect/setup on every call


def test_partial_failure_keeps_pool_and_closes_it_once(monkeypatch):
    state = _install_factories(monkeypatch, store_error=RuntimeError("no store schema"))
    persistence = cg.get_graph_persistence({})

    assert persistence.checkpointer is state["savers"][0]
    assert persistence.store is None
    pool = state["pools"][0]
    assert pool.close_calls == 0  # still serving the checkpointer

    cg.close_graph_persistence()
    cg.close_graph_persistence()  # idempotent
    assert pool.close_calls == 1
    assert persistence.closed
    assert persistence.checkpointer is None and persistence.store is None


def test_total_failure_closes_pool_and_close_resets_for_reinit(monkeypatch):
    state = _install_factories(monkeypatch, saver_error=RuntimeError("no ckpt"), store_error=RuntimeError("no store"))
    persistence = cg.get_graph_persistence({})
    assert not persistence.closed
    assert persistence.checkpointer is None and persistence.store is None
    assert state["pools"][0].close_calls == 1

    cg.close_graph_persistence()
    _install_factories(monkeypatch)  # healthy DB after restart
    rebuilt = cg.get_graph_persistence({})
    assert rebuilt is not persistence
    assert rebuilt.checkpointer is not None and rebuilt.store is not None


def test_build_oracle_helpers_preserve_existing_connection_and_never_close_it(monkeypatch):
    state = _install_factories(monkeypatch)
    existing = FakePool(label="caller-owned")

    saver = cg.build_oracle_checkpointer(connection=existing)
    store = cg.build_oracle_store(connection=existing, config={"ignored": True})

    assert saver.conn is existing and store.conn is existing
    assert saver.setup_calls == 1 and store.setup_calls == 1
    assert existing.close_calls == 0
    assert state["pools"] == []  # never created the shared pool

    cg.close_graph_persistence()
    assert existing.close_calls == 0  # caller retains ownership


def test_build_oracle_helpers_without_connection_share_the_lifecycle(monkeypatch):
    state = _install_factories(monkeypatch)

    saver = cg.build_oracle_checkpointer()
    store = cg.build_oracle_store()

    assert saver is state["savers"][0]
    assert store is state["stores"][0]
    assert len(state["pools"]) == 1
    assert saver.setup_calls == 1 and store.setup_calls == 1
    assert saver.conn is store.conn is state["pools"][0]


def test_create_oracle_pool_passes_bounds_and_wallet(monkeypatch):
    calls = []

    fake_oracledb = types.ModuleType("oracledb")

    def create_pool(**kwargs):
        calls.append(kwargs)
        return FakePool(**kwargs)

    fake_oracledb.create_pool = create_pool
    monkeypatch.setitem(sys.modules, "oracledb", fake_oracledb)

    cg._create_oracle_pool({
        "ORACLE_DB_USERNAME": "user",
        "ORACLE_DB_PASSWORD": "pw",
        "ORACLE_DB_DSN": "host:1521/svc",
        "ORACLE_DB_POOL_MIN": "2",
        "ORACLE_DB_POOL_MAX": "6",
        "ORACLE_DB_WALLET_LOCATION": "/wallet",
        "ORACLE_DB_WALLET_PASSWORD": "wpw",
    })
    kwargs = calls[0]
    assert kwargs["user"] == "user" and kwargs["password"] == "pw"
    assert kwargs["dsn"] == "host:1521/svc"
    assert kwargs["min"] == 2 and kwargs["max"] == 6
    assert kwargs["config_dir"] == "/wallet"
    assert kwargs["wallet_location"] == "/wallet"
    assert kwargs["wallet_password"] == "wpw"

    with pytest.raises(ValueError):
        cg._create_oracle_pool({})


# --------------------------------------------------------------------------
# LocalRAGAgent integration with lightweight stubs (no Chroma/Ollama)
# --------------------------------------------------------------------------
@contextlib.contextmanager
def _isolated_local_rag():
    saved = {k: v for k, v in sys.modules.items() if k == "src" or k.startswith("src.")}
    stubs = {
        "src.store": _module("src.store", VectorStore=object),
        "src.agents": _module("src.agents", __path__=[]),
        "src.agents.agent_factory": _module(
            "src.agents.agent_factory",
            create_agents=lambda *a, **k: {},
            normalize_findings=lambda findings: findings,
            memory_context=lambda memories: [],
        ),
        "src.OraDBVectorStore": None,
    }
    for name, module in stubs.items():
        sys.modules[name] = module
    try:
        yield importlib.import_module("src.local_rag_agent")
    finally:
        for key in [k for k in sys.modules if k == "src" or k.startswith("src.")]:
            if key not in saved:
                del sys.modules[key]
        sys.modules.update(saved)


def _module(name, **attrs):
    mod = types.ModuleType(name)
    for key, value in attrs.items():
        setattr(mod, key, value)
    return mod


def test_local_rag_agent_instances_reuse_shared_persistence(monkeypatch):
    state = _install_factories(monkeypatch)
    with _isolated_local_rag() as lra:
        lra.OllamaModelHandler = lambda *a, **k: SimpleNamespace()
        agent_cls = lra.LocalRAGAgent
        first = agent_cls(vector_store=SimpleNamespace(), use_cot=False,
                          agent_memory=False, use_langgraph=True)
        second = agent_cls(vector_store=SimpleNamespace(), use_cot=False,
                           agent_memory=False, use_langgraph=True)

        cp1, st1 = first._graph_persistence()
        cp2, st2 = second._graph_persistence()

        assert cp1 is cp2 is state["savers"][0]
        assert st1 is st2 is state["stores"][0]
        assert len(state["pools"]) == 1
        assert cp1.setup_calls == 1 and st1.setup_calls == 1


def test_local_rag_query_overrides_do_not_mutate_shared_agent():
    with _isolated_local_rag() as lra:
        barrier = threading.Barrier(2, timeout=5)

        class ConcurrentAgent(lra.LocalRAGAgent):
            def process_query(this, query, task_id=None, user_id=None):
                barrier.wait()
                return {
                    "query": query,
                    "collection": this.collection,
                    "use_cot": this.use_cot,
                    "use_langgraph": this.use_langgraph,
                    "instance_id": id(this),
                }

        agent = object.__new__(ConcurrentAgent)
        agent.collection = "Repository Collection"
        agent.use_cot = False
        agent.use_langgraph = True

        async def run_both():
            return await asyncio.gather(
                agent.query("q1", collection="PDF", use_cot=True, use_langgraph=True),
                agent.query("q2", collection="Web", use_cot=False, use_langgraph=False),
            )

        results = asyncio.run(run_both())

        by_query = {r["query"]: r for r in results}
        assert by_query["q1"]["collection"] == "PDF Collection"
        assert by_query["q1"]["use_cot"] is True
        assert by_query["q1"]["use_langgraph"] is True
        assert by_query["q2"]["collection"] == "Web Knowledge Base"
        assert by_query["q2"]["use_cot"] is False
        assert by_query["q2"]["use_langgraph"] is False
        # Each call ran on its own copy; shared agent state is unchanged.
        assert by_query["q1"]["instance_id"] != id(agent)
        assert by_query["q2"]["instance_id"] != id(agent)
        assert by_query["q1"]["instance_id"] != by_query["q2"]["instance_id"]
        assert agent.collection == "Repository Collection"
        assert agent.use_cot is False
        assert agent.use_langgraph is True
