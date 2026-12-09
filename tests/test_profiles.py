"""URI building, header rotation and profile loading."""
import os

import pytest

from config import ConfigError, load_config
from config.profile_handler import (
    build_request_headers,
    build_uri,
    load_profile,
    resolve_profile_name,
)


class TestBuildUriWithoutProfile:
    def test_uses_config_paths(self, minimal_config):
        assert build_uri(None, "request", None, minimal_config) == "/book?isbn="
        assert build_uri(None, "response", None, minimal_config) == "/inventory"
        assert build_uri(None, "cwd_response", None, minimal_config) == "/title"
        assert build_uri(None, "file_upload", None, minimal_config) == "/reviews"

    def test_appends_quoted_data(self, minimal_config):
        uri = build_uri(None, "request", "a+b/c=", minimal_config)
        assert uri.startswith("/book?isbn=")
        # quote(safe='') percent-encodes everything including + / =
        assert uri == "/book?isbn=a%2Bb%2Fc%3D"

    def test_unknown_request_type_falls_back(self, minimal_config):
        assert build_uri(None, "nope", None, minimal_config) == "/"


class TestBuildUriWithProfile:
    def test_uses_profile_pattern(self, minimal_config):
        profile = load_profile("jquery_cdn")
        uri = build_uri(profile, "request", None, minimal_config)
        assert uri.startswith("/ajax/libs/jquery/3.7.1/jquery.min.js")
        assert "?v=" in uri

    def test_appends_data_after_random_suffix(self, minimal_config):
        profile = load_profile("jquery_cdn")
        uri = build_uri(profile, "request", "TOKEN", minimal_config)
        assert "&data=TOKEN" in uri

    def test_random_suffix_varies(self, minimal_config):
        profile = load_profile("jquery_cdn")
        seen = {build_uri(profile, "request", None, minimal_config) for _ in range(20)}
        assert len(seen) > 1

    def test_response_path_has_no_data_append(self, minimal_config):
        profile = load_profile("jquery_cdn")
        assert build_uri(profile, "response", None, minimal_config) == "/api/v1/telemetry"


class TestBuildHeaders:
    def test_no_profile_uses_config_user_agent(self, minimal_config):
        headers = build_request_headers(None, "request", minimal_config)
        assert headers == {"User-Agent": "Mozilla/5.0 (test)"}

    def test_profile_supplies_headers(self, minimal_config):
        profile = load_profile("jquery_cdn")
        headers = build_request_headers(profile, "request", minimal_config)
        assert "User-Agent" in headers
        assert "Accept-Language" in headers

    def test_user_agent_rotates(self, minimal_config):
        profile = load_profile("jquery_cdn")
        seen = {build_request_headers(profile, "request", minimal_config)["User-Agent"] for _ in range(30)}
        assert len(seen) > 1


class TestProfileResolution:
    def test_cli_flag_wins(self, minimal_config, monkeypatch):
        monkeypatch.setenv("C2_PROFILE", "amazon_cdn")
        assert resolve_profile_name("jquery_cdn", minimal_config) == "jquery_cdn"

    def test_env_wins_over_config(self, monkeypatch):
        monkeypatch.setenv("C2_PROFILE", "amazon_cdn")
        cfg = load_config()
        assert resolve_profile_name(None, cfg) == "amazon_cdn"

    def test_config_used_when_no_flag_or_env(self, monkeypatch):
        monkeypatch.delenv("C2_PROFILE", raising=False)
        assert resolve_profile_name(None, load_config()) is None

    def test_unknown_profile_lists_available(self):
        with pytest.raises(ConfigError, match="available:"):
            load_profile("does_not_exist")


class TestProfileFiles:
    @pytest.mark.parametrize("name", ["jquery_cdn", "amazon_cdn"])
    def test_bundled_profiles_load(self, name):
        profile = load_profile(name)
        assert profile is not None
        assert "http" in profile
        for request_type in ("request", "file_request", "file_upload", "response", "cwd_response"):
            assert profile["http"][request_type]["uri_pattern"]
