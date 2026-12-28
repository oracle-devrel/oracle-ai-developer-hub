"""Integration test: the built Agentic RAG web UI loads and accepts a question.

Launches the FastAPI backend via the backend_server fixture, which serves the
built frontend from ``frontend/dist``, and drives it with Playwright. Requires:
- Oracle DB reachable
- Ollama reachable
- ``frontend/dist`` built (``cd frontend && npm install && npm run build``)
- playwright + chromium installed
"""
from pathlib import Path

import pytest

pytestmark = [
    pytest.mark.integration,
    pytest.mark.requires_oracle,
    pytest.mark.requires_ollama,
    pytest.mark.requires_playwright,
]

_DIST_INDEX = Path(__file__).resolve().parents[2] / "frontend" / "dist" / "index.html"


def _require_built_frontend() -> None:
    if not _DIST_INDEX.exists():
        pytest.skip("frontend not built. Run `cd frontend && npm install && npm run build`")


def test_web_ui_loads_without_error(backend_server, playwright_page):
    """The workbench renders on the FastAPI server without page errors."""
    _require_built_frontend()
    console_errors = []
    playwright_page.on("pageerror", lambda err: console_errors.append(str(err)))
    playwright_page.goto(backend_server, wait_until="networkidle", timeout=60_000)
    assert playwright_page.locator("h1").first.inner_text() == "Ask the knowledge base"
    assert playwright_page.locator(".panel").count() >= 2
    assert console_errors == []


def test_web_ui_accepts_a_question(backend_server, playwright_page):
    """Submitting a question renders the run trace without crashing the UI."""
    _require_built_frontend()
    playwright_page.goto(backend_server, wait_until="networkidle", timeout=60_000)
    textbox = playwright_page.locator("#ask-question")
    textbox.wait_for(timeout=15_000)
    textbox.fill("Hello from the integration test")
    textbox.press("Enter")
    question = playwright_page.locator(".question-text")
    question.wait_for(timeout=15_000)
    assert question.inner_text() == "Hello from the integration test"
    assert "Traceback" not in playwright_page.content()
