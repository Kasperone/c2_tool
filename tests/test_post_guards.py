"""Guards on the POST path (`/inventory`, `/title`).

`do_PUT` was hardened in #47/#51; `do_POST` is the endpoint every implant result
travels on and got none of the same checks. These pin the four failures: an
unparseable Content-Length must be 400, an oversized one 413 before the body is
read, invalid UTF-8 400, and an undecryptable body must not answer 200.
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


def make(minimal_config, cipher, body=b"", content_length="auto",
         max_bytes="unset", path="/inventory"):
    cfg = minimal_config
    if max_bytes != "unset":
        cfg._data["server"]["max_upload_bytes"] = max_bytes

    h = object.__new__(C2Handler)
    h.path = path
    h.config = cfg
    h.profile = None
    h.session_mgr = SessionManager()
    h.activity_log = None
    h.rfile = io.BytesIO(body)
    h.wfile = io.BytesIO()
    h.client_address = ("127.0.0.1", 12345)
    h.headers = {}
    if content_length == "auto":
        content_length = str(len(body))
    if content_length is not None:
        h.headers["Content-Length"] = content_length
    h._cipher = cipher
    h.status = None

    def send_response(code, message=None):
        h.status = code

    h.send_response = send_response
    h.end_headers = lambda: None
    return h


def valid_body(cipher, text="hello\n"):
    token = cipher.encrypt(text.encode()).decode()
    return f"index={quote(token, safe='')}".encode()


class TestPostContentLength:
    def test_missing_content_length_is_400(self, minimal_config, cipher):
        h = make(minimal_config, cipher, body=b"x", content_length=None)
        C2Handler.do_POST(h)
        assert h.status == 400

    def test_non_numeric_content_length_is_400(self, minimal_config, cipher):
        h = make(minimal_config, cipher, body=b"x", content_length="abc")
        C2Handler.do_POST(h)
        assert h.status == 400

    def test_negative_content_length_is_400(self, minimal_config, cipher):
        h = make(minimal_config, cipher, body=b"x", content_length="-5")
        C2Handler.do_POST(h)
        assert h.status == 400

    def test_oversized_body_is_413_before_reading(self, minimal_config, cipher):
        h = make(minimal_config, cipher, body=b"", content_length="9999999999")
        C2Handler.do_POST(h)
        assert h.status == 413

    def test_body_is_not_consumed_when_refused(self, minimal_config, cipher):
        h = make(minimal_config, cipher, body=b"1234567890",
                 content_length="9999999999")
        C2Handler.do_POST(h)
        assert h.rfile.tell() == 0

    def test_one_over_the_limit_is_refused(self, minimal_config, cipher):
        body = valid_body(cipher)
        h = make(minimal_config, cipher, body=body,
                 content_length=str(len(body)), max_bytes=len(body) - 1)
        C2Handler.do_POST(h)
        assert h.status == 413

    def test_at_the_limit_is_allowed(self, minimal_config, cipher):
        body = valid_body(cipher)
        h = make(minimal_config, cipher, body=body,
                 content_length=str(len(body)), max_bytes=len(body))
        C2Handler.do_POST(h)
        assert h.status == 200

    def test_zero_means_unlimited(self, minimal_config, cipher):
        # A tiny valid body would still 200 under the default cap, so declare a
        # length the cap would refuse. 0 must let the read proceed; the short
        # body then fails to decrypt rather than returning 413.
        h = make(minimal_config, cipher, body=b"short",
                 content_length="100000000", max_bytes=0)
        C2Handler.do_POST(h)
        assert h.status != 413
        assert h.rfile.tell() == 5

    def test_body_is_not_consumed_when_content_length_is_bad(self, minimal_config, cipher):
        h = make(minimal_config, cipher, body=b"x", content_length="abc")
        C2Handler.do_POST(h)
        assert h.rfile.tell() == 0


class TestPostBodyGuards:
    def test_bad_utf8_is_400(self, minimal_config, cipher):
        h = make(minimal_config, cipher, body=b"\xff\xfe")
        C2Handler.do_POST(h)
        assert h.status == 400

    def test_undecryptable_body_is_not_200(self, minimal_config, cipher):
        h = make(minimal_config, cipher, body=b"not-a-fernet-token")
        C2Handler.do_POST(h)
        assert h.status == 400

    def test_valid_body_returns_200_and_output(self, minimal_config, cipher, monkeypatch):
        seen: list[str] = []
        monkeypatch.setattr("c2.server.console.say", lambda message="": seen.append(message))
        h = make(minimal_config, cipher, body=valid_body(cipher, "root\n"))
        C2Handler.do_POST(h)
        assert h.status == 200
        assert "root\n" in seen


class TestCwdPostGuards:
    """`/title` shares `_handle_post_data`, so the same refusals must apply."""

    def test_non_numeric_content_length_is_400(self, minimal_config, cipher):
        h = make(minimal_config, cipher, body=b"x", content_length="abc",
                 path="/title")
        C2Handler.do_POST(h)
        assert h.status == 400
        assert h.rfile.tell() == 0

    def test_oversized_body_is_413_before_reading(self, minimal_config, cipher):
        h = make(minimal_config, cipher, body=b"1234567890",
                 content_length="9999999999", path="/title")
        C2Handler.do_POST(h)
        assert h.status == 413
        assert h.rfile.tell() == 0

    def test_bad_utf8_is_400(self, minimal_config, cipher):
        h = make(minimal_config, cipher, body=b"\xff\xfe", path="/title")
        C2Handler.do_POST(h)
        assert h.status == 400

    def test_undecryptable_body_is_not_200(self, minimal_config, cipher):
        h = make(minimal_config, cipher, body=b"not-a-fernet-token", path="/title")
        C2Handler.do_POST(h)
        assert h.status == 400

    def test_valid_body_returns_200(self, minimal_config, cipher):
        h = make(minimal_config, cipher, body=valid_body(cipher, "/tmp"),
                 path="/title")
        C2Handler.do_POST(h)
        assert h.status == 200
        assert h.session_mgr.active_cwd == "/tmp"
