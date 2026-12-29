"""URI building, header rotation and profile loading."""

import pathlib

import pytest

from config import ConfigError, load_config
from config.profile_handler import (
    build_request_headers,
    build_response_headers,
    build_server_response,
    build_uri,
    load_profile,
    resolve_profile_name,
)

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent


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


class TestResponseShaping:
    """#121: profiles shape server replies as well as client requests."""

    def test_no_profile_has_no_headers(self):
        assert build_response_headers(None, "response") == {}

    def test_profile_supplies_response_headers(self):
        profile = load_profile("jquery_cdn")
        headers = build_response_headers(profile, "response", load_config())
        assert headers["Content-Type"] == "application/json"

    def test_default_response_used_for_unknown_path(self):
        profile = load_profile("jquery_cdn")
        headers = build_response_headers(profile, None, load_config())
        assert "text/html" in headers["Content-Type"]

    def test_content_type_falls_back_to_request_header(self):
        """Older custom profiles without response_headers still get a Content-Type."""
        profile = {
            "http": {
                "response": {
                    "headers": {"Content-Type": "application/json", "Accept": "*/*"}
                }
            }
        }
        headers = build_response_headers(profile, "response")
        assert headers == {"Content-Type": "application/json"}

    def test_success_status_and_decoy_body_come_from_profile(self):
        profile = load_profile("jquery_cdn")
        status, headers, body = build_server_response(
            profile, "response", code=200
        )
        assert status == 200
        assert headers["Content-Type"] == "application/json"
        assert body == b'{"status":"ok"}'

    def test_protocol_body_wins_over_decoy_body(self):
        profile = load_profile("jquery_cdn")
        status, headers, body = build_server_response(
            profile, "request", code=200, body=b"fernet-token"
        )
        assert status == 200
        assert headers["Content-Type"].startswith("application/javascript")
        assert body == b"fernet-token"

    def test_error_status_is_never_rewritten(self):
        profile = load_profile("jquery_cdn")
        status, headers, body = build_server_response(
            profile, "response", code=413
        )
        assert status == 413
        assert headers["Content-Type"] == "application/json"

    def test_unknown_path_uses_default_response_block(self):
        profile = load_profile("jquery_cdn")
        status, headers, body = build_server_response(
            profile, None, code=404
        )
        assert status == 404
        assert "text/html" in headers["Content-Type"]
        assert b"404 Not Found" in body

    @pytest.mark.parametrize("name", ["jquery_cdn", "amazon_cdn"])
    def test_bundled_profiles_shape_every_response(self, name):
        profile = load_profile(name)
        for request_type in (
            "request",
            "file_request",
            "file_upload",
            "response",
            "cwd_response",
            None,
        ):
            status, headers, body = build_server_response(
                profile, request_type, code=200 if request_type else 404
            )
            assert headers.get("Content-Type"), request_type
            if request_type != "file_request":
                assert body, request_type


class TestProfileDataBlockStaysRemoved:
    """#82: the `data:` block was two keys nothing read, so it was deleted.

    It sat in `jquery_cdn.yaml`, the file `README.md` tells a reader to copy, and
    promised header/Cookie data hiding that no code implemented. A reader cannot
    tell a working knob from a decorative one, which is why this is pinned rather
    than merely removed — the keys are the kind that come back by reflex.
    """

    KEYS = ("hide_in_headers", "hide_in_cookies")
    PROFILES = sorted(p.stem for p in (REPO_ROOT / "config" / "profiles").glob("*.yaml"))

    @pytest.mark.parametrize("name", PROFILES)
    def test_no_bundled_profile_has_a_data_block(self, name):
        assert "data" not in load_profile(name)

    @pytest.mark.parametrize("name", PROFILES)
    def test_the_keys_appear_nowhere_in_the_yaml(self, name):
        """A re-add must fail wherever it lands, not only under a `data:` section."""
        text = (REPO_ROOT / "config" / "profiles" / f"{name}.yaml").read_text(encoding="utf-8")
        assert not [k for k in self.KEYS if k in text]

    def test_no_shipping_module_reads_the_keys(self):
        """If someone wires it up later, that must arrive with a real test, not a key.

        Scoped to the shipping tree (`c2/`, `config/`, the entry points) — this test
        has to name the keys to look for them, so including `tests/` would match itself.
        """
        shipping = [p for sub in ("c2", "config", "payloads") for p in (REPO_ROOT / sub).rglob("*.py")]
        shipping += [REPO_ROOT / n for n in ("run_server.py", "run_client.py", "generate_payload.py")]
        offenders = []
        for path in shipping:
            text = path.read_text(encoding="utf-8", errors="ignore")
            hit = [k for k in self.KEYS if k in text]
            if hit:
                offenders.append(f"{path}: {hit}")
        assert not offenders, offenders
