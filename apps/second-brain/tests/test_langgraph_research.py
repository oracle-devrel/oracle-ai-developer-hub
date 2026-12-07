"""Focused test cases for the default Second Brain research engine."""

import pathlib
import sys
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import MagicMock, Mock, patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "oracle" / "agent"))

import content  # noqa: E402
import conversation  # noqa: E402


class RetrievalAndConversationTests(TestCase):
    def test_scoped_embedding_is_bound_and_wiki_sources_are_checked(self):
        conn = MagicMock()
        cursor = conn.cursor.return_value.__enter__.return_value
        cursor.description = []
        cursor.fetchall.return_value = []
        cursor.fetchone.return_value = None
        content.search_content(conn, "question", query_vector=[0.1] * 384)
        sql, = cursor.execute.call_args.args
        assert "VECTOR_DISTANCE(content_embedding, :qvec" in sql
        assert "NVL(p.visibility, 'content') <> 'content'" in sql
        assert len(cursor.execute.call_args.kwargs["qvec"]) == 384
        content.get_wiki_page(conn, "stale wiki", content_only_sources=True)
        assert "NOT EXISTS" in cursor.execute.call_args.args[0]
        with self.assertRaises(ValueError):
            content.search_content(conn, "question", query_vector=[0.1])

    def test_exchange_rolls_back_if_writing_either_role_fails(self):
        conn = MagicMock()
        cursor = conn.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = (1,)
        cursor.executemany.side_effect = RuntimeError("insert failed")
        with patch("oamp_memory.violates_privacy", return_value=False):
            with self.assertRaises(RuntimeError):
                conversation.record_exchange(conn, "sess-0123456789", "question", "answer")
        conn.rollback.assert_called_once()
        conn.commit.assert_not_called()

    def test_private_question_keeps_both_roles_out_of_recall(self):
        conn = MagicMock()
        cursor = conn.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = (3,)
        with patch("oamp_memory.violates_privacy", side_effect=[True, False]):
            assert conversation.record_exchange(conn, "sess-0123456789", "private", "answer") == (4, "business")
        rows = cursor.executemany.call_args.args[1]
        assert [row[-1] for row in rows] == ["business", "business"]
        conn.commit.assert_called_once()


class LangGraphResearchTests(TestCase):
    def setUp(self):
        try:
            import langgraph_research as engine
        except ModuleNotFoundError as exc:
            if exc.name in {"langchain_oracledb", "langgraph", "langgraph_oracledb"}:
                self.skipTest("Install oracle/agent/requirements.txt to run the graph tests.")
            raise
        self.engine = engine

    def test_cli_defaults_to_langgraph_for_new_and_saved_threads(self):
        from contextlib import nullcontext

        import ask

        sid = "sess-0123456789"
        with (
            patch.object(ask, "new_session", return_value=sid),
            patch.object(ask, "_chat") as chat,
            patch.object(self.engine, "thread_lock", return_value=nullcontext()),
        ):
            assert ask.main([]) == 0
            chat.assert_called_once_with(sid, graph_engine=self.engine.LangGraphResearch, resume=False)
            chat.reset_mock()
            assert ask.main(["--thread-id", sid]) == 0
            chat.assert_called_once_with(sid, graph_engine=self.engine.LangGraphResearch, resume=True)

    def test_model_tools_and_verification_follow_graph_edges(self):
        engine = self.engine
        client = Mock()
        client.with_options.return_value = client
        usage = SimpleNamespace(input_tokens=1, output_tokens=1)
        tool = SimpleNamespace(type="tool_use", name="search_content", id="tool1", input={"query": "MINILM"})
        final = SimpleNamespace(type="text", text="The Search Guide covers MINILM.")
        client.messages.create.side_effect = [
            SimpleNamespace(stop_reason="tool_use", content=[tool], usage=usage),
            SimpleNamespace(stop_reason="end_turn", content=[final], usage=usage),
        ]
        embedder = Mock()
        embedder.embed_query.return_value = [0.1] * 384
        build = engine._turn_graph(client, Mock(), embedder, lambda: 60)
        with (
            patch.object(engine.research.llm, "record_usage"),
            patch.object(engine.research, "search_hybrid", return_value=[{"title": "Search Guide", "url": ""}]),
            patch.object(engine.research, "verify_answer", return_value=(final.text, [])) as verify,
        ):
            result = build.invoke({"turn": engine.research.ResearchTurn([{"role": "user", "content": "question"}])})
        embedder.embed_query.assert_called_once_with("MINILM")
        verify.assert_called_once()
        assert result["result"] == (final.text, ["Search Guide"], 0)

    def test_turn_cap_never_returns_a_completed_answer(self):
        engine = self.engine
        client = Mock()
        graph = engine._turn_graph(client, Mock(), Mock(), lambda: 60)
        turn = engine.research.ResearchTurn([], turns=1)
        with patch.dict("os.environ", {"RESEARCH_MAX_TURNS": "1"}):
            with self.assertRaises(engine.ResearchIncomplete):
                graph.invoke({"turn": turn})
        client.messages.create.assert_not_called()

    def test_checkpoint_can_rebuild_from_an_already_committed_turn(self):
        from langgraph.checkpoint.memory import InMemorySaver

        engine = self.engine
        saver = InMemorySaver()
        saver.setup = Mock()
        sid = "sess-0123456789"
        conn, client = Mock(), Mock()
        turn = engine.research.ResearchTurn([])
        graph = Mock()
        graph.invoke.return_value = {"turn": turn, "result": ("answer", ["source"], 0)}
        with (
            patch.object(engine, "_require_memory_backend"),
            patch.object(engine, "_oracle_saver", return_value=saver),
            patch.object(engine, "OracleEmbeddings") as embeddings,
            patch.object(engine, "last_completed_sequence", return_value=2),
            patch.object(engine, "recent_turns", return_value=[{"role": "assistant", "content": "prior"}]),
            patch.object(engine.research, "prepare_research", return_value=turn) as prepare,
            patch.object(engine, "_turn_graph", return_value=graph),
            patch.object(engine, "record_exchange", return_value=(2, "content")) as record,
            patch.object(engine.research, "remember_research"),
        ):
            embeddings.return_value.embed_query.return_value = [0.1] * 384
            first = engine.LangGraphResearch(client, conn, sid)
            with patch.object(first, "_save_checkpoint", side_effect=RuntimeError("failed")):
                assert first.ask("question") == ("answer", ["source"])
            resumed = engine.LangGraphResearch(client, conn, sid, resume=True)
            state = resumed.checkpoint.get_state(resumed.config).values
        record.assert_called_once()
        assert prepare.call_args.args[2] == [{"role": "assistant", "content": "prior"}]
        assert state == {"committed_sequence": 2, "last_completed_sequence": 2}
