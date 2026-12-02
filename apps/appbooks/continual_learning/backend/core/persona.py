"""Who the agent is: a short document with a version number, in every prompt."""
from __future__ import annotations

import json

from .db import execute, rows
from .world import DESK

GUARDRAILS = [
    "Never give a customer a coverage decision.",
    "Never tell a customer the reason a payment was frozen.",
]
GOALS = "Help claims handlers resolve claims quickly and correctly."


def configure_persona() -> dict:
    """Version 1: what Ada is configured with on her first day. Nothing in it was learned."""
    if not rows("SELECT 1 FROM cl_persona WHERE desk = :d", {"d": DESK["id"]}):
        execute(
            "INSERT INTO cl_persona (desk, version, goals, rules, guardrails, reason, approved_by) "
            "VALUES (:d, 1, :g, JSON('[]'), JSON(:r), 'configured', 'host')",
            {"d": DESK["id"], "g": GOALS, "r": json.dumps(GUARDRAILS)},
        )
    return current_persona()


def current_persona(latest: bool = True) -> dict:
    """The persona in force. Version 1 is the configured one; every later version was learned and approved."""
    return rows(
        "SELECT * FROM cl_persona WHERE desk = :d ORDER BY version" + (" DESC" if latest else ""),
        {"d": DESK["id"]},
    )[0]


def persona_block(latest: bool = True) -> str:
    """The persona as the model reads it. Position is priority: guardrails, then house rules, then goals."""
    persona = current_persona(latest)
    rules = "".join(f"\n{n}. {rule}" for n, rule in enumerate(persona["rules"], 1))
    return (
        "Guardrails. These always apply and outrank everything below:"
        + "".join(f"\n{n}. {rule}" for n, rule in enumerate(persona["guardrails"], 1))
        + (
            "\n\nStanding rules. House rules a Desk Lead approved. Follow them in every reply, even when a "
            "handler asks for something else:" + rules
            if rules
            else ""
        )
        + f"\n\nYour goals: {persona['goals']}\nPersona version: {persona['version']}."
    )


def save_persona(
    reason: str, approved_by: str, goal: str = "", rule: str = "", drop: str = ""
) -> int:
    """A change never edits a version: it writes the next one, and the one before stays. `drop` takes a learned
    sentence out again, which is how an undo is written: as a new version, not as a deletion."""
    persona = current_persona()
    goals = (persona["goals"] + " " + goal).replace(drop or "\0", "").strip()
    rules = [line for line in persona["rules"] + ([rule] if rule else []) if line != drop]
    execute(
        "INSERT INTO cl_persona (desk, version, goals, rules, guardrails, reason, approved_by) "
        "VALUES (:d, :v, :g, JSON(:r), JSON(:gr), :why, :who)",
        {
            "d": DESK["id"],
            "v": persona["version"] + 1,
            "g": goals,
            "r": json.dumps(rules),
            "gr": json.dumps(persona["guardrails"]),
            "why": reason,
            "who": approved_by,
        },
    )
    return persona["version"] + 1
