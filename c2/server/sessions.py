"""Session state: registered implants, per-session command queues, liveness.

Session ids are `account@hostname@epoch`, so every implant restart is a new id
and the previous one stays in the table forever. `last_seen` (monotonic) powers
the console's "last beacon Ns ago" column, and `prune()` / `kill_session()` are
how a dead id actually leaves the table — nothing here signals an implant.
"""
import threading
import time

# `prune` with no argument drops sessions quiet for longer than this.
DEFAULT_PRUNE_SECONDS = 300.0


class SessionManager:
    def __init__(
        self,
        activity_log=None,
        auto_switch_on_new_session: bool = False,
        auto_switch_quiet_seconds: float | None = None,
    ):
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
        # Opt-in: when a new implant registers while the active one is quiet,
        # follow the new one. Off by default so several implants do not yank the
        # operator around.
        self.auto_switch_on_new_session = auto_switch_on_new_session
        self.auto_switch_quiet_seconds = auto_switch_quiet_seconds
        # (previous, new) of the most recent automatic switch, for the console.
        self.last_auto_switch: tuple[int, int] | None = None

    def register_client(self, client_str: str) -> int:
        with self.lock:
            if client_str in self.sessions.values():
                session_id = list(self.sessions.keys())[list(self.sessions.values()).index(client_str)]
                self.last_seen[session_id] = time.monotonic()
                self._sync_active_labels(session_id)
                return session_id
            was_empty = not self.sessions
            self.pwned_id += 1
            self.sessions[self.pwned_id] = client_str
            self.last_seen[self.pwned_id] = time.monotonic()
            parts = client_str.split("@")
            account = parts[0] if len(parts) > 0 else ""
            hostname = parts[1] if len(parts) > 1 else ""
            if self.activity_log:
                self.activity_log.log_session(self.pwned_id, client_str, hostname=hostname, account=account)
            if was_empty and self.active_session_id not in self.sessions:
                # Nothing was selected (fresh server, or the last session was
                # dropped). Adopt the only implant there is: this is not the
                # auto-switch an operator would find disorienting, it is the
                # pointer being dangling, which silently sent commands nowhere.
                self.active_session_id = self.pwned_id
            else:
                self._maybe_auto_switch(self.pwned_id)
            self._sync_active_labels(self.pwned_id)
            return self.pwned_id

    def _maybe_auto_switch(self, new_session_id: int) -> None:
        """Follow a newly registered implant when the active one has gone quiet.

        Called with the lock held. A session is "quiet" when it is gone from the
        table, has no beacon timestamp, or has not beaconed within
        `auto_switch_quiet_seconds` (the caller derives that from the beacon
        interval, so a session that simply has not polled yet is not enough).
        """
        if not self.auto_switch_on_new_session:
            return
        previous = self.active_session_id
        if previous == new_session_id:
            return
        age = self.seconds_since_seen(previous)
        threshold = self.auto_switch_quiet_seconds
        quiet = previous not in self.sessions or age is None
        if not quiet and threshold is not None:
            quiet = age > threshold
        if not quiet:
            return
        self.active_session_id = new_session_id
        self._sync_active_labels(new_session_id)
        self.last_auto_switch = (previous, new_session_id)
        if self.activity_log:
            self.activity_log.log_event(
                "session_auto_switch",
                f"from={previous} to={new_session_id}",
                new_session_id,
            )

    def take_auto_switch(self) -> tuple[int, int] | None:
        """Consume the last automatic switch, for the console to announce once.

        Registration happens on the HTTP thread; the console polls this instead
        of being called back, which keeps the two directions of control separate.
        """
        with self.lock:
            switch, self.last_auto_switch = self.last_auto_switch, None
            return switch

    def seconds_since_seen(self, session_id: int) -> float | None:
        seen = self.last_seen.get(session_id)
        return None if seen is None else time.monotonic() - seen

    def _sync_active_labels(self, session_id: int) -> None:
        """Keep the console prompt showing the active implant."""
        if session_id == self.active_session_id:
            self.client_account, self.client_hostname = self.get_client_parts(session_id)

    def _activate_newest_live(self) -> None:
        """Move the active pointer to the newest live session, or to none.

        Called with the lock held after the active session was removed. Falling
        back to id 1 is the same "no session selected" sentinel the console has
        always used, so an empty table behaves exactly as before.
        """
        if not self.sessions:
            self.active_session_id = 1
            self.client_account = ""
            self.client_hostname = ""
            return
        newest = max(self.sessions, key=lambda sid: self.last_seen.get(sid, 0.0))
        self.active_session_id = newest
        self._sync_active_labels(newest)

    def kill_session(self, session_id: int, reason: str = "operator") -> bool:
        """Drop a session and everything queued for it. Does not signal the implant.

        Returns False when the id is not registered, so the console can say so
        instead of claiming a removal that did not happen.
        """
        with self.lock:
            client = self.sessions.pop(session_id, None)
            if client is None:
                return False
            self.last_seen.pop(session_id, None)
            self.pending_commands.pop(session_id, None)
            if self.active_session_id == session_id:
                self._activate_newest_live()
        if self.activity_log:
            self.activity_log.log_event(
                "session_killed", f"{client} ({reason})", session_id
            )
        return True

    def prune(self, max_age_seconds: float = DEFAULT_PRUNE_SECONDS) -> list[tuple[int, str, float]]:
        """Drop every session whose last beacon is older than `max_age_seconds`.

        Returns the removed `(session_id, client, age_seconds)` tuples so the
        console can print exactly what it dropped.
        """
        removed: list[tuple[int, str, float]] = []
        with self.lock:
            for session_id in list(self.sessions):
                age = self.seconds_since_seen(session_id)
                if age is None or age <= max_age_seconds:
                    continue
                removed.append((session_id, self.sessions.pop(session_id), age))
                self.last_seen.pop(session_id, None)
                self.pending_commands.pop(session_id, None)
            if any(session_id == self.active_session_id for session_id, _, _ in removed):
                self._activate_newest_live()
        if self.activity_log:
            for session_id, client, age in removed:
                self.activity_log.log_event(
                    "session_pruned",
                    f"{client} (quiet {age:.0f}s, limit {max_age_seconds:.0f}s)",
                    session_id,
                )
        return removed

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
        # `attach_output()` treats an empty output column as unanswered, so
        # recording "" cannot close a waiting command. With nothing pending it
        # would insert a command-less junk row that still looks unanswered and
        # steals the next real output (#120). Refuse "" here so both transports
        # share that rule; a failed POST never reaches this method.
        if not output:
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
