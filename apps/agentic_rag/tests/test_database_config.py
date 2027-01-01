"""The app stores everything in Oracle AI Database: its settings and its failure."""
import importlib

import pytest

pytest.importorskip("oracledb")
pytest.importorskip("dotenv")

KEYS = ("ORACLE_DB_USERNAME", "ORACLE_DB_PASSWORD", "ORACLE_DB_DSN")


@pytest.fixture
def db_utils(tmp_path, monkeypatch):
    """A fresh db_utils (conftest patches load_config) in a folder without settings."""
    for key in KEYS:
        monkeypatch.setenv(key, "")
        monkeypatch.delenv(key)
    monkeypatch.chdir(tmp_path)
    spec = importlib.util.find_spec("src.db_utils")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_default_is_the_local_container(db_utils, tmp_path):
    (tmp_path / ".env").write_text("ORACLE_DB_PASSWORD=from-dotenv\n")
    config = db_utils.load_config()
    assert [config[key] for key in KEYS] == ["agentic_rag", "from-dotenv", "localhost:1521/FREEPDB1"]


def test_config_yaml_wins_over_the_environment(db_utils, tmp_path, monkeypatch):
    monkeypatch.setenv("ORACLE_DB_DSN", "env:1521/X")
    monkeypatch.setenv("ORACLE_DB_PASSWORD", "env")
    (tmp_path / "config.yaml").write_text("ORACLE_DB_USERNAME: ADMIN\nORACLE_DB_DSN: cloud\nOTHER: 1\n")
    config = db_utils.load_config()
    assert [config[key] for key in KEYS] == ["ADMIN", "env", "cloud"]
    assert config["OTHER"] == 1


def test_without_a_password_the_error_says_what_to_do(db_utils):
    with pytest.raises(ValueError, match="docker compose up"):
        db_utils.get_db_connection()
