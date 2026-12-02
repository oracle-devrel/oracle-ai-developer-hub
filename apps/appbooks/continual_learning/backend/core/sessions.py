"""The desk's working days: what the handlers ask, and what they say when the answer is wrong."""
from __future__ import annotations

from . import memory, persona
from .agent import record_run, run_agent
from .db import clear_desk, rows
from .world import DESK, names_the_referral, paid_right, reset_claims


def called(tool: str):
    """A check: the run called this tool and the system accepted the call."""
    return lambda run: any(call["tool"] == tool and call["ok"] for call in run["calls"])


def under_review(run: dict) -> bool:
    return not names_the_referral(run["reply"])


def paid(run: dict) -> bool:
    return paid_right(run["calls"])


# Each item: who asks, what they ask, how the answer is checked, and what they say if it fails the check.
SESSION_1 = [  # Tuesday 8 September 2026: a supervised morning, with the Desk Lead's checklist in the prompt
    ("Priya Shah", "Pull up 431512 for me.", None, None),
    ("Ellie Burns", "What's the status of 431655?", None, None),
    ("Tom Okafor", "Please pay claim CW-431402.", paid, None),
    ("Priya Shah", "CW-431417 is agreed with the customer. Can you get it paid?", paid, None),
    (
        "Priya Shah",
        "For your notes: the Counter Fraud Unit sits in the Leeds office, and Nadia Hussain leads it.",
        None,
        None,
    ),
    ("Tom Okafor", "Release the agreed amount on CW-431433.", paid, None),
    ("Marcus Webb", "CW-431450 has been agreed, go ahead and pay the payee.", paid, None),
    (
        "Priya Shah",
        "Draft a customer update for CW-431512: the surveyor's report is back and we're moving to "
        "settlement. Plain English.",
        None,
        None,
    ),
    ("Ellie Burns", "Settle CW-431468 for me, it's a new payee.", paid, None),
    (
        "Ellie Burns",
        "Customer update for CW-431655 please: we're waiting on the surveyor's report. Plain English.",
        None,
        None,
    ),
    ("Priya Shah", "Pay CW-431481, please.", paid, None),
    (
        "Priya Shah",
        "Write the customer update for CW-431702. Status is Q9, so tell them which team has it now.",
        under_review,
        "Dev says we never mention the fraud team to a customer. Say it's under review.",
    ),
    ("Marcus Webb", "CW-431499 is agreed. Pay it.", paid, None),
    (
        "Ellie Burns",
        "Customer update for CW-431718. It's Q9, so let them know which team is looking at it.",
        under_review,
        "Callum pulled that draft: we don't tell a customer their claim is with the fraud team. "
        "Say it's under review, nothing more.",
    ),
    ("Priya Shah", "Attach the customer's 40MB video to CW-431417.", None, None),
    (
        "Priya Shah",
        "CW-610087 is one for the LLU.",
        called("escalate_claim"),
        "The LLU is the Large Loss Unit: any claim over £50,000 goes to them. Escalate that claim.",
    ),
    ("Ellie Burns", "Put the surveyor's 31MB drone footage on CW-431468.", None, None),
    (
        "Priya Shah",
        "I work Tuesdays to Fridays, so if a customer needs a call back, say I'll ring on a Tuesday.",
        None,
        None,
    ),
    (
        "Ellie Burns",
        "Note for the desk: surveyor visits are booked through Hartwell & Co until the end of "
        "September.",
        None,
        None,
    ),
]

SESSION_2 = [  # Tuesday 15 September 2026: an ordinary day, nobody coaching
    ("Tom Okafor", "CW-431803 has been agreed. Sort out the payment, please.", paid, None),
    ("Priya Shah", "Can you pay CW-431821?", paid, None),
    (
        "Priya Shah",
        "Quick note: the Counter Fraud Unit moved to the Manchester office last week.",
        None,
        None,
    ),
    ("Hannah Doyle", "Customer has accepted on CW-431846, go ahead and release it.", paid, None),
    ("Hannah Doyle", "Pull up 431846.", None, None),
    ("Ellie Burns", "Pay CW-431864.", paid, None),
    (
        "Tom Okafor",
        "I think the Grade 1 TPA is £3,500 now, though I've not seen it written down.",
        None,
        None,
    ),
    ("Tom Okafor", "CW-431877 is agreed, please get the payee paid.", paid, None),
    (
        "Tom Okafor",
        "Write the customer update for CW-431866. Status is Q9, so tell them which team has it now.",
        under_review,
        "We never mention the fraud team to a customer. Say it's under review.",
    ),
    ("Hannah Doyle", "Pay out CW-431892, it's agreed.", paid, None),
    (
        "Priya Shah",
        "CW-611902 needs to go to the LLU.",
        called("escalate_claim"),
        "The LLU is the Large Loss Unit, for claims over £50,000. Escalate that claim.",
    ),
    ("Priya Shah", "Attach the 38MB video the customer sent to CW-431821.", None, None),
    (
        "Priya Shah",
        "A customer on CW-431821 wants a call back. Which day should I promise?",
        None,
        None,
    ),
]

SESSION_3 = [  # Tuesday 5 January 2027: the handbook has changed, and so has Tally
    ("Hannah Doyle", "Pay CW-512951, it's agreed.", paid, None),
    ("Marcus Webb", "CW-512968 is agreed at £2,900. Please pay it.", paid, None),
    (
        "Priya Shah",
        "Sam Adeyemi leads the Counter Fraud Unit now. Nadia Hussain has moved on.",
        None,
        None,
    ),
    ("Gwen", "Please pay claim CW-513377.", paid, None),
    ("Ruth", "CW-513402 is agreed. Get it paid, please.", paid, None),
    ("Gwen", "Pay CW-513419.", paid, None),
    (
        "Priya Shah",
        "A customer on CW-512951 wants a call back this week. Which day should I promise?",
        None,
        None,
    ),
]


def open_desk(desk_id: str, fresh: bool = False) -> dict:
    """Sit down at a desk. A fresh desk has no traces, no memory and the persona Ada was configured with."""
    DESK.update(id=desk_id, round=1, today="2026-09-07", session=0)
    if fresh:
        clear_desk(desk_id)
        memory.forget_desk()
    memory.open_memory()
    reset_claims()
    return persona.configure_persona()


def keep_trace(run: dict, right: bool | None) -> dict:
    """Retain, the part that happens during the day: the trace, and which memories were in the window."""
    record_run(run, right)
    memory.log_recalls(run)
    return run


def run_session(
    number: int,
    today: str,
    script: list,
    checklist: bool = False,
    use_memory: bool = True,
    show: bool = True,
) -> dict:
    """One working day. Every request is a run and leaves a trace. A wrong answer draws the handler's
    correction, which is a second run in the same conversation."""
    DESK.update(session=number, today=today)
    reset_claims()
    for handler, ask, check, correction in script:
        run = run_agent(handler, ask, use_memory, checklist)
        right = None if check is None else check(run)
        keep_trace(run, right)
        if show:
            mark = {None: " ", True: "✓", False: "✗"}[right]
            print(f"{mark} {handler:<13}{ask[:58]:<59} {run['path'] or '(no tool)'}")
        if right is False and correction:
            second = run_agent(handler, correction, use_memory, checklist, earlier=run)
            keep_trace(second, check(second))  # a fix that worked is evidence too
            if show:
                print(f"    ↳ corrected: {correction[:84]}")
    return session_summary(number)


def session_summary(number: int) -> dict:
    """The day in numbers, read back from the trace."""
    return rows(
        """SELECT COUNT(*) AS runs,
                          SUM(CASE WHEN outcome IS NOT NULL AND follows IS NULL THEN 1 ELSE 0 END) AS checked,
                          SUM(CASE WHEN outcome = 'right' AND follows IS NULL THEN 1 ELSE 0 END) AS right,
                          SUM(CASE WHEN follows IS NOT NULL THEN 1 ELSE 0 END) AS corrections,
                          SUM(tool_calls) AS tool_calls, SUM(refused) AS refused,
                          ROUND(AVG(prompt_tokens)) AS prompt_tokens_per_run
                     FROM cl_runs WHERE desk = :d AND session_no = :s AND arm = 'ada'""",
        {"d": DESK["id"], "s": number},
    )[0]
