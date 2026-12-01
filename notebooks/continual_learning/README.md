# Agent memory engineering: continual learning in token space

One notebook that builds an agent which gets better at its job across three working days while the model
stays frozen. What changes between sessions is what the agent retains, how that is refined, and what is
recalled into the context window. Everything is stored in Oracle AI Database.

|                       |                                                                                                                                  |
| --------------------- | -------------------------------------------------------------------------------------------------------------------------------- |
| **Notebook**          | [`continual_learning_in_token_space.ipynb`](continual_learning_in_token_space.ipynb)                                             |
| **Companion appbook** | [`apps/appbooks/continual_learning`](../../apps/appbooks/continual_learning): the same agent run three ways, live in the browser |
| **Stack**             | Oracle AI Database 26ai, Oracle Agent Memory, xAI Grok on OCI Generative AI, in-database ONNX embeddings                         |

> **AI agents:** to set this up for someone, see [For AI agents](#for-ai-agents) at the end of this file.

## What it covers

The agent is Ada, an assistant on the claims desk of an invented insurer, so no model knows the desk's
systems, limits or house rules before it is told. Twelve Parts follow the four Rs of memory engineering:

| Part      | What it builds                                                                                                                                       |
| --------- | ---------------------------------------------------------------------------------------------------------------------------------------------------- |
| 1 to 3    | The idea, the setup, the desk, an agent with no memory, and an exam of twelve tasks that never changes                                               |
| 4 and 5   | **Retain** and **recall**: traces, facts with provenance, entity memory, and the context window                                                      |
| 6 and 7   | **Refine** and evolve: a source rule for conflicting facts, entity evolution, toolbox evolution, promotion of workflows to skills, persona evolution |
| 8         | The Refine Cycle: one ordered pass between sessions, with a review queue for anything that instructs the agent                                       |
| 9 and 10  | **Reuse**: an ordinary day, then a day on which the handbook and a system change                                                                     |
| 11 and 12 | The scoreboard, a memory changelog, three agents side by side, and what to copy first                                                                |

The saved outputs are from a real run, so the notebook can be read without running it. Sections marked ⭐
are the short path.

## Run it

You need Python 3.11 or later, Docker (the notebook starts Oracle AI Database Free in a container the first
time), and an API key for OCI Generative AI.

```bash
cd notebooks/continual_learning
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env            # then put your OCI Generative AI key in .env
jupyter lab continual_learning_in_token_space.ipynb
```

To run it from top to bottom without opening it, and save the outputs into the file:

```bash
python run_notebook.py continual_learning_in_token_space.ipynb
```

A full run takes about twenty-five minutes and roughly 1.9 million tokens. The three sessions and the seven
sittings of the scoreboard are about fourteen minutes and 750,000 tokens of that. The rest is section 11.5,
which sits the exam twenty times: pass `repeats=1` there for a quick run.

The model does not answer the same way twice, so a rerun moves some scores by a task. Section 11.6 says what
the numbers do and do not show.

## Files

| File                                      | What it is                                                                                      |
| ----------------------------------------- | ----------------------------------------------------------------------------------------------- |
| `continual_learning_in_token_space.ipynb` | The notebook, with saved outputs                                                                |
| `oracle_setup.py`                         | Starts the database, creates the user and loads the embedding model. The appbook imports it too |
| `run_notebook.py`                         | Runs a notebook from top to bottom and saves the outputs in place                               |
| `.env.example`                            | The names of the settings. Copy it to `.env`, which git ignores                                 |
| `img/`                                    | The diagrams the notebook shows                                                                 |

If you already have an Oracle AI Database, set `ORACLE_DSN`, `ORACLE_USER` and `ORACLE_PASSWORD` in `.env`,
and `ORACLE_ADMIN_PASSWORD` if the schema still has to be created.

Run the notebook and the appbook one at a time on Database Free. Each holds its own connections, and the free
edition caps memory.

## For AI agents

You are setting this notebook up for a person. Work in `notebooks/continual_learning`. To run the live appbook
instead, follow [`apps/appbooks/continual_learning/AGENTS.md`](../../apps/appbooks/continual_learning/AGENTS.md).

| What                       | Where                                                                                    |
| -------------------------- | ---------------------------------------------------------------------------------------- |
| The notebook               | `notebooks/continual_learning/continual_learning_in_token_space.ipynb`                   |
| Python packages to install | `notebooks/continual_learning/requirements.txt`                                          |
| Settings template          | `notebooks/continual_learning/.env.example`, copied to `.env` beside it (git-ignored)    |
| Database helper            | `notebooks/continual_learning/oracle_setup.py`: starts Oracle AI Database Free in Docker |
| Headless runner            | `notebooks/continual_learning/run_notebook.py`                                           |
| Diagrams                   | `notebooks/continual_learning/img/`                                                      |
| OCI Generative AI API key  | from the person: OCI Console, Generative AI, API Keys                                    |

1. **Check the prerequisites.** `python3 --version` must be 3.11 or later, and `docker info` must succeed. If
   Docker is not running, ask the person to start it.
2. **Install the packages** into a virtual environment: `python3 -m venv .venv && source .venv/bin/activate`,
   then `pip install -r requirements.txt`.
3. **Create the settings file** with `cp -n .env.example .env`. `OCI_GENAI_ENDPOINT` and `OCI_GENAI_API_KEY`
   need values. Ask the person for the key. Never invent one, never print it, and never commit `.env`.
4. **Reading needs no run.** The notebook's outputs are saved in the file, so to answer questions about it,
   read it.
5. **Ask before a full run.** `python run_notebook.py continual_learning_in_token_space.ipynb` takes about
   twenty-five minutes and 1.9 million tokens, clears the notebook's desk in the database, and overwrites the
   saved outputs. Scores move by a task between runs, so the result notes under the tables may no longer
   match.
6. **For the live demo**, use the appbook instead: follow "For AI agents" in
   [`apps/appbooks/continual_learning/README.md`](../../apps/appbooks/continual_learning/README.md). Do not
   run the notebook while the appbook is working.
