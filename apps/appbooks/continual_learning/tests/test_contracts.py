"""Offline checks of the appbook: nothing here opens a database connection or calls a model."""
import ast
import re
from pathlib import Path

APPBOOK = Path(__file__).resolve().parents[1]
REPO = APPBOOK.parents[2]
MAIN = (APPBOOK / "backend" / "main.py").read_text()
ARENA = (APPBOOK / "backend" / "arena.py").read_text()
FRONTEND = "\n".join(path.read_text() for path in (APPBOOK / "frontend").glob("*.js"))
README = (APPBOOK / "README.md").read_text()
NOTEBOOK = REPO / "notebooks" / "continual_learning" / "continual_learning_in_token_space.ipynb"


def routed(node) -> bool:
    return isinstance(node, ast.FunctionDef) and any(
        re.match(r"(app|router)\.(get|post)", ast.unparse(d)) for d in node.decorator_list
    )


def test_every_route_the_page_calls_exists():
    served = set(re.findall(r'@(?:app|router)\.(?:get|post)\(\s*"([^"]+)"', MAIN + ARENA))
    patterns = [re.compile("^" + re.sub(r"\{[^}]+\}", "[^/]+", route) + "$") for route in served]
    called = {
        re.split(r"[$?]", re.sub(r"\$\{[^}]+\}", "x", path.split("${day")[0]))[0]
        for path in re.findall(r'["`](/api/[^"`\s]+)', FRONTEND)
    }
    missing = sorted(path for path in called if not any(p.match(path) for p in patterns))
    assert not missing, missing


def test_every_route_waits_for_the_desk_and_bounds_its_input():
    for source, gate in ((MAIN, "at_lab()"), (ARENA, "HOST.at_lab()")):
        for node in ast.parse(source).body:
            if routed(node) and node.name not in ("status", "events", "resume"):
                assert gate in ast.unparse(node), f"{node.name} does not wait for the desk"
    for source, model in ((MAIN, "Decision"), (ARENA, "ArenaAsk"), (ARENA, "Decision")):
        body = source[source.index(f"class {model}(BaseModel)") :]
        assert "max_length" in body[: body.index("\n\n\n")], f"{model} has an unbounded text field"
    assert "ge=1, le=10" in ARENA  # how many times the exam may be sat in one go


def test_keys_are_never_sent_to_the_browser():
    status = MAIN[MAIN.index('@app.get("/api/status")') : MAIN.index('@app.get("/api/events")')]
    assert "API_KEY" not in status and "environ" not in status
    assert not re.search(r"sk-[A-Za-z0-9]{20,}", MAIN + ARENA + FRONTEND)
    assert "API_KEY" not in ARENA


def test_the_three_agents_differ_only_in_memory():
    """One loop, two switches: every agent is run through run_agent with nothing else changed."""
    specs = re.findall(r'"use_memory": (True|False),\s*"learned": (True|False)', ARENA)
    assert specs[:3] == [("False", "False"), ("True", "False"), ("True", "True")]
    assert specs[3:] == [("False", "False")]  # the exam's control: agent 1 again, only padded
    assert ARENA.count("agent.run_agent(") >= 3 and "temperature" not in ARENA


def test_numbers_come_from_the_run_tables():
    numbers = ARENA[ARENA.index("def numbers()") : ARENA.index("def entity_cards(")]
    assert "FROM cl_runs" in numbers and "cl_arena_log" in numbers and "AS stage" in numbers
    assert "recorded" in FRONTEND and "not a live run" in FRONTEND


def test_dollars_are_labelled_as_illustrative_until_someone_says_otherwise():
    assert re.search(r'os\.getenv\(\s*"PRICE_LABEL",\s*"Illustrative prices"\s*\)', ARENA)
    assert "data.price.label" in FRONTEND


def test_a_reason_never_contradicts_the_grader():
    explain = ARENA[ARENA.index("def explain(") : ARENA.index("def reason(")]
    assert (
        "!= verdict" in explain and "return []" in explain
    )  # lines that disagree with the grader are dropped
    assert "/api/arena/run/" in FRONTEND and "Why it failed" in FRONTEND


def test_no_name_is_defined_twice():
    for source in (MAIN, ARENA):
        names = [
            n.name for n in ast.parse(source).body if isinstance(n, ast.FunctionDef | ast.ClassDef)
        ]
        assert sorted(set(names)) == sorted(names), [n for n in set(names) if names.count(n) > 1]


def test_the_appbook_and_the_notebook_point_at_each_other():
    hub = "https://github.com/oracle-devrel/oracle-ai-developer-hub"
    page = (APPBOOK / "frontend" / "index.html").read_text()
    assert (
        f"{hub}/blob/main/notebooks/continual_learning/continual_learning_in_token_space.ipynb"
        in page
    )
    assert "notebooks/continual_learning" in README
    assert f"{hub}/tree/main/apps/appbooks/continual_learning" in NOTEBOOK.read_text()


def test_the_runbook_tells_an_agent_where_everything_is():
    runbook = (APPBOOK / "AGENTS.md").read_text()
    for needed in (
        "requirements.txt",
        ".env.example",
        "run.sh",
        "/api/status",
        "OCI_GENAI_API_KEY",
        "pytest",
    ):
        assert needed in runbook, f"the runbook does not mention {needed}"
    named = set(re.findall(r"`((?:apps/appbooks|notebooks)/continual_learning[^`\s]*)`", runbook))
    made_later = (".env", ".venv/", "appbook.log")  # created by the steps, and ignored by git
    missing = sorted(p for p in named if not p.endswith(made_later) and not (REPO / p).exists())
    assert (
        len(named) > 12 and not missing
    ), f"the runbook names paths that are not in the repository: {missing}"
    assert "AGENTS.md" in README and "@AGENTS.md" in (APPBOOK / "CLAUDE.md").read_text()
