"""Setup shared by the application walkthroughs in this folder.

It holds only the parts that are not the lesson: credentials, loading the embedding
model, checking Ollama, finding an app checkout and the chart theme.
"""

import getpass
import io
import json
import os
import sys
import urllib.request
import zipfile
from pathlib import Path

import oracledb

# langchain-oracledb turns this off when it first embeds. Doing it before any query keeps
# python-oracledb from decoding a cached statement with the old column types.
oracledb.defaults.fetch_lobs = False

EMBED_MODEL = "ALL_MINILM_L12_V2"
EMBED_MODEL_URL = (
    "https://adwc4pm.objectstorage.us-ashburn-1.oci.customer-oci.com/p/"
    "TtH6hL2y25EypZ0-rrczRZ1aXp7v1ONbRBfCiT-BDBN8WLKQ3lgyW6RxCfIFLdA6/n/adwc4pm/b/"
    "OML-ai-models/o/all_MiniLM_L12_v2_augmented.zip"
)
OLLAMA_URL = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/")
if not OLLAMA_URL.startswith("http"):
    OLLAMA_URL = f"http://{OLLAMA_URL}"


def setting(name, default=None):
    """Read an environment variable, or ask for it. Values are never printed."""
    value = os.environ.get(name) or default
    if not value:
        ask = getpass.getpass if "PASSWORD" in name else input
        value = os.environ[name] = ask(f"{name}: ")
    return value


def connect(prefix="ORACLE"):
    """Connect with <prefix>_USER, <prefix>_PASSWORD and ORACLE_DSN."""
    return oracledb.connect(
        user=setting(f"{prefix}_USER"),
        password=setting(f"{prefix}_PASSWORD"),
        dsn=setting("ORACLE_DSN", "localhost:1521/FREEPDB1"),
    )


def load_embedding_model(conn):
    """Load the ONNX embedding model into the connected schema if it is absent."""
    with conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM user_mining_models WHERE model_name = :1", [EMBED_MODEL])
        if cur.fetchone()[0]:
            return EMBED_MODEL
        local = os.environ.get("ONNX_MODEL_FILE")
        if local:
            data = Path(local).read_bytes()
        else:
            print("Downloading the embedding model (about 120 MB, once per schema)...")
            with urllib.request.urlopen(EMBED_MODEL_URL, timeout=600) as response:
                archive = zipfile.ZipFile(io.BytesIO(response.read()))
            data = archive.read(next(n for n in archive.namelist() if n.endswith(".onnx")))
        blob = conn.createlob(oracledb.DB_TYPE_BLOB)
        blob.write(data)
        meta = {
            "function": "embedding",
            "embeddingOutput": "embedding",
            "input": {"input": ["DATA"]},
        }
        cur.execute(
            "BEGIN DBMS_VECTOR.LOAD_ONNX_MODEL(:1, :2, JSON(:3)); END;",
            [EMBED_MODEL, blob, json.dumps(meta)],
        )
    return EMBED_MODEL


def require_ollama(model):
    """Return the model name, or say how to get it."""
    try:
        with urllib.request.urlopen(f"{OLLAMA_URL}/api/tags", timeout=5) as response:
            names = {m["name"] for m in json.load(response)["models"]}
    except OSError as exc:
        raise RuntimeError(f"No Ollama server at {OLLAMA_URL}. Start it, then rerun.") from exc
    if model not in names:
        raise RuntimeError(f"Run `ollama pull {model}`, then rerun this cell.")
    return model


def generate(model, prompt, max_tokens=160):
    """One deterministic completion from the local model."""
    body = {
        "model": model,
        "prompt": prompt,
        "stream": False,
        "options": {"temperature": 0, "seed": 7, "num_predict": max_tokens},
    }
    request = urllib.request.Request(
        f"{OLLAMA_URL}/api/generate",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=300) as response:
        return json.load(response)["response"].strip()


def find_app(name, marker, env):
    """Find apps/<name> above the notebook, or the root of the app's own repository."""
    here = Path.cwd().resolve()
    roots = [Path(os.environ[env]).expanduser()] if os.environ.get(env) else []
    for base in (here, *here.parents):
        roots += [base / "apps" / name, base]
    for root in roots:
        if (root / marker).exists():
            if str(root) not in sys.path:
                sys.path.insert(0, str(root))
            return root
    raise FileNotFoundError(f"{name} not found. Start Jupyter in the repository or set {env}.")


INK, MUTED, PAPER = "#e8e8e8", "#a9aab0", "#141517"
BLUE, ORANGE, GREEN, RED, GREY = "#7aaed6", "#dba552", "#7fb77e", "#d16969", "#55565c"


def use_chart_theme():
    """Dark serif theme matching the diagrams in these notebooks."""
    import matplotlib.pyplot as plt

    plt.rcParams.update(
        {
            "figure.facecolor": PAPER,
            "axes.facecolor": PAPER,
            "savefig.facecolor": PAPER,
            "savefig.dpi": 170,
            "figure.dpi": 150,
            "font.family": "STIXGeneral",
            "mathtext.fontset": "stix",
            "font.size": 13,
            "text.color": INK,
            "axes.labelcolor": MUTED,
            "axes.edgecolor": GREY,
            "xtick.color": MUTED,
            "ytick.color": INK,
            "axes.spines.top": False,
            "axes.spines.right": False,
            "axes.titlelocation": "left",
            "axes.titlesize": 15,
        }
    )


def heatmap(scores, rows, columns, title):
    """Draw a labelled similarity table with the best row of each column in bold."""
    import textwrap

    import matplotlib.pyplot as plt
    from matplotlib.colors import LinearSegmentedColormap

    use_chart_theme()
    shades = LinearSegmentedColormap.from_list("shades", [PAPER, "#2f5f80", BLUE])
    fig, ax = plt.subplots(figsize=(11, 1.6 + 0.34 * len(rows)))
    top = scores.max()
    ax.imshow(scores, cmap=shades, vmin=0, vmax=top, aspect="auto")
    for r, c in ((r, c) for r in range(len(rows)) for c in range(len(columns))):
        best = scores[r, c] == scores[:, c].max()
        ax.text(
            c,
            r,
            f"{scores[r, c]:.2f}",
            ha="center",
            va="center",
            color=PAPER if scores[r, c] > 0.75 * top else INK,
            alpha=1 if scores[r, c] > 0.2 * top else 0.55,
            weight="bold" if best else "normal",
            fontsize=14 if best else 11,
        )
    ax.set_yticks(range(len(rows)), [textwrap.shorten(row, 54, placeholder="...") for row in rows])
    ax.set_xticks(range(len(columns)), ["\n".join(textwrap.wrap(c, 19)) for c in columns])
    ax.xaxis.tick_top()
    ax.tick_params(length=0, labelsize=11.5)
    ax.spines[:].set_visible(False)
    fig.suptitle(title, x=0.01, ha="left", fontsize=15)
    fig.tight_layout()
    plt.show()
