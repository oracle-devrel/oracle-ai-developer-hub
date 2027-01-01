"""Deterministic hashing embedder — LABELLED FALLBACK, not a semantic model.

Why this exists: PicoOraClaw's Go store embeds in-database with
``VECTOR_EMBEDDING(ALL_MINILM_L12_V2 ...)``, but that ONNX model is not loaded
in every Oracle AI Database Free instance. The bridge uses a feature-hashing
embedder in a separate demo schema without model-generated vectors:

* tokens + token bigrams are hashed (SHA-256, signed) into 384 dims
  (same dimensionality as ALL_MINILM_L12_V2, so vectors can later be
  replaced 1:1 by real model embeddings in the same VECTOR column);
* vectors are L2-normalised, so cosine distance behaves sensibly;
* identical text always yields the identical vector (no randomness).

It captures lexical overlap only. Swap in ``OracleEmbeddings`` /
``OracleDBEmbedder`` with a loaded ONNX model, or any LangChain
``Embeddings`` provider, for production semantic quality — every bridge
function takes the embedder as a parameter for exactly that reason.
"""

from __future__ import annotations

import hashlib
import math
import re

DIM = 384  # matches ALL_MINILM_L12_V2 output dimensionality
_TOKEN = re.compile(r"[a-z0-9]+")


def _features(text: str) -> list[str]:
    tokens = _TOKEN.findall(text.lower())
    bigrams = [f"{a} {b}" for a, b in zip(tokens, tokens[1:])]
    return tokens + bigrams


def hashing_embed(text: str, dim: int = DIM) -> list[float]:
    """Embed one text into a unit-norm ``dim``-vector via signed hashing."""
    vec = [0.0] * dim
    for feat in _features(text):
        digest = hashlib.sha256(feat.encode("utf-8")).digest()
        idx = int.from_bytes(digest[:4], "big") % dim
        sign = 1.0 if digest[4] % 2 == 0 else -1.0
        vec[idx] += sign
    norm = math.sqrt(sum(v * v for v in vec))
    if norm == 0.0:  # empty / punctuation-only text
        return vec
    return [v / norm for v in vec]


def cosine(a: list[float], b: list[float]) -> float:
    """Cosine similarity of two vectors (assumed same length)."""
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


try:  # LangChain interface (langchain-core is a bridge dependency)
    from langchain_core.embeddings import Embeddings

    class HashingEmbeddings(Embeddings):
        """LangChain ``Embeddings`` adapter over :func:`hashing_embed`."""

        def embed_documents(self, texts: list[str]) -> list[list[float]]:
            return [hashing_embed(t) for t in texts]

        def embed_query(self, text: str) -> list[float]:
            return hashing_embed(text)

except Exception:  # pragma: no cover - langchain-core missing
    HashingEmbeddings = None  # type: ignore[assignment]


try:  # Oracle AI Agent Memory interface (oracleagentmemory)
    import numpy as np
    from oracleagentmemory.apis.embedders.embedder import IEmbedder

    class HashingOAMPEmbedder(IEmbedder):
        """``oracleagentmemory`` ``IEmbedder`` adapter over the hashing fallback."""

        @property
        def embedding_dimension(self) -> int:
            return DIM

        @property
        def max_input_tokens(self) -> int:
            return 512

        def embed(self, texts: list[str], *, is_query: bool = False):
            return np.array([hashing_embed(t) for t in texts], dtype=np.float32)

        async def embed_async(self, texts: list[str], *, is_query: bool = False):
            return self.embed(texts, is_query=is_query)

except Exception:  # pragma: no cover - oracleagentmemory missing
    HashingOAMPEmbedder = None  # type: ignore[assignment]
