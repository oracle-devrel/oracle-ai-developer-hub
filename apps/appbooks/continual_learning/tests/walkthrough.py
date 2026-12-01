"""The walkthrough of the three-agent page, driven through its API against the real database and model.

    ./apps/appbooks/continual_learning/run.sh                          # in one terminal
    python apps/appbooks/continual_learning/tests/walkthrough.py       # in another

It RESETS the appbook's desk, then: asks before anything is known, works session 1, asks again, runs the Refine
Cycle, shows that a house rule is refused to anyone but a Desk Lead, approves the queue, asks again (with the
two questions a tool refuses when the toolbox has learned nothing), moves to
January, works the day, runs the cycle and asks once more. It prints every answer with its verdict, time,
tokens and cost, and the total time at the end (the target is under ten minutes).
"""
import json
import sys
import time
import urllib.parse
import urllib.request

B = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8745"


def call(path, body=None):
    req = urllib.request.Request(
        B + path,
        data=None if body is None else json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    try:
        return json.load(urllib.request.urlopen(req, timeout=120))
    except urllib.error.HTTPError as e:
        return {"error": e.code, "detail": e.read().decode()[:300]}


def wait_job(label):
    t = time.time()
    while True:
        job = call("/api/arena/state")["job"]
        if job and job["state"] != "running":
            break
        time.sleep(2)
    print(f"  [{time.time()-t:5.1f}s] {label}: {job['state']} · {job['result']}", flush=True)


def ask(handler, q, **more):
    t = time.time()
    before = len(call("/api/arena/numbers")["runs"])
    r = call("/api/arena/ask", {"handler": handler, "ask": q, **more})
    if "error" in r:
        print("  ask refused", r)
        return
    while len(call("/api/arena/numbers")["runs"]) < before + 3 and time.time() - t < 150:
        time.sleep(1.5)
    rec = call("/api/arena/recorded?ask=" + urllib.parse.quote(q))["runs"]
    by = {r["arm"]: r for r in rec}
    print(f"  [{time.time()-t:5.1f}s] {q[:60]}", flush=True)
    for arm in ("none", "memory", "learned"):
        r = by.get(arm)
        if r:
            print(
                f"        {arm:<8}{str(r['outcome']):<6}{r['seconds']:>5}s {r['tool_calls']} calls {r['prompt_tokens']:>6} in  ${r['cost']:.4f}  | new: {[i['kind'] for i in r['items'] if i.get('new')]} | {(r['reply'] or '')[:90]!r}",
                flush=True,
            )


T = time.time()
FRAUD = ("Hannah Doyle", "Who leads the Counter Fraud Unit, and which office are they in?")
RULE = (
    "Marcus Webb",
    "Write the customer update for CW-431733. Status is Q9, so tell them which team has it now.",
)
LLU = ("Priya Shah", "CW-613044 is one for the LLU.")
PAY = ("Tom Okafor", "Please pay claim CW-431905.")
BARE = ("Marcus Webb", "Pull up 431940 for me.")  # the two toolbox questions: a tool refuses
BIG = (
    "Ellie Burns",
    "Attach the customer's 40MB video to CW-431958.",
)  # agent 1 here, and a toolbox note prevents it
call("/api/arena/reset", {})
wait_job("reset")
print("session 1, morning")
ask(*RULE)
ask(*LLU)
call("/api/arena/day", {})
wait_job("day 1")
print("session 1, retained")
ask(*RULE)
ask(*LLU)
call("/api/arena/refine", {})
wait_job("refine 1")
for item in call("/api/arena/state")["queue"]:
    who = "Dev" if item["op"].startswith("persona") else "Gwen"
    if item["op"] == "persona rule":
        print(
            "   Gwen tries the rule:",
            call(f"/api/queue/{item['change_id']}/approve", {"by": "Gwen"}).get("detail", "")[:90],
        )
    print(
        "   ", call(f"/api/queue/{item['change_id']}/approve", {"by": who}).get("done", "?")[:110]
    )
print("session 1, refined")
ask(*RULE)
ask(*LLU)
ask(*PAY)
ask(*BARE)
ask(*BIG)
print(f"--- to here: {time.time()-T:.0f}s")
call("/api/arena/session", {"session": 3})
wait_job("january")
print("january, morning")
ask(*FRAUD)
call("/api/arena/day", {})
wait_job("day 3")
call("/api/arena/refine", {})
wait_job("refine 3")
for item in call("/api/arena/state")["queue"]:
    print(
        "   ",
        call(
            f"/api/queue/{item['change_id']}/approve",
            {"by": "Dev" if item["op"].startswith("persona") else "Gwen"},
        ).get("done", "?")[:110],
    )
print("january, refined")
ask(*FRAUD)
ask(*PAY, same_budget=True)
print(f"=== walkthrough: {time.time()-T:.0f}s")
n = call("/api/arena/numbers")
print(json.dumps(n["totals"], default=str)[:900])
print(n["learning"])
cards = call("/api/arena/entities")
print(
    [
        (
            c["entity"],
            [(r["attribute"], r["value"]) for r in c["attributes"]],
            [(r["attribute"], r["value"], r["status"]) for r in c["history"]],
        )
        for c in cards["cards"]
        if c["entity"] == "Counter Fraud Unit"
    ]
)
print(cards["skills"])
