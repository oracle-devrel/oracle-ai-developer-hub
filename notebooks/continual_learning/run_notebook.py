"""Run a notebook from top to bottom and save the outputs into the same file.

    python run_notebook.py continual_learning_in_token_space.ipynb

The notebook runs with its own folder as the working directory. A cell that fails stops the run, and what
ran before it is still saved, so the failing cell can be read in place.
"""
import sys
import time
from pathlib import Path

import nbformat
from nbclient import NotebookClient
from nbclient.exceptions import CellExecutionError

path = Path(sys.argv[1]).resolve()
notebook = nbformat.read(path, as_version=4)
client = NotebookClient(
    notebook,
    timeout=1800,
    kernel_name="python3",
    resources={"metadata": {"path": str(path.parent)}},
)
started = time.time()
try:
    client.execute()
    print(
        f"ran {sum(c.cell_type == 'code' for c in notebook.cells)} code cells in {time.time() - started:.0f}s"
    )
except CellExecutionError as error:
    print(f"stopped after {time.time() - started:.0f}s:\n{str(error)[-1500:]}")
    raise SystemExit(1) from error
finally:
    for cell in notebook.cells:  # keep the file small and free of local detail
        cell.metadata.pop("execution", None)
    nbformat.write(notebook, path)
