"""Integration test: CoT query through LocalRAGAgent.

Requires Oracle DB or ChromaDB and Ollama. Checks that the agent returns the
answer, reasoning steps and retrieved context expected by the UI and API.
"""
import sys
from pathlib import Path

import pytest

sys.path.append(str(Path(__file__).parent.parent))

try:
    from src.local_rag_agent import LocalRAGAgent
    from src.store import VectorStore

    _IMPORT_OK = True
    _IMPORT_ERR = ""
except Exception as exc:  # Heavy optional dependencies may be absent.
    _IMPORT_OK = False
    _IMPORT_ERR = str(exc)
    LocalRAGAgent = None
    VectorStore = None

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not _IMPORT_OK, reason=f"Integration deps unavailable: {_IMPORT_ERR}"),
]


def test_cot_agent_response_structure():
    """The CoT agent returns an answer with reasoning steps and context."""
    try:
        from src.OraDBVectorStore import OraDBVectorStore

        vector_store = OraDBVectorStore()
    except Exception:
        vector_store = VectorStore()

    agent = LocalRAGAgent(vector_store, model_name="gemma3:270m", use_cot=True)
    response = agent.process_query("What is self-instruct in AI?")

    assert isinstance(response, dict)
    for key in ("answer", "reasoning_steps", "context"):
        assert key in response, f"Response missing required key: {key}"
