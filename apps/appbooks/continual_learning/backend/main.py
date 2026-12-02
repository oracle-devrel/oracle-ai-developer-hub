"""The appbook's server: FastAPI in front of the same harness the notebook builds, cell by cell.

The page is three agents at one desk (arena.py). This module starts the database and the model, keeps the
desk's place in its calendar, runs one job at a time, and streams what happens to the page.
"""
from __future__ import annotations

import asyncio
import contextlib
import io
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any

BACKEND = Path(__file__).resolve().parent
APPBOOK = BACKEND.parent
NOTEBOOK_DIR = (
    APPBOOK.parents[2] / "notebooks" / "continual_learning"
)  # oracle_setup.py and .env live there
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(NOTEBOOK_DIR))


def load_env() -> None:
    """Settings from .env: the appbook's own first, then the notebook's. The shell wins over both, and keys
    never leave this process."""
    for folder in (APPBOOK, NOTEBOOK_DIR):
        if (folder / ".env").exists():
            for line in (folder / ".env").read_text().splitlines():
                if "=" in line and not line.lstrip().startswith("#"):
                    key, value = line.split("=", 1)
                    os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


load_env()

import arena  # noqa: E402
from core import db, llm, memory, persona, refine, world  # noqa: E402
from core.world import DESK  # noqa: E402
from fastapi import FastAPI, HTTPException  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402
from pydantic import BaseModel, Field  # noqa: E402
from sse_starlette.sse import EventSourceResponse  # noqa: E402

app = FastAPI(title="Continual learning in token space: appbook")
# The appbook works at its own desk. The notebook's desk is only read, for the exam scores its run saved.
NOTEBOOK_DESK, LAB_DESK = "home-claims-desk", "appbook-lab-desk"
STATE: dict[str, Any] = {"ready": False, "error": None, "job": None, "console": []}
JOB = threading.Lock()


class Bus:
    """Events from worker threads to open pages, as server-sent events."""

    def __init__(self) -> None:
        self.loop: asyncio.AbstractEventLoop | None = None
        self.queues: set[asyncio.Queue] = set()

    def publish(self, topic: str, **data: Any) -> None:
        if self.loop is not None:
            for queue in list(self.queues):
                self.loop.call_soon_threadsafe(queue.put_nowait, {"topic": topic, **data})

    async def stream(self):
        import json

        queue: asyncio.Queue = asyncio.Queue()
        self.queues.add(queue)
        try:
            while True:
                event = await queue.get()
                yield {"event": event["topic"], "data": json.dumps(event, default=str)}
        finally:
            self.queues.discard(queue)


bus = Bus()


class Console(io.TextIOBase):
    """What a job prints, sent to the page a line at a time."""

    def __init__(self) -> None:
        self.partial = ""

    def write(self, text: str) -> int:
        self.partial += text
        *lines, self.partial = self.partial.split("\n")
        for line in lines:
            STATE["console"] = [*STATE["console"][-400:], line]
            bus.publish("console", line=line)
        return len(text)


# ----------------------------------------------------------------------------- the desk
def sit_at_lab() -> None:
    """Sit down at the appbook's desk, where it was left. A desk nobody has sat at starts on the morning of session 1."""
    saved = db.rows(
        "SELECT session_no, today, round_no FROM cl_desks WHERE desk = :d", {"d": LAB_DESK}
    )
    place = saved[0] if saved else {"session_no": 1, "today": "2026-09-08", "round_no": 1}
    DESK.update(
        id=LAB_DESK, session=place["session_no"] or 1, today=place["today"], round=place["round_no"]
    )
    if not db.rows("SELECT 1 FROM cl_persona WHERE desk = :d", {"d": LAB_DESK}):
        memory.open_memory()
        persona.configure_persona()
    world.reset_claims()


def save_desk(step: int | None = None) -> None:
    db.execute(
        """MERGE INTO cl_desks t USING (SELECT :d AS desk FROM dual) s ON (t.desk = s.desk)
                  WHEN MATCHED THEN UPDATE SET session_no = :s, today = :t, round_no = :r
                  WHEN NOT MATCHED THEN INSERT (desk, session_no, today, round_no, step) VALUES (:d, :s, :t, :r, 0)""",
        {"d": DESK["id"], "s": DESK["session"], "t": DESK["today"], "r": DESK["round"]},
    )


def at_lab() -> None:
    """Every request works at the appbook's desk, and only once the database and the model have answered."""
    if not STATE["ready"]:
        raise HTTPException(
            503, STATE["error"] or "Still starting: the database and the model are being checked."
        )


def warm() -> None:
    try:
        db.start_database()
        db.ensure_schema()
        db.ensure_embedding_model()
        db.create_tables()
        db.ddl(
            "CREATE TABLE cl_desks (desk VARCHAR2(60) PRIMARY KEY, session_no NUMBER, today VARCHAR2(10), "
            "round_no NUMBER, step NUMBER)"
        )
        arena.create_tables()
        memory.agent_memory()
        sit_at_lab()
        STATE.update(
            ready=True,
            error=None,
            version=db.rows(
                "SELECT version_full AS v FROM product_component_version FETCH FIRST 1 ROW ONLY"
            )[0]["v"],
        )
    except Exception as error:  # noqa: BLE001 - whatever went wrong is shown on the status chip
        STATE.update(ready=False, error=str(error).splitlines()[0][:300])


@app.on_event("startup")
async def startup() -> None:
    bus.loop = asyncio.get_running_loop()
    threading.Thread(target=warm, daemon=True).start()


# ----------------------------------------------------------------------------- jobs
def start_job(title: str, work, step: int | None = None) -> dict:
    """Run one piece of work in the background. One job at a time: they share a desk and a model budget."""
    if not JOB.acquire(blocking=False):
        raise HTTPException(409, f"“{STATE['job']['title']}” is still running.")
    STATE["job"] = {"title": title, "state": "running", "started": time.time(), "result": None}
    STATE["console"] = []
    bus.publish("job", **STATE["job"])

    def run() -> None:
        calls = len(llm.MODEL_CALLS)
        try:
            with contextlib.redirect_stdout(Console()):
                result = work()
            STATE["job"].update(state="done", result=str(result)[:600])
            save_desk(step)
        except Exception as error:  # noqa: BLE001 - shown on the page
            STATE["job"].update(state="failed", result=str(error).splitlines()[0][:400])
        finally:
            JOB.release()
            STATE["job"].update(
                {**llm.spent(calls), "seconds": round(time.time() - STATE["job"]["started"], 1)}
            )
            bus.publish("job", **STATE["job"])

    threading.Thread(target=run, daemon=True).start()
    return STATE["job"]


# ----------------------------------------------------------------------------- routes
class Decision(BaseModel):
    by: str = Field(..., min_length=2, max_length=40)


@app.get("/api/status")
def status() -> dict:
    return {
        "ready": STATE["ready"],
        "error": STATE["error"],
        "model": llm.MODEL,
        "keys": len(llm.CLIENTS) or None,
        "database": {
            "version": STATE.get("version"),
            "dsn": db.ORA.dsn,
            "user": db.ORA.user,
            "embed_model": db.ORA.embed_model,
        },
        "job": STATE["job"],
        "usage": llm.spent(),
    }


@app.get("/api/events")
async def events():
    return EventSourceResponse(bus.stream())


@app.post("/api/queue/{change_id}/approve")
def approve(change_id: str, decision: Decision) -> dict:
    at_lab()
    try:
        return {"done": refine.approve(change_id, decision.by)}
    except PermissionError as refusal:
        raise HTTPException(403, str(refusal)) from refusal
    except IndexError as missing:
        raise HTTPException(404, "That proposal is no longer waiting.") from missing


@app.post("/api/changes/{change_id}/undo")
def undo(change_id: str, decision: Decision) -> dict:
    at_lab()
    try:
        return {"done": refine.undo(change_id, decision.by)}
    except (IndexError, StopIteration) as missing:
        raise HTTPException(
            404, "That change cannot be undone (it is not applied, or its record is gone)."
        ) from missing


@app.get("/api/changelog")
def changelog() -> dict:
    at_lab()
    return {
        "changes": db.rows(
            """SELECT change_id, session_no, desk_date, job, op, record, why, evidence, status,
                                         approved_by FROM cl_changelog WHERE desk = :d ORDER BY created_at""",
            {"d": DESK["id"]},
        )
    }


arena.mount(app, sys.modules[__name__])


class Fresh(StaticFiles):
    """The page's own files are checked with the server on every load, so an edit is never hidden by a cache."""

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-cache"
        return response


app.mount("/", Fresh(directory=APPBOOK / "frontend", html=True), name="frontend")
