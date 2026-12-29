"""Profile-driven response shaping on the server (#121).

With a profile active every reply — command poll, file download, upload, result
POST, even an unknown path — carries the profile's response status, headers and
(where the protocol has no payload of its own) a decoy body, plus Content-Length.
Without a profile the handler keeps its bare status-only replies.
"""
import io
from urllib.parse import quote

import pytest

from c2.crypto.encryption import create_cipher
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
def profile():
    from config.profile_handler import load_profile

    return load_profile("jquery_cdn")


def make(minimal_config, cipher, profile, path, body=b"", headers=None):
    h = object.__new__(C2Handler)
    h.path = path
    h.config = minimal_config
    h.profile = profile
    h.session_mgr = SessionManager()
    h.activity_log = None
    h._cipher = cipher
    h.rfile = io.BytesIO(body)
    h.wfile = io.BytesIO()
    h.client_address = ("127.0.0.1", 12345)
    h.headers = dict(headers or {"Content-Length": str(len(body))})
    h.status = None
    h.response_headers = {}

    def send_response(code, message=None):
        h.status = code

    def send_header(key, value):
        h.response_headers[key] = value

    h.send_response = send_response
    h.send_header = send_header
    h.end_headers = lambda: None
    return h


def encrypted_identity(cipher):
    token = cipher.encrypt(b"user@host@1").decode()
    return f"/ajax/libs/jquery/3.7.1/jquery.min.js?data={quote(token, safe='')}"


def valid_post_body(cipher, message="root\n"):
    token = cipher.encrypt(message.encode()).decode()
    return f"data={quote(token, safe='')}".encode()


class TestShapedReplies:
    def test_unknown_path_gets_profile_404_headers_and_body(
        self, minimal_config, cipher, profile
    ):
        h = make(minimal_config, cipher, profile, "/wp-login.php")
        h.do_GET()
        assert h.status == 404
        assert "text/html" in h.response_headers["Content-Type"]
        assert int(h.response_headers["Content-Length"]) == len(h.wfile.getvalue())
        assert b"404 Not Found" in h.wfile.getvalue()

    def test_poll_with_command_keeps_encrypted_body_and_adds_headers(
        self, minimal_config, cipher, profile
    ):
        h = make(minimal_config, cipher, profile, encrypted_identity(cipher))
        h.session_mgr.register_client("user@host@1")
        h.session_mgr.active_session_id = 1
        h.session_mgr.queue_command("whoami")
        h.do_GET()
        assert h.status == 200
        assert h.response_headers["Content-Type"].startswith("application/javascript")
        payload = h.wfile.getvalue()
        assert int(h.response_headers["Content-Length"]) == len(payload)
        assert cipher.decrypt(payload).decode() == "whoami"

    def test_poll_without_command_gets_shaped_404(self, minimal_config, cipher, profile):
        h = make(minimal_config, cipher, profile, encrypted_identity(cipher))
        h.session_mgr.register_client("user@host@1")
        h.session_mgr.active_session_id = 1
        h.do_GET()
        assert h.status == 404
        assert h.response_headers["Content-Type"].startswith("application/javascript")
        assert h.wfile.getvalue() == b"/* 404 Not Found */"

    def test_post_output_success_gets_shaped_body_and_headers(
        self, minimal_config, cipher, profile
    ):
        h = make(
            minimal_config,
            cipher,
            profile,
            "/api/v1/telemetry",
            body=valid_post_body(cipher),
        )
        h.do_POST()
        assert h.status == 200
        assert h.response_headers["Content-Type"] == "application/json"
        assert h.response_headers["Content-Length"] == str(len(b'{"status":"ok"}'))
        assert h.wfile.getvalue() == b'{"status":"ok"}'

    def test_upload_success_gets_shaped_body_and_headers(
        self, minimal_config, cipher, profile, tmp_path
    ):
        minimal_config.set("server.storage_dir", str(tmp_path))
        name = quote(cipher.encrypt(b"notes.txt").decode(), safe="")
        body = cipher.encrypt(b"x")
        h = make(
            minimal_config,
            cipher,
            profile,
            f"/api/v1/upload/{name}",
            body=body,
            headers={"Content-Length": str(len(body))},
        )
        h.do_PUT()
        assert h.status == 200
        assert h.response_headers["Content-Type"] == "application/json"
        assert h.wfile.getvalue() == b'{"status":"ok"}'

    def test_bad_poll_is_400_with_profile_headers(self, minimal_config, cipher, profile):
        h = make(minimal_config, cipher, profile, "/ajax/libs/jquery/3.7.1/jquery.min.js?data=bogus")
        h.do_GET()
        assert h.status == 400
        assert h.response_headers["Content-Type"].startswith("application/javascript")
        assert b"404 Not Found" in h.wfile.getvalue()

    def test_no_profile_keeps_bare_status_only_reply(
        self, minimal_config, cipher
    ):
        h = make(minimal_config, cipher, None, "/wp-login.php")
        h.do_GET()
        assert h.status == 404
        assert h.response_headers == {}
        assert h.wfile.getvalue() == b""
