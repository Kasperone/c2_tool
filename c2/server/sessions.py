import threading
import time
from datetime import datetime, timezone


class SessionManager:
    def __init__(self, activity_log=None):
        self.active_session_id = 1
        self.sessions = {}
        self.pwned_id = 0
        self.active_cwd = "~"
        self.client_account = ""
        self.client_hostname = ""
        self.lock = threading.Lock()
        self.activity_log = activity_log
        # Command queue: session_id -> command string (set by operator, consumed by beacon handler)
        self.pending_commands = {}
        # Monotonic timestamp of the last beacon per session, used to flag dead implants
        self.last_seen = {}

    def register_client(self, client_str: str) -> int:
        with self.lock:
            if client_str in self.sessions.values():
                session_id = list(self.sessions.keys())[list(self.sessions.values()).index(client_str)]
                self.last_seen[session_id] = time.monotonic()
                self._sync_active_labels(session_id)
                return session_id
            self.pwned_id += 1
            self.sessions[self.pwned_id] = client_str
            self.last_seen[self.pwned_id] = time.monotonic()
            parts = client_str.split("@")
            account = parts[0] if len(parts) > 0 else ""
            hostname = parts[1] if len(parts) > 1 else ""
            if self.activity_log:
                self.activity_log.log_session(self.pwned_id, client_str, hostname=hostname, account=account)
            self._sync_active_labels(self.pwned_id)
            return self.pwned_id

    def seconds_since_seen(self, session_id: int) -> float | None:
        seen = self.last_seen.get(session_id)
        return None if seen is None else time.monotonic() - seen

    def _sync_active_labels(self, session_id: int) -> None:
        """Keep the console prompt showing the active implant."""
        if session_id == self.active_session_id:
            self.client_account, self.client_hostname = self.get_client_parts(session_id)

    def get_client_parts(self, session_id: int = None) -> tuple[str, str]:
        sid = session_id or self.active_session_id
        client = self.sessions.get(sid, "")
        parts = client.split("@")
        account = parts[0] if len(parts) > 0 else ""
        hostname = parts[1] if len(parts) > 1 else ""
        return account, hostname

    def queue_command(self, command: str, session_id: int = None):
        sid = session_id or self.active_session_id
        self.pending_commands[sid] = command

    def dequeue_command(self, session_id: int = None) -> str | None:
        sid = session_id or self.active_session_id
        return self.pending_commands.pop(sid, None)

    def has_pending(self, session_id: int = None) -> bool:
        sid = session_id or self.active_session_id
        return sid in self.pending_commands
