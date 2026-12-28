"""The app against the real agent-reasoning package and a fake Ollama server.

The other suites stub ``agent_reasoning``, so they cannot notice when the package and
the app disagree. These tests run the installed package over HTTP. They skip when the
package or FastAPI is missing, as in the pytest-only smoke run.
"""
import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

agent_reasoning = pytest.importorskip("agent_reasoning")
if not hasattr(agent_reasoning, "__version__"):
    pytest.skip("agent-reasoning is stubbed in this run", allow_module_level=True)
pytest.importorskip("trafilatura")
fastapi = pytest.importorskip("fastapi")
testclient = pytest.importorskip("fastapi.testclient")

from src import openai_compat  # noqa: E402
from src.agents.plan import plan_steps  # noqa: E402
from src.openai_models import REASONING_MODELS  # noqa: E402
from src.reasoning.rag_ensemble import RAGReasoningEnsemble  # noqa: E402

QUESTION = "What is the average speed?"


class FakeStore:
    def __init__(self, text="The train covers 60 km in 45 minutes."):
        self.text = text

    def _hits(self, query, n_results=3):
        return [{"content": self.text, "metadata": {"source": "train.pdf"}, "score": 0.9}]

    query_pdf_collection = query_web_collection = _hits
    query_repo_collection = query_general_collection = _hits


@pytest.fixture
def ollama(monkeypatch):
    """Fake Ollama; returns the list of prompts it received.

    Like a thinking model on a small token budget, it answers nothing unless thinking
    is switched off.
    """
    prompts = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            prompts.append(body["prompt"])
            missing = body["model"] == "missing"
            reply = {"error": "model 'missing' not found"} if missing else {
                "response": "" if body.get("think") is not False
                else "Step 1: 45 min is 0.75 h.\nFinal Answer: 80 km/h",
                "done": True, "prompt_eval_count": 7, "eval_count": 5,
            }
            data = json.dumps(reply).encode()
            self.send_response(404 if missing else 200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
    # Without a scheme, as Ollama's own documentation writes it.
    monkeypatch.setenv("OLLAMA_HOST", f"127.0.0.1:{server.server_port}")
    yield prompts
    server.shutdown()
    server.server_close()


@pytest.fixture
def client(ollama):
    def make(model="test-model"):
        openai_compat.init_openai_compat(
            vector_store=FakeStore(), reasoning_ensemble=None, config={"model_name": model}
        )
        app = fastapi.FastAPI()
        app.include_router(openai_compat.router)
        return testclient.TestClient(app)

    return make


def ask(client, model, stream=False, messages=None):
    return client.post("/v1/chat/completions", json={
        "model": model, "stream": stream,
        "messages": messages or [{"role": "user", "content": QUESTION}],
    })


def deltas(response):
    lines = [line[6:] for line in response.text.splitlines() if line.startswith("data: {")]
    return [json.loads(line)["choices"][0]["delta"] for line in lines]


@pytest.mark.parametrize("model", list(REASONING_MODELS))
def test_every_model_runs_its_strategy(client, ollama, model):
    api = client()
    ask(api, "standard")
    standard = list(ollama)
    ollama.clear()
    response = ask(api, model)
    assert response.status_code == 200, response.text
    assert response.json()["choices"][0]["message"]["content"].strip()
    assert (ollama == standard) == (model == "standard")


def test_rag_models_send_retrieved_context(client, ollama):
    api = client()
    ask(api, "standard")
    ask(api, "standard-rag")
    assert "60 km in 45 minutes" not in ollama[0]
    assert "60 km in 45 minutes" in ollama[1]


def test_answer_and_trace_are_separate(client):
    api = client()
    message = ask(api, "tot").json()["choices"][0]["message"]
    assert "Exploring branches" in message["reasoning_content"]
    assert "Exploring branches" not in message["content"]

    chunks = deltas(ask(api, "tot", stream=True))
    assert "Exploring branches" in "".join(c.get("reasoning_content", "") for c in chunks)
    answer = "".join(c.get("content", "") for c in chunks)
    assert "80 km/h" in answer and "Exploring branches" not in answer


def test_earlier_turns_reach_the_model(client, ollama):
    ask(client(), "standard", messages=[
        {"role": "user", "content": "My train is called Aurora."},
        {"role": "assistant", "content": "Noted."},
        {"role": "user", "content": "What is it called?"},
    ])
    assert "Aurora" in ollama[0] and "What is it called?" in ollama[0]


def test_attached_file_reaches_the_model(client, ollama, monkeypatch):
    async def attach(message):
        return "Summarize it", "FILE: quarterly notes", None

    api = client()
    monkeypatch.setattr(openai_compat, "_file_handler", object())
    monkeypatch.setattr(openai_compat, "process_file_references", attach)
    ask(api, "standard", messages=[{"role": "user", "content": "@notes.txt Summarize it"}])
    assert "quarterly notes" in ollama[0]


def test_unknown_model_is_rejected(client):
    assert ask(client(), "nonexistent-model").status_code == 400


def test_ollama_failure_is_reported(client):
    api = client("missing")
    assert ask(api, "cot").status_code == 500
    assert "not found" in "".join(c.get("content", "") for c in deltas(ask(api, "cot", stream=True)))


def test_a2a_agents_get_an_answer_from_thinking_models(ollama):
    from src.a2a_handler import A2AHandler

    handler = A2AHandler.__new__(A2AHandler)
    assert "80 km/h" in handler._call_ollama_api("test-model", QUESTION)


def collect(ensemble, **kwargs):
    async def run():
        return [event async for event in ensemble.run_with_streaming(QUESTION, **kwargs)]

    return asyncio.run(run())


def test_ensemble_runs_every_listed_strategy(ollama):
    ensemble = RAGReasoningEnsemble(model_name="test-model")
    for strategy in ensemble.available_strategies:
        result = collect(ensemble, strategies=[strategy])[-1].data["result"]
        assert result.winner["strategy"] == strategy
        assert result.winner["response"].strip()


@pytest.mark.parametrize(("strategy", "param"), [
    ("tot", "depth"), ("self_reflection", "max_turns"), ("consistency", "samples"),
])
def test_ensemble_settings_change_the_run(ollama, strategy, param):
    ensemble = RAGReasoningEnsemble(model_name="test-model")
    collect(ensemble, strategies=[strategy], config={strategy: {param: 1}})
    small = len(ollama)
    collect(ensemble, strategies=[strategy], config={strategy: {param: 3}})
    assert len(ollama) - small > small


def test_ensemble_reports_failure_with_the_reason(ollama):
    ensemble = RAGReasoningEnsemble(model_name="missing")
    with pytest.raises(Exception, match="not found"):
        collect(ensemble, strategies=["cot", "tot"])


def test_leaving_the_stream_stops_the_run(ollama):
    ensemble = RAGReasoningEnsemble(model_name="test-model")
    stopped = []

    async def slow_run(*args, **kwargs):
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            stopped.append(True)
            raise

    ensemble.ensemble.run = slow_run

    async def leave_early():
        events = ensemble.run_with_streaming(QUESTION, strategies=["cot"])
        async for event in events:
            if event.message.endswith(": starting"):
                break
        pending = asyncio.ensure_future(events.__anext__())
        await asyncio.sleep(0.01)
        pending.cancel()
        await asyncio.gather(pending, return_exceptions=True)
        await asyncio.sleep(0)

    asyncio.run(leave_early())
    assert stopped


def test_plan_steps_leave_out_the_talk_around_the_list():
    plan = """Self-consistency picks the answer by **majority vote**:

1.  **Generate**: Answer the question several times.
    - Use sampling.
2.  **Vote**: Count the answers.
The largest group wins.

This method needs no training."""
    assert plan_steps(plan) == [
        "**Generate**: Answer the question several times. - Use sampling.",
        "**Vote**: Count the answers. The largest group wins.",
    ]


@pytest.mark.parametrize("plan, steps", [
    ("Here is the plan:\n- find it\n- read it", ["find it", "read it"]),
    ("### Step 1: Find it\nLook around.\n### Step 2: Read it", ["Find it Look around.", "Read it"]),
    ("Find it\n\nRead it", ["Find it", "Read it"]),
    ("  1. Find it\n  2. Read it", ["Find it", "Read it"]),
    ("", []),
    ("1. Check the log\n09:00 hand over\n1.5 hours later\n2. Restart",
     ["Check the log 09:00 hand over 1.5 hours later", "Restart"]),
])
def test_plan_steps_formats(plan, steps):
    assert plan_steps(plan) == steps
