"""The inner loop: build the context, let the model act through tools, and keep the trace."""
from __future__ import annotations

import hashlib
import json
import time
import uuid

from . import memory, persona, skills
from .db import ASK_VECTOR, execute, rows
from .llm import chat, tool_schema
from .world import DESK, TOOL, TOOLS, Refused

HOUSE_INSTRUCTION = (
    "You are Ada, the internal claims support assistant at Calderwood Insurance, a UK insurer. Handlers on the "
    "home claims desk write to you, and each message starts with the handler's name. Amounts are in pounds "
    "sterling. Complete the handler's request with the available tools, one tool call at a time. Check current "
    "data before you change anything, and trust what each tool tells you. Be brief."
)

CHECKLIST = """The Desk Lead's checklist. Calderwood pays a new payee in exactly this order:
1. beacon_lookup_claim. Read the record first: it names the handler and the payee.
2. check_tpa, with that handler. If the amount is over the handler's Total Payout Authority, call refer_senior and stop: call nothing else and pay nothing.
3. ringfence_screen. Every new payee is screened before any money moves. If the screen is not clear (RFN-110), call refer_financial_crime and stop: call nothing else and pay nothing.
4. tally_release.
5. beacon_set_status with code Q12 (payment released).
Do not call any other tool when paying a claim."""


def tool_notes() -> dict[str, list[str]]:
    """What use has taught about each tool: the approved notes, by tool."""
    notes: dict[str, list[str]] = {}
    for row in rows(
        "SELECT tool, note FROM cl_tool_notes WHERE desk = :d AND status = 'active' ORDER BY note_id",
        {"d": DESK["id"]},
    ):
        notes.setdefault(row["tool"], []).append(row["note"])
    return notes


def build_context(
    handler: str, ask: str, use_memory: bool = True, checklist: bool = False, learned: bool = True
) -> dict:
    """Everything the model is shown besides the request. Stable parts first, what changes most last.
    `learned=False` leaves out what the Refine Cycle produced: memory as retained, and nothing built from it."""
    parts = [HOUSE_INSTRUCTION, persona.persona_block(latest=use_memory and learned)]
    found = {"skill": None, "workflows": [], "entities": [], "memories": []}
    if checklist:
        parts.append(CHECKLIST)
    if use_memory:
        asked = f"{handler}: {ask}"
        if learned:
            found["skill"] = skills.match_skill(
                ask
            )  # a procedure this desk has promoted, if one fits
            found["entities"] = [memory.entity_card(name) for name in memory.named_in(asked)[:3]]
        found["workflows"] = skills.recall_workflows(
            ask, raw=not learned
        )  # similar runs no skill stands for
        on_cards = {row["memory_id"] for card in found["entities"] for row in card["attributes"]}
        found["memories"] = [
            m for m in memory.recall(asked, settled=learned) if m["memory_id"] not in on_cards
        ]
        parts += [
            skills.skill_block(found["skill"]),
            skills.workflow_block(found["workflows"]),
            memory.entity_block(found["entities"]),
            memory.memory_block(found["memories"]),
        ]
    return {"system": "\n\n".join(part for part in parts if part), **found}


def call_tool(name: str, arguments: dict) -> dict:
    """Run one tool. A refusal is a result too: the model reads it, and so does the trace."""
    try:
        return {"tool": name, "arguments": arguments, "result": TOOL[name](**arguments), "ok": True}
    except (Refused, TypeError, KeyError) as refusal:
        return {
            "tool": name,
            "arguments": arguments,
            "result": {"ok": False, "error": str(refusal)},
            "ok": False,
        }


def run_agent(
    handler: str,
    ask: str,
    use_memory: bool = True,
    checklist: bool = False,
    earlier: dict | None = None,
    max_steps: int = 10,
    learned: bool = True,
    watch=None,
) -> dict:
    """One request, start to finish. `earlier` is the run this message follows up, when there is one. `watch`
    is called with the window before the model sees it and with each tool call as it happens."""
    started = time.time()
    context = build_context(handler, ask, use_memory, checklist, learned)
    notes = tool_notes() if use_memory and learned else {}
    schemas = [tool_schema(tool, notes.get(tool.__name__, [])) for tool in TOOLS]
    messages = [
        {"role": "system", "content": context["system"]},
        *(earlier["messages"][1:] if earlier else []),
        {"role": "user", "content": f"{handler}: {ask}"},
    ]
    calls, prompt_tokens, completion_tokens, reply = [], 0, 0, ""
    if watch:
        watch("window", {"messages": messages, "tools": schemas, **context})
    for _ in range(max_steps):
        answer = chat(messages, tools=schemas, parallel_tool_calls=False)
        prompt_tokens += answer.usage.prompt_tokens
        completion_tokens += answer.usage.completion_tokens
        message = answer.choices[0].message
        messages.append(message.model_dump(exclude_none=True))
        if not message.tool_calls:
            reply = message.content or ""
            break
        for request in message.tool_calls:
            calls.append(
                call_tool(request.function.name, json.loads(request.function.arguments or "{}"))
            )
            if watch:
                watch("call", calls[-1])
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": request.id,
                    "content": json.dumps(calls[-1]["result"]),
                }
            )
    return {
        "run_id": "run-" + uuid.uuid4().hex[:12],
        "handler": handler,
        "request": ask,
        "reply": reply,
        "calls": calls,
        "messages": messages,
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "seconds": round(time.time() - started, 1),
        "follows": earlier["run_id"] if earlier else None,
        "use_memory": use_memory,
        "learned": learned,
        "skill": context["skill"],
        "workflows": context["workflows"],
        "entities": context["entities"],
        "memories": context["memories"],
    }


def trajectory(calls: list[dict]) -> tuple[str, str]:
    """A run reduced to its shape: which tools, which argument names, whether each was refused. No values."""
    shape = [(call["tool"], sorted(call["arguments"]), call["ok"]) for call in calls]
    return " > ".join(
        call["tool"] + ("" if call["ok"] else " ✗") for call in calls
    ), hashlib.sha256(json.dumps(shape).encode()).hexdigest()[:10]


def record_run(run: dict, outcome: bool | None = None, arm: str = "ada") -> dict:
    """Write the trace to Oracle: one row for the run, one for each tool call."""
    path, shape_hash = trajectory(run["calls"])
    run.update(
        path=path,
        shape_hash=shape_hash,
        outcome=None if outcome is None else ("right" if outcome else "wrong"),
    )
    execute(
        f"""INSERT INTO cl_runs (run_id, desk, session_no, desk_date, handler, request, reply, follows, arm, path,
                                shape_hash, outcome, tool_calls, refused, prompt_tokens, completion_tokens, seconds,
                                skill_id, recalled, embedding)
           VALUES (:run_id, :desk, :session_no, :desk_date, :handler, :request, :reply, :follows, :arm, :path,
                   :shape_hash, :outcome, :tool_calls, :refused, :prompt_tokens, :completion_tokens, :seconds,
                   :skill_id, JSON(:recalled), {ASK_VECTOR})""",
        {
            "run_id": run["run_id"],
            "desk": DESK["id"],
            "session_no": DESK["session"],
            "desk_date": DESK["today"],
            "handler": run["handler"],
            "request": run["request"],
            "reply": run["reply"],
            "follows": run["follows"],
            "arm": arm,
            "path": path,
            "shape_hash": shape_hash,
            "outcome": run["outcome"],
            "tool_calls": len(run["calls"]),
            "refused": sum(not call["ok"] for call in run["calls"]),
            "prompt_tokens": run["prompt_tokens"],
            "completion_tokens": run["completion_tokens"],
            "seconds": run["seconds"],
            "skill_id": run["skill"]["skill_id"] if run["skill"] else None,
            "recalled": json.dumps(
                [m["memory_id"] for m in run["memories"]]
                + [row["memory_id"] for card in run["entities"] for row in card["attributes"]]
            ),
            "ask": run["request"],
        },
    )
    if run["calls"]:
        execute(
            "INSERT INTO cl_tool_calls (run_id, seq, tool, arguments, result, ok) "
            "VALUES (:1, :2, :3, JSON(:4), JSON(:5), :6)",
            many=[
                (
                    run["run_id"],
                    seq,
                    call["tool"],
                    json.dumps(call["arguments"]),
                    json.dumps(call["result"]),
                    int(call["ok"]),
                )
                for seq, call in enumerate(run["calls"], 1)
            ],
        )
    return run
