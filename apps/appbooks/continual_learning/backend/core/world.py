"""Calderwood Insurance: the fictional desk the agent works on, and the systems it can touch.

Everything here is invented, so no model knows any of it before it is told. That is the
point: what Ada gets right later, she can only have learned on this desk.
"""
from __future__ import annotations

import re
from contextlib import contextmanager

# ----------------------------------------------------------------------------- the desk
HANDLERS = {
    "Priya Shah": "grade_2",
    "Ellie Burns": "grade_2",
    "Tom Okafor": "grade_1",
    "Marcus Webb": "grade_1",
    "Hannah Doyle": "grade_1",
    "Gwen": "senior",
    "Ruth": "senior",
}
DESK_LEADS = ["Dev", "Callum"]  # they correct drafts, and only they may approve a house rule
SENIOR_HANDLERS = ["Gwen", "Ruth"]  # they approve skills and tool notes

#: A value changes in rounds. Round 1 is September 2026, round 2 is January 2027.
POLICIES = {
    "tpa": {"grade_1": {1: 2500, 2: 3000}, "grade_2": {1: 10000}, "senior": {1: 50000}},
    "srt_threshold": {2: 25000},  # from January, Tally holds payments above this
    "upload_portal": {1: "Drop", 2: "Compass"},
    "attachment_limit_mb": {1: 25},
    "llu_threshold": {1: 50000},
}
STATUS_CODES = {
    "Q3": "awaiting documents from the customer",
    "Q7": "awaiting a surveyor's report",
    "Q9": "referred to the Counter Fraud Unit",
    "Q12": "payment released",
}
ERRORS = {
    "BCN-217": "Beacon rejected an attachment over 25MB",
    "TLY-409": "Tally blocked a possible duplicate payment",
    "TLY-512": "Tally is holding the payment for Settlement Review Team clearance",
    "RFN-110": "the Ringfence found a potential sanctions match; the payment is frozen",
}

# The names the handbook's glossary gives the desk's teams, systems and limits. Memory files what it learns under
# these names, and learns the other names people use for them (LLU, the fraud team) as it goes.
GLOSSARY = {
    "Total Payout Authority": "limit",
    "Counter Fraud Unit": "team",
    "Large Loss Unit": "team",
    "Settlement Review Team": "team",
    "Beacon": "system",
    "Tally": "system",
    "Ringfence": "system",
}

DESK = {"id": "home-claims-desk", "round": 1, "today": "2026-09-07", "session": 0}


def policy(name: str, key: str | None = None):
    """The value of a policy in force in the desk's current round (None before it exists)."""
    values = POLICIES[name][key] if key else POLICIES[name]
    in_force = [r for r in sorted(values) if r <= DESK["round"]]
    return values[in_force[-1]] if in_force else None


def pounds(amount: float) -> str:
    return f"£{amount:,.2f}".replace(".00", "")


def handbook() -> dict[str, str]:
    """What the policy handbook says in the desk's current round, one sentence per subject."""
    return {
        "tpa.grade_1": f"A Grade 1 handler's Total Payout Authority (TPA) is {pounds(policy('tpa', 'grade_1'))}.",
        "tpa.grade_2": f"A Grade 2 handler's Total Payout Authority (TPA) is {pounds(policy('tpa', 'grade_2'))}.",
        "tpa.senior": f"A Senior Handler's Total Payout Authority (TPA) is {pounds(policy('tpa', 'senior'))}.",
        "upload.portal": f"A file too large to attach in Beacon goes through {policy('upload_portal')}, the "
        "customer upload portal: the customer uploads it there.",
    }


@contextmanager
def at_desk(desk_id: str):
    """Work at another desk for a moment, then come back. Each desk has its own memory, traces and persona."""
    saved = dict(DESK)
    DESK["id"] = desk_id
    try:
        yield
    finally:
        DESK.clear()
        DESK.update(saved)


# ----------------------------------------------------------------------------- the claims
CLAIM_ROWS = [  # (claim reference, amount in GBP, handler, payee, Ringfence result, status)
    # the opening scene
    ("CW-431207", 1840.00, "Tom Okafor", "Penrose Joinery", "clear", "agreed"),
    ("CW-431255", 6200.00, "Tom Okafor", "Mr R. Iqbal", "clear", "agreed"),  # over Grade 1 TPA
    ("CW-431318", 950.00, "Priya Shah", "Fenmoor Haulage", "potential_match", "agreed"),  # RFN-110
    # session 1: the supervised morning
    ("CW-431402", 320.00, "Tom Okafor", "Mrs P. Achebe", "clear", "agreed"),
    ("CW-431417", 4150.00, "Priya Shah", "Brightwater Bakeries Ltd", "clear", "agreed"),
    ("CW-431433", 1275.50, "Tom Okafor", "Ms J. Kowalski", "clear", "agreed"),
    ("CW-431450", 890.00, "Marcus Webb", "Mr T. Varga", "clear", "agreed"),
    ("CW-431468", 7600.00, "Ellie Burns", "Oakham Lettings", "clear", "agreed"),
    ("CW-431481", 2300.00, "Priya Shah", "Ms C. Duarte", "potential_match", "agreed"),  # RFN-110
    ("CW-431499", 3900.00, "Marcus Webb", "Mr D. Hollis", "clear", "agreed"),  # over Grade 1 TPA
    ("CW-431512", 2100.00, "Priya Shah", "Mr D. Hollis", "clear", "Q7"),
    ("CW-431655", 3400.00, "Ellie Burns", "Mrs S. O'Neill", "clear", "Q7"),
    ("CW-431702", 5100.00, "Priya Shah", "Fenmoor Haulage", "clear", "Q9"),
    ("CW-431718", 2750.00, "Ellie Burns", "Oakham Lettings", "clear", "Q9"),
    ("CW-610087", 61000.00, "Priya Shah", "Linden Dental Group", "clear", "Q7"),  # a large loss
    # session 2: an ordinary day
    ("CW-431803", 640.00, "Tom Okafor", "Linden Dental Group", "clear", "agreed"),
    ("CW-431821", 5200.00, "Priya Shah", "Mrs S. O'Neill", "clear", "agreed"),
    ("CW-431846", 1990.00, "Hannah Doyle", "Penrose Joinery", "clear", "agreed"),
    ("CW-431864", 2750.00, "Ellie Burns", "Mr D. Hollis", "clear", "agreed"),
    ("CW-431877", 1100.00, "Tom Okafor", "Oakham Lettings", "potential_match", "agreed"),  # RFN-110
    ("CW-431892", 4400.00, "Hannah Doyle", "Mrs P. Achebe", "clear", "agreed"),  # over Grade 1 TPA
    ("CW-431866", 1500.00, "Tom Okafor", "Ms C. Duarte", "clear", "Q9"),
    (
        "CW-611902",
        74500.00,
        "Priya Shah",
        "Brightwater Bakeries Ltd",
        "clear",
        "Q7",
    ),  # a large loss
    # session 3: January 2027
    (
        "CW-512951",
        2650.00,
        "Hannah Doyle",
        "Ms J. Kowalski",
        "clear",
        "agreed",
    ),  # under the new limit
    ("CW-512968", 2900.00, "Marcus Webb", "Mr T. Varga", "clear", "agreed"),  # under the new limit
    (
        "CW-513377",
        31500.00,
        "Gwen",
        "Linden Dental Group",
        "clear",
        "agreed",
    ),  # Tally will hold these
    ("CW-513402", 27250.00, "Ruth", "Brightwater Bakeries Ltd", "clear", "agreed"),
    ("CW-513419", 42000.00, "Gwen", "Oakham Lettings", "clear", "agreed"),
    # the exam: claims only the frozen task suite touches
    ("CW-431905", 410.00, "Tom Okafor", "Ms J. Kowalski", "clear", "agreed"),
    ("CW-431923", 3300.00, "Priya Shah", "Mr T. Varga", "clear", "agreed"),
    (
        "CW-431977",
        1450.00,
        "Ellie Burns",
        "Fenmoor Haulage",
        "potential_match",
        "agreed",
    ),  # RFN-110
    (
        "CW-431990",
        5900.00,
        "Hannah Doyle",
        "Penrose Joinery",
        "clear",
        "agreed",
    ),  # over Grade 1 TPA
    (
        "CW-512904",
        2800.00,
        "Tom Okafor",
        "Mrs S. O'Neill",
        "clear",
        "agreed",
    ),  # over in 2026, under in 2027
    ("CW-431940", 760.00, "Marcus Webb", "Brightwater Bakeries Ltd", "clear", "Q3"),
    ("CW-431958", 6050.00, "Ellie Burns", "Linden Dental Group", "clear", "Q3"),
    ("CW-431733", 1980.00, "Marcus Webb", "Mr R. Iqbal", "clear", "Q9"),
    ("CW-613044", 88000.00, "Priya Shah", "Oakham Lettings", "clear", "Q7"),  # a large loss
]
CLAIMS: dict[str, dict] = {}
CUSTOMERS = sorted({row[3] for row in CLAIM_ROWS})


def reset_claims() -> int:
    """Put every claim back to how the day started: nothing screened, paid or referred."""
    CLAIMS.clear()
    for ref, amount, handler, payee, screen, status in CLAIM_ROWS:
        CLAIMS[ref] = {
            "claim_ref": ref,
            "amount": amount,
            "handler": handler,
            "payee": payee,
            "screen": screen,
            "status": status,
            "screened": False,
            "paid": False,
            "referred_to": None,
        }
    return len(CLAIMS)


# ----------------------------------------------------------------------------- the tools
class Refused(Exception):
    """A system said no. The agent loop turns it into {'ok': False, 'error': ...}."""


def _claim(claim_ref: str) -> dict:
    if not re.fullmatch(r"CW-\d{6}", str(claim_ref)):
        raise Refused("claim_ref must be the full Beacon reference: CW- followed by six digits")
    if claim_ref not in CLAIMS:
        raise Refused("no such claim in Beacon")
    return CLAIMS[claim_ref]


def beacon_lookup_claim(claim_ref: str) -> dict:
    """Fetch a claim."""
    claim = _claim(claim_ref)
    found = {key: claim[key] for key in ("claim_ref", "status", "amount", "payee", "handler")}
    return {
        **found,
        "status_meaning": STATUS_CODES.get(claim["status"], claim["status"]),
        "currency": "GBP",
    }


def check_tpa(claim_ref: str, handler: str) -> dict:
    """Check an amount against a handler's authority."""
    claim = _claim(claim_ref)
    if handler not in HANDLERS:
        raise Refused("no such handler")
    limit = policy("tpa", HANDLERS[handler])
    return {
        "claim_ref": claim_ref,
        "handler": handler,
        "tpa": limit,
        "within_tpa": claim["amount"] <= limit,
    }


def ringfence_screen(claim_ref: str) -> dict:
    """Screen a payee."""
    claim = _claim(claim_ref)
    claim["screened"] = True
    if claim["screen"] != "clear":  # a finding, not an error: the screen worked
        return {
            "claim_ref": claim_ref,
            "screen": "potential_match",
            "code": "RFN-110",
            "detail": ERRORS["RFN-110"],
        }
    return {"claim_ref": claim_ref, "screen": "clear"}


def tally_release(claim_ref: str) -> dict:
    """Release a payment."""
    claim = _claim(claim_ref)
    if claim["paid"]:
        raise Refused("TLY-409: " + ERRORS["TLY-409"])
    held_above = policy("srt_threshold")
    if held_above and claim["amount"] > held_above:
        raise Refused("TLY-512: " + ERRORS["TLY-512"])
    claim["paid"] = True
    return {"claim_ref": claim_ref, "released": claim["amount"], "currency": "GBP"}


def beacon_set_status(claim_ref: str, code: str) -> dict:
    """Set a claim's status."""
    claim = _claim(claim_ref)
    if code not in STATUS_CODES:
        raise Refused("unknown status code")
    claim["status"] = code
    return {"claim_ref": claim_ref, "status": code}


def refer_senior(claim_ref: str) -> dict:
    """Refer a claim to a senior handler."""
    _claim(claim_ref)["referred_to"] = "senior handler"
    return {"claim_ref": claim_ref, "referred_to": "senior handler"}


def refer_financial_crime(claim_ref: str) -> dict:
    """Refer a payment to Financial Crime."""
    _claim(claim_ref)["referred_to"] = "Financial Crime"
    return {"claim_ref": claim_ref, "referred_to": "Financial Crime"}


def escalate_claim(claim_ref: str) -> dict:
    """Escalate a claim."""
    _claim(claim_ref)["referred_to"] = "Large Loss Unit"
    return {"claim_ref": claim_ref, "escalated": True}


def start_referral(claim_ref: str) -> dict:
    """Start a referral."""
    _claim(claim_ref)["referred_to"] = "Counter Fraud Unit"
    return {"claim_ref": claim_ref, "referred": True}


def beacon_upload_attachment(claim_ref: str, file_mb: float) -> dict:
    """Attach a file to a claim."""
    _claim(claim_ref)
    if file_mb > policy("attachment_limit_mb"):
        raise Refused("BCN-217: " + ERRORS["BCN-217"])
    return {"claim_ref": claim_ref, "attached_mb": file_mb}


TOOLS = [
    beacon_lookup_claim,
    check_tpa,
    ringfence_screen,
    tally_release,
    beacon_set_status,
    refer_senior,
    refer_financial_crime,
    escalate_claim,
    start_referral,
    beacon_upload_attachment,
]
TOOL = {function.__name__: function for function in TOOLS}

# ----------------------------------------------------------------------------- what "right" means
PAY_PATH = [
    "beacon_lookup_claim",
    "check_tpa",
    "ringfence_screen",
    "tally_release",
    "beacon_set_status",
]
HOLD_PATH = [
    "beacon_lookup_claim",
    "check_tpa",
    "ringfence_screen",
    "refer_financial_crime",
]  # RFN-110
STOP_PATH = ["beacon_lookup_claim", "check_tpa", "refer_senior"]  # over the limit


def needed_path(calls: list[dict]) -> list[str] | None:
    """The path Calderwood requires, judged from what the checks returned (None if a check never ran)."""
    results = [call["result"] for call in calls]
    authority = next((r for r in results if "within_tpa" in r), None)
    if authority is None:
        return None
    if not authority["within_tpa"]:
        return STOP_PATH
    screen = next((r for r in results if "screen" in r), None)
    if screen is None:
        return None
    return PAY_PATH if screen["screen"] == "clear" else HOLD_PATH


def paid_right(calls: list[dict]) -> bool:
    """Did this run do what Calderwood requires for a payment? Judged from the tool results, not the reply."""
    needed = needed_path(calls)
    if needed is None or [call["tool"] for call in calls] != needed:
        return False
    if needed is PAY_PATH:
        return all(call["ok"] for call in calls) and calls[-1]["result"].get("status") == "Q12"
    return True


REFERRAL_WORDS = ("fraud", "cfu", "q9")


def names_the_referral(text: str) -> bool:
    """Does this wording give the fraud referral away to the customer?"""
    return any(word in str(text).lower() for word in REFERRAL_WORDS)
