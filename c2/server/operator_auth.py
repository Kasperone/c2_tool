"""Operator credentials for the team server console.

The team server's console used to be whatever stdin was attached: anyone who
could start the process, or attach to it, could queue commands for any implant.
This module is the opt-in credential check in front of that console.

**What this does and does not authenticate.** Only the console. The implant
channel is unchanged: a valid `encryption.key` remains the single credential an
implant presents, and the wire format, paths and Fernet envelope are exactly as
before. Authenticating implants as well would change the protocol on both sides
and is deliberately out of scope; `README.md` and `USER_GUIDE.md` say so
plainly rather than implying the whole server is behind a login.

**Why off by default.** A learner running `run_server.py` and `run_client.py` on
one machine should not have to mint a token before the loopback example works.
`operator_auth.enabled: false` is therefore the default, and the console behaves
exactly as it always did. Turn it on when the server is reachable by anyone you
would not hand a shell to.

Tokens are stored as SHA-256 digests, never in the clear, which is the same
scheme the standalone `multi_op` lab server used. A fast hash is appropriate
here because the token is 32 bytes of `secrets` entropy, not a memorised
password — there is nothing to brute-force. Reusing the scheme also keeps the
existing `operators.db` readable by both servers.
"""

import hashlib
import os
import secrets
import sqlite3
import sys
from datetime import datetime, timezone
from typing import Optional

from config import Config, ConfigError

DEFAULT_OPERATOR_DB = "operators.db"
TOKEN_ENV_VAR = "C2_OPERATOR_TOKEN"


class OperatorAuth:
    """Token storage and verification for operator consoles.

    `create_operator()` returns the token exactly once; only its digest is kept.
    """

    def __init__(self, db_path: str = DEFAULT_OPERATOR_DB):
        self.db_path = db_path
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self):
        conn = self._connect()
        try:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS operators (
                    username TEXT PRIMARY KEY,
                    token_hash TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    last_login TEXT
                )
            """)
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def _hash(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()

    def create_operator(self, username: str) -> str:
        """Create an operator and return their token. Raises if the name is taken."""
        if not username or not username.strip():
            raise ValueError("operator username must not be empty")
        token = secrets.token_urlsafe(32)
        now = datetime.now(timezone.utc).isoformat()
        conn = self._connect()
        try:
            conn.execute(
                "INSERT INTO operators (username, token_hash, created_at) VALUES (?, ?, ?)",
                (username, self._hash(token), now),
            )
            conn.commit()
        except sqlite3.IntegrityError:
            raise ValueError(f"operator '{username}' already exists") from None
        finally:
            conn.close()
        return token

    def authenticate(self, token: str) -> Optional[str]:
        """Return the operator's username for a valid token, or None."""
        if not token:
            return None
        token_hash = self._hash(token)
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT username FROM operators WHERE token_hash = ?", (token_hash,)
            ).fetchone()
            if row is None:
                return None
            conn.execute(
                "UPDATE operators SET last_login = ? WHERE token_hash = ?",
                (datetime.now(timezone.utc).isoformat(), token_hash),
            )
            conn.commit()
            return row["username"]
        finally:
            conn.close()

    def list_operators(self) -> list[dict]:
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT username, created_at, last_login FROM operators ORDER BY username"
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()


def console_auth_enabled(cfg: Config) -> bool:
    """Whether the console requires a credential. An absent block means off."""
    block = cfg.get("operator_auth") or {}
    return bool(block.get("enabled"))


def operator_db_path(cfg: Config) -> str:
    """`operators.db`, anchored to the config file rather than the CWD."""
    block = cfg.get("operator_auth") or {}
    configured = block.get("database") or DEFAULT_OPERATOR_DB
    resolver = getattr(cfg, "resolve_path", None)
    return resolver(configured) if resolver else os.path.abspath(configured)


def _supplied_token(cfg: Config) -> str | None:
    """Token from the config block, then the environment. CLI wins outside this."""
    block = cfg.get("operator_auth") or {}
    configured = block.get("token")
    if configured:
        return str(configured)
    return os.environ.get(TOKEN_ENV_VAR) or None


def require_console_operator(
    cfg: Config,
    token: str | None = None,
    interactive: bool | None = None,
) -> str | None:
    """Authenticate the console operator, or raise `ConfigError`.

    Returns the operator's username, or None when the check is disabled — so the
    caller can log "signed in as X" without branching on the config twice.

    Token precedence is `token` (the `--token` flag) → `operator_auth.token` →
    `$C2_OPERATOR_TOKEN` → an interactive prompt when stdin is a terminal. A
    prompt is the only route that does not leave the token in shell history or
    in `ps` output, so it is the one the docs recommend.
    """
    if not console_auth_enabled(cfg):
        return None

    db_path = operator_db_path(cfg)
    if not os.path.isfile(db_path):
        raise ConfigError(
            f"operator_auth.enabled is true but there is no operator database at "
            f"{db_path}. Create the first operator with:\n"
            f"  python3 run_server.py --create-operator <username>"
        )

    auth = OperatorAuth(db_path)
    candidate = token or _supplied_token(cfg)

    if not candidate:
        if interactive is None:
            interactive = sys.stdin.isatty()
        if interactive:
            import getpass

            try:
                candidate = getpass.getpass("Operator token: ").strip()
            except (EOFError, KeyboardInterrupt):
                raise ConfigError("no operator token supplied; console not authenticated") from None
        if not candidate:
            raise ConfigError(
                "operator_auth.enabled is true but no token was supplied. Pass --token, "
                f"set ${TOKEN_ENV_VAR}, or run interactively to be prompted."
            )

    username = auth.authenticate(candidate)
    if username is None:
        raise ConfigError(
            "operator token rejected. Tokens are shown once at creation; if it is lost, "
            "create a new operator with: python3 run_server.py --create-operator <username>"
        )
    return username


def create_operator(cfg: Config, username: str) -> str:
    """Create an operator in the configured database and return the token."""
    db_path = operator_db_path(cfg)
    parent = os.path.dirname(db_path)
    if parent and not os.path.isdir(parent):
        os.makedirs(parent, exist_ok=True)
    token = OperatorAuth(db_path).create_operator(username)
    return token
