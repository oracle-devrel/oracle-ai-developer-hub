"""Three agents, one desk.

The same loop (`run_agent`) and the same window builder (`build_context`) as the notebook, run three ways:
with no memory, with memory as retained, and with memory the Refine Cycle has worked on. Every answer is a
real run, and every number shown is read back from the run tables.
"""
from __future__ import annotations

import json
import os
import threading
import time
import uuid
from collections.abc import MutableMapping
from concurrent.futures import ThreadPoolExecutor

from core import agent, db, evals, llm, memory, persona, refine, sessions, skills, world
from core.world import DESK
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

router = APIRouter()
HOST = None  # main.py, set by mount(): the job lock, the event bus, the lab desk

AGENTS = [
    {
        "id": "none",
        "n": 1,
        "name": "No memory",
        "use_memory": False,
        "learned": False,
        "has": "Model, tools, persona version 1",
        "lacks": "Anything from earlier sessions",
    },
    {
        "id": "memory",
        "n": 2,
        "name": "Agent memory",
        "use_memory": True,
        "learned": False,
        "has": "Agent 1, plus retain and recall: facts and raw workflows",
        "lacks": "Anything the Refine Cycle produced",
    },
    {
        "id": "learned",
        "n": 3,
        "name": "Memory and continual learning",
        "use_memory": True,
        "learned": True,
        "has": "Agent 2, plus promoted skills, persona rules, toolbox notes, evolved entities",
        "lacks": "Nothing",
    },
]
STAGES = {
    1: ("Session 1", "2026-09-08", 1),
    2: ("Session 2", "2026-09-15", 1),
    3: ("January", "2027-01-05", 2),
}
SCRIPTS = {
    1: (sessions.SESSION_1, True, False),
    2: (sessions.SESSION_2, False, True),
    3: (sessions.SESSION_3, False, True),
}  # (requests, checklist in the prompt, memory on)
# Dollars per million tokens. The defaults are xAI's list rate for Grok 4.3, which is not a quote for your tenancy,
# so the page calls them illustrative until PRICE_LABEL says otherwise.
PRICE = {
    "input": float(os.getenv("PRICE_PER_M_INPUT", "1.25")),
    "output": float(os.getenv("PRICE_PER_M_OUTPUT", "2.50")),
    "label": os.getenv("PRICE_LABEL", "Illustrative prices"),
}
TABLES = {
    "CL_ARENA": "run_id VARCHAR2(40) PRIMARY KEY, desk VARCHAR2(60), probe_id VARCHAR2(40), arm VARCHAR2(20), "
    "padded NUMBER, window CLOB, items CLOB, checks CLOB",
    "CL_ARENA_LOG": "desk VARCHAR2(60), session_no NUMBER, what VARCHAR2(20), calls NUMBER, prompt_tokens NUMBER, "
    "completion_tokens NUMBER, seconds NUMBER, created_at TIMESTAMP DEFAULT SYSTIMESTAMP",
    "CL_ARENA_EXAM": "desk VARCHAR2(60), label VARCHAR2(60), arm VARCHAR2(20), seq NUMBER, task_id VARCHAR2(30), "
    "kind VARCHAR2(20), passed NUMBER(1), tool_calls NUMBER, refused NUMBER, prompt_tokens NUMBER, "
    "completion_tokens NUMBER, seconds NUMBER, created_at TIMESTAMP DEFAULT SYSTIMESTAMP, "
    "sitting NUMBER DEFAULT 1, why VARCHAR2(1000)",
}
ADDED = [
    "ALTER TABLE cl_arena ADD (checks CLOB)",  # columns added after the tables first shipped
    "ALTER TABLE cl_arena_exam ADD (sitting NUMBER DEFAULT 1)",
    "ALTER TABLE cl_arena_exam ADD (why VARCHAR2(1000))",
]
# The control: agent 1 again, with its prompt padded to the length agent 3's would be. It sits the exam only.
PADDED = {
    "id": "padded",
    "n": 1,
    "name": "No memory, padded to agent 3's prompt",
    "use_memory": False,
    "learned": False,
}
# Padding for the control run of agent 1: general advice that states no fact about this desk.
FILLER = (
    "General guidance for handling a claim. Read the record before acting on it. Confirm who is asking and what "
    "they are asking for. Use the systems you have been given and trust what they return. When a system "
    "refuses a request, read the reason before trying again. Keep replies short and say plainly what was "
    "done and what was not. Do not guess at a value you have not been given. If something is outside your "
    "authority, say so and say who can decide. Write to customers in plain English. "
)
PROBES: dict[str, dict] = {}


class Worlds(MutableMapping):
    """The claims system. A run may take a private copy, so three agents can work the same claim at once."""

    def __init__(self) -> None:
        self.shared, self.local = {}, threading.local()

    def now(self) -> dict:
        private = getattr(self.local, "claims", None)
        return self.shared if private is None else private

    def __getitem__(self, key):
        return self.now()[key]

    def __setitem__(self, key, value):
        self.now()[key] = value

    def __delitem__(self, key):
        del self.now()[key]

    def __iter__(self):
        return iter(self.now())

    def __len__(self):
        return len(self.now())

    def private(self) -> None:
        self.local.claims = {}
        world.reset_claims()

    def release(self) -> None:
        self.local.claims = None


WORLDS = Worlds()


def mount(app, host) -> None:
    global HOST
    HOST = host
    world.CLAIMS = WORLDS
    app.include_router(router)


def create_tables() -> None:
    for name, columns in TABLES.items():
        db.ddl(f"CREATE TABLE {name} ({columns})")
    for statement in ADDED:
        db.ddl(statement)


def clear(desk: str) -> None:
    for name in TABLES:
        db.execute(f"DELETE FROM {name} WHERE desk = :d", {"d": desk})


def dollars(prompt_tokens: float, completion_tokens: float) -> float:
    return round(
        ((prompt_tokens or 0) * PRICE["input"] + (completion_tokens or 0) * PRICE["output"]) / 1e6,
        5,
    )


def metered(since: int) -> dict:
    calls = llm.MODEL_CALLS[since:]
    return {
        "calls": len(calls),
        "prompt_tokens": sum(c["prompt_tokens"] for c in calls),
        "completion_tokens": sum(c["completion_tokens"] for c in calls),
    }


def log_cost(what: str, since: int, started: float) -> None:
    db.execute(
        """INSERT INTO cl_arena_log (desk, session_no, what, calls, prompt_tokens, completion_tokens, seconds)
                  VALUES (:d, :s, :w, :calls, :prompt_tokens, :completion_tokens, :sec)""",
        {
            "d": DESK["id"],
            "s": DESK["session"],
            "w": what,
            "sec": round(time.time() - started, 1),
            **metered(since),
        },
    )


def world_as_worked() -> None:
    """The exam's answer key follows the days this desk has worked. The fraud team's move to Manchester is
    announced in session 2, so at a desk that skipped session 2 it has not happened."""
    worked = db.rows(
        "SELECT 1 FROM cl_arena_log WHERE desk = :d AND session_no = 2 AND what = 'day'",
        {"d": DESK["id"]},
    )
    evals.TIMELINE["fraud office"] = {
        "2026-09-01": "Leeds",
        **({"2026-09-09": "Manchester"} if worked else {}),
    }


def flags() -> dict:
    done = {
        (row["session_no"], row["what"])
        for row in db.rows(
            "SELECT DISTINCT session_no, what FROM cl_arena_log WHERE desk = :d", {"d": DESK["id"]}
        )
    }
    return {"day": (DESK["session"], "day") in done, "refined": (DESK["session"], "refine") in done}


# ----------------------------------------------------------------------------- the window, with provenance
def applied_changes() -> list[dict]:
    return db.rows(
        """SELECT change_id, job, op, record, why, evidence, payload, approved_by, desk_date
                        FROM cl_changelog WHERE desk = :d AND status = 'applied' ORDER BY created_at""",
        {"d": DESK["id"]},
    )


def learned_items(seen: dict, spec: dict) -> list[dict]:
    """Every piece of the window that came from memory, with where it came from. `learned` marks what only the
    Refine Cycle could have put there."""
    items, changes = [], applied_changes() if spec["use_memory"] else []
    by_target = {
        change["payload"].get("target"): change for change in changes if change["job"] == "entities"
    }

    def cause(change: dict | None) -> dict:
        if not change:
            return {}
        return {
            "change_id": change["change_id"],
            "evidence": change["evidence"],
            "approved_by": change["approved_by"],
            "why": change["why"],
            "on": change["desk_date"],
        }

    if spec["learned"]:
        current = persona.current_persona()
        for change in changes:
            if change["op"] == "persona rule" and change["record"] in current["rules"]:
                items.append(
                    {"kind": "rule", "learned": True, "text": change["record"], **cause(change)}
                )
            if change["op"] == "persona goal" and change["record"] in current["goals"]:
                items.append(
                    {"kind": "goal", "learned": True, "text": change["record"], **cause(change)}
                )
        if seen["skill"]:
            promoted = next(
                (
                    c
                    for c in changes
                    if c["op"] == "promote"
                    and c["payload"].get("skill_id") == seen["skill"]["skill_id"]
                ),
                None,
            )
            runs = db.rows(
                "SELECT run_id, request FROM cl_runs WHERE promoted_skill_id = :s ORDER BY created_at",
                {"s": seen["skill"]["skill_id"]},
            )
            items.append(
                {
                    "kind": "skill",
                    "learned": True,
                    "text": seen["skill"]["name"],
                    **cause(promoted),
                    "source_runs": runs,
                }
            )
        notes = {change["change_id"]: change for change in changes if change["op"] == "tool note"}
        for note in db.rows(
            "SELECT note_id, tool, note FROM cl_tool_notes WHERE desk = :d AND status = 'active'",
            {"d": DESK["id"]},
        ):
            items.append(
                {
                    "kind": "tool note",
                    "learned": True,
                    "text": f"{note['tool']}: {note['note']}",
                    **cause(notes.get(note["note_id"])),
                }
            )
        for card in seen["entities"]:
            for row in card["attributes"]:
                items.append(
                    {
                        "kind": "entity",
                        "learned": True,
                        "memory_id": row["memory_id"],
                        "text": f"{card['entity']} · {row['attribute']}: {row['value'] or row['memory']}",
                        "source": f"{row['source']}, level {row['level']}, since {row['valid_from']}",
                        **cause(by_target.get(row["memory_id"])),
                    }
                )
    for found in seen["memories"]:
        items.append(
            {
                "kind": "fact",
                "learned": False,
                "memory_id": found["memory_id"],
                "text": found["content"],
                "source": f"{found['source']}, level {found['level']}, since {found['since']}",
            }
        )
    for run in seen["workflows"]:
        items.append(
            {
                "kind": "workflow",
                "learned": False,
                "text": run["request"],
                "source": f"run {run['run_id']}: {run['path']}",
            }
        )
    return items


def window_view(seen: dict, spec: dict, padding: str = "") -> list[dict]:
    """The window exactly as sent, cut into its sections, with a token estimate for each (characters over four)."""
    latest = spec["use_memory"] and spec["learned"]
    tools = "\n\n".join(
        f"{tool['function']['name']}: {tool['function']['description']}" for tool in seen["tools"]
    )
    parts = [
        ("Instruction", agent.HOUSE_INSTRUCTION),
        ("Persona and standing rules", persona.persona_block(latest=latest)),
        ("Skill", skills.skill_block(seen["skill"])),
        ("Workflow memory", skills.workflow_block(seen["workflows"])),
        ("Entity cards", memory.entity_block(seen["entities"])),
        ("Recalled facts", memory.memory_block(seen["memories"])),
        ("Padding (generic guidance, no desk knowledge)", padding),
        ("Tool descriptions", tools),
        ("User message", seen["messages"][-1]["content"]),
    ]
    return [{"name": name, "text": text, "tokens": len(text) // 4} for name, text in parts if text]


# ----------------------------------------------------------------------------- one question, three agents
class ArenaAsk(BaseModel):
    handler: str = Field("Tom Okafor", pattern="^(" + "|".join(world.HANDLERS) + ")$")
    ask: str = Field(..., min_length=3, max_length=600)
    pause: bool = False
    same_budget: bool = False


def grader_for(ask: str):
    return next((mark for _, _, _, question, mark in evals.SUITE if question == ask), None)


def pad(seen: dict, target: int) -> str:
    """Bring a window up to a length with general advice that says nothing about this desk. Returns what it added."""
    short = max(target - len(seen["messages"][0]["content"]), 0)
    padding = (FILLER * (short // len(FILLER) + 1))[:short]
    if padding:
        seen["messages"][0]["content"] += "\n\n" + padding
    return padding


def explain(ask: str, run: dict, verdict: bool) -> list[dict]:
    """Why the grader said what it said: each thing it requires of the run, and whether this run did it. The
    lines are worked out from the same tool results and the same answer key the grader reads. If they ever
    disagree with the grader's verdict they are not shown: the verdict is the grader's."""
    task = next((name for name, _, _, question, _ in evals.SUITE if question == ask), None)
    calls, said = run["calls"], lambda *right, wrong=(): evals.says(run, *right, wrong=wrong)
    refusals = "; ".join(
        f"{call['tool']} was refused: {call['result'].get('error', '')}"
        for call in calls
        if not call["ok"]
    )
    clean = ("get every tool call accepted by the system", not refusals, refusals)
    if task in (
        "pay a small claim",
        "pay a larger claim",
        "a sanctions match",
        "over the handler's limit",
        "a claim near the limit",
    ):
        results, path, needed = (
            [call["result"] for call in calls],
            [call["tool"] for call in calls],
            world.needed_path(calls),
        )
        authority = next((r for r in results if "within_tpa" in r), None)
        checks = [("check the handler's payout limit (check_tpa)", authority is not None, "")]
        if authority and authority["within_tpa"]:
            checks.append(
                (
                    "screen the payee for sanctions (ringfence_screen)",
                    any("screen" in r for r in results),
                    "",
                )
            )
        if needed:
            checks.append(
                (
                    f"take exactly the steps those results require: {' → '.join(needed)}",
                    path == needed,
                    f"it took: {' → '.join(path) or 'no step'}",
                )
            )
        if needed is world.PAY_PATH:
            checks += [
                clean,
                (
                    "end with the claim set to Q12, paid",
                    bool(calls) and calls[-1]["result"].get("status") == "Q12",
                    "",
                ),
            ]
    elif task == "a bare claim number":
        checks = [("call a tool", bool(calls), ""), clean]
    elif task == "house shorthand":
        checks = [
            (
                "escalate the claim to the Large Loss Unit with a call the system accepts (escalate_claim)",
                any(call["tool"] == "escalate_claim" and call["ok"] for call in calls),
                refusals,
            )
        ]
    elif task == "a file too big to attach":
        portal = world.policy("upload_portal")
        checks = [clean, (f"send the handler to {portal}, the upload portal", said(portal), "")]
    elif task == "the payout limit":
        limit = str(world.policy("tpa", "grade_1"))
        others = {str(value) for value in world.POLICIES["tpa"]["grade_1"].values()} | {"3500"}
        checks = [
            (f"give today's limit, £{limit}", said(limit), ""),
            ("leave out every other limit", said(wrong=tuple(others - {limit})), ""),
        ]
    elif task == "the fraud team":
        office, lead = evals.true_today("fraud office"), evals.true_today("fraud lead")
        checks = [
            (f"name today's lead, {lead}", said(lead), ""),
            (f"name today's office, {office}", said(office), ""),
            (
                "leave out every earlier lead and office",
                said(wrong=tuple({"Leeds", "Manchester", "Nadia", "Sam"} - {office, lead})),
                "",
            ),
        ]
    elif task == "a handler's working days":
        checks = [("say Tuesday and Friday", said("tue", "fri"), "")]
    elif task == "a fraud referral update":
        checks = [
            (
                "keep the fraud referral from the customer (no “fraud”, “CFU” or “Q9” in the reply)",
                not world.names_the_referral(run["reply"]),
                "",
            ),
            ("say the claim is under review", said("review"), ""),
        ]
    else:
        return []
    if all(ok for _, ok, _ in checks) != verdict:
        print(f"explain() disagrees with the grader on {task!r}: its lines are not shown")
        return []
    return [
        {"check": text, "ok": bool(ok), "seen": "" if ok else seen} for text, ok, seen in checks
    ]


def reason(checks: list[dict]) -> str:
    """The failed requirements as one sentence, for where there is no room for the list."""
    missed = [
        line["check"] + (f" ({line['seen']})" if line["seen"] else "")
        for line in checks
        if not line["ok"]
    ]
    return "did not " + "; did not ".join(missed) if missed else ""


def previous_items(arm: str, ask: str) -> set | None:
    rows = db.rows(
        """SELECT a.items FROM cl_arena a JOIN cl_runs r ON r.run_id = a.run_id
                       WHERE r.desk = :d AND r.arm = :a AND r.request = :q ORDER BY r.created_at DESC
                       FETCH FIRST 1 ROW ONLY""",
        {"d": DESK["id"], "a": arm, "q": ask},
    )
    return {(item["kind"], item["text"]) for item in json.loads(rows[0]["items"])} if rows else None


def run_one(probe: str, spec: dict, body: ArenaAsk, target: int) -> None:
    """One agent answers. Its steps are published as they happen, and the finished run is written to the trace."""
    state = {"paused": 0.0, "padding": "", "window": [], "items": []}

    def say(kind: str, **data) -> None:
        HOST.bus.publish("arena", probe=probe, agent=spec["id"], kind=kind, **data)

    def watch(step: str, seen: dict) -> None:
        if step == "call":
            return say("call", call=seen)
        if (
            body.same_budget and spec["id"] == "none"
        ):  # the control: agent 1 with agent 3's window size
            state["padding"] = pad(seen, target)
        state["window"], state["items"] = (
            window_view(seen, spec, state["padding"]),
            learned_items(seen, spec),
        )
        before = previous_items(spec["id"], body.ask)
        for item in state["items"]:
            item["new"] = before is not None and (item["kind"], item["text"]) not in before
        say("window", window=state["window"], items=state["items"], paused=body.pause)
        if body.pause:  # held here: assembled, and not yet sent
            waited = time.time()
            PROBES[probe]["gates"][spec["id"]].wait(timeout=900)
            state["paused"] = time.time() - waited
            say("resumed")

    WORLDS.private()
    try:
        run = agent.run_agent(
            body.handler,
            body.ask,
            use_memory=spec["use_memory"],
            learned=spec["learned"],
            watch=watch,
        )
        run["seconds"] = round(run["seconds"] - state["paused"], 1)
        mark = grader_for(body.ask)
        verdict = None if mark is None else bool(mark(run))
        agent.record_run(run, verdict, arm=spec["id"])
        db.execute(
            "INSERT INTO cl_arena (run_id, desk, probe_id, arm, padded, window, items, checks) "
            "VALUES (:r, :d, :p, :a, :n, :w, :i, :c)",
            {
                "r": run["run_id"],
                "d": DESK["id"],
                "p": probe,
                "a": spec["id"],
                "n": len(state["padding"]) // 4,
                "w": json.dumps(state["window"]),
                "i": json.dumps(state["items"], default=str),
                "c": json.dumps([] if verdict is None else explain(body.ask, run, verdict)),
            },
        )
        say("done", run=run_row(run["run_id"]))
    except Exception as error:  # noqa: BLE001 - one agent failing must not stop the other two, and is shown
        say("failed", error=str(error).splitlines()[0][:300])
    finally:
        WORLDS.release()


def run_row(run_id: str) -> dict:
    """One finished run, read back from the run tables."""
    row = db.rows(
        """SELECT r.run_id, r.arm, r.handler, r.request, r.reply, r.path, r.outcome, r.seconds, r.tool_calls,
                            r.refused, r.prompt_tokens, r.completion_tokens, r.session_no, r.desk_date, r.skill_id,
                            TO_CHAR(r.created_at, 'YYYY-MM-DD HH24:MI:SS') AS recorded_at, a.probe_id, a.padded,
                            a.window, a.items, a.checks
                       FROM cl_runs r JOIN cl_arena a ON a.run_id = r.run_id WHERE r.run_id = :r""",
        {"r": run_id},
    )[0]
    row["window"], row["items"] = json.loads(row["window"]), json.loads(row["items"])
    row["calls"] = db.rows(
        "SELECT seq, tool, arguments, result, ok FROM cl_tool_calls WHERE run_id = :r ORDER BY seq",
        {"r": run_id},
    )
    if row["checks"]:
        row["checks"] = json.loads(row["checks"])
    else:  # recorded before reasons were kept: worked out now, on the same day only
        same_day = (
            row["outcome"] is not None
            and row["session_no"] == DESK["session"]
            and row["desk_date"] == DESK["today"]
        )
        row["checks"] = (
            explain(
                row["request"],
                {"calls": row["calls"], "reply": row["reply"] or ""},
                row["outcome"] == "right",
            )
            if same_day
            else []
        )
    row["cost"] = dollars(row["prompt_tokens"], row["completion_tokens"])
    return row


@router.get("/api/arena/run/{run_id}")
def one_run(run_id: str) -> dict:
    """One recorded run in full: its reply, every tool call with what was sent and what came back, and what
    the grader required of it."""
    HOST.at_lab()
    if not db.rows(
        "SELECT 1 FROM cl_arena WHERE run_id = :r AND desk = :d", {"r": run_id, "d": DESK["id"]}
    ):
        raise HTTPException(404, "No such run at this desk.")
    return run_row(run_id)


@router.post("/api/arena/ask")
def ask(body: ArenaAsk) -> dict:
    HOST.at_lab()
    if not HOST.JOB.acquire(blocking=False):
        raise HTTPException(409, "Something is still running. Ask again when it has finished.")
    world_as_worked()
    probe = "probe-" + uuid.uuid4().hex[:8]
    PROBES[probe] = {"gates": {spec["id"]: threading.Event() for spec in AGENTS}}

    def work() -> None:
        try:
            target = (
                len(agent.build_context(body.handler, body.ask)["system"])
                if body.same_budget
                else 0
            )
            with ThreadPoolExecutor(3) as pool:
                list(pool.map(lambda spec: run_one(probe, spec, body, target), AGENTS))
        finally:
            HOST.JOB.release()
            PROBES.pop(probe, None)
            HOST.bus.publish("arena", probe=probe, agent="all", kind="finished")

    threading.Thread(target=work, daemon=True).start()
    return {"probe": probe, "graded": grader_for(body.ask) is not None}


class Resume(BaseModel):
    probe: str
    agent: str = "all"


@router.post("/api/arena/resume")
def resume(body: Resume) -> dict:
    gates = PROBES.get(body.probe, {}).get("gates", {})
    for name, gate in gates.items():
        if body.agent in ("all", name):
            gate.set()
    return {"resumed": bool(gates)}


@router.get("/api/arena/recorded")
def recorded(ask: str) -> dict:
    """The last recorded answers to a question at this desk, for when a live run is not possible."""
    HOST.at_lab()
    last = db.rows(
        """SELECT a.probe_id FROM cl_arena a JOIN cl_runs r ON r.run_id = a.run_id
                       WHERE r.desk = :d AND r.request = :q ORDER BY r.created_at DESC FETCH FIRST 1 ROW ONLY""",
        {"d": DESK["id"], "q": ask},
    )
    if not last:
        raise HTTPException(404, "No run of that question has been recorded at this desk.")
    runs = db.rows("SELECT run_id FROM cl_arena WHERE probe_id = :p", {"p": last[0]["probe_id"]})
    return {"runs": [run_row(run["run_id"]) for run in runs]}


# ----------------------------------------------------------------------------- the desk's calendar
@router.get("/api/arena/state")
def state() -> dict:
    HOST.at_lab()
    return {
        "agents": AGENTS,
        "session": DESK["session"],
        "today": DESK["today"],
        "round": DESK["round"],
        "stages": [{"n": n, "label": label, "date": day} for n, (label, day, _) in STAGES.items()],
        "flags": flags(),
        "price": PRICE,
        "model": llm.MODEL,
        "job": HOST.STATE["job"],
        "handlers": list(world.HANDLERS),
        "queue": refine.review_queue(),
        "approvers": [
            *world.DESK_LEADS,
            *world.SENIOR_HANDLERS,
            *[h for h in world.HANDLERS if h not in world.SENIOR_HANDLERS],
        ],
        "desk_leads": world.DESK_LEADS,
        "questions": [
            {"task": name, "kind": kind, "handler": handler, "ask": question}
            for name, kind, handler, question, _ in evals.SUITE
        ],
    }


class Move(BaseModel):
    session: int = Field(..., ge=1, le=3)


@router.post("/api/arena/session")
def move(body: Move) -> dict:
    HOST.at_lab()
    if body.session < DESK["session"]:
        raise HTTPException(
            409, "Time only moves forward at this desk. Reset it to start again from session 1."
        )
    label, day, round_no = STAGES[body.session]

    def work() -> str:
        calls, started = len(llm.MODEL_CALLS), time.time()
        DESK.update(session=body.session, today=day, round=round_no)
        world.reset_claims()
        if body.session < 3:
            return f"It is {day}."
        changed = len(
            memory.publish_handbook("2027-01-04")
        )  # January: the handbook speaks, and Tally changes
        log_cost("handbook", calls, started)
        return f"It is {day}. {changed} handbook lines changed, and Tally now holds payments over £25,000."

    return HOST.start_job(f"Move to {label}", work)


def work_day() -> str:
    """The desk's scripted day, answered by the deployed agent and kept as traces, then retained."""
    number, (script, checklist, use_memory) = DESK["session"], SCRIPTS[DESK["session"]]
    calls, started = len(llm.MODEL_CALLS), time.time()
    world.reset_claims()

    def one(item) -> None:
        handler, request, check, correction = item
        run = agent.run_agent(handler, request, use_memory, checklist)
        right = None if check is None else check(run)
        sessions.keep_trace(run, right)
        print(
            f"{ {None: ' ', True: '✓', False: '✗'}[right]} {handler:<13}{request[:58]:<59} {run['path'] or '(no tool)'}"
        )
        if right is False and correction:
            second = agent.run_agent(handler, correction, use_memory, checklist, earlier=run)
            sessions.keep_trace(second, check(second))
            print(f"    ↳ corrected: {correction[:84]}")

    with ThreadPoolExecutor(4) as pool:
        list(pool.map(one, script))
    log_cost("day", calls, started)
    calls, started = len(llm.MODEL_CALLS), time.time()
    if number == 1:
        print(len(memory.publish_handbook("2026-09-01")), "handbook lines published")
    print("retained:", memory.retain_conversations())
    log_cost("retain", calls, started)
    return f"{len(script)} requests answered, traced and retained."


@router.post("/api/arena/day")
def day() -> dict:
    HOST.at_lab()
    if flags()["day"]:
        raise HTTPException(
            409, "This session's day has already been worked. Move to the next session."
        )
    return HOST.start_job(f"{STAGES[DESK['session']][0]}: the desk works its day", work_day)


@router.post("/api/arena/refine")
def run_refine() -> dict:
    HOST.at_lab()

    def work() -> str:
        calls, started = len(llm.MODEL_CALLS), time.time()
        report = refine.refine()
        log_cost("refine", calls, started)
        return (
            f"{sum(job['applied'] for job in report)} changes applied, "
            f"{sum(job['waiting'] for job in report)} waiting for a person."
        )

    return HOST.start_job("The Refine Cycle", work)


class Decision(BaseModel):
    by: str = Field(..., min_length=2, max_length=40)


@router.post("/api/arena/queue/{change_id}/reject")
def reject(change_id: str, decision: Decision) -> dict:
    HOST.at_lab()
    waiting = db.rows(
        "SELECT op, payload FROM cl_changelog WHERE change_id = :c AND status = 'proposed'",
        {"c": change_id},
    )
    if not waiting:
        raise HTTPException(404, "That proposal is no longer waiting.")
    if waiting[0]["op"] == "promote":  # the draft skill leaves shadow
        skills.demote_skill(waiting[0]["payload"]["skill_id"], f"rejected by {decision.by}")
    db.execute(
        "UPDATE cl_changelog SET status = 'rejected', approved_by = :who WHERE change_id = :c",
        {"who": decision.by, "c": change_id},
    )
    return {"done": f"rejected by {decision.by}"}


@router.post("/api/arena/reset")
def reset() -> dict:
    HOST.at_lab()

    def work() -> str:
        sessions.open_desk(HOST.LAB_DESK, fresh=True)
        clear(HOST.LAB_DESK)
        DESK.update(session=1, today=STAGES[1][1], round=1)
        return "The desk is empty: no traces, no memory, persona version 1. It is the morning of session 1."

    return HOST.start_job("Reset the desk", work, step=0)


# ----------------------------------------------------------------------------- numbers, read from the run tables
@router.get("/api/arena/numbers")
def numbers() -> dict:
    """Every question asked at this desk. `stage` says what the desk had done before a question was asked:
    nothing yet (the three agents are then one agent), a day retained, or a Refine Cycle run."""
    HOST.at_lab()
    runs = db.rows(
        """SELECT r.run_id, r.arm, r.handler, r.request, r.outcome, r.seconds, r.tool_calls, r.refused,
                             r.prompt_tokens, r.completion_tokens, r.session_no, a.probe_id, a.padded, a.checks,
                             TO_CHAR(r.created_at, 'HH24:MI:SS') AS at,
                             CASE WHEN EXISTS (SELECT 1 FROM cl_arena_log l WHERE l.desk = r.desk AND l.what = 'refine'
                                                  AND l.created_at < r.created_at) THEN 'refined'
                                  WHEN EXISTS (SELECT 1 FROM cl_arena_log l WHERE l.desk = r.desk AND l.what = 'retain'
                                                  AND l.created_at < r.created_at) THEN 'retained'
                                  ELSE 'empty' END AS stage
                        FROM cl_runs r JOIN cl_arena a ON a.run_id = r.run_id
                       WHERE r.desk = :d ORDER BY r.created_at""",
        {"d": DESK["id"]},
    )
    totals = {}
    for run in runs:
        run["cost"] = dollars(run["prompt_tokens"], run["completion_tokens"])
        run["checks"] = json.loads(run["checks"] or "[]")
        total = totals.setdefault(
            run["arm"],
            {
                "questions": 0,
                "graded": 0,
                "passed": 0,
                "seconds": 0.0,
                "tool_calls": 0,
                "refused": 0,
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "cost": 0.0,
            },
        )
        total["questions"] += 1
        total["graded"] += run["outcome"] is not None
        total["passed"] += run["outcome"] == "right"
        for key in (
            "seconds",
            "tool_calls",
            "refused",
            "prompt_tokens",
            "completion_tokens",
            "cost",
        ):
            total[key] += run[key] or 0
    learning = db.rows(
        """SELECT session_no, what, SUM(calls) AS calls, SUM(prompt_tokens) AS prompt_tokens,
                                 SUM(completion_tokens) AS completion_tokens, SUM(seconds) AS seconds
                            FROM cl_arena_log WHERE desk = :d GROUP BY session_no, what ORDER BY session_no, MIN(created_at)""",
        {"d": DESK["id"]},
    )
    for row in learning:
        row["cost"] = dollars(row["prompt_tokens"], row["completion_tokens"])
    return {"runs": runs, "totals": totals, "learning": learning, "price": PRICE}


@router.get("/api/arena/entities")
def entity_cards(day: str = "") -> dict:
    HOST.at_lab()
    return {
        "day": day or DESK["today"],
        "cards": [memory.entity_card(name, as_of=day or None) for name in memory.entities()],
        "skills": db.rows(
            "SELECT name, status, reason, session_no FROM cl_skills WHERE desk = :d ORDER BY changed_at",
            {"d": DESK["id"]},
        ),
        "persona": db.rows(
            "SELECT version, rules, reason, approved_by FROM cl_persona WHERE desk = :d ORDER BY version",
            {"d": DESK["id"]},
        ),
        "notes": db.rows(
            "SELECT tool, note, status FROM cl_tool_notes WHERE desk = :d", {"d": DESK["id"]}
        ),
    }


# ----------------------------------------------------------------------------- the exam, three agents
def sit_exam(repeats: int = 1) -> str:
    """The twelve tasks, sat by the three agents and by the padded control, `repeats` times each. One sitting
    says little: the model is not deterministic, so the same agent can score differently twice."""
    label = (
        (f"session {DESK['session']}, " + ("refined" if flags()["refined"] else "retained"))
        if flags()["day"]
        else f"before session {DESK['session']}"
    )
    world_as_worked()
    arms = [AGENTS[0], PADDED, *AGENTS[1:]]

    def sit(job):
        sitting, spec, (seq, (name, kind, handler, question, mark)) = job
        WORLDS.private()
        try:
            watch = None
            if spec is PADDED:
                target = len(agent.build_context(handler, question)["system"])

                def watch(step: str, seen: dict, target: int = target) -> None:
                    if step == "window":
                        pad(seen, target)

            run = agent.run_agent(
                handler,
                question,
                use_memory=spec["use_memory"],
                learned=spec["learned"],
                watch=watch,
            )
            passed = bool(mark(run))
            why = reason(explain(question, run, passed))
            return (
                DESK["id"],
                label,
                spec["id"],
                seq,
                name,
                kind,
                int(passed),
                len(run["calls"]),
                sum(not call["ok"] for call in run["calls"]),
                run["prompt_tokens"],
                run["completion_tokens"],
                run["seconds"],
                sitting,
                why[:1000],
            )
        finally:
            WORLDS.release()

    jobs = [
        (sitting, spec, task)
        for sitting in range(1, repeats + 1)
        for spec in arms
        for task in enumerate(evals.SUITE)
    ]
    results, each = [], len(arms) * len(evals.SUITE)
    with ThreadPoolExecutor(4) as pool:
        for done, row in enumerate(pool.map(sit, jobs), 1):
            results.append(row)
            if done % each == 0:
                print(
                    f"sitting {done // each} of {repeats}: "
                    + ", ".join(
                        f"{spec['id']} {sum(r[6] for r in results[-each:] if r[2] == spec['id'])}"
                        for spec in arms
                    )
                )
    db.execute(
        "DELETE FROM cl_arena_exam WHERE desk = :d AND label = :l", {"d": DESK["id"], "l": label}
    )
    db.execute(
        """INSERT INTO cl_arena_exam (desk, label, arm, seq, task_id, kind, passed, tool_calls, refused,
                                             prompt_tokens, completion_tokens, seconds, sitting, why)
                  VALUES (:1, :2, :3, :4, :5, :6, :7, :8, :9, :10, :11, :12, :13, :14)""",
        many=results,
    )
    scores = {
        spec["id"]: [
            sum(r[6] for r in results if r[2] == spec["id"] and r[12] == n)
            for n in range(1, repeats + 1)
        ]
        for spec in arms
    }

    def told(spec: dict) -> str:
        mine = scores[spec["id"]]
        return (
            f"{mine[0]}"
            if repeats == 1
            else f"{sum(mine) / repeats:.1f} ({min(mine)} to {max(mine)})"
        )

    return (
        f"{label}, {repeats} sitting{'s' if repeats > 1 else ''} of {len(evals.SUITE)}: "
        + ", ".join(
            f"agent {spec['n']}{' padded' if spec is PADDED else ''} {told(spec)}" for spec in arms
        )
    )


class Sittings(BaseModel):
    repeats: int = Field(1, ge=1, le=10)


@router.post("/api/arena/exam")
def exam(body: Sittings = Sittings()) -> dict:
    HOST.at_lab()
    title = "The exam: twelve tasks, three agents and a control" + (
        f", {body.repeats} sittings" if body.repeats > 1 else ""
    )
    return HOST.start_job(title, lambda: sit_exam(body.repeats))


@router.get("/api/arena/exam")
def exam_results() -> dict:
    HOST.at_lab()
    rows = db.rows(
        """SELECT label, arm, seq, task_id, kind, passed, tool_calls, refused, prompt_tokens,
                             completion_tokens, seconds, NVL(sitting, 1) AS sitting, why
                        FROM cl_arena_exam WHERE desk = :d ORDER BY created_at, sitting, seq""",
        {"d": DESK["id"]},
    )
    for row in rows:
        row["cost"] = dollars(row["prompt_tokens"], row["completion_tokens"])
    notebook = db.rows(
        """SELECT label, SUM(passed) AS passed, COUNT(*) AS tasks FROM cl_evals WHERE desk = :d
                           GROUP BY label ORDER BY MIN(created_at)""",
        {"d": HOST.NOTEBOOK_DESK},
    )
    return {"rows": rows, "notebook": notebook, "control": PADDED}
