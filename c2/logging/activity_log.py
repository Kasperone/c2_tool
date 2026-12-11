import sqlite3
import threading
from datetime import datetime, timezone


class ActivityLog:
    def __init__(self, db_path: str = "c2_activity.db", enabled: bool = True):
        self.enabled = enabled
        self.db_path = db_path
        self._local = threading.local()
        if self.enabled:
            self._init_db()

    def _get_conn(self) -> sqlite3.Connection:
        if not hasattr(self._local, "conn") or self._local.conn is None:
            self._local.conn = sqlite3.connect(self.db_path)
            self._local.conn.row_factory = sqlite3.Row
        return self._local.conn

    def _init_db(self):
        conn = self._get_conn()
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS sessions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id INTEGER UNIQUE NOT NULL,
                client_name TEXT NOT NULL,
                hostname TEXT,
                account TEXT,
                first_seen TEXT NOT NULL,
                last_seen TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS commands (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id INTEGER NOT NULL,
                timestamp TEXT NOT NULL,
                command TEXT NOT NULL,
                output TEXT,
                status TEXT DEFAULT 'success',
                FOREIGN KEY (session_id) REFERENCES sessions(session_id)
            );
            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id INTEGER,
                timestamp TEXT NOT NULL,
                event_type TEXT NOT NULL,
                detail TEXT
            );
        """)
        conn.commit()

    def _now(self) -> str:
        return datetime.now(timezone.utc).isoformat()

    def log_session(self, session_id: int, client_name: str, hostname: str = "", account: str = ""):
        if not self.enabled:
            return
        conn = self._get_conn()
        now = self._now()
        conn.execute(
            "INSERT OR REPLACE INTO sessions (session_id, client_name, hostname, account, first_seen, last_seen) "
            "VALUES (?, ?, ?, ?, COALESCE((SELECT first_seen FROM sessions WHERE session_id=?), ?), ?)",
            (session_id, client_name, hostname, account, session_id, now, now),
        )
        conn.execute(
            "INSERT INTO events (session_id, timestamp, event_type, detail) VALUES (?, ?, 'session_new', ?)",
            (session_id, now, client_name),
        )
        conn.commit()

    def log_command(self, session_id: int, command: str, output: str = "", status: str = "success") -> int | None:
        """Record a command. Returns the row id so output can be attached later."""
        if not self.enabled:
            return None
        conn = self._get_conn()
        now = self._now()
        cur = conn.execute(
            "INSERT INTO commands (session_id, timestamp, command, output, status) VALUES (?, ?, ?, ?, ?)",
            (session_id, now, command, output, status),
        )
        conn.commit()
        return cur.lastrowid

    def delete_command(self, command_id: int) -> None:
        """Remove a command row.

        A transport writes the row before delivering, so that a result arriving
        immediately cannot race ahead of the row it belongs to. If delivery then
        fails and the command is put back on the queue, the row has to go too or
        the retry would leave two rows for one command.
        """
        if not self.enabled:
            return
        conn = self._get_conn()
        conn.execute("DELETE FROM commands WHERE id = ?", (command_id,))
        conn.commit()

    def attach_output(self, session_id: int, output: str, command_id: int | None = None) -> bool:
        """Attach output to the command that produced it.

        With `command_id`, updates that row. Without it, updates the most recent
        command for the session that has no output yet — which is what the POST
        handler can do without carrying an id over the wire. Returns False when
        no matching row exists, so callers can fall back to a plain insert.
        """
        if not self.enabled:
            return False
        conn = self._get_conn()
        if command_id is not None:
            cur = conn.execute(
                "UPDATE commands SET output = ? WHERE id = ?",
                (output, command_id),
            )
        else:
            # Commands dequeue FIFO, so the first output belongs to the oldest
            # command still waiting for one.
            cur = conn.execute(
                "UPDATE commands SET output = ? WHERE id = ("
                "  SELECT id FROM commands WHERE session_id = ? AND (output IS NULL OR output = '')"
                "  ORDER BY id ASC LIMIT 1"
                ")",
                (output, session_id),
            )
        conn.commit()
        return cur.rowcount > 0

    def log_event(self, event_type: str, detail: str = "", session_id: int = None):
        if not self.enabled:
            return
        conn = self._get_conn()
        now = self._now()
        conn.execute(
            "INSERT INTO events (session_id, timestamp, event_type, detail) VALUES (?, ?, ?, ?)",
            (session_id, now, event_type, detail),
        )
        conn.commit()

    def get_session_history(self, session_id: int = None, limit: int = 100):
        if not self.enabled:
            return []
        conn = self._get_conn()
        if session_id is not None:
            rows = conn.execute(
                "SELECT * FROM commands WHERE session_id=? ORDER BY timestamp DESC LIMIT ?",
                (session_id, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM commands ORDER BY timestamp DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(r) for r in rows]

    def get_events(self, limit: int = 100):
        if not self.enabled:
            return []
        conn = self._get_conn()
        rows = conn.execute(
            "SELECT * FROM events ORDER BY timestamp DESC LIMIT ?", (limit,)
        ).fetchall()
        return [dict(r) for r in rows]
