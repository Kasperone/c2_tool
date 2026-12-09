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
