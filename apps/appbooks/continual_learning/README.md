# Appbook: three agents, one desk

The live companion to the notebook
[Agent memory engineering: continual learning in token space](../../../notebooks/continual_learning/continual_learning_in_token_space.ipynb).
Three agents answer the same question at one claims desk. They share a model, a temperature, a set of
tools and a prompt. Only memory differs.

| Agent                            | Has                                                                           | Does not have                      |
| -------------------------------- | ----------------------------------------------------------------------------- | ---------------------------------- |
| 1. No memory                     | Model, tools, persona version 1                                               | Anything from earlier sessions     |
| 2. Agent memory                  | Agent 1, plus retain and recall (facts, raw workflows)                        | Anything the Refine Cycle produced |
| 3. Memory and continual learning | Agent 2, plus promoted skills, persona rules, toolbox notes, evolved entities | Nothing                            |

They are one agent with two switches: every answer is `run_agent(..., use_memory=, learned=)`. Nothing is
scripted or mocked. Each answer is a real run against Oracle AI Database and the model, and every number on
the page is read back from the run tables.

> **AI agents:** to install this appbook and get it running for someone, go straight to
> [For AI agents](#for-ai-agents) at the end of this file. It is seven steps, each with a check, and it needs
> Python 3.11 or later, Docker and an OCI Generative AI key.

## What you need

- Python 3.11 or later
- Docker, running. The appbook starts Oracle AI Database Free in a container the first time
- An API key for OCI Generative AI (the model is xAI Grok, through the OpenAI-compatible endpoint)

## Run it

From the repository root:

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r apps/appbooks/continual_learning/requirements.txt

cp notebooks/continual_learning/.env.example notebooks/continual_learning/.env
# put your OCI Generative AI key in notebooks/continual_learning/.env

./apps/appbooks/continual_learning/run.sh        # http://127.0.0.1:8745   (HOST and PORT override)
```

The first start takes a few minutes: it pulls the database image, creates a user called `TOKEN_SPACE` and
loads a small embedding model into the database. The chip at the top right of the page turns green when the
database and the model have both answered.

The appbook and the notebook share one `.env`, in the notebook's folder. An `.env` in this folder is read
first if you want different settings here.

## A walkthrough

It takes about seven minutes.

1. **Reset the desk.** It is the morning of session 1: no traces, no memory.
2. **Ask a question.** The twelve exam questions are one click each. All three agents answer the same way,
   because none of them knows anything yet.
3. **Work the day and retain.** The desk's scripted day is answered and traced, the handbook is published,
   and the conversations go into Oracle Agent Memory.
4. **Ask again.** Agents 2 and 3 now remember. Agent 1 does not.
5. **Run the Refine Cycle**, and approve what it proposes in the review queue. A house rule needs a Desk
   Lead.
6. **Ask again.** Agent 3's column names what is in its window now that was not there before, and links to
   the change that put it there. Ask "Pull up 431940 for me." and "Attach the customer's 40MB video to
   CW-431958." here too: a tool refuses agent 1 on both, and agent 3 has a toolbox note for each.
7. **Move to January.** The handbook and the payments system change. Work the day, run the cycle, and watch
   a skill step down and the fraud team's lead get superseded, with the old value still on its card.

Session 2 is there for the longer version: it is the day the fraud team moves office and a handler repeats a
rumour about a payout limit.

## What is on the page

| Where                              | What it shows                                                                                                                                                                               |
| ---------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| The three columns                  | Each agent's tool calls as they happen, its answer, the grader's verdict with what the grader required and what the run did not do, seconds, tokens and cost                                |
| Trace                              | Every tool call in order with its arguments and result                                                                                                                                      |
| Context window                     | The window exactly as sent, section by section with token estimates, and for each line of memory where it came from                                                                         |
| Pause before the model is called   | Holds each run after the window is assembled. Resume continues the same run                                                                                                                 |
| Agent 1 with the same token budget | Pads agent 1's window to the size of agent 3's with general advice, so a gain cannot be put down to a longer prompt                                                                         |
| Show recorded                      | The last recorded answers to a question, labelled as recorded, for when a live run is not possible                                                                                          |
| Tokenomics                         | Accuracy, refused tool calls, latency and cost per passed task. A picker chooses what is counted: questions asked since the Refine Cycle, every question asked, or one exam sitting         |
| Refine Cycle                       | The cycle's report as it runs, and the review queue with named approvers                                                                                                                    |
| What was learned                   | Entity cards for any date, skills with their status, the persona's rules, toolbox notes                                                                                                     |
| Changelog                          | Every memory change with its evidence and approver, and an undo button                                                                                                                      |
| Exam                               | The notebook's twelve tasks, sat by all three agents and a padded control, once or five times. Five sittings give each agent a mean and a range. Under the table: why each failure happened |

**A refused tool call** is one where the agent called a tool and the system behind it said no, for example a
claim number without its `CW-` prefix. It is a wasted step. The Refine Cycle turns repeated refusals into a
note on the tool, which is why agent 3 has none.

**Why a run failed.** Per question, at the foot of Tokenomics, has a sentence under every failed run: what
the grader required and the run did not do. "Show the trace" opens the run's own tool calls with their
arguments and results, read back from `CL_TOOL_CALLS`, and its reply. The reasons are worked out from the
same tool results the grader reads, and are dropped if they ever disagree with the grader's verdict.

**Reading Tokenomics.** Memory costs tokens on every call, so agents 2 and 3 cost more per question than
agent 1. What the money buys is answers that pass, which is why the cost chart is per passed task. Dollar
figures use `PRICE_PER_M_INPUT` and `PRICE_PER_M_OUTPUT` from `.env`. The defaults are xAI's list rate for
Grok 4.3, not a quote for your tenancy, so the page labels them "Illustrative prices" until you set
`PRICE_LABEL`.

**What the numbers show.** Twelve tasks, one desk and one model are an illustration of a mechanism, not a
benchmark. The model does not answer the same way twice, which is why the exam can be sat five times.

## When something is missing

| What you see                                           | What to do                                                                                             |
| ------------------------------------------------------ | ------------------------------------------------------------------------------------------------------ |
| `run.sh` says packages are missing                     | Run the `pip install` line it prints                                                                   |
| The chip stays amber and names Docker or the database  | Start Docker, or set `ORACLE_DSN`, `ORACLE_USER` and `ORACLE_PASSWORD` in `.env` for your own database |
| The first question fails and names `OCI_GENAI_API_KEY` | Put the key in `notebooks/continual_learning/.env` and restart                                         |
| "Something is still running"                           | One job at a time: wait for the bar under the header to finish                                         |
| A dropped database connection during a long job        | Do not run the notebook while the appbook is working. Database Free caps memory, and they add up       |
| The page looks out of date after an update             | Reload once                                                                                            |

## Tests

```bash
pytest apps/appbooks/continual_learning/tests -q                 # offline: routes, input bounds, the three agents
python apps/appbooks/continual_learning/tests/walkthrough.py     # live, against a running server
```

The walkthrough resets the desk, then runs the seven steps above through the API and prints every answer
with its verdict, time, tokens and cost. It takes about seven minutes and about 300,000 tokens.

`tests/test_notebook_sync.py` fails when the code in `backend/core/` and the code in the notebook's cells
stop being the same code.

## Layout

```text
apps/appbooks/continual_learning/
  run.sh                 starts the server
  requirements.txt       the notebook's requirements, plus FastAPI
  backend/
    main.py              start-up, the job runner, server-sent events, approve, undo, changelog
    arena.py             the three agents: live runs, the pausable window, reasons, numbers, the exam
    core/                the notebook's functions as modules, one per subject
  frontend/              index.html, arena.js, styles.css: no build step
  tests/                 offline contracts, the notebook sync check, the live walkthrough
notebooks/continual_learning/
  oracle_setup.py        the database helper both of them import
  .env                   your settings (ignored by git)
```

The appbook keeps its own desk, `appbook-lab-desk`. It never writes to the desk the notebook uses.

## For AI agents

You are setting this appbook up for a person and getting it running. Work from the repository root, do the
steps in order, and check each one before the next.

1. **Check the prerequisites.** `python3 --version` must be 3.11 or later. `docker info` must succeed. If
   Docker is not running, ask the person to start it. Do not install Docker yourself.
2. **Install the packages** into a virtual environment, not the system Python:

   ```bash
   python3 -m venv .venv && source .venv/bin/activate
   pip install -r apps/appbooks/continual_learning/requirements.txt
   ```

   That file also installs the notebook's requirements (`oracleagentmemory`, `oracledb`, `openai`).

3. **Create the settings file** if it does not exist:

   ```bash
   cp -n notebooks/continual_learning/.env.example notebooks/continual_learning/.env
   ```

   `OCI_GENAI_ENDPOINT` and `OCI_GENAI_API_KEY` must have values. Ask the person for the key. Never invent
   one, never print it, and never commit `.env`.

4. **Start the server** in the background and keep its output:

   ```bash
   ./apps/appbooks/continual_learning/run.sh > /tmp/continual-learning-appbook.log 2>&1 &
   ```

5. **Wait until it is ready.** Poll `curl -s http://127.0.0.1:8745/api/status` until it returns
   `"ready": true`. The first start can take ten minutes, because it pulls the database image and loads the
   embedding model. If `"error"` is not null, read it and use the table under "When something is missing".
6. **Check it.** Run `pytest apps/appbooks/continual_learning/tests -q`; every test should pass, and none of
   them needs the database. Then ask one question through the API and confirm three runs come back:

   ```bash
   curl -s -X POST http://127.0.0.1:8745/api/arena/ask -H 'Content-Type: application/json' \
     -d '{"handler": "Marcus Webb", "ask": "Pull up 431940 for me."}'
   sleep 30 && curl -s http://127.0.0.1:8745/api/arena/numbers | head -c 600
   ```

7. **Hand over.** Tell the person the appbook is at http://127.0.0.1:8745 and that the walkthrough above
   starts with "Reset the desk".

Rules while you work:

- `tests/walkthrough.py` and the Reset button empty the appbook's desk. Ask before running either on a desk
  the person has been using.
- Every live question costs model tokens. The full walkthrough is about 300,000.
- Do not run the notebook while the appbook is working: on Database Free the two together can exhaust memory.
- `backend/core/` mirrors the notebook's cells. If you change one, change the other, or
  `tests/test_notebook_sync.py` fails.
- If port 8745 is taken, start with `PORT=8746 ./apps/appbooks/continual_learning/run.sh` and use that port
  in every URL above.
