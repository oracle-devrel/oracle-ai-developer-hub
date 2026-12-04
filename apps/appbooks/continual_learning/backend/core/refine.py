"""Refine: the pass that runs between sessions and turns a day's traces into better memory."""
from __future__ import annotations

import json
import re
import time

from . import memory, persona, skills
from .db import execute, log_change, rows
from .llm import MODEL_CALLS, TEXT, ask_json, fields, listed, spent
from .world import DESK, DESK_LEADS, HANDLERS

# ----------------------------------------------------------------------------- toolbox evolution
USAGE_NOTE = """An agent's tool calls were refused by the system. For each group of refusals write one usage note for
the tool's description, so the next caller gets it right the first time. Write it as an instruction that starts
with a verb: what to pass, or what not to attempt and what to do instead. One sentence, at most 200 characters.
You may repeat a limit that the refusal itself states. Never include an argument value from the calls."""


def learn_tool_notes() -> list[dict]:
    """Toolbox evolution: a refusal seen twice is worth a note on the tool. The model words it, the code checks
    it, and a person approves it."""
    groups = rows(
        """
        SELECT c.tool, JSON_VALUE(c.result, '$.error') AS error, COUNT(*) AS refusals,
               MIN(JSON_SERIALIZE(c.arguments)) AS refused_with,
               MIN((SELECT JSON_SERIALIZE(w.arguments) FROM cl_tool_calls w
                     WHERE w.run_id = c.run_id AND w.tool = c.tool AND w.ok = 1 AND w.seq > c.seq
                     FETCH FIRST 1 ROW ONLY)) AS then_worked_with
          FROM cl_tool_calls c JOIN cl_runs r ON r.run_id = c.run_id
         WHERE r.desk = :d AND r.session_no = :s AND r.arm = 'ada' AND c.ok = 0
         GROUP BY c.tool, JSON_VALUE(c.result, '$.error') HAVING COUNT(*) >= 2""",
        {"d": DESK["id"], "s": DESK["session"]},
    )
    known = {
        row["why"].split(" · ")[0]
        for row in rows(
            "SELECT why FROM cl_changelog WHERE desk = :d AND job = 'toolbox'", {"d": DESK["id"]}
        )
    }
    groups = [group for group in groups if f"{group['tool']}: {group['error']}" not in known]
    if not groups:
        return []
    notes = ask_json(
        USAGE_NOTE,
        json.dumps(groups),
        fields(notes=listed(fields(tool=TEXT, note=TEXT))),
        purpose="toolbox",
    )["notes"]
    changes = []
    for group, note in zip(groups, notes):  # noqa: B905
        text = note["note"].strip()
        if note["tool"] != group["tool"] or len(text) > 200 or re.search(r"\d{4,}", text):
            continue  # the wrong tool, too long, or a copied value
        changes.append(
            {
                "op": "tool note",
                "record": f"{group['tool']}: {text}",
                "target": group["tool"],
                "why": f"{group['tool']}: {group['error']} · refused {group['refusals']} times",
                "payload": {"tool": group["tool"], "note": text},
                "status": "proposed",
            }
        )
    return changes


# ----------------------------------------------------------------------------- promotion
def promote_skills() -> list[dict]:
    """Promotion: a shape of run that repeats, succeeds and varies in wording is distilled into a skill.
    The skill lands in shadow and waits for a person."""
    have = {
        row["shape_hash"]
        for row in rows(
            "SELECT shape_hash FROM cl_skills WHERE desk = :d AND status IN ('shadow', 'active')",
            {"d": DESK["id"]},
        )
    }
    changes = []
    for shape in skills.run_shapes():
        if shape["shape_hash"] in have or skills.clears_gates(shape):
            continue
        for _ in range(3):  # a refused draft gets two more tries
            skill = skills.distil_skill(shape)
            if "refused" not in skill:
                break
        else:
            changes.append(
                {
                    "op": "refuse skill",
                    "record": shape["path"],
                    "why": skill["refused"],
                    "status": "noted",
                }
            )
            continue
        skill_id = skills.save_skill(skill)
        changes.append(
            {
                "op": "promote",
                "record": f"{skill['name']} (skill, in shadow)",
                "target": skill_id,
                "why": f"{shape['runs']} checked runs, {shape['success']:.0%} right, {shape['wordings']} wordings",
                "evidence": skill["wordings"],
                "payload": {"skill_id": skill_id},
                "status": "proposed",
            }
        )
    return changes


# ----------------------------------------------------------------------------- persona evolution
REVIEW = """You review one working day of messages that claims handlers sent to their assistant.
Look for two things, and propose nothing when the evidence is not there.
1. goal: one sentence, starting with a verb, that could be added to the assistant's goals: a kind of work several
   handlers kept bringing. It describes work; it is not a rule.
2. rule: one house rule that handlers had to repeat as a correction after the assistant's answer.
Support each with quotes copied word for word from the messages, each with the run_id it came from.
Use an empty sentence and no quotes when there is nothing to propose, or when the assistant's current goals and
rules (given with the messages) already cover it."""
PROPOSAL = fields(sentence=TEXT, quotes=listed(fields(run_id=TEXT, quote=TEXT)))


def persona_review() -> list[dict]:
    """The model proposes one goal and one rule; the code checks every quote and counts who said it.
    A goal needs three conversations and two people. A rule needs two corrections from two people."""
    said = rows(
        """SELECT run_id, handler, request, follows FROM cl_runs
                    WHERE desk = :d AND session_no = :s AND arm = 'ada' ORDER BY created_at""",
        {"d": DESK["id"], "s": DESK["session"]},
    )
    waiting = rows(
        "SELECT 1 FROM cl_changelog WHERE desk = :d AND job = 'persona' AND status = 'proposed'",
        {"d": DESK["id"]},
    )
    if len(said) < 3 or waiting:
        return []
    by_run, current = {row["run_id"]: row for row in said}, persona.current_persona()
    material = {
        "current goals": current["goals"],
        "current rules": current["rules"],
        "messages": [{**row, "is_correction": bool(row["follows"])} for row in said],
    }
    answer = ask_json(
        REVIEW, json.dumps(material), fields(goal=PROPOSAL, rule=PROPOSAL), purpose="persona review"
    )
    changes = []
    for kind, proposal in answer.items():
        sentence = proposal["sentence"].strip()
        real = [
            q
            for q in proposal["quotes"]
            if q["run_id"] in by_run
            and q["quote"] in by_run[q["run_id"]]["request"]
            and (kind == "goal" or by_run[q["run_id"]]["follows"])
        ]  # a rule's evidence is a correction
        runs = {q["run_id"] for q in real}
        people = {by_run[run_id]["handler"] for run_id in runs}
        named = any(name in sentence for name in [*HANDLERS, *DESK_LEADS])
        is_rule = bool(re.search(r"\b(always|never|only|must)\b", sentence, re.I))
        if (
            not sentence
            or named
            or len(sentence) > 200
            or len(people) < 2
            or len(runs) < (3 if kind == "goal" else 2)
            or (kind == "goal" and is_rule)
            or sentence in current["goals"]
            or sentence in current["rules"]
        ):
            continue
        changes.append(
            {
                "op": f"persona {kind}",
                "record": sentence,
                "status": "proposed",
                "why": f"{len(runs)} {'conversations' if kind == 'goal' else 'corrections'} "
                f"from {len(people)} people",
                "evidence": [f"{by_run[q['run_id']]['handler']}: “{q['quote']}”" for q in real],
                "payload": {kind: sentence},
            }
        )
    return changes


# ----------------------------------------------------------------------------- the cycle
JOBS = [
    ("monitor", skills.watch_skills),
    ("entities", memory.settle_facts),
    ("toolbox", learn_tool_notes),
    ("promotion", promote_skills),
    ("persona", persona_review),
    ("decay", memory.decay),
]


def refine(show: bool = True) -> list[dict]:
    """The Refine Cycle: one ordered pass over memory, between sessions. Each job reads what the jobs before it
    left behind, every change is written to the changelog, and anything that would instruct the agent waits for
    a person."""
    report = []
    for name, job in JOBS:
        calls, started = len(MODEL_CALLS), time.time()
        changes = job()
        for change in changes:
            change.setdefault("status", "applied")
            log_change(
                name,
                change["op"],
                change["record"],
                change["why"],
                change.get("target", ""),
                change.get("evidence"),
                change.get("payload"),
                change["status"],
            )
        report.append(
            {
                "job": name,
                "applied": sum(c["status"] == "applied" for c in changes),
                "waiting": sum(c["status"] == "proposed" for c in changes),
                "tokens": spent(calls)["tokens"],
                "seconds": round(time.time() - started, 1),
            }
        )
        if show:
            print(
                f"{name:<11}{report[-1]['applied']:>2} applied {report[-1]['waiting']:>2} waiting "
                f"{report[-1]['tokens']:>7,} tokens {report[-1]['seconds']:>6}s"
            )
            for change in changes:
                print(f"    {change['status']:<9}{change['op']:<13}{change['record'][:110]}")
    return report


def review_queue() -> list[dict]:
    """What is waiting for a person."""
    return rows(
        """SELECT change_id, job, op, record, why, evidence FROM cl_changelog
                    WHERE desk = :d AND status = 'proposed' ORDER BY created_at""",
        {"d": DESK["id"]},
    )


def approve(change_id: str, by: str) -> str:
    """A named person says yes, and only then does the change reach the agent. A house rule needs a Desk Lead."""
    change = rows(
        "SELECT op, record, why, payload FROM cl_changelog WHERE change_id = :c AND status = 'proposed'",
        {"c": change_id},
    )[0]
    payload = change["payload"]
    if change["op"] == "persona rule" and by not in DESK_LEADS:
        raise PermissionError(
            f"A standing rule needs a Desk Lead ({' or '.join(DESK_LEADS)}), not {by}."
        )
    if change["op"] == "promote":
        skills.activate_skill(payload["skill_id"])
    elif change["op"] == "tool note":
        execute(
            "INSERT INTO cl_tool_notes (note_id, desk, tool, note, status) VALUES (:n, :d, :t, :note, 'active')",
            {"n": change_id, "d": DESK["id"], "t": payload["tool"], "note": payload["note"]},
        )
    else:
        persona.save_persona(
            change["why"], by, goal=payload.get("goal", ""), rule=payload.get("rule", "")
        )
    execute(
        "UPDATE cl_changelog SET status = 'applied', approved_by = :who WHERE change_id = :c",
        {"who": by, "c": change_id},
    )
    return f"{change['op']}: {change['record'][:90]} (approved by {by})"


def undo(change_id: str, by: str) -> str:
    """Take a change back. Nothing was deleted when it was made, so there is always something to return to."""
    change = rows(
        "SELECT op, record, payload FROM cl_changelog WHERE change_id = :c AND status = 'applied'",
        {"c": change_id},
    )[0]
    target = change["payload"].get("target")
    if change["op"] == "tool note":
        execute("UPDATE cl_tool_notes SET status = 'undone' WHERE note_id = :c", {"c": change_id})
    elif change["op"] == "promote":
        skills.demote_skill(target, f"undone by {by}")
    elif change["op"].startswith("persona"):
        persona.save_persona(f"undid “{change['record'][:60]}”", by, drop=change["record"])
    elif change["op"] == "alias":
        memory.file_entity(change["payload"]["entity"], drop=change["payload"]["alias"])
    else:  # a decay, a merge or a rumour kept beside
        memory.restore(next(record for record in memory.memories() if record.id == target))
    execute(
        "UPDATE cl_changelog SET status = 'undone', approved_by = :who WHERE change_id = :c",
        {"who": by, "c": change_id},
    )
    return f"undone: {change['op']}: {change['record'][:80]} (by {by})"
