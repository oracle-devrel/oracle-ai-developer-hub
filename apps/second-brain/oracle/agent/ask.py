"""Chat with your research agent — ask anything about your content; it searches your
brain + the web, answers grounded with citations, and remembers each exchange.

  cd oracle/agent
  ../../.venv/bin/python ask.py

Type a question and press enter. Type 'exit' (or Ctrl-D) to quit.
"""
import argparse

import anthropic
import oracledb
from conversation import new_session, recent_turns, record_turn
from db import connect
from research_agent import run_research


def main(argv=None):
    parser = argparse.ArgumentParser(description="Chat with your Second Brain.")
    parser.add_argument("--engine", choices=("classic", "langgraph"), default="langgraph",
                        help="Research engine (default: langgraph).")
    parser.add_argument("--thread-id", help="Resume a saved LangGraph conversation.")
    args = parser.parse_args(argv)
    if args.thread_id and args.engine != "langgraph":
        parser.error("--thread-id cannot be used with --engine classic.")
    if args.engine == "classic":
        _chat(new_session())
        return 0

    try:
        from langgraph_research import LangGraphResearch, thread_lock
    except ImportError:
        parser.exit(2, "Install the research dependencies from oracle/agent/requirements.txt.\n")
    sid = args.thread_id or new_session()
    try:
        with thread_lock(sid):
            _chat(sid, graph_engine=LangGraphResearch, resume=bool(args.thread_id))
    except ValueError as exc:
        parser.exit(2, f"{exc}\n")
    except anthropic.AnthropicError:
        parser.exit(1, "Could not start the research model. Check the Anthropic configuration.\n")
    except oracledb.Error:
        parser.exit(1, "Could not start or resume research. Check the Second Brain database connection.\n")
    return 0


def _chat(sid, *, graph_engine=None, resume=False):
    client = anthropic.Anthropic()
    conn = connect()
    try:
        if graph_engine is not None:
            from langgraph_research import ResearchIncomplete

            engine = graph_engine(client, conn, sid, resume=resume)
            print(f"🧠  Ask your brain. (type 'exit' to quit)  [LangGraph session {sid}]\n")
        else:
            print(f"🧠  Ask your brain. (type 'exit' to quit)  [session {sid}]\n")
        while True:
            try:
                q = input("you> ").strip()
            except EOFError:
                break
            if not q:
                continue
            if q.lower() in ("exit", "quit"):
                break
            if graph_engine is None:
                history = recent_turns(conn, sid, 12)
                answer, sources = run_research(client, conn, q, history=history)
                record_turn(conn, sid, "user", q)
                record_turn(conn, sid, "assistant", answer)
            else:
                try:
                    answer, sources = engine.ask(q)
                except ResearchIncomplete as exc:
                    conn.rollback()
                    print(f"\n{exc}\n")
                    continue
                except (anthropic.APIError, oracledb.Error):
                    conn.rollback()
                    print("\nResearch was interrupted. Check the model and database connections, then resubmit.\n")
                    continue
            print("\n" + answer + "\n")
            if sources:
                print("grounded in: " + ", ".join(sources[:6]) + "\n")
    finally:
        conn.close()
        print("\nbye 👋")


if __name__ == "__main__":
    raise SystemExit(main())
