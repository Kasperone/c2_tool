"""A failed POST must not record an empty result (#120).

`_handle_post_data()` used to return "" on an undecryptable body, and the
caller recorded that empty string as a result: with nothing pending it inserted
a `command=''` junk row that stole the next command's output, and `/title`
blanked `active_cwd`. None means the POST failed; a successful decrypt of
empty plaintext is still a result.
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


def post(cfg, cipher, path, body, sessions, log):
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


def encrypted_post(cfg, cipher, path, message, sessions, log):
    token = cipher.encrypt(message.encode()).decode()
    body = f"index={quote(token, safe='')}".encode()
    return post(cfg, cipher, path, body, sessions, log)


def make_post_handler(cfg, cipher, path, body, sessions, log, headers=None):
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
    h.headers = headers if headers is not None else {"Content-Length": str(len(body))}
    h.status = None
    h.send_response = lambda code, message=None: setattr(h, "status", code)
    h.end_headers = lambda: None
    return h


class TestFailedPostIsNotRecorded:
    def test_failed_post_with_nothing_pending_inserts_no_row(
        self, minimal_config, cipher, sessions, log
    ):
        post(minimal_config, cipher, "/inventory", b"not-a-fernet-token", sessions, log)
        assert rows(log) == []

    def test_failed_post_does_not_steal_the_next_real_output(
        self, minimal_config, cipher, sessions, log
    ):
        sessions.register_client("user@host@1")
        sessions.active_session_id = 1

        post(minimal_config, cipher, "/inventory", b"not-a-fernet-token", sessions, log)
        sessions.queue_command("whoami")
        sessions.dequeue_command(1)
        log.log_command(1, "whoami")
        encrypted_post(minimal_config, cipher, "/inventory", "root\n", sessions, log)

        assert rows(log) == [{"command": "whoami", "output": "root\n"}]

    def test_failed_post_with_a_command_pending_leaves_it_for_the_real_output(
        self, minimal_config, cipher, sessions, log
    ):
        sessions.register_client("user@host@1")
        sessions.active_session_id = 1
        log.log_command(1, "whoami")

        post(minimal_config, cipher, "/inventory", b"not-a-fernet-token", sessions, log)
        assert rows(log) == [{"command": "whoami", "output": ""}]
        encrypted_post(minimal_config, cipher, "/inventory", "root\n", sessions, log)

        assert rows(log) == [{"command": "whoami", "output": "root\n"}]

    def test_failed_cwd_post_does_not_blank_active_cwd_or_insert_a_row(
        self, minimal_config, cipher, sessions, log
    ):
        sessions.register_client("user@host@1")
        sessions.active_session_id = 1
        sessions.active_cwd = "/home/user"

        post(minimal_config, cipher, "/title", b"not-a-fernet-token", sessions, log)

        assert sessions.active_cwd == "/home/user"
        assert rows(log) == []

    def test_failed_cwd_post_with_cd_pending_does_not_close_or_blank(
        self, minimal_config, cipher, sessions, log
    ):
        sessions.register_client("user@host@1")
        sessions.active_session_id = 1
        sessions.active_cwd = "/home/user"
        log.log_command(1, "cd /tmp")

        post(minimal_config, cipher, "/title", b"not-a-fernet-token", sessions, log)

        assert sessions.active_cwd == "/home/user"
        assert rows(log) == [{"command": "cd /tmp", "output": ""}]
        encrypted_post(minimal_config, cipher, "/title", "/tmp", sessions, log)
        assert sessions.active_cwd == "/tmp"
        assert rows(log) == [{"command": "cd /tmp", "output": "/tmp"}]

    def test_missing_content_length_is_not_recorded(
        self, minimal_config, cipher, sessions, log
    ):
        h = make_post_handler(
            minimal_config, cipher, "/inventory", b"", sessions, log, headers={}
        )
        h.do_POST()
        assert rows(log) == []

    def test_undecryptable_body_returns_none(
        self, minimal_config, cipher, sessions, log
    ):
        h = make_post_handler(
            minimal_config, cipher, "/inventory", b"not-a-fernet-token", sessions, log
        )
        assert h._handle_post_data("response") is None

    def test_successful_empty_plaintext_is_not_a_failed_post(
        self, minimal_config, cipher, sessions, log
    ):
        token = cipher.encrypt(b"").decode()
        body = f"index={quote(token, safe='')}".encode()
        h = make_post_handler(
            minimal_config, cipher, "/inventory", body, sessions, log
        )
        assert h._handle_post_data("response") == ""

    def test_successful_empty_plaintext_still_reaches_the_logger(
        self, minimal_config, cipher, sessions, log
    ):
        """`true` and similar commands decrypt to "": that is a result, not a failure."""
        sessions.register_client("user@host@1")
        sessions.active_session_id = 1
        log.log_command(1, "true")
        seen: list[str] = []
        original = sessions.record_output

        def capture(output, session_id=None):
            seen.append(output)
            return original(output, session_id)

        sessions.record_output = capture
        encrypted_post(minimal_config, cipher, "/inventory", "", sessions, log)
        assert seen == [""]


class TestRecordOutputRefusesEmpty:
    def test_empty_output_does_not_insert_a_row(self, sessions, log):
        sessions.register_client("user@host@1")
        assert sessions.record_output("") is None
        assert rows(log) == []

    def test_empty_output_does_not_close_an_unanswered_command(self, sessions, log):
        sessions.register_client("user@host@1")
        log.log_command(1, "whoami")
        assert sessions.record_output("") is None
        sessions.record_output("root\n")
        assert rows(log) == [{"command": "whoami", "output": "root\n"}]

    def test_websocket_path_also_ignores_empty_output(self, sessions, log):
        sessions.register_client("user@host@1")
        assert sessions.record_output("", session_id=1) is None
        assert rows(log) == []
