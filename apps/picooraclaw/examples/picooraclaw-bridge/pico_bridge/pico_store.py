"""Read/write the *same* PICO_* tables the Go binary uses, via python-oracledb.

Schema compatibility verdict (verified against ``pkg/oracle/schema.go``):
PicoOraClaw owns 8 tables (PICO_META, PICO_MEMORIES, PICO_DAILY_NOTES,
PICO_SESSIONS, PICO_STATE, PICO_CONFIG, PICO_PROMPTS, PICO_TRANSCRIPTS).
``oracleagentmemory`` manages its *own* tables (AGENTS_* by default) and
cannot adopt PICO_MEMORIES in place — its record model (threads, users,
memory types, links, TTL) has no column-for-column mapping onto
``(memory_id, agent_id, content, embedding, importance, category)``.
So the bridge does the honest thing: it *reads* PICO_* with ``oracledb``
and *mirrors* memories into Oracle AI Agent Memory through its public API,
keeping provenance (``pico_memory_id``) in metadata. The Go store stays the
system of record for the local-first assistant; OAMP adds typed, scoped,
searchable memory for Python agents over the same content.

Embeddings: Go writes ``embedding`` via in-DB ``VECTOR_EMBEDDING()`` when
ALL_MINILM_L12_V2 is loaded, otherwise (after the companion Go fallback fix)
stores the memory with a NULL embedding instead of losing it. The bridge can
backfill NULL embeddings with the labelled hashing embedder so
``VECTOR_DISTANCE`` recall works end-to-end; real model vectors can replace
them later in the same column (same 384 dims).
"""

from __future__ import annotations

from dataclasses import dataclass

from .embedder import hashing_embed

PICO_TABLES = [
    "PICO_META", "PICO_MEMORIES", "PICO_DAILY_NOTES", "PICO_SESSIONS",
    "PICO_STATE", "PICO_CONFIG", "PICO_PROMPTS", "PICO_TRANSCRIPTS",
]


@dataclass
class PicoMemory:
    memory_id: str
    agent_id: str
    content: str
    importance: float
    category: str | None
    has_embedding: bool


def _clob(value) -> str:
    if value is None:
        return ""
    return value.read() if hasattr(value, "read") else str(value)


def table_counts(conn, agent_id: str = "default") -> dict[str, int | None]:
    """Row counts per PICO_* table (None = table does not exist yet)."""
    cur = conn.cursor()
    counts: dict[str, int | None] = {}
    for table in PICO_TABLES:
        try:
            cur.execute(f"SELECT COUNT(*) FROM {table}")
            counts[table] = cur.fetchone()[0]
        except Exception:
            counts[table] = None
    return counts


def list_memories(conn, agent_id: str = "default", limit: int = 50) -> list[PicoMemory]:
    cur = conn.cursor()
    cur.execute(
        """SELECT memory_id, agent_id, content, importance, category,
                  CASE WHEN embedding IS NULL THEN 0 ELSE 1 END
           FROM PICO_MEMORIES WHERE agent_id = :1
           ORDER BY importance DESC, created_at DESC
           FETCH FIRST :2 ROWS ONLY""",
        [agent_id, limit],
    )
    return [
        PicoMemory(r[0], r[1], _clob(r[2]), float(r[3] or 0.5), r[4], bool(r[5]))
        for r in cur.fetchall()
    ]


def list_transcripts(conn, agent_id: str = "default", limit: int = 50) -> list[dict]:
    cur = conn.cursor()
    cur.execute(
        """SELECT session_key, sequence_num, role, content
           FROM PICO_TRANSCRIPTS WHERE agent_id = :1
           ORDER BY session_key, sequence_num FETCH FIRST :2 ROWS ONLY""",
        [agent_id, limit],
    )
    return [{"session_key": r[0], "seq": r[1], "role": r[2], "content": _clob(r[3])}
            for r in cur.fetchall()]


def _vec_literal(vec: list[float]) -> str:
    return "[" + ",".join(f"{v:.6f}" for v in vec) + "]"


def backfill_embeddings(conn, agent_id: str = "default", embed=hashing_embed) -> int:
    """Fill NULL PICO_MEMORIES.embedding values; returns rows updated.

    Only NULLs are touched — vectors written by Go's in-DB ONNX model are
    never overwritten.
    """
    cur = conn.cursor()
    cur.execute(
        "SELECT memory_id, content FROM PICO_MEMORIES "
        "WHERE agent_id = :1 AND embedding IS NULL",
        [agent_id],
    )
    rows = cur.fetchall()
    for memory_id, content in rows:
        vec = _vec_literal(embed(_clob(content)))
        cur.execute(
            "UPDATE PICO_MEMORIES SET embedding = TO_VECTOR(:1), "
            "updated_at = CURRENT_TIMESTAMP WHERE memory_id = :2",
            [vec, memory_id],
        )
    conn.commit()
    return len(rows)


def vector_recall(conn, query: str, agent_id: str = "default", k: int = 5,
                  embed=hashing_embed) -> list[dict]:
    """Cosine recall over PICO_MEMORIES — the same VECTOR_DISTANCE the Go
    ``MemoryStore.Recall`` runs, driven from Python via oracledb."""
    cur = conn.cursor()
    cur.execute(
        """SELECT memory_id, content, importance, category,
                  VECTOR_DISTANCE(embedding, TO_VECTOR(:1), COSINE) AS distance
           FROM PICO_MEMORIES
           WHERE agent_id = :2 AND embedding IS NOT NULL
           ORDER BY distance ASC FETCH FIRST :3 ROWS ONLY""",
        [_vec_literal(embed(query)), agent_id, k],
    )
    return [
        {"memory_id": r[0], "content": _clob(r[1]), "importance": float(r[2] or 0.5),
         "category": r[3], "score": 1.0 - float(r[4])}
        for r in cur.fetchall()
    ]


def remember(conn, content: str, agent_id: str = "default", importance: float = 0.7,
             category: str = "bridge", embed=hashing_embed) -> str:
    """Write a memory the Go assistant will read back (same table/columns).

    This is the reverse direction of the bridge: Python agents can leave
    memories for the local-first Go assistant.
    """
    import uuid

    memory_id = uuid.uuid4().hex[:8]  # Go uses uuid.New().String()[:8]
    cur = conn.cursor()
    cur.execute(
        """INSERT INTO PICO_MEMORIES (memory_id, agent_id, content, embedding, importance, category)
           VALUES (:1, :2, :3, TO_VECTOR(:4), :5, :6)""",
        [memory_id, agent_id, content, _vec_literal(embed(content)), importance, category],
    )
    conn.commit()
    return memory_id
