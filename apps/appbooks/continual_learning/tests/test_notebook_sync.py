"""The notebook and the appbook's harness are two copies of the same code. These tests say when they drift,
and hold the notebook to its own rules: short cells, an explanation before each one, nothing secret."""
import ast
import json
import re
from pathlib import Path

APPBOOK = Path(__file__).resolve().parents[1]
NOTEBOOK = (
    APPBOOK.parents[2]
    / "notebooks"
    / "continual_learning"
    / "continual_learning_in_token_space.ipynb"
)
CORE = APPBOOK / "backend" / "core"
CELLS = json.loads(NOTEBOOK.read_text())["cells"]
CODE = ["".join(cell["source"]) for cell in CELLS if cell["cell_type"] == "code"]
PROSE = ["".join(cell["source"]) for cell in CELLS if cell["cell_type"] == "markdown"]


def flatten(text: str) -> str:
    """Module code calls memory.recall(); the notebook has one namespace and calls recall()."""
    return re.sub(r"\b(memory|skills|persona|refine|sessions|evals|agent)\.(?=[a-z_]+\b)", "", text)


def definitions(source: str) -> dict[str, str]:
    """Each top-level function and assignment in a piece of code, by name, as its syntax tree: two copies
    that differ only in layout or comments are the same code."""
    found = {}
    for node in ast.parse(source).body:
        if isinstance(node, ast.FunctionDef | ast.ClassDef):
            found[node.name] = ast.dump(node)
        elif isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
            found[node.targets[0].id] = ast.dump(node)
    return found


def test_notebook_and_harness_agree():
    in_notebook = {}
    for cell in CODE:  # a later cell may redefine a name: the last one counts
        in_notebook.update(definitions(cell))
    drifted = []
    for module in sorted(CORE.glob("*.py")):
        for name, body in definitions(flatten(module.read_text())).items():
            if name in in_notebook and in_notebook[name] != body:
                drifted.append(f"{module.name}:{name}")
    assert not drifted, f"the notebook and the harness differ in: {drifted}"


def test_code_cells_are_short_and_explained():
    long = [c["id"] for c in CELLS if c["cell_type"] == "code" and len(c["source"]) > 45]
    bare = [
        cell["id"]
        for before, cell in zip(CELLS, CELLS[1:], strict=False)
        if cell["cell_type"] == "code"
        and before["cell_type"] != "markdown"
        and len(cell["source"]) > 12
    ]
    assert {"over 45 lines": long, "no explanation above": bare} == {
        "over 45 lines": [],
        "no explanation above": [],
    }


def test_wording_and_secrets():
    text = "\n".join(PROSE)
    banned = [
        w
        for w in ("webinar", "workshop", "lesson", "course", "class")
        if re.search(rf"\b{w}", text, re.I)
    ]
    assert not banned, f"words the notebook should not use: {banned}"
    whole = NOTEBOOK.read_text()
    assert not re.search(r"sk-[A-Za-z0-9]{20,}", whole), "an API key is in the notebook"
    assert "/Users/" not in whole, "a local path is in the notebook"
