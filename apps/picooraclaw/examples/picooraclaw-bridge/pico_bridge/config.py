"""Connection config for the PicoOraClaw Python bridge.

Credentials come from the environment only (optionally via a local ``.env``
next to the bridge, gitignored). Both the short names exported by the
walkthrough environment file (``ORACLE_USER`` / ``ORACLE_PASSWORD`` /
``ORACLE_DSN``) and the legacy ``ORACLE_DB_*`` names are accepted. Nothing
secret is hard-coded, printed, or embedded in the notebook: :meth:`redacted`
is the only representation meant for display.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

BRIDGE_DIR = Path(__file__).resolve().parent.parent


def _load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip())


def _first_env(*names: str) -> str | None:
    for name in names:
        value = os.environ.get(name)
        if value:
            return value
    return None


@dataclass(frozen=True)
class BridgeConfig:
    user: str
    password: str
    dsn: str
    agent_id: str = "default"  # PICO_* rows are scoped by agent_id in Go
    user_id: str = "pico-demo-user"  # oracleagentmemory scope

    @classmethod
    def from_env(cls, dotenv: Path | None = None) -> "BridgeConfig":
        candidates = [dotenv] if dotenv is not None else [BRIDGE_DIR / ".env", Path.cwd() / ".env"]
        for candidate in candidates:
            if candidate is not None:
                _load_dotenv(candidate)
        user = _first_env("ORACLE_DB_USERNAME", "ORACLE_USER")
        password = _first_env("ORACLE_DB_PASSWORD", "ORACLE_PASSWORD")
        dsn = _first_env("ORACLE_DB_DSN", "ORACLE_DSN")
        missing = [name for name, value in (
            ("ORACLE_USER", user),
            ("ORACLE_PASSWORD", password),
            ("ORACLE_DSN", dsn),
        ) if not value]
        if missing:
            raise RuntimeError(
                f"Missing {', '.join(missing)}. Export them in the environment or put "
                f"ORACLE_USER/ORACLE_PASSWORD/ORACLE_DSN in {BRIDGE_DIR / '.env'} "
                "(see the walkthrough notebook). Credentials are never hard-coded."
            )
        return cls(
            user=user,
            password=password,
            dsn=dsn,
            agent_id=os.environ.get("PICO_AGENT_ID", "default"),
            user_id=os.environ.get("PICO_USER_ID", "pico-demo-user"),
        )

    def redacted(self) -> dict:
        return {"user": self.user, "password": "<redacted>", "dsn": self.dsn,
                "agent_id": self.agent_id, "user_id": self.user_id}

    def oracle_parts(self) -> dict[str, str | int]:
        """Split a simple ``host[:port]/service`` DSN for the Go binary's env."""
        match = re.match(
            r"^(?P<host>[^:/]+)(?::(?P<port>\d+))?(?:/(?P<service>[^/?]+))?$",
            self.dsn,
        )
        if not match or not match.group("service"):
            return {"host": self.dsn, "port": 1521, "service": "FREEPDB1"}
        return {
            "host": match.group("host"),
            "port": int(match.group("port") or 1521),
            "service": match.group("service"),
        }

    def connect(self):
        """Open a python-oracledb connection (the ``oracledb`` leg of the bridge)."""
        import oracledb

        return oracledb.connect(user=self.user, password=self.password, dsn=self.dsn)

    def conn_string(self) -> str:
        """Connection string for langgraph-oracledb's ``OracleSaver.from_conn_string``."""
        return f"{self.user}/{self.password}@{self.dsn}"
