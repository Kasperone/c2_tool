"""URI building, header rotation and profile loading."""

import ast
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


class TestEveryProfileKeyHasAReader:
    """#124: a profile key nobody reads is a decoy in the file operators copy.

    `method:` sat under every request block and no Python file read it: the
    client hardcoded the verb and the server routed by `do_GET`/`do_POST`/
    `do_PUT`, so editing it changed nothing. The guard collects every config
    key in the shipped profiles (skipping header names, which are free-form)
    and requires each one to be in the live profile contract — keys the
    profile readers actually load — or to be documented metadata. Matching
    any string literal in the tree is not enough: `"data"` and `"proxy"`
    already appear in shipping code for unrelated reasons, so a re-added
    unread key with one of those names would otherwise pass.
    """

    # Keys `profile_handler`, the handler, the client and `run_server` read
    # from a loaded profile. Header *names* are free-form and skipped.
    LIVE_KEYS = {
        "profile",
        "name",
        "http",
        "request",
        "file_request",
        "file_upload",
        "response",
        "cwd_response",
        "uri_pattern",
        "uri_random_suffix",
        "headers",
        "user_agent_rotation",
        "accept_language_rotation",
        "referer_rotation",
        "enabled",
        "list",
        "post_key",
        "response_status",
        "response_headers",
        "response_body",
        "default_response",
    }
    METADATA_KEYS = {"description"}
    PROFILE_READERS = (
        REPO_ROOT / "config" / "profile_handler.py",
        REPO_ROOT / "c2" / "client" / "client.py",
        REPO_ROOT / "c2" / "server" / "handler.py",
        REPO_ROOT / "c2" / "server" / "server.py",
    )
    PROFILES = sorted(p.stem for p in (REPO_ROOT / "config" / "profiles").glob("*.yaml"))

    @staticmethod
    def _collect_keys(node, keys):
        if isinstance(node, dict):
            for key, value in node.items():
                keys.add(key)
                if key in ("headers", "response_headers"):
                    continue
                TestEveryProfileKeyHasAReader._collect_keys(value, keys)
        elif isinstance(node, list):
            for item in node:
                TestEveryProfileKeyHasAReader._collect_keys(item, keys)

    @staticmethod
    def _has_key(node, target):
        if isinstance(node, dict):
            for key, value in node.items():
                if key == target:
                    return True
                if key in ("headers", "response_headers"):
                    continue
                if TestEveryProfileKeyHasAReader._has_key(value, target):
                    return True
            return False
        if isinstance(node, list):
            return any(
                TestEveryProfileKeyHasAReader._has_key(item, target) for item in node
            )
        return False

    @classmethod
    def _string_literals_in_profile_readers(cls):
        literals = set()
        for path in cls.PROFILE_READERS:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="ignore"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Constant) and isinstance(node.value, str):
                    literals.add(node.value)
        return literals

    @pytest.mark.parametrize("name", PROFILES)
    def test_every_key_is_in_the_live_profile_contract(self, name):
        keys = set()
        self._collect_keys(load_profile(name), keys)
        unread = sorted(keys - self.LIVE_KEYS - self.METADATA_KEYS)
        assert not unread, (
            f"profile {name!r} has keys outside the live contract: {unread}. "
            "Wire them up with a real test or delete them."
        )

    def test_live_keys_still_appear_in_profile_readers(self):
        """The allow-list cannot rot: dropping a reader must fail here too."""
        literals = self._string_literals_in_profile_readers()
        missing = sorted(key for key in self.LIVE_KEYS if key not in literals)
        assert not missing, (
            f"live profile keys no longer named by a profile reader: {missing}"
        )

    @pytest.mark.parametrize("name", PROFILES)
    def test_method_key_stays_removed(self, name):
        assert not self._has_key(load_profile(name), "method")

    def test_no_profile_reader_loads_method(self):
        literals = self._string_literals_in_profile_readers()
        assert "method" not in literals
