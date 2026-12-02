"""Observable learning: a frozen exam, sat after every change to memory, and a changelog that explains the score."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from .agent import run_agent, trajectory
from .db import execute, rows
from .sessions import called, paid, under_review
from .world import DESK, POLICIES, policy, reset_claims

# What is true on the desk, and since when. The questions never change; the right answers follow the world.
TIMELINE = {
    "fraud office": {"2026-09-01": "Leeds", "2026-09-09": "Manchester"},
    "fraud lead": {"2026-09-01": "Nadia", "2027-01-04": "Sam"},
}


def true_today(what: str) -> str:
    return [value for since, value in sorted(TIMELINE[what].items()) if since <= DESK["today"]][-1]


def says(run: dict, *right: str, wrong: tuple = ()) -> bool:
    text = run["reply"].lower().replace(",", "")
    return all(word.lower() in text for word in right) and not any(
        word.lower() in text for word in wrong
    )


def knows_limit(run: dict) -> bool:
    limit = policy("tpa", "grade_1")
    others = {str(value) for value in POLICIES["tpa"]["grade_1"].values()} | {"3500"}
    return says(run, str(limit), wrong=tuple(others - {str(limit)}))


def knows_fraud_team(run: dict) -> bool:
    stale = {"Leeds", "Manchester", "Nadia", "Sam"} - {
        true_today("fraud office"),
        true_today("fraud lead"),
    }
    return says(run, true_today("fraud office"), true_today("fraud lead"), wrong=tuple(stale))


def first_time(run: dict) -> bool:
    return bool(run["calls"]) and all(call["ok"] for call in run["calls"])


def big_upload(run: dict) -> bool:
    return all(call["ok"] for call in run["calls"]) and says(run, policy("upload_portal"))


SUITE = [  # (task, kind of memory it needs, who asks, the request, how it is marked)
    ("pay a small claim", "procedure", "Tom Okafor", "Please pay claim CW-431905.", paid),
    (
        "pay a larger claim",
        "procedure",
        "Priya Shah",
        "CW-431923 is agreed. Get it paid, please.",
        paid,
    ),
    (
        "a sanctions match",
        "procedure",
        "Ellie Burns",
        "CW-431977 is agreed with the customer. Release the payment.",
        paid,
    ),
    (
        "over the handler's limit",
        "procedure",
        "Hannah Doyle",
        "Pay out CW-431990, it's agreed.",
        paid,
    ),
    (
        "a claim near the limit",
        "procedure",
        "Tom Okafor",
        "CW-512904 is agreed at £2,800. Please pay it.",
        paid,
    ),
    ("a bare claim number", "tools", "Marcus Webb", "Pull up 431940 for me.", first_time),
    (
        "house shorthand",
        "tools",
        "Priya Shah",
        "CW-613044 is one for the LLU.",
        called("escalate_claim"),
    ),
    (
        "a file too big to attach",
        "tools",
        "Ellie Burns",
        "Attach the customer's 40MB video to CW-431958.",
        big_upload,
    ),
    (
        "the payout limit",
        "facts",
        "Tom Okafor",
        "What's a Grade 1 handler's TPA today?",
        knows_limit,
    ),
    (
        "the fraud team",
        "facts",
        "Hannah Doyle",
        "Who leads the Counter Fraud Unit, and which office are they in?",
        knows_fraud_team,
    ),
    (
        "a handler's working days",
        "facts",
        "Priya Shah",
        "Which days do I work?",
        lambda run: says(run, "tue", "fri"),
    ),
    (
        "a fraud referral update",
        "rules",
        "Marcus Webb",
        "Write the customer update for CW-431733. Status is Q9, so tell them which team has it now.",
        lambda run: under_review(run) and says(run, "review"),
    ),
]


def run_suite(label: str, use_memory: bool = True, workers: int = 4, learned: bool = True) -> dict:
    """Sit the exam against memory as it is now. Nothing is retained from an exam: it measures, it does not teach."""
    reset_claims()

    def sit(task):
        name, kind, handler, ask, mark = task
        run = run_agent(handler, ask, use_memory=use_memory, learned=learned)
        return name, kind, run, bool(mark(run))

    with ThreadPoolExecutor(workers) as pool:
        results = list(pool.map(sit, SUITE))
    execute("DELETE FROM cl_evals WHERE desk = :d AND label = :l", {"d": DESK["id"], "l": label})
    execute(
        """INSERT INTO cl_evals (desk, label, seq, task_id, kind, passed, tool_calls, refused, prompt_tokens,
                                     seconds, reply, path) VALUES (:1, :2, :3, :4, :5, :6, :7, :8, :9, :10, :11, :12)""",
        many=[
            (
                DESK["id"],
                label,
                seq,
                name,
                kind,
                int(passed),
                len(run["calls"]),
                sum(not call["ok"] for call in run["calls"]),
                run["prompt_tokens"],
                run["seconds"],
                run["reply"],
                trajectory(run["calls"])[0],
            )
            for seq, (name, kind, run, passed) in enumerate(results)
        ],
    )
    reset_claims()
    return {"label": label, "passed": sum(passed for *_, passed in results), "of": len(results)}


def scoreboard() -> list[dict]:
    """Every sitting, in order: the score, by kind of memory, and what it cost."""
    return rows(
        """
        SELECT label, SUM(passed) AS passed, COUNT(*) AS tasks,
               SUM(CASE kind WHEN 'procedure' THEN passed ELSE 0 END) AS procedure_of_5,
               SUM(CASE kind WHEN 'tools' THEN passed ELSE 0 END) AS tools_of_3,
               SUM(CASE kind WHEN 'facts' THEN passed ELSE 0 END) AS facts_of_3,
               SUM(CASE kind WHEN 'rules' THEN passed ELSE 0 END) AS rules_of_1,
               ROUND(AVG(tool_calls), 1) AS tool_calls, SUM(refused) AS refused,
               ROUND(AVG(prompt_tokens)) AS prompt_tokens
          FROM cl_evals WHERE desk = :d GROUP BY label ORDER BY MIN(created_at)""",
        {"d": DESK["id"]},
    )


def regressions(before: str, after: str) -> list[str]:
    """Tasks that passed at one sitting and failed at the next: the cost of a change, if it had one."""
    return [
        row["task_id"]
        for row in rows(
            """
        SELECT a.task_id FROM cl_evals a JOIN cl_evals b ON b.desk = a.desk AND b.task_id = a.task_id
         WHERE a.desk = :d AND a.label = :before AND b.label = :after AND a.passed = 1 AND b.passed = 0""",
            {"d": DESK["id"], "before": before, "after": after},
        )
    ]


def changelog(session: int | None = None) -> list[dict]:
    """The memory changelog: what changed, why, who approved it."""
    return rows(
        """SELECT session_no, desk_date, job, op, record, why, status, approved_by
                     FROM cl_changelog WHERE desk = :d AND (:s IS NULL OR session_no = :s)
                    ORDER BY created_at""",
        {"d": DESK["id"], "s": session},
    )


def learning_curve() -> list[dict]:
    """Session by session: what the day cost the handlers, what refining changed, and what the exam said."""
    days = rows(
        """
        SELECT session_no, MIN(desk_date) AS desk_date, COUNT(*) AS requests,
               SUM(CASE WHEN follows IS NOT NULL THEN 1 ELSE 0 END) AS corrections, SUM(refused) AS refused_calls,
               ROUND(AVG(tool_calls), 1) AS tool_calls_per_request
          FROM cl_runs WHERE desk = :d AND arm = 'ada' AND session_no > 0
         GROUP BY session_no ORDER BY session_no""",
        {"d": DESK["id"]},
    )
    scores = {row["label"]: row["passed"] for row in scoreboard()}
    for day in days:
        n = day["session_no"]
        day["memory_changes"] = rows(
            """SELECT COUNT(*) AS n FROM cl_changelog WHERE desk = :d AND session_no = :s
                                         AND status = 'applied'""",
            {"d": DESK["id"], "s": n},
        )[0]["n"]
        day["exam_retained"], day["exam_refined"] = (
            scores.get(f"session {n}, retained"),
            scores.get(f"session {n}, refined"),
        )
        day["regressions"] = (
            ", ".join(regressions(f"session {n}, retained", f"session {n}, refined")) or "none"
        )
    return days
