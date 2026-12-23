"""Mirror PicoOraClaw memories into Oracle AI Agent Memory (oracleagentmemory).

PICO_MEMORIES cannot be adopted in place by OAMP (different record model —
see pico_store docstring), so this module copies content through the public
API: one OAMP thread per Pico agent, one typed memory per PICO_MEMORIES row,
transcript turns via ``add_messages``. Provenance is kept in metadata
(``source="picooraclaw"``, ``pico_memory_id=...``) and mirroring is
idempotent by checking already-mirrored ids before inserting.

No LLM is configured: memory *extraction* from messages is disabled
(``extract_memories=False``). ``add_memory``/``search`` need only an embedder —
here the labelled hashing fallback; pass ``OracleDBEmbedder`` with a loaded
ONNX model in production.
"""

from __future__ import annotations

from .config import BridgeConfig
from .embedder import HashingOAMPEmbedder
from .pico_store import PicoMemory, list_memories, list_transcripts

_CATEGORY_TO_TYPE = {
    "preference": "preference",
    "fact": "fact",
    "interest": "fact",
    "long_term": "memory",
}


def make_memory_client(cfg: BridgeConfig, embedder=None, memory_store_id: str = "pico_bridge"):
    """Create an OracleAgentMemory client scoped to a bridge-owned store.

    ``memory_store_id="pico_bridge"`` keeps OAMP's tables (PICO_BRIDGE_*)
    clearly separate from both PicoOraClaw's PICO_* tables and any default
    AGENTS_* schema in the same database.
    """
    from oracleagentmemory.core import MemoryExtractionConfig, OracleAgentMemory, SchemaPolicy

    return OracleAgentMemory(
        connection=cfg.connect(),
        embedder=embedder or HashingOAMPEmbedder(),
        schema_policy=SchemaPolicy.CREATE_IF_NECESSARY,
        memory_store_id=memory_store_id,
        memory_extraction_config=MemoryExtractionConfig(extract_memories=False),
    )


def mirror_memories(client, conn, cfg: BridgeConfig, limit: int = 50) -> dict:
    """Copy PICO_MEMORIES rows into OAMP; skip ones already mirrored."""
    from oracleagentmemory.apis.searchscope import SearchScope

    thread_id = f"picooraclaw-{cfg.agent_id}"
    try:
        thread = client.get_thread(thread_id)
    except Exception:
        thread = client.create_thread(
            thread_id=thread_id,
            user_id=cfg.user_id,
            agent_id=cfg.agent_id,
            metadata={"source": "picooraclaw", "bridge": "picooraclaw-bridge"},
        )
    existing = client.list_memories(user_id=cfg.user_id, agent_id=cfg.agent_id, limit=500)
    seen = set()
    for rec in existing or []:
        meta = getattr(rec, "metadata", None) or {}
        if isinstance(meta, dict) and meta.get("pico_memory_id"):
            seen.add(meta["pico_memory_id"])

    pico_memories: list[PicoMemory] = list_memories(conn, cfg.agent_id, limit=limit)
    added, skipped = [], []
    for mem in pico_memories:
        if mem.memory_id in seen:
            skipped.append(mem.memory_id)
            continue
        memory_id = thread.add_memory(
            mem.content,
            memory_type=_CATEGORY_TO_TYPE.get(mem.category or "", "memory"),
            metadata={
                "source": "picooraclaw",
                "pico_memory_id": mem.memory_id,
                "pico_category": mem.category,
                "pico_importance": mem.importance,
            },
        )
        added.append({"pico_memory_id": mem.memory_id, "oamp_memory_id": str(memory_id)})
    return {"thread_id": thread.thread_id, "added": added, "skipped": skipped,
            "pico_total": len(pico_memories)}


def mirror_transcripts(client, conn, cfg: BridgeConfig, limit: int = 50) -> dict:
    """Copy PICO_TRANSCRIPTS turns into the OAMP thread via add_messages."""
    thread = client.get_thread(f"picooraclaw-{cfg.agent_id}")
    turns = list_transcripts(conn, cfg.agent_id, limit=limit)
    existing = thread.get_messages() or []
    if not turns or len(existing) >= len(turns):
        return {"thread_id": thread.thread_id, "messages_added": 0,
                "messages_existing": len(existing)}
    messages = [{"role": t["role"], "content": t["content"]} for t in turns]
    ids = thread.add_messages(messages)
    return {"thread_id": thread.thread_id, "messages_added": len(ids or [])}


def search_memories(client, cfg: BridgeConfig, query: str, max_results: int = 5) -> list[dict]:
    """Scoped OAMP search over the mirrored Pico memories."""
    from oracleagentmemory.apis.searchscope import SearchScope

    results = client.search(
        query,
        scope=SearchScope(user_id=cfg.user_id, agent_id=cfg.agent_id),
        max_results=max_results,
        # memory-like records only; transcript messages are mirrored too but
        # would otherwise crowd out the long-term memories in recall.
        record_types=["memory", "fact", "preference", "guideline"],
    )
    out = []
    for r in results or []:
        distance = getattr(r, "distance", None)
        meta = getattr(r, "metadata", None) or {}
        out.append({
            "content": getattr(r, "content", None) or str(r),
            "score": (1.0 - float(distance)) if distance is not None else None,
            "memory_type": getattr(getattr(r, "record", None), "record_type", None),
            "pico_memory_id": meta.get("pico_memory_id") if isinstance(meta, dict) else None,
        })
    return out
