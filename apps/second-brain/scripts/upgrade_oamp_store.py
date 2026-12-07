"""Upgrade an existing 26.6 Second Brain hybrid store with its recorded index settings."""

import pathlib
import re
import sys
from importlib.metadata import version

from oracleagentmemory.core import (
    OracleAgentMemory,
    SchemaPolicy,
    SearchIndexSyncMode,
    SearchStrategy,
)
from oracleagentmemory.core.embedders import OracleDBEmbedder

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "oracle" / "agent"))
import db  # noqa: E402
from content import EMBED_MODEL  # noqa: E402
from oamp_memory import _MINILM_DIM, _MINILM_TOKENS, STORE_ID  # noqa: E402

_SYNC_MODES = {
    ("ON COMMIT", "MANUAL"): SearchIndexSyncMode.ON_COMMIT,
    ("MANUAL", "MANUAL"): SearchIndexSyncMode.MANUAL,
    ("MANUAL", "AUTO"): SearchIndexSyncMode.AUTO,
}


def restore_legacy_sync_mode(conn, store_id):
    """Supply the missing v12 setting that the 26.8.1 migration expects."""
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,15}", store_id):
        raise ValueError("Invalid Oracle AI Agent Memory store ID.")
    prefix = store_id.upper()
    metadata_table = f"{prefix}_ORACLEAGENTMEMORY_SCHEMA_META"
    index_name = f"{prefix}_RECORD_CHUNKS_CONTENT_HVX_I"
    chunks_table = f"{prefix}_RECORD_CHUNKS"

    with conn.cursor() as cur:
        cur.execute("SELECT 1 FROM user_tables WHERE table_name = :name", name=metadata_table)
        if cur.fetchone() is None:
            return None
        metadata = dict(
            cur.execute(
                f"SELECT metadata_key, metadata_value FROM {metadata_table} "
                "WHERE metadata_key IN ('schema_version', 'record_chunks_indexing_mode', 'search_index_sync')"
            )
        )
        if (metadata.get("schema_version"), metadata.get("record_chunks_indexing_mode")) != (
            "12",
            "hybrid",
        ):
            return None

        # Oracle Text reports automatic maintenance as manual sync with AUTO maintenance.
        cur.execute(
            "SELECT idx_sync_type, idx_maintenance_type FROM ctx_user_indexes "
            "WHERE idx_name = :index_name AND idx_table = :table_name",
            index_name=index_name,
            table_name=chunks_table,
        )
        mode = _SYNC_MODES.get(cur.fetchone())
        if mode is None:
            raise ValueError(f"Could not determine a supported sync mode for {index_name}.")
        if "search_index_sync" in metadata:
            if metadata["search_index_sync"] != mode.value:
                raise ValueError(f"Stored sync mode disagrees with Oracle Text for {index_name}.")
        else:
            cur.execute(
                f"INSERT INTO {metadata_table} (metadata_key, metadata_value) "
                "VALUES ('search_index_sync', :sync_mode)",
                sync_mode=mode.value,
            )
            conn.commit()
    return mode


def main():
    if version("oracleagentmemory") != "26.8.1":
        raise SystemExit(
            "Install the Second Brain requirements with oracleagentmemory 26.8.1 first."
        )
    with db.connect() as conn:
        mode = restore_legacy_sync_mode(conn, STORE_ID)
        if mode is None:
            print(f"No schema-version-12 hybrid store found for {STORE_ID!r}.")
            return
        OracleAgentMemory(
            connection=conn,
            embedder=OracleDBEmbedder(
                connection=conn,
                model=EMBED_MODEL,
                embedding_dimension=_MINILM_DIM,
                max_input_tokens=_MINILM_TOKENS,
            ),
            schema_policy=SchemaPolicy.CREATE_IF_NECESSARY,
            memory_store_id=STORE_ID,
            search_strategy=SearchStrategy.HYBRID,
            search_index_sync=mode,
        )
        print(f"Upgraded Oracle AI Agent Memory store {STORE_ID!r} with {mode.value} sync.")


if __name__ == "__main__":
    main()
