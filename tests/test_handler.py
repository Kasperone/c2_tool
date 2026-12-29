"""C2Handler routing and data extraction.

These use a real C2Handler instance created without its socket __init__: the
units under test are the pure helpers that once decided a percent-encoded
Fernet token was undecryptable.
"""
from urllib.parse import quote

import pytest

from c2.crypto.encryption import create_cipher
from c2.server.handler import C2Handler


@pytest.fixture(autouse=True)
def _reset_uri_map():
    """uri_map is a class attribute built once; reset it between tests."""
    C2Handler.uri_map = None
    yield
    C2Handler.uri_map = None


def make_handler(path, config, profile=None) -> C2Handler:
    """A C2Handler with only the attributes the routing helpers read."""
    handler = object.__new__(C2Handler)
    handler.path = path
    handler.config = config
    handler.profile = profile
    return handler


class TestStaticRouting:
    def test_extracts_after_prefix(self, minimal_config):
        assert make_handler("/book?isbn=TOKEN", minimal_config)._extract_data_from_path("request") == "TOKEN"

    def test_matches_request_path(self, minimal_config):
        assert make_handler("/book?isbn=T", minimal_config)._match_path("request")
        assert not make_handler("/nope", minimal_config)._match_path("request")

    def test_each_endpoint_has_its_own_prefix(self, minimal_config):
        for path, key in [
            ("/book?isbn=T", "request"),
            ("/author?name=T", "file_request"),
            ("/reviews/T", "file_upload"),
            ("/inventory", "response"),
            ("/title", "cwd_response"),
        ]:
            assert make_handler(path, minimal_config)._match_path(key), path


class TestPercentDecoding:
    def test_quoted_token_is_decoded(self, minimal_config):
        cipher = create_cipher("test-key")
        token = cipher.encrypt(b"user@host@1").decode()
        handler = make_handler(f"/book?isbn={quote(token, safe='')}", minimal_config)
        extracted = handler._extract_data_from_path("request")
        assert extracted == token
        assert cipher.decrypt(extracted.encode()) == b"user@host@1"

    def test_unquoted_token_is_unchanged(self, minimal_config):
        handler = make_handler("/book?isbn=abcDEF123-_", minimal_config)
        assert handler._extract_data_from_path("request") == "abcDEF123-_"

    def test_plus_sign_survives(self, minimal_config):
        # Fernet tokens are urlsafe-base64, but a '+' must not become a space.
        handler = make_handler("/book?isbn=a%2Bb", minimal_config)
        assert handler._extract_data_from_path("request") == "a+b"


class TestProfileRouting:
    def test_uri_map_built_from_profile(self, minimal_config):
        from config.profile_handler import load_profile

        profile = load_profile("jquery_cdn")
        handler = make_handler(
            "/ajax/libs/jquery/3.7.1/jquery.min.js?v=abc&data=TOK", minimal_config, profile
        )
        assert handler._match_path("request")
        assert handler._extract_data_from_path("request") == "TOK"

    def test_data_param_wins_over_path_stripping(self, minimal_config):
        from config.profile_handler import load_profile

        profile = load_profile("jquery_cdn")
        handler = make_handler(
            "/ajax/libs/jquery/3.7.1/jquery.min.js?v=x&data=REAL", minimal_config, profile
        )
        assert handler._extract_data_from_path("request") == "REAL"

    def test_profile_path_decodes_quoted_value(self, minimal_config):
        from config.profile_handler import load_profile

        profile = load_profile("jquery_cdn")
        handler = make_handler(
            f"/ajax/libs/jquery/3.7.1/jquery.min.js?data={quote('a=b', safe='')}",
            minimal_config,
            profile,
        )
        assert handler._extract_data_from_path("request") == "a=b"

    def test_uri_map_resets_between_starts(self, minimal_config):
        C2Handler.uri_map = {"stale": "/x"}
        C2Handler.uri_map = None  # what run_server() does on each start
        handler = make_handler("/book?isbn=T", minimal_config)
        handler._init_uri_map()
        assert "request" in C2Handler.uri_map
        assert "stale" not in C2Handler.uri_map


@pytest.mark.parametrize(
    "path",
    ["/", "/book", "/book?isbn=", "/author", "/reviews/", "/unknown/path?x=1"],
)
def test_odd_paths_do_not_raise(path, minimal_config):
    handler = make_handler(path, minimal_config)
    # None of these should blow up; do_GET answers 400/404 for them.
    handler._extract_data_from_path("request")


class TestClientKillDropsTheSession:
    """`client kill` used to pop the name only, leaving a half-dead session (#40).

    `last_seen` and any queued commands survived, so the id still appeared in
    `sessions` (with a stale age) and could be re-selected and queued into.
    """

    def _drive(self, minimal_config, sessions, cipher, command):
        import io
        from urllib.parse import quote

        from c2.server.handler import C2Handler as Handler

        Handler.uri_map = None
        token = cipher.encrypt(b"user@host@1").decode()
        h = object.__new__(Handler)
        h.path = f"/book?isbn={quote(token, safe='')}"
        h.config = minimal_config
        h.profile = None
        h.session_mgr = sessions
        h.activity_log = None
        h._cipher = cipher
        h.wfile = io.BytesIO()
        h.status = None

        def send_response(code, message=None):
            h.status = code

        h.send_response = send_response
        h.end_headers = lambda: None
        sessions.register_client("user@host@1")
        sessions.active_session_id = 1
        if command is not None:
            sessions.queue_command(command)
        h.do_GET()
        Handler.uri_map = None
        return h

    def test_kill_removes_the_whole_session_record(self, minimal_config):
        from c2.crypto.encryption import create_cipher
        from c2.server.sessions import SessionManager

        sessions = SessionManager()
        self._drive(minimal_config, sessions, create_cipher("test-key"), "client kill")
        assert sessions.sessions == {}
        assert sessions.last_seen == {}
        assert sessions.pending_commands == {}

    def test_an_ordinary_command_leaves_the_session_registered(self, minimal_config):
        from c2.crypto.encryption import create_cipher
        from c2.server.sessions import SessionManager

        sessions = SessionManager()
        self._drive(minimal_config, sessions, create_cipher("test-key"), "whoami")
        assert list(sessions.sessions) == [1]
        assert sessions.last_seen


class TestUnimplementedMethods:
    """#139: unimplemented methods must not leak a 501 page or an access log.

    `log_request()` suppressed the GET/POST/PUT log line, but the stdlib's
    fallback for a missing `do_<METHOD>` calls `send_error(501)` → `log_error()`
    → `log_message()`, which was not overridden. A scanner sending HEAD or
    OPTIONS got an HTML error page and a stderr line the protocol paths never
    emit.
    """

    def _make(self, minimal_config, method="HEAD", path="/"):
        import io

        h = object.__new__(C2Handler)
        h.path = path
        h.config = minimal_config
        h.profile = None
        h.client_address = ("127.0.0.1", 12345)
        h.wfile = io.BytesIO()
        h.command = method
        h.status = None

        def send_response(code, message=None):
            h.status = code

        h.send_response = send_response
        h.send_header = lambda key, value: None
        h.end_headers = lambda: None
        return h

    def test_log_message_writes_nothing(self, capsys):
        C2Handler.log_message(object.__new__(C2Handler), "code %d, message %s", 501, "Unsupported method ('HEAD')")
        assert capsys.readouterr().err == ""

    @pytest.mark.parametrize("method", ["HEAD", "OPTIONS", "DELETE", "PATCH", "TRACE", "CONNECT"])
    def test_unimplemented_method_is_a_quiet_404(self, minimal_config, method):
        h = self._make(minimal_config, method)
        getattr(C2Handler, f"do_{method}")(h)
        assert h.status == 404
        # No stdlib 501 HTML page, and no body at all for HEAD.
        assert h.wfile.getvalue() == b""


class TestKeyMismatchWarning:
    """#140: a wrong encryption.key is named, once per source, not re-dumped.

    The old line repeated the full query string (the Fernet token) on every
    failed beacon and never said which knob was wrong. The server now names
    `encryption.key` like the client does, and says it once per source address.
    """

    def _drive(self, minimal_config, addr="127.0.0.1"):
        import io

        h = object.__new__(C2Handler)
        h.path = "/book?isbn=not-a-valid-token"
        h.config = minimal_config
        h.profile = None
        h.client_address = (addr, 12345)
        h.wfile = io.BytesIO()
        h.status = None

        def send_response(code, message=None):
            h.status = code

        h.send_response = send_response
        h.send_header = lambda key, value: None
        h.end_headers = lambda: None
        return h

    def test_bad_key_names_the_cause_and_not_the_token(self, minimal_config, capsys):
        C2Handler._warned_bad_key = set()
        h = self._drive(minimal_config)
        C2Handler._handle_cmd_request(h)
        out = capsys.readouterr().out
        assert h.status == 400
        assert "encryption.key" in out
        assert "not-a-valid-token" not in out

    def test_bad_key_is_warned_once_per_source(self, minimal_config, capsys):
        C2Handler._warned_bad_key = set()
        C2Handler._handle_cmd_request(self._drive(minimal_config))
        capsys.readouterr()
        C2Handler._handle_cmd_request(self._drive(minimal_config))
        assert capsys.readouterr().out == ""

    def test_roadmap_no_longer_claims_a_hang(self):
        import pathlib

        text = (
            pathlib.Path(__file__).resolve().parent.parent / "FEATURE_ROADMAP.md"
        ).read_text(encoding="utf-8")
        assert "look like a hang" not in text
        assert "encryption.key" in text

