"""Shared fixtures for the c2_tool test suite."""
import sys
import threading
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from config import Config  # noqa: E402


class FakeStream:
    """A text stream that records every character, for driving `Console`.

    `slow` makes `write()` yield between characters, which is what a real
    terminal does when it echoes: without the console's lock, two threads
    writing at once interleave *inside* a message and a test sees shredded
    lines. `writes` keeps one entry per `write()` call, so a test can assert a
    logical message was one call rather than three. `tty` is what `isatty()`
    answers, which is how the writer decides whether escape sequences are safe.
    """

    def __init__(self, tty: bool = False, slow: bool = False) -> None:
        self._tty = tty
        self._slow = slow
        self._chars: list[str] = []
        self._lock = threading.Lock()
        self.writes: list[str] = []
        self.flushes = 0

    def write(self, text: str) -> int:
        with self._lock:
            self.writes.append(text)
        for char in text:
            with self._lock:
                self._chars.append(char)
            if self._slow and char != "\n":
                time.sleep(0)
        return len(text)

    def flush(self) -> None:
        self.flushes += 1

    def isatty(self) -> bool:
        return self._tty

    def clear(self) -> None:
        with self._lock:
            self._chars.clear()
            self.writes.clear()

    @property
    def text(self) -> str:
        return "".join(self._chars)

    def lines(self) -> list[str]:
        """Logical lines, split on newline only.

        Not `str.splitlines()`: that also splits on `\\r`, which the redraw's
        erase sequence starts with, so one redrawn message would look like two.
        """
        text = self.text
        if not text:
            return []
        return text.split("\n")[:-1] if text.endswith("\n") else text.split("\n")


@pytest.fixture
def minimal_config() -> Config:
    """A config with every section the runtime reads."""
    return Config(
        {
            "network": {"port": 8080, "bind_address": "", "c2_server": "localhost"},
            "encryption": {"key": "test-key", "zip_password": "test-pass"},
            "http": {
                "cmd_request_path": "/book?isbn=",
                "file_request_path": "/author?name=",
                "file_upload_path": "/reviews",
                "response_path": "/inventory",
                "cwd_response_path": "/title",
                "response_key": "index",
                "user_agent": "Mozilla/5.0 (test)",
                "proxy": None,
            },
            "beacon": {"sleep_seconds": 60, "jitter_percent": 20},
            "server": {
                "storage_dir": "incoming",
                "input_timeout": None,
                "keep_alive_cmd": "date",
            },
            "logging": {"enabled": False, "database": "c2_activity.db"},
            "persistence": {
                "cron": False,
                "systemd": False,
                "systemd_service_name": "sysupdate",
                "registry_run": False,
                "scheduled_task": False,
                "task_name": "SystemHealthMonitor",
            },
            "profile": None,
        }
    )
