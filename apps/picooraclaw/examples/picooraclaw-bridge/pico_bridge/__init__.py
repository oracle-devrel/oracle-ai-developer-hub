"""PicoOraClaw Python bridge: Go PICO_* memory, all four Oracle Python packages.

Legs: ``oracledb`` (pico_store), ``oracleagentmemory`` (oamp_bridge),
``langchain-oracledb`` (langchain_bridge), ``langgraph-oracledb``
(langgraph_bridge). See notebooks/picooraclaw_walkthrough.ipynb at the
repository root.
"""

from .config import BridgeConfig
from .embedder import HashingEmbeddings, HashingOAMPEmbedder, hashing_embed

__all__ = ["BridgeConfig", "HashingEmbeddings", "HashingOAMPEmbedder", "hashing_embed"]
