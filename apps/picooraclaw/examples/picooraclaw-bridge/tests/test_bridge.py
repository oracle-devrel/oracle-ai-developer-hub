"""Unit tests (no DB) + integration tests (demo DB, skipped without .env)."""

import math
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pico_bridge.config import BridgeConfig
from pico_bridge.embedder import DIM, HashingEmbeddings, cosine, hashing_embed
from pico_bridge.pico_store import PICO_TABLES, _vec_literal


# ---- unit -----------------------------------------------------------------

def test_hashing_embed_deterministic_unit_norm():
    a, b = hashing_embed("Oracle AI Database memory"), hashing_embed("Oracle AI Database memory")
    assert a == b
    assert len(a) == DIM == 384
    assert math.isclose(math.sqrt(sum(v * v for v in a)), 1.0, rel_tol=1e-9)


def test_hashing_embed_lexical_overlap_scores_higher():
    q = hashing_embed("what database does the assistant use for memory")
    near = hashing_embed("the assistant uses Oracle Database for persistent memory")
    far = hashing_embed("RISC-V embedded Linux boards and I2C bus devices")
    assert cosine(q, near) > cosine(q, far)


def test_hashing_embed_empty_is_zero_vector():
    assert hashing_embed("") == [0.0] * DIM
    assert cosine(hashing_embed(""), hashing_embed("x")) == 0.0


def test_langchain_embeddings_adapter():
    emb = HashingEmbeddings()
    docs = emb.embed_documents(["alpha beta", "gamma"])
    assert len(docs) == 2 and all(len(d) == DIM for d in docs)
    assert emb.embed_query("alpha beta") == docs[0]


def test_vec_literal_format():
    lit = _vec_literal([0.1, -0.2, 0.0])
    assert lit.startswith("[") and lit.endswith("]") and lit.count(",") == 2


def test_config_redacted_hides_password():
    cfg = BridgeConfig(user="PICO_DEMO", password="s3cret-value", dsn="localhost:1522/FREEPDB1")
    assert "s3cret-value" not in str(cfg.redacted())
    assert cfg.redacted()["password"] == "<redacted>"


def test_config_accepts_short_oracle_env_names(monkeypatch):
    for name in ("ORACLE_DB_USERNAME", "ORACLE_DB_PASSWORD", "ORACLE_DB_DSN"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("ORACLE_USER", "LAB_USER")
    monkeypatch.setenv("ORACLE_PASSWORD", "not-a-real-secret")
    monkeypatch.setenv("ORACLE_DSN", "127.0.0.1:15579/FREEPDB1")
    cfg = BridgeConfig.from_env(dotenv=Path("/nonexistent-env-file"))
    assert cfg.user == "LAB_USER"
    assert cfg.oracle_parts() == {"host": "127.0.0.1", "port": 15579, "service": "FREEPDB1"}
    assert "not-a-real-secret" not in str(cfg.redacted())


def test_pico_tables_match_go_schema():
    # pkg/oracle/schema.go tableOrder — keep in sync with the Go store.
    assert PICO_TABLES == [
        "PICO_META", "PICO_MEMORIES", "PICO_DAILY_NOTES", "PICO_SESSIONS",
        "PICO_STATE", "PICO_CONFIG", "PICO_PROMPTS", "PICO_TRANSCRIPTS",
    ]


# ---- integration (require demo DB + seeded PICO_* tables) ------------------

def _cfg_or_skip():
    try:
        cfg = BridgeConfig.from_env()
        conn = cfg.connect()
    except Exception as exc:
        pytest.skip(f"demo DB unavailable: {exc}")
    return cfg, conn


@pytest.mark.integration
def test_pico_tables_exist_and_have_memories():
    from pico_bridge.pico_store import list_memories, table_counts

    cfg, conn = _cfg_or_skip()
    counts = table_counts(conn, cfg.agent_id)
    assert all(v is not None for v in counts.values()), counts
    assert counts["PICO_MEMORIES"] > 0
    memories = list_memories(conn, cfg.agent_id)
    assert memories and all(m.content for m in memories)


@pytest.mark.integration
def test_backfill_and_vector_recall():
    from pico_bridge.pico_store import backfill_embeddings, vector_recall

    cfg, conn = _cfg_or_skip()
    backfill_embeddings(conn, cfg.agent_id)  # idempotent: only NULLs
    hits = vector_recall(conn, "Oracle Database persistent memory", cfg.agent_id, k=3)
    assert hits and hits[0]["score"] > 0


@pytest.mark.integration
def test_oamp_mirror_and_search_idempotent():
    from pico_bridge.oamp_bridge import make_memory_client, mirror_memories, search_memories

    cfg, conn = _cfg_or_skip()
    client = make_memory_client(cfg)
    first = mirror_memories(client, conn, cfg)
    second = mirror_memories(client, conn, cfg)
    assert second["added"] == []  # provenance metadata prevents duplicates
    assert first["pico_total"] > 0
    hits = search_memories(client, cfg, "database memory", max_results=3)
    assert hits


@pytest.mark.integration
def test_langchain_vector_and_text_retrieval():
    from pico_bridge.langchain_bridge import (
        build_vector_store,
        text_retriever,
        text_search,
        vector_search,
    )

    cfg, conn = _cfg_or_skip()
    vs, n = build_vector_store(cfg, conn)
    assert n > 0
    assert vector_search(vs, "Oracle Database memory", k=3)
    retriever = text_retriever(cfg, conn, k=3)
    assert text_search(retriever, "Oracle Database")


@pytest.mark.integration
def test_langgraph_recall_loop_checkpoints():
    from pico_bridge.langgraph_bridge import run_recall_loop
    from pico_bridge.oamp_bridge import make_memory_client, mirror_memories

    cfg, conn = _cfg_or_skip()
    client = make_memory_client(cfg)
    mirror_memories(client, conn, cfg)
    results = run_recall_loop(
        cfg, client,
        ["What database does the assistant use?", "What are the deployment targets?"],
        thread_id="pico-bridge-test",
    )
    assert len(results) == 2
    assert results[0]["recalled"]
    # history accumulates via the OracleSaver checkpoint (2 entries per turn)
    assert results[1]["history_len"] > results[0]["history_len"]
