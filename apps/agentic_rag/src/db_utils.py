import os
from pathlib import Path
from typing import Dict, Optional

import oracledb
import yaml
from dotenv import load_dotenv

# The gvenzl/oracle-free container that docker-compose.yml starts.
LOCAL_DATABASE = {
    "ORACLE_DB_USERNAME": "agentic_rag",
    "ORACLE_DB_PASSWORD": "",
    "ORACLE_DB_DSN": "localhost:1521/FREEPDB1",
}
NO_PASSWORD = (
    "No database password is set. For the local Oracle AI Database Free container, put "
    "ORACLE_DB_PASSWORD=<password> in .env and run `docker compose up -d --wait`. For another "
    "database, set ORACLE_DB_USERNAME, ORACLE_DB_PASSWORD and ORACLE_DB_DSN in config.yaml."
)


def load_config() -> Dict[str, str]:
    """Load config.yaml from the current directory or its parent, if there is one.

    Database settings missing from the file come from the environment or .env,
    and then from the defaults of the local container.
    """
    config = {}
    for folder in (Path.cwd(), Path.cwd().parent):
        config_path = folder / "config.yaml"
        if config_path.exists():
            try:
                config = yaml.safe_load(config_path.read_text()) or {}
            except (OSError, yaml.YAMLError) as e:
                print(f"Warning: Error loading config: {str(e)}")
            break
    load_dotenv(Path.cwd() / ".env")
    for key, default in LOCAL_DATABASE.items():
        config[key] = config.get(key) or os.getenv(key) or default
    return config


def get_db_connection(config: Optional[Dict[str, str]] = None) -> oracledb.Connection:
    """Establish a connection to the Oracle Database"""
    if config is None:
        config = load_config()

    username = config.get("ORACLE_DB_USERNAME", "ADMIN")
    password = config.get("ORACLE_DB_PASSWORD", "")
    dsn = config.get("ORACLE_DB_DSN", "")
    wallet_path = config.get("ORACLE_DB_WALLET_LOCATION")
    wallet_password = config.get("ORACLE_DB_WALLET_PASSWORD")

    if not password or not dsn:
        raise ValueError(NO_PASSWORD)

    try:
        if not wallet_path:
            print(f'Connecting (no wallet) to dsn {dsn} and user {username}')
            connection = oracledb.connect(user=username, password=password, dsn=dsn)
        else:
            print(f'Connecting (with wallet) to dsn {dsn} and user {username}')
            connection = oracledb.connect(user=username, password=password, dsn=dsn,
                                       config_dir=wallet_path, wallet_location=wallet_path, wallet_password=wallet_password)
        return connection
    except Exception as e:
        print("Oracle DB Connection failed!", e)
        raise
