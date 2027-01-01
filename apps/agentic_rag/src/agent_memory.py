"""Oracle AI Agent Memory (``oracleagentmemory``) integration for agentic_rag.

One memory thread per A2A task: the planner/researcher/reasoner/synthesizer
turns of a task are stored as thread messages, a short fact is added with
``add_memory``, and the planner recalls prior tasks for the same user via
``memory.search(..., scope=SearchScope(user_id=...))`` before planning.

This augments (does not replace) the raw-SQL ``OraDBEventLogger``: the event
logger remains the audit trail, Agent Memory is the semantic recall layer.

Everything here is feature-flagged and degrades gracefully:

- ``AGENTIC_RAG_AGENT_MEMORY=0`` disables it entirely.
- If ``oracleagentmemory`` is not installed, no Oracle config is present, or
  the database is unreachable, :func:`build_agent_memory` returns ``None``
  and callers simply skip recall/recording. Existing behaviour is unchanged.

Embeddings: the in-database ``ALL_MINILM_L12_V2`` model via
``langchain-oracledb``'s ``OracleEmbeddings`` when it is loaded in the
database; otherwise a deterministic local hashing embedder (384-dim, same
width) so the feature still works offline. The hashing embedder is a
teaching fallback, not a semantic model -- load the ONNX model with
``python -m src.load_model`` for production recall quality.
"""
from __future__ import annotations

import hashlib
import logging
import math
import os
import re
import uuid
from typing import Any, Dict, List, Optional, Sequence

logger = logging.getLogger(__name__)

ENV_FLAG = "AGENTIC_RAG_AGENT_MEMORY"


def agent_memory_enabled() -> bool:
    """Feature flag: on unless explicitly disabled."""
    return os.getenv(ENV_FLAG, "1").strip().lower() not in ("0", "false", "no", "off")


def _hashing_vectors(texts: Sequence[str], dim: int = 384):
    import numpy as np

    rows = []
    for text in texts:
        vec = [0.0] * dim
        for tok in re.findall(r"[a-z0-9]+", (text or "").lower()):
            vec[int(hashlib.md5(tok.encode()).hexdigest(), 16) % dim] += 1.0
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        rows.append([v / norm for v in vec])
    return np.asarray(rows, dtype=np.float32)


def _make_embedder(connection):
    """Return an oracleagentmemory IEmbedder, preferring in-DB embeddings."""
    from oracleagentmemory.apis.embedders.embedder import IEmbedder

    class _HashingEmbedder(IEmbedder):
        """Deterministic offline fallback (not semantic)."""

        @property
        def embedding_dimension(self):  # noqa: D102
            return 384

        def embed(self, texts, *, is_query=False):
            return _hashing_vectors(list(texts))

        async def embed_async(self, texts, *, is_query=False):
            return self.embed(texts, is_query=is_query)

    try:
        # Probe first so a missing in-DB model does not spam a traceback.
        cursor = connection.cursor()
        cursor.execute(
            "select count(*) from user_mining_models "
            "where model_name = 'ALL_MINILM_L12_V2'"
        )
        if not cursor.fetchone()[0]:
            raise ValueError("ALL_MINILM_L12_V2 not loaded in this database")
        from langchain_oracledb import OracleEmbeddings

        provider = OracleEmbeddings(
            conn=connection,
            params={"provider": "database", "model": "ALL_MINILM_L12_V2"},
        )
        probe = provider.embed_query("agent memory embedding probe")
        if not probe:
            raise ValueError("empty embedding from in-database model")

        class _OracleEmbedder(IEmbedder):
            @property
            def embedding_dimension(self):
                return len(probe)

            def embed(self, texts, *, is_query=False):
                import numpy as np

                return np.asarray(
                    provider.embed_documents(list(texts)), dtype=np.float32
                )

            async def embed_async(self, texts, *, is_query=False):
                return self.embed(texts, is_query=is_query)

        logger.info("Agent Memory embeddings: in-database ALL_MINILM_L12_V2")
        return _OracleEmbedder()
    except Exception as exc:  # model not loaded / langchain-oracledb missing
        logger.warning(
            "Agent Memory embeddings: in-database model unavailable (%s); "
            "using deterministic hashing fallback",
            exc,
        )
        return _HashingEmbedder()


class AgentMemory:
    """Thin, failure-isolating wrapper around ``OracleAgentMemory``.

    ``client`` is injectable so unit tests can pass a fake; production code
    should use :func:`build_agent_memory`.
    """

    def __init__(self, client: Any, default_user_id: Optional[str] = None, *, owned_connection=None):
        self._client = client
        self._owned_connection = owned_connection
        self.default_user_id = default_user_id or f"local-{uuid.uuid4().hex}"

    @property
    def client(self):
        return self._client

    def close(self):
        """Stop the SDK before releasing a connection created by this wrapper."""
        try:
            self._client.close()
        finally:
            if self._owned_connection is not None:
                self._owned_connection.close()
                self._owned_connection = None

    def recall(self, query: str, user_id: Optional[str] = None,
               max_results: int = 3) -> List[str]:
        """Recall finished tasks for this user. Returns [] on any failure.

        Only facts (a question with its final answer) are searched. The plan and
        reasoning messages stay in the thread, but they are model guesses and must
        not come back later as things the user did.
        """
        try:
            from oracleagentmemory.apis.searchscope import SearchScope

            results = self._client.search(
                query,
                scope=SearchScope(user_id=user_id or self.default_user_id),
                max_results=max_results,
                record_types=["fact"],
            )
            texts = []
            for result in results or []:
                text = getattr(result, "content", None) or getattr(result, "text", None)
                if text is None and isinstance(result, dict):
                    text = result.get("content") or result.get("text")
                if text:
                    texts.append(str(text))
            return texts
        except Exception as exc:
            logger.warning("Agent Memory recall failed, continuing without it: %s", exc)
            return []

    def _thread(self, task_id: str, user_id: str):
        try:
            thread = self._client.create_thread(
                thread_id=task_id,
                user_id=user_id,
                metadata={"source": "agentic_rag", "a2a_task_id": task_id},
            )
        except Exception:
            # Thread already exists (retry / second turn of the same task).
            thread = self._client.get_thread(task_id)
        if thread.user_id != user_id:
            raise ValueError("This task belongs to another memory scope")
        return thread

    def record_task(
        self,
        task_id: Optional[str],
        query: str,
        answer: str,
        user_id: Optional[str] = None,
        turns: Optional[Sequence[Dict[str, str]]] = None,
    ) -> Optional[str]:
        """Store one A2A task as a memory thread. Returns thread id or None."""
        task_id = task_id or f"task-{uuid.uuid4().hex[:12]}"
        user_id = user_id or self.default_user_id
        try:
            thread = self._thread(task_id, user_id)
            messages: List[Dict[str, str]] = [{"role": "user", "content": query}]
            for turn in turns or []:
                content = (turn.get("content") or "").strip()
                if content:
                    messages.append({"role": "assistant", "content": content})
            if answer:
                messages.append({"role": "assistant", "content": answer})
            thread.add_messages(messages)
            if answer:
                thread.add_memory(
                    f"Q: {query}\nA: {answer[:1000]}",
                    memory_type="fact",
                    metadata={"a2a_task_id": task_id, "source": "agentic_rag"},
                )
            return task_id
        except Exception as exc:
            logger.warning("Agent Memory record_task failed, continuing: %s", exc)
            return None


def build_agent_memory(connection=None, config: Optional[Dict[str, Any]] = None,
                       embedder=None) -> Optional[AgentMemory]:
    """Build AgentMemory from an existing connection or app config.

    Returns ``None`` (feature off) when disabled, uninstalled, unconfigured
    or unreachable -- never raises into the request path.
    """
    if not agent_memory_enabled():
        logger.info("Agent Memory disabled via %s=0", ENV_FLAG)
        return None
    try:
        from oracleagentmemory.core import (
            MemoryExtractionConfig,
            OracleAgentMemory,
            SchemaPolicy,
        )
    except ImportError:
        logger.warning("oracleagentmemory not installed; Agent Memory disabled")
        return None
    owned_connection = None
    try:
        if connection is None:
            from .db_utils import get_db_connection, load_config

            connection = owned_connection = get_db_connection(load_config() if config is None else config)
        client = OracleAgentMemory(
            connection=connection,
            embedder=embedder or _make_embedder(connection),
            # No LLM extraction: turns/facts are written explicitly, so no
            # extraction model (or API key) is required.
            memory_extraction_config=MemoryExtractionConfig(extract_memories=False),
            schema_policy=SchemaPolicy.CREATE_IF_NECESSARY,
            memory_store_id=os.getenv("AGENTIC_RAG_MEMORY_STORE_ID", "agentic_rag"),
        )
        logger.info("Oracle AI Agent Memory enabled (one thread per A2A task)")
        return AgentMemory(client, owned_connection=owned_connection)
    except Exception as exc:
        if owned_connection is not None:
            owned_connection.close()
        logger.warning("Agent Memory unavailable, continuing without it: %s", exc)
        return None
