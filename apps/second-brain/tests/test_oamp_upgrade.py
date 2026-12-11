"""Regression cases for the Oracle AI Agent Memory 26.6 hybrid-store migration."""

import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from upgrade_oamp_store import SearchIndexSyncMode, restore_legacy_sync_mode  # noqa: E402


def _connection(metadata, index=("ON COMMIT", "MANUAL")):
    conn = MagicMock()
    cursor = conn.cursor.return_value.__enter__.return_value
    cursor.fetchone.side_effect = [None if metadata is None else (1,), index]
    cursor.execute.return_value = [] if metadata is None else list(metadata.items())
    return conn, cursor


def test_restores_missing_sync_from_index():
    legacy = {"schema_version": "12", "record_chunks_indexing_mode": "hybrid"}
    for index, expected in (
        (("ON COMMIT", "MANUAL"), SearchIndexSyncMode.ON_COMMIT),
        (("MANUAL", "MANUAL"), SearchIndexSyncMode.MANUAL),
        (("MANUAL", "AUTO"), SearchIndexSyncMode.AUTO),
    ):
        conn, cursor = _connection(legacy, index=index)
        assert restore_legacy_sync_mode(conn, "brain") is expected
        assert cursor.execute.call_args.kwargs == {"sync_mode": expected.value}
        assert "INSERT INTO BRAIN_ORACLEAGENTMEMORY_SCHEMA_META" in cursor.execute.call_args.args[0]
        conn.commit.assert_called_once()


def test_no_metadata_write_for_existing_sync_or_other_store_shapes():
    for metadata in (
        None,
        {"schema_version": "13", "record_chunks_indexing_mode": "hybrid"},
        {"schema_version": "12", "record_chunks_indexing_mode": "vector"},
    ):
        conn, cursor = _connection(metadata)
        assert restore_legacy_sync_mode(conn, "brain") is None
        conn.commit.assert_not_called()
        assert all("INSERT" not in call.args[0] for call in cursor.execute.call_args_list)
    conn, cursor = _connection(
        {
            "schema_version": "12",
            "record_chunks_indexing_mode": "hybrid",
            "search_index_sync": "on_commit",
        }
    )
    assert restore_legacy_sync_mode(conn, "brain") is SearchIndexSyncMode.ON_COMMIT
    conn.commit.assert_not_called()
    assert all("INSERT" not in call.args[0] for call in cursor.execute.call_args_list)


def test_unknown_or_conflicting_index_settings_fail_before_write():
    legacy = {"schema_version": "12", "record_chunks_indexing_mode": "hybrid"}
    for metadata, index in (
        (legacy, None),
        (legacy, ("AUTOMATIC", "MANUAL")),
        ({**legacy, "search_index_sync": "manual"}, ("ON COMMIT", "MANUAL")),
    ):
        conn, cursor = _connection(metadata, index=index)
        with unittest.TestCase().assertRaises(ValueError):
            restore_legacy_sync_mode(conn, "brain")
        assert all("INSERT" not in call.args[0] for call in cursor.execute.call_args_list)
        conn.commit.assert_not_called()

    conn = MagicMock()
    with unittest.TestCase().assertRaises(ValueError):
        restore_legacy_sync_mode(conn, "invalid;identifier")
    conn.cursor.assert_not_called()


def test_wrong_sdk_exits_before_opening_the_database():
    import upgrade_oamp_store

    with (
        patch.object(upgrade_oamp_store, "version", return_value="26.6.1"),
        patch.object(upgrade_oamp_store.db, "connect") as connect,
        unittest.TestCase().assertRaises(SystemExit),
    ):
        upgrade_oamp_store.main()
    connect.assert_not_called()
