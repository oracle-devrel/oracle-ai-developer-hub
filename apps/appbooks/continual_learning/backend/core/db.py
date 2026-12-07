"""Oracle AI Database: the connection helpers, and the tables this project adds beside Oracle Agent Memory's."""
from __future__ import annotations

import json
import sys
import uuid
from pathlib import Path

sys.path.insert(
    0, str(Path(__file__).resolve().parents[5] / "notebooks" / "continual_learning")
)  # oracle_setup.py

from oracle_setup import (  # noqa: E402,F401
    EMBED,
    ORA,
    ddl,
    ensure_embedding_model,
    ensure_schema,
    execute,
    pool,
    rows,
    start_database,
)

from .world import DESK  # noqa: E402

# A request as a vector, computed inside the database. Numbers are masked first, so two requests that differ
# only in the claim they name land on the same point.
ASK_VECTOR = (
    "VECTOR_EMBEDDING(ALL_MINILM_L12_V2 USING REGEXP_REPLACE(:ask, '[0-9][0-9,.]*', '#') AS DATA)"
)

TABLES = {
    # the trace: one row per request the agent handled ...
    "CL_RUNS": """
        run_id VARCHAR2(40) PRIMARY KEY, desk VARCHAR2(60), session_no NUMBER, desk_date VARCHAR2(10),
        handler VARCHAR2(60), request VARCHAR2(1000), reply CLOB, follows VARCHAR2(40), arm VARCHAR2(20),
        path VARCHAR2(600), shape_hash VARCHAR2(12), outcome VARCHAR2(10), tool_calls NUMBER, refused NUMBER,
        prompt_tokens NUMBER, completion_tokens NUMBER, seconds NUMBER, skill_id VARCHAR2(40),
        promoted_skill_id VARCHAR2(40), recalled JSON, embedding VECTOR(384, FLOAT32),
        created_at TIMESTAMP DEFAULT SYSTIMESTAMP""",
    # ... and one row per tool call inside it
    "CL_TOOL_CALLS": """
        run_id VARCHAR2(40), seq NUMBER, tool VARCHAR2(60), arguments JSON, result JSON, ok NUMBER(1),
        PRIMARY KEY (run_id, seq)""",
    # procedures that earned promotion
    "CL_SKILLS": """
        skill_id VARCHAR2(40) PRIMARY KEY, desk VARCHAR2(60), name VARCHAR2(120), description VARCHAR2(600),
        body CLOB, tools JSON, shape_hash VARCHAR2(12), status VARCHAR2(12), baseline NUMBER,
        reason VARCHAR2(300), session_no NUMBER, changed_at TIMESTAMP""",
    # one line a tool's description gained from its own failures
    "CL_TOOL_NOTES": """
        note_id VARCHAR2(40) PRIMARY KEY, desk VARCHAR2(60), tool VARCHAR2(60), note VARCHAR2(300),
        status VARCHAR2(12)""",
    # who the agent is, one row per version
    "CL_PERSONA": """
        desk VARCHAR2(60), version NUMBER, goals VARCHAR2(1500), rules JSON, guardrails JSON,
        reason VARCHAR2(300), approved_by VARCHAR2(60), PRIMARY KEY (desk, version)""",
    # what the desk's facts are about: one canonical name per entity, and the other names people use for it
    "CL_ENTITIES": """
        desk VARCHAR2(60), name VARCHAR2(120), entity_type VARCHAR2(20), aliases JSON, PRIMARY KEY (desk, name)""",
    # which memory was put in front of the model, and when
    "CL_RECALLS": "desk VARCHAR2(60), memory_id VARCHAR2(64), run_id VARCHAR2(40), desk_date VARCHAR2(10)",
    # every change to memory: what, why, on what evidence, and who said yes
    "CL_CHANGELOG": """
        change_id VARCHAR2(40) PRIMARY KEY, desk VARCHAR2(60), session_no NUMBER, desk_date VARCHAR2(10),
        job VARCHAR2(30), op VARCHAR2(30), record VARCHAR2(600), why VARCHAR2(600), evidence JSON, payload JSON,
        status VARCHAR2(12), approved_by VARCHAR2(60), created_at TIMESTAMP DEFAULT SYSTIMESTAMP""",
    # the exam results, one row per task per sitting
    "CL_EVALS": """
        desk VARCHAR2(60), label VARCHAR2(60), seq NUMBER, task_id VARCHAR2(30), kind VARCHAR2(20),
        passed NUMBER(1), tool_calls NUMBER, refused NUMBER, prompt_tokens NUMBER, seconds NUMBER,
        reply CLOB, path VARCHAR2(600), created_at TIMESTAMP DEFAULT SYSTIMESTAMP""",
}


def create_tables() -> list[str]:
    for name, columns in TABLES.items():
        ddl(f"CREATE TABLE {name} ({columns})")
    return list(TABLES)


def clear_desk(desk: str) -> None:
    """Remove one desk's rows from every table, so a run can start again from nothing."""
    for name in sorted(
        TABLES, key=lambda name: name != "CL_TOOL_CALLS"
    ):  # tool calls first: they hang off runs
        key = (
            "run_id IN (SELECT run_id FROM cl_runs WHERE desk = :d)"
            if name == "CL_TOOL_CALLS"
            else "desk = :d"
        )
        execute(f"DELETE FROM {name} WHERE {key}", {"d": desk})


def log_change(
    job: str,
    op: str,
    record: str,
    why: str,
    target: str = "",
    evidence=None,
    payload=None,
    status: str = "applied",
    approved_by: str | None = None,
) -> str:
    """The memory changelog: every change, with its reason, its evidence and who said yes."""
    change_id = "chg-" + uuid.uuid4().hex[:10]
    execute(
        """INSERT INTO cl_changelog (change_id, desk, session_no, desk_date, job, op, record, why, evidence,
                                         payload, status, approved_by)
               VALUES (:id, :d, :s, :today, :job, :op, :record, :why, JSON(:evidence), JSON(:payload), :status, :who)""",
        {
            "id": change_id,
            "d": DESK["id"],
            "s": DESK["session"],
            "today": DESK["today"],
            "job": job,
            "op": op,
            "record": record[:600],
            "why": why[:600],
            "evidence": json.dumps(evidence or []),
            "payload": json.dumps({**(payload or {}), "target": target}),
            "status": status,
            "who": approved_by,
        },
    )
    return change_id
