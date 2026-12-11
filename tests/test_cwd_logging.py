"""A `cd` must leave a row in the commands table (#39).

The implant reports a successful directory change on the cwd endpoint (`/title`)
instead of the normal response endpoint. `do_POST` used that branch only to set
the operator prompt, so every `cd` an engagement performed was missing from the
`commands` table and `client report` under-reported.

The fix records it the same way a normal response is recorded: the command row is
written when the command is dequeued, and `attach_output()` pairs the `/title`
POST with the oldest unanswered command for the session.
"""
import io
from urllib.parse import quote

import pytest

from c2.crypto.encryption import create_cipher
from c2.logging.activity_log import ActivityLog
from c2.server.handler import C2Handler
from c2.server.sessions import SessionManager


@pytest.fixture(autouse=True)
def _reset_uri_map():
    C2Handler.uri_map = None
    yield
    C2Handler.uri_map = None


@pytest.fixture
def cipher():
    return create_cipher("test-key")


@pytest.fixture
def log(tmp_path):
    return ActivityLog(str(tmp_path / "activity.db"))


@pytest.fixture
def sessions(log):
    return SessionManager(activity_log=log)


def post(cfg, cipher, path, payload, sessions, log):
    """Drive `do_POST` with only the socket parts stubbed out."""
    token = cipher.encrypt(payload.encode()).decode()
    body = f"index={quote(token, safe='')}".encode()

    h = object.__new__(C2Handler)
    h.path = path
    h.config = cfg
    h.profile = None
    h.session_mgr = sessions
    h.activity_log = log
    h._cipher = cipher
    h.rfile = io.BytesIO(body)
    h.wfile = io.BytesIO()
    h.client_address = ("127.0.0.1", 12345)
    h.headers = {"Content-Length": str(len(body))}
    h.status = None

    def send_response(code, message=None):
        h.status = code

    h.send_response = send_response
    h.end_headers = lambda: None
    h.do_POST()
    return h


def rows(log, session_id=1):
    conn = log._get_conn()
    return [
        dict(r)
        for r in conn.execute(
            "SELECT command, output FROM commands WHERE session_id = ? ORDER BY id",
            (session_id,),
        ).fetchall()
    ]


class TestCwdIsLogged:
    def test_cd_result_is_paired_with_the_queued_command(
        self, minimal_config, cipher, sessions, log
    ):
        """The shape the issue asks for: one row, command and result together."""
        sessions.register_client("user@host@1")
        sessions.active_session_id = 1
        sessions.queue_command("cd /tmp")
        assert sessions.dequeue_command(1) == "cd /tmp"
        log.log_command(1, "cd /tmp")  # what _handle_cmd_request does

        post(minimal_config, cipher, "/title", "/tmp", sessions, log)

        assert rows(log) == [{"command": "cd /tmp", "output": "/tmp"}]

    def test_operator_prompt_still_updates(self, minimal_config, cipher, sessions, log):
        sessions.register_client("user@host@1")
        sessions.active_session_id = 1

        post(minimal_config, cipher, "/title", "/var/log", sessions, log)

        assert sessions.active_cwd == "/var/log"

    def test_cd_shows_up_in_the_command_report(
        self, minimal_config, cipher, sessions, log, monkeypatch
    ):
        from c2.modules import activity_report

        sessions.register_client("user@host@1")
        sessions.active_session_id = 1
        sessions.queue_command("cd /tmp")
        sessions.dequeue_command(1)
        log.log_command(1, "cd /tmp")
        post(minimal_config, cipher, "/title", "/tmp", sessions, log)

        monkeypatch.setenv("C2_ACTIVITY_DB", str(log.db_path))
        out = activity_report.run(["commands"])

        assert "Total commands executed: 1" in out
        assert "cd /tmp" in out

    def test_two_cds_pair_in_order(self, minimal_config, cipher, sessions, log):
        sessions.register_client("user@host@1")
        sessions.active_session_id = 1

        for cmd, dest in (("cd /tmp", "/tmp"), ("cd /etc", "/etc")):
            sessions.queue_command(cmd)
            sessions.dequeue_command(1)
            log.log_command(1, cmd)
            post(minimal_config, cipher, "/title", dest, sessions, log)

        assert rows(log) == [
            {"command": "cd /tmp", "output": "/tmp"},
            {"command": "cd /etc", "output": "/etc"},
        ]

    def test_a_cd_does_not_steal_the_next_commands_output(
        self, minimal_config, cipher, sessions, log
    ):
        """The old failure was worse than a missing row: it corrupted later ones.

        `cd`'s result was never attached, so the row stayed output-less and the next
        normal response paired with it instead of its own command. Observed on the
        previous code, driving `cd /tmp` then `echo after-cd`:

            (1, 'cd /tmp',      'after-cd\\n')
            (2, 'echo after-cd', '')
        """
        sessions.register_client("user@host@1")
        sessions.active_session_id = 1

        sessions.queue_command("cd /tmp")
        sessions.dequeue_command(1)
        log.log_command(1, "cd /tmp")
        post(minimal_config, cipher, "/title", "/tmp", sessions, log)

        sessions.queue_command("echo after-cd")
        sessions.dequeue_command(1)
        log.log_command(1, "echo after-cd")
        post(minimal_config, cipher, "/inventory", "after-cd\n", sessions, log)

        assert rows(log) == [
            {"command": "cd /tmp", "output": "/tmp"},
            {"command": "echo after-cd", "output": "after-cd\n"},
        ]

    def test_a_spontaneous_cwd_post_still_gets_a_row(self, minimal_config, cipher, sessions, log):
        """No queued command to pair with: record the change rather than drop it."""
        sessions.register_client("user@host@1")
        sessions.active_session_id = 1

        post(minimal_config, cipher, "/title", "/root", sessions, log)

        assert rows(log) == [{"command": "", "output": "/root"}]


class TestNormalResponsesUnchanged:
    def test_a_command_output_still_pairs_with_its_command(
        self, minimal_config, cipher, sessions, log
    ):
        sessions.register_client("user@host@1")
        sessions.active_session_id = 1
        sessions.queue_command("echo hi")
        sessions.dequeue_command(1)
        log.log_command(1, "echo hi")

        post(minimal_config, cipher, "/inventory", "hi\n", sessions, log)

        assert rows(log) == [{"command": "echo hi", "output": "hi\n"}]

    def test_logging_disabled_does_not_raise(self, minimal_config, cipher, sessions):
        """A config with logging off must still accept a cd POST."""
        sessions.register_client("user@host@1")
        sessions.active_session_id = 1

        h = post(minimal_config, cipher, "/title", "/tmp", sessions, None)
        assert sessions.active_cwd == "/tmp"
        assert h.status == 200
