import threading
import time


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
        # Command queue: session_id -> [command, ...], FIFO, guarded by self.lock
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

    def queue_command(self, command: str, session_id: int = None) -> int:
        """Append a command for a session. Returns the resulting queue depth."""
        sid = session_id or self.active_session_id
        with self.lock:
            queue = self.pending_commands.setdefault(sid, [])
            queue.append(command)
            return len(queue)

    def dequeue_command(self, session_id: int = None) -> str | None:
        """Pop the oldest queued command, or None when the session has no work."""
        sid = session_id or self.active_session_id
        with self.lock:
            queue = self.pending_commands.get(sid)
            if not queue:
                return None
            command = queue.pop(0)
            if not queue:
                del self.pending_commands[sid]
            return command

    def requeue_command(self, command: str, session_id: int = None) -> int:
        """Put a dequeued command back at the front of the queue.

        Used when a transport took a command and then could not deliver it
        (the WebSocket dropped mid-send). Losing console input silently is worse
        than re-running it: the operator cannot tell that nothing happened.
        """
        sid = session_id or self.active_session_id
        with self.lock:
            self.pending_commands.setdefault(sid, []).insert(0, command)
            return len(self.pending_commands[sid])

    def touch(self, session_id: int = None) -> None:
        """Refresh a session's last-seen time.

        The HTTP path refreshes it on every poll, because polling *is* the
        beacon. A WebSocket implant holds one connection open, so it refreshes
        here whenever a frame arrives — otherwise the console would report a
        live implant as "last beacon 600s ago".
        """
        sid = session_id or self.active_session_id
        with self.lock:
            if sid in self.sessions:
                self.last_seen[sid] = time.monotonic()

    def record_output(self, output: str, session_id: int = None) -> int | None:
        """Attach output to the command that produced it, or record it alone.

        Shared by both transports on purpose: the wire format carries no command
        id, so "attach to the oldest output-less row, else insert" has to be one
        implementation or the two paths drift and start pairing results with the
        wrong commands. Returns the inserted row id when there was nothing to
        attach to, else None.
        """
        sid = session_id if session_id is not None else self.active_session_id
        if not self.activity_log:
            return None
        if self.activity_log.attach_output(sid, output):
            return None
        return self.activity_log.log_command(sid, "", output=output)

    def has_pending(self, session_id: int = None) -> bool:
        sid = session_id or self.active_session_id
        with self.lock:
            return bool(self.pending_commands.get(sid))

    def pending_count(self, session_id: int = None) -> int:
        sid = session_id or self.active_session_id
        with self.lock:
            return len(self.pending_commands.get(sid, ()))
