"""Procedures: runs that keep succeeding become a skill; a skill that stops working steps down."""
from __future__ import annotations

import json
import re
import uuid

from .db import ASK_VECTOR, execute, rows
from .llm import TEXT, ask_json, fields, listed
from .world import CUSTOMERS, DESK, HANDLERS

SKILL_RULES = {
    "min_runs": 3,
    "min_success": 0.8,
    "min_wordings": 3,
    "min_steps": 3,  # the promotion gates
    "match_distance": 0.25,
    "recall_distance": 0.4,
    "window": 4,
    "grace": 3,
    "drop": 0.4,
}


def run_shapes() -> list[dict]:
    """Group this desk's graded runs by shape and count what the gates need. A shape whose skill was demoted
    starts counting again from the demotion: old successes do not vouch for a procedure that has stopped working."""
    return rows(
        """
        SELECT shape_hash, MIN(path) AS path, COUNT(*) AS runs,
               ROUND(AVG(CASE outcome WHEN 'right' THEN 1 ELSE 0 END), 2) AS success,
               COUNT(DISTINCT REGEXP_REPLACE(request, '[0-9]+', '#')) AS wordings, MAX(tool_calls) AS steps
          FROM cl_runs r
         WHERE desk = :d AND arm = 'ada' AND outcome IS NOT NULL AND follows IS NULL
           AND created_at > NVL((SELECT MAX(changed_at) FROM cl_skills s WHERE s.desk = r.desk
                                    AND s.shape_hash = r.shape_hash AND s.status = 'demoted'),
                                TIMESTAMP '2000-01-01 00:00:00')
         GROUP BY shape_hash ORDER BY runs DESC""",
        {"d": DESK["id"]},
    )


def clears_gates(shape: dict) -> str:
    """'' when a shape may be promoted, otherwise the first gate it fails."""
    for gate, have in [
        ("min_runs", shape["runs"]),
        ("min_success", shape["success"]),
        ("min_wordings", shape["wordings"]),
        ("min_steps", shape["steps"]),
    ]:
        if have < SKILL_RULES[gate]:
            return f"{gate.replace('min_', '')} {have} < {SKILL_RULES[gate]}"
    return ""


def shape_runs(shape_hash: str, limit: int = 3) -> list[dict]:
    """A few right runs of one shape, each with its tool calls: the evidence a skill is distilled from."""
    runs = rows(
        """SELECT run_id, request FROM cl_runs WHERE desk = :d AND shape_hash = :h AND outcome = 'right'
                    AND arm = 'ada' ORDER BY created_at DESC FETCH FIRST :n ROWS ONLY""",
        {"d": DESK["id"], "h": shape_hash, "n": limit},
    )
    for run in runs:
        run["calls"] = rows(
            "SELECT tool, arguments, result FROM cl_tool_calls WHERE run_id = :r ORDER BY seq",
            {"r": run["run_id"]},
        )
    return runs


def sibling_runs(shape: dict) -> list[dict]:
    """Right runs that began like this one and ended early, because a check came back differently."""
    start = " > ".join(shape["path"].split(" > ")[:2])
    found = rows(
        """SELECT shape_hash, MIN(run_id) AS run_id FROM cl_runs
                     WHERE desk = :d AND arm = 'ada' AND outcome = 'right' AND shape_hash <> :h
                       AND path LIKE :begins || '%' GROUP BY shape_hash""",
        {"d": DESK["id"], "h": shape["shape_hash"], "begins": start},
    )
    return [
        {
            "calls": rows(
                "SELECT tool, arguments, result FROM cl_tool_calls WHERE run_id = :r ORDER BY seq",
                {"r": row["run_id"]},
            )
        }
        for row in found
    ]


DISTIL = """You turn an agent's own successful runs into a reusable skill for the same agent.
Write what to do, in order, so that a request of the same kind is handled the same way.
- steps: one step per tool call, in the order the runs made them. Name the tool in backticks. Say where each
  argument comes from (the request, or an earlier result) and what the result must show before the next step.
- A value listed under 'the same in every run' is fixed by the procedure: write it out in its step.
- when_a_check_fails: 'ended differently' holds right runs that began the same way and stopped early. For each,
  one line: which result, which tool to call instead, and that nothing else is called after it.
- Never copy a value from the runs: no claim reference, no person or company name, no amount."""


def distil_skill(shape: dict) -> dict:
    """The model drafts; this function decides. A draft that leaks a value, names an unknown tool or leaves
    out a fixed value is refused."""
    runs, others = shape_runs(shape["shape_hash"]), sibling_runs(shape)
    tools = [call["tool"] for call in runs[0]["calls"]]
    allowed = set(tools) | {call["tool"] for other in others for call in other["calls"]}
    same = {
        f"{call['tool']}.{key}": value
        for step, call in enumerate(runs[0]["calls"])
        for key, value in call["arguments"].items()
        if all(run["calls"][step]["arguments"].get(key) == value for run in runs)
        and len(str(value)) <= 4
    }
    evidence = {"runs": runs, "the same in every run": same, "ended differently": others}
    draft = ask_json(
        DISTIL,
        json.dumps(evidence, default=float),
        fields(
            name=TEXT,
            description=TEXT,
            when_to_apply=TEXT,
            steps=listed(TEXT),
            when_a_check_fails=listed(TEXT),
        ),
        purpose="distil skill",
    )
    text = " ".join(
        [
            draft["name"],
            draft["description"],
            draft["when_to_apply"],
            *draft["steps"],
            *draft["when_a_check_fails"],
        ]
    )
    unknown = (
        set(re.findall(r"`(\w+)`", text)) - allowed - {"claim_ref", "handler", "code", "file_mb"}
    )
    leaks = [name for name in [*HANDLERS, *CUSTOMERS] if name in text] + re.findall(r"\d{3,}", text)
    missing = [value for value in same.values() if str(value) not in text]
    if unknown or leaks or missing:
        return {
            "refused": f"unknown tools {sorted(unknown)}, copied values {leaks}, fixed values left out {missing}"
        }
    numbered = "\n".join(f"{n}. {step}" for n, step in enumerate(draft["steps"], 1))
    checks = "\n".join(f"- {line}" for line in draft["when_a_check_fails"])
    body = (
        f"---\nname: {draft['name']}\ndescription: {draft['description']}\ntools: [{', '.join(tools)}]\n---\n\n"
        f"## When to apply\n{draft['when_to_apply']}\n\n## Procedure\n{numbered}\n"
        + (f"\n## When a check fails\n{checks}\n" if checks else "")
    )
    return {
        **draft,
        "body": body,
        "tools": tools,
        "shape_hash": shape["shape_hash"],
        "baseline": shape["success"],
        "wordings": [run["request"] for run in runs],
    }


def save_skill(skill: dict) -> str:
    """Store a skill in shadow: kept and readable, but not yet shown to the agent."""
    skill_id = "skill-" + uuid.uuid4().hex[:8]
    execute(
        """INSERT INTO cl_skills (skill_id, desk, name, description, body, tools, shape_hash, status, baseline,
                                      session_no, changed_at)
               VALUES (:id, :d, :name, :description, :body, JSON(:tools), :h, 'shadow', :baseline, :s,
                       SYSTIMESTAMP)""",
        {
            "id": skill_id,
            "d": DESK["id"],
            "name": skill["name"][:120],
            "description": skill["description"][:600],
            "body": skill["body"],
            "tools": json.dumps(skill["tools"]),
            "h": skill["shape_hash"],
            "baseline": skill["baseline"],
            "s": DESK["session"],
        },
    )
    return skill_id


def activate_skill(skill_id: str) -> int:
    """A person said yes. The skill goes live, and the raw runs it stands for step out of recall (not out of
    the store): one representation of a procedure per prompt."""
    execute(
        "UPDATE cl_skills SET status = 'active', changed_at = SYSTIMESTAMP WHERE skill_id = :s",
        {"s": skill_id},
    )
    return execute(
        """UPDATE cl_runs SET promoted_skill_id = :s WHERE desk = :d AND arm = 'ada' AND shape_hash =
                      (SELECT shape_hash FROM cl_skills WHERE skill_id = :s)""",
        {"s": skill_id, "d": DESK["id"]},
    )


def match_skill(ask: str) -> dict | None:
    """A skill is found through the requests it was learned from: if this request reads like one of the runs
    an active skill stands for, that skill fits. The evidence is the retrieval key."""
    found = rows(
        f"""
        SELECT s.skill_id, s.name, s.body, ROUND(m.distance, 3) AS distance
          FROM cl_skills s
          JOIN (SELECT promoted_skill_id, MIN(VECTOR_DISTANCE(embedding, {ASK_VECTOR}, COSINE)) AS distance
                  FROM cl_runs WHERE desk = :d AND promoted_skill_id IS NOT NULL
                 GROUP BY promoted_skill_id) m ON m.promoted_skill_id = s.skill_id
         WHERE s.status = 'active' ORDER BY m.distance FETCH FIRST 1 ROW ONLY""",
        {"ask": ask, "d": DESK["id"]},
    )
    return found[0] if found and found[0]["distance"] <= SKILL_RULES["match_distance"] else None


def skill_block(skill: dict | None) -> str:
    if not skill:
        return ""
    return (
        "A skill this desk learned from its own checked runs, reviewed and approved by a senior handler. "
        "When the request matches it, follow it step by step:\n\n" + skill["body"]
    )


def recall_workflows(ask: str, limit: int = 3, raw: bool = False) -> list[dict]:
    """Workflow memory: for each way a similar request has gone, the closest earlier run that was checked and
    found right, with every step it took. Runs that a live skill already stands for are left out: one
    representation of a procedure per prompt. `raw` reads every run, promoted or not."""
    runs = rows(
        f"""
        SELECT run_id, request, path FROM (
            SELECT run_id, request, path, VECTOR_DISTANCE(embedding, {ASK_VECTOR}, COSINE) AS distance,
                   ROW_NUMBER() OVER (PARTITION BY shape_hash
                                      ORDER BY VECTOR_DISTANCE(embedding, {ASK_VECTOR}, COSINE)) AS nearest
              FROM cl_runs
             WHERE desk = :d AND arm = 'ada' AND outcome = 'right' AND tool_calls > 0
               AND (promoted_skill_id IS NULL OR :promoted_too = 1))
         WHERE nearest = 1 AND distance <= :near ORDER BY distance FETCH FIRST :n ROWS ONLY""",
        {
            "ask": ask,
            "d": DESK["id"],
            "n": limit,
            "near": SKILL_RULES["recall_distance"],
            "promoted_too": int(raw),
        },
    )
    for run in runs:
        run["calls"] = rows(
            "SELECT tool, arguments, result FROM cl_tool_calls WHERE run_id = :r ORDER BY seq",
            {"r": run["run_id"]},
        )
    return runs


def workflow_block(runs: list[dict]) -> str:
    if not runs:
        return ""
    shown = []
    for run in runs:
        steps = "\n".join(
            f"   {call['tool']}({json.dumps(call['arguments'], default=float)}) -> {json.dumps(call['result'], default=float)}"
            for call in run["calls"]
        )
        shown.append(f"- Request: {run['request']}\n{steps}")
    return (
        "Earlier runs on this desk that were checked and found right. They show what was done for a similar "
        "request, not what must be done for this one:\n" + "\n".join(shown)
    )


def demote_skill(skill_id: str, reason: str) -> None:
    """The skill steps down, and the raw runs it stood for return to recall. Nothing is deleted."""
    execute(
        "UPDATE cl_skills SET status = 'demoted', reason = :why, changed_at = SYSTIMESTAMP WHERE skill_id = :s",
        {"why": reason, "s": skill_id},
    )
    execute(
        "UPDATE cl_runs SET promoted_skill_id = NULL WHERE promoted_skill_id = :s", {"s": skill_id}
    )


def watch_skills() -> list[dict]:
    """The monitor. For each live skill, read from the trace how its last few graded uses went. When that rate
    falls well below the rate the skill was promoted on, it is demoted without waiting for a person: taking an
    instruction away is the safe direction."""
    changes = []
    for skill in rows(
        "SELECT skill_id, name, baseline FROM cl_skills WHERE desk = :d AND status = 'active'",
        {"d": DESK["id"]},
    ):
        used = rows(
            """SELECT outcome FROM cl_runs WHERE skill_id = :s AND arm = 'ada' AND outcome IS NOT NULL
                        ORDER BY created_at DESC FETCH FIRST :w ROWS ONLY""",
            {"s": skill["skill_id"], "w": SKILL_RULES["window"]},
        )
        rate = sum(run["outcome"] == "right" for run in used) / max(len(used), 1)
        if len(used) >= SKILL_RULES["grace"] and rate < skill["baseline"] - SKILL_RULES["drop"]:
            reason = f"drift: {rate:.0%} right in its last {len(used)} uses, against {skill['baseline']:.0%} at promotion"
            demote_skill(skill["skill_id"], reason)
            changes.append(
                {
                    "op": "demote",
                    "record": skill["name"],
                    "target": skill["skill_id"],
                    "why": reason,
                }
            )
    return changes
