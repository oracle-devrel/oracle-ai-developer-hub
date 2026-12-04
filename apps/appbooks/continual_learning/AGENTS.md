# Instructions for coding agents

Your job: get the appbook **Three agents, one desk** running on this machine at http://127.0.0.1:8745 for the
person you are working with, and confirm it works. Everything you need is in this repository or is fetched
by the steps below. Follow the steps in order and run the check after each one.

All paths in this file are relative to the repository root. Find it with `git rev-parse --show-toplevel`. If
the repository is not on the machine yet:

```bash
git clone https://github.com/oracle-devrel/oracle-ai-developer-hub.git
cd oracle-ai-developer-hub
```

## Where everything is

In the repository:

| What                                  | Where                                                                  |
| ------------------------------------- | ---------------------------------------------------------------------- |
| This runbook                          | `apps/appbooks/continual_learning/AGENTS.md`                           |
| The appbook                           | `apps/appbooks/continual_learning/`                                    |
| The launcher                          | `apps/appbooks/continual_learning/run.sh`                              |
| Python packages to install            | `apps/appbooks/continual_learning/requirements.txt`                    |
| The notebook's packages (pulled in)   | `notebooks/continual_learning/requirements.txt`                        |
| Settings template                     | `notebooks/continual_learning/.env.example`                            |
| Settings (you create it, git-ignored) | `notebooks/continual_learning/.env`                                    |
| Database helper                       | `notebooks/continual_learning/oracle_setup.py`                         |
| Server                                | `apps/appbooks/continual_learning/backend/main.py`                     |
| The three agents, numbers, exam       | `apps/appbooks/continual_learning/backend/arena.py`                    |
| The agent's own code                  | `apps/appbooks/continual_learning/backend/core/`                       |
| The page (no build step)              | `apps/appbooks/continual_learning/frontend/`                           |
| Offline tests                         | `apps/appbooks/continual_learning/tests/test_contracts.py`             |
| Notebook and code in step             | `apps/appbooks/continual_learning/tests/test_notebook_sync.py`         |
| Live walkthrough                      | `apps/appbooks/continual_learning/tests/walkthrough.py`                |
| What the page shows, for people       | `apps/appbooks/continual_learning/README.md`                           |
| The notebook this is the companion to | `notebooks/continual_learning/continual_learning_in_token_space.ipynb` |

Fetched or created while you work:

| What                      | Where it comes from                                                                        | Where it ends up                                             |
| ------------------------- | ------------------------------------------------------------------------------------------ | ------------------------------------------------------------ |
| Virtual environment       | `python3 -m venv` (step 2)                                                                 | `apps/appbooks/continual_learning/.venv/` (git-ignored)      |
| Python packages           | PyPI, through `pip`                                                                        | that virtual environment                                     |
| Oracle AI Database Free   | `container-registry.oracle.com/database/free:latest-lite`, pulled by `oracle_setup.py`     | Docker container `token-space-oracle-26ai`, port 1521        |
| Database user and tables  | created by the server at start                                                             | user `TOKEN_SPACE`; tables named `CL_*` and `ADA_*`          |
| Embedding model           | `all_MiniLM_L12_v2.onnx`, downloaded by `oracle_setup.py` from Oracle Object Storage       | `~/.cache/oracle-onnx/`, then loaded into the database       |
| The model that answers    | xAI Grok on OCI Generative AI, at the address in `OCI_GENAI_ENDPOINT`                      | called over HTTPS; nothing is installed                      |
| OCI Generative AI API key | the person. They create one in the OCI Console under Generative AI, API Keys ([how][keys]) | `OCI_GENAI_API_KEY` in `notebooks/continual_learning/.env`   |
| Server log                | step 4                                                                                     | `apps/appbooks/continual_learning/appbook.log` (git-ignored) |

[keys]: https://docs.oracle.com/iaas/Content/generative-ai/api-keys.htm

Addresses once it is running:

| What                      | Address                                 |
| ------------------------- | --------------------------------------- |
| The page                  | http://127.0.0.1:8745                   |
| Is it ready               | http://127.0.0.1:8745/api/status        |
| Where the desk is         | http://127.0.0.1:8745/api/arena/state   |
| Every run and its numbers | http://127.0.0.1:8745/api/arena/numbers |

## Steps

### 1. Check the machine

```bash
python3 --version      # 3.11 or later
docker info            # must succeed
bash --version         # run.sh is a bash script: macOS, Linux or WSL
```

If Docker is not running, ask the person to start it. Do not install Docker yourself.

### 2. Install the packages

```bash
cd apps/appbooks/continual_learning
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
cd -
```

Check: `apps/appbooks/continual_learning/.venv/bin/python -c "import fastapi, oracledb, openai, oracleagentmemory"`
prints nothing and exits 0. `run.sh` uses this `.venv` by itself when it is there.

### 3. Create the settings file

```bash
cp -n notebooks/continual_learning/.env.example notebooks/continual_learning/.env
```

`OCI_GENAI_API_KEY` must have a value, and `OCI_GENAI_ENDPOINT` must be the region the key belongs to. Ask the
person for the key and the region. Never invent a key, never print it, and never commit `.env`.

Check: `grep -Ec '^OCI_GENAI_API_KEY=.+' notebooks/continual_learning/.env` prints `1`.

Leave the `ORACLE_*` lines commented out unless the person has their own database: the defaults start a
local one in Docker.

### 4. Start the server

```bash
./apps/appbooks/continual_learning/run.sh > apps/appbooks/continual_learning/appbook.log 2>&1 &
```

### 5. Wait until it is ready

```bash
until curl -s http://127.0.0.1:8745/api/status | grep -q '"ready": *true'; do sleep 10; done
```

The first start can take ten minutes: it pulls the database image, creates the user and loads the embedding
model. Later starts take seconds. While you wait, `curl -s http://127.0.0.1:8745/api/status` shows `"error"`:
if it is not `null`, read it and use the table under "If something goes wrong".

### 6. Check that it works

Offline tests, which need no database:

```bash
apps/appbooks/continual_learning/.venv/bin/python -m pytest apps/appbooks/continual_learning/tests -q
```

One live question. It makes three real model calls, a few thousand tokens:

```bash
curl -s -X POST http://127.0.0.1:8745/api/arena/ask -H 'Content-Type: application/json' \
  -d '{"handler": "Marcus Webb", "ask": "Pull up 431940 for me."}'
sleep 40
curl -s http://127.0.0.1:8745/api/arena/numbers | grep -o '"arm": *"[a-z]*"' | sort | uniq -c
```

Check: the last command lists the three agents, `none`, `memory` and `learned`, with at least one run each.

### 7. Hand over

Tell the person:

- the appbook is at http://127.0.0.1:8745
- the walkthrough is in `apps/appbooks/continual_learning/README.md` and starts with "Reset the desk"
- to stop the server: `pkill -f "uvicorn main:app"`
- the database container keeps running after that. `docker stop token-space-oracle-26ai` stops it, and its
  data is kept

## If something goes wrong

| What you see                                                                       | What to do                                                                                                                                    |
| ---------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------- |
| `run.sh` prints "Some packages are missing"                                        | Repeat step 2, or run the `pip install` line it prints                                                                                        |
| `"error"` mentions `docker` or a refused connection                                | Docker is not running. Ask the person to start it, then restart the server                                                                    |
| `"error"` says the container is not running and `ORACLE_ADMIN_PASSWORD` is not set | Another database already answers on port 1521. Set `ORACLE_DSN=127.0.0.1:1531/FREEPDB1` in `.env` so this one gets its own port, then restart |
| A question fails and the message names `OCI_GENAI_API_KEY` or says 401             | The key is missing or wrong, or the endpoint is for another region. Ask the person, fix `.env`, restart                                       |
| "Address already in use"                                                           | Start with `PORT=8746 ./apps/appbooks/continual_learning/run.sh` and use 8746 in every address above                                          |
| `/api/arena/ask` answers 409                                                       | Something is still running. Wait and ask again                                                                                                |
| A dropped database connection during a long job                                    | Something else is using the same database heavily, usually the notebook. Stop it and restart the server                                       |

Restart means: `pkill -f "uvicorn main:app"`, then step 4 and step 5.

## Rules

- Ask before you run `apps/appbooks/continual_learning/tests/walkthrough.py` or call `/api/arena/reset`. Both
  empty the appbook's desk. The walkthrough also takes about seven minutes and about 300,000 tokens.
- Every live question costs model tokens. Do not loop over questions or sit the exam unless asked.
- Do not run the notebook while the appbook is working. On Database Free the two together can exhaust memory.
- `backend/core/` mirrors the notebook's cells. If you change one, change the other, or
  `tests/test_notebook_sync.py` fails.
- Do not commit `.env`, `.venv/` or `appbook.log`. They are git-ignored; keep it that way.
