"""langchain-oracledb leg: OracleVS vector store + Oracle Text retriever
over PicoOraClaw memories.

Two complementary retrievers over the same content:

* ``OracleVS`` (vector): memories are indexed into a bridge-owned table
  ``PICO_BRIDGE_VS`` with the labelled hashing embedder (swap for
  ``OracleEmbeddings`` + a loaded ONNX model in production). This is the
  LangChain-native way to do what Go's ``MemoryStore.Recall`` does with raw
  ``VECTOR_DISTANCE`` SQL.
* ``OracleTextSearchRetriever`` (lexical): Oracle Text ``CONTAINS`` search
  directly over ``PICO_MEMORIES.content`` — no copy, the Go table itself.
  Needs a CONTEXT index on the column; :func:`ensure_text_index` creates it
  idempotently (requires Oracle Text privileges, e.g. CTXAPP on the demo
  schema). If index creation is not permitted, callers get a clear error and
  can fall back to the vector retriever — the notebook demonstrates both.
"""

from __future__ import annotations

from .config import BridgeConfig
from .embedder import HashingEmbeddings
from .pico_store import list_memories

VS_TABLE = "PICO_BRIDGE_VS"
TEXT_INDEX = "IDX_PICO_MEMORIES_CTX"


def build_vector_store(cfg: BridgeConfig, conn=None, embeddings=None):
    """Index current PICO_MEMORIES into OracleVS (idempotent by document id)."""
    from langchain_oracledb import OracleVS
    from langchain_oracledb.vectorstores import DistanceStrategy

    conn = conn or cfg.connect()
    embeddings = embeddings or HashingEmbeddings()
    vs = OracleVS(
        conn,
        embeddings,
        VS_TABLE,
        distance_strategy=DistanceStrategy.COSINE,
        mutate_on_duplicate=True,
    )
    memories = list_memories(conn, cfg.agent_id, limit=200)
    if memories:
        vs.add_texts(
            [m.content for m in memories],
            metadatas=[{"pico_memory_id": m.memory_id, "category": m.category or "",
                        "importance": m.importance, "source": "picooraclaw"}
                       for m in memories],
            ids=[m.memory_id for m in memories],
        )
    return vs, len(memories)


def vector_search(vs, query: str, k: int = 4) -> list[dict]:
    docs = vs.similarity_search_with_score(query, k=k)
    return [{"content": d.page_content, "score": float(score),
             "pico_memory_id": d.metadata.get("pico_memory_id"),
             "category": d.metadata.get("category")} for d, score in docs]


def ensure_text_index(conn) -> str:
    """Create the Oracle Text CONTEXT index on PICO_MEMORIES(content) if absent."""
    cur = conn.cursor()
    cur.execute("SELECT COUNT(*) FROM user_indexes WHERE index_name = :1", [TEXT_INDEX])
    if cur.fetchone()[0]:
        return f"{TEXT_INDEX} already exists"
    cur.execute(
        f"CREATE INDEX {TEXT_INDEX} ON PICO_MEMORIES(content) "
        "INDEXTYPE IS CTXSYS.CONTEXT"
    )
    conn.commit()
    return f"{TEXT_INDEX} created"


def text_retriever(cfg: BridgeConfig, conn=None, k: int = 4):
    """OracleTextSearchRetriever directly over the Go-owned PICO_MEMORIES table."""
    from langchain_oracledb import OracleTextSearchRetriever

    conn = conn or cfg.connect()
    ensure_text_index(conn)
    return OracleTextSearchRetriever(
        client=conn,
        table_name="PICO_MEMORIES",
        column_name="CONTENT",
        k=k,
        return_scores=True,
        returned_columns=["MEMORY_ID", "CATEGORY", "IMPORTANCE"],
    )


def text_search(retriever, query: str) -> list[dict]:
    docs = retriever.invoke(query)
    return [{"content": d.page_content, "metadata": d.metadata} for d in docs]
