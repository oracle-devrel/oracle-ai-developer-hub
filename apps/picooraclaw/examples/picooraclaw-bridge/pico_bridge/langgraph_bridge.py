"""langgraph-oracledb leg: a recall loop checkpointed in Oracle AI Database.

Graph: ``recall -> answer`` where

* ``recall`` searches the mirrored Pico memories through Oracle AI Agent
  Memory (scoped to the bridge user/agent) — long-term memory;
* ``answer`` quotes the matching rows so readers can compare each result
  directly with the stored text without a model call.

The graph is compiled with ``OracleSaver`` (langgraph-oracledb) so
conversation state (turn count, history, last recall) persists in Oracle
and resumes across invocations/processes under the same ``thread_id`` —
short-term memory next to OAMP's long-term memory, both in the same
database PicoOraClaw already uses.
"""

from __future__ import annotations

import operator
from typing import Annotated, TypedDict

from .config import BridgeConfig
from .oamp_bridge import search_memories


class RecallState(TypedDict):
    question: str
    recalled: list[str]
    answer: str
    history: Annotated[list[str], operator.add]  # accumulates across checkpoints


def build_graph(cfg: BridgeConfig, oamp_client, checkpointer):
    from langgraph.graph import END, START, StateGraph

    def recall(state: RecallState) -> dict:
        hits = search_memories(oamp_client, cfg, state["question"], max_results=4)
        return {"recalled": [h["content"] for h in hits]}

    def answer(state: RecallState) -> dict:
        if state["recalled"]:
            bullets = "\n".join(f"- {r}" for r in state["recalled"])
            text = f"Matching PicoOraClaw memories ({len(state['recalled'])}):\n{bullets}"
        else:
            text = "No matching PicoOraClaw memories."
        return {"answer": text,
                "history": [f"Q: {state['question']}", f"A: {text.splitlines()[0]}"]}

    graph = StateGraph(RecallState)
    graph.add_node("recall", recall)
    graph.add_node("answer", answer)
    graph.add_edge(START, "recall")
    graph.add_edge("recall", "answer")
    graph.add_edge("answer", END)
    return graph.compile(checkpointer=checkpointer)


def run_recall_loop(cfg: BridgeConfig, oamp_client, questions: list[str],
                    thread_id: str = "pico-bridge-demo") -> list[dict]:
    """Invoke the graph once per question under one checkpointed thread."""
    from langgraph_oracledb.checkpoint.oracle import OracleSaver

    results = []
    with OracleSaver.from_conn_string(cfg.conn_string()) as checkpointer:
        checkpointer.setup()
        app = build_graph(cfg, oamp_client, checkpointer)
        config = {"configurable": {"thread_id": thread_id}}
        for q in questions:
            state = app.invoke(
                {"question": q, "recalled": [], "answer": "", "history": []},
                config=config,
            )
            results.append({
                "question": q,
                "recalled": state["recalled"],
                "answer": state["answer"],
                "history_len": len(state["history"]),
            })
    return results
