"""Operator console authentication (#42): opt-in, console-only, no wire change.

The team server had no authentication at all — whatever stdin was attached could
queue commands for any implant. `operator_auth.enabled: true` now puts a token
check in front of the console.

Design decisions these tests pin:

- **Off by default.** With the block absent or disabled, `require_console_operator`
  returns None and the console behaves exactly as before, so a loopback study
  setup needs no token.
- **Console only.** Nothing in `c2/server/handler.py` or the client changes, so
  the wire format, paths and Fernet envelope are untouched. The implant channel
  still authenticates on `encryption.key` alone, and the docs say so.
- **Only the digest is stored.** The token is returned once at creation.
"""
import os

import pytest

from c2.server.operator_auth import (
    TOKEN_ENV_VAR,
    OperatorAuth,
    console_auth_enabled,
    create_operator,
    operator_db_path,
    require_console_operator,
)
from config import Config
from config.config import ConfigError


def make_config(tmp_path, enabled=True, token=None) -> Config:
    db = tmp_path / "operators.db"
    return Config(
        {
            "operator_auth": {
                "enabled": enabled,
                "database": str(db),
                "token": token,
            }
        }
    )


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    monkeypatch.delenv(TOKEN_ENV_VAR, raising=False)


class TestStorage:
    def test_token_is_returned_once_and_only_the_digest_is_stored(self, tmp_path):
        db = tmp_path / "operators.db"
        auth = OperatorAuth(str(db))
        token = auth.create_operator("alice")

        assert token and len(token) > 20
        import sqlite3

        conn = sqlite3.connect(db)
        stored = conn.execute("SELECT token_hash FROM operators WHERE username='alice'").fetchone()[0]
        conn.close()
        assert token not in stored
        assert stored == OperatorAuth._hash(token)

    def test_authenticate_accepts_the_right_token_and_rejects_others(self, tmp_path):
        auth = OperatorAuth(str(tmp_path / "o.db"))
        token = auth.create_operator("alice")
        assert auth.authenticate(token) == "alice"
        assert auth.authenticate(token + "x") is None
        assert auth.authenticate("") is None

    def test_authenticate_records_last_login(self, tmp_path):
        auth = OperatorAuth(str(tmp_path / "o.db"))
        token = auth.create_operator("alice")
        auth.authenticate(token)
        assert auth.list_operators()[0]["last_login"] is not None

    def test_duplicate_username_is_refused(self, tmp_path):
        auth = OperatorAuth(str(tmp_path / "o.db"))
        auth.create_operator("alice")
        with pytest.raises(ValueError):
            auth.create_operator("alice")

    def test_empty_username_is_refused(self, tmp_path):
        with pytest.raises(ValueError):
            OperatorAuth(str(tmp_path / "o.db")).create_operator("  ")

    def test_list_is_sorted_and_shows_no_tokens(self, tmp_path):
        auth = OperatorAuth(str(tmp_path / "o.db"))
        auth.create_operator("zed")
        auth.create_operator("alice")
        listed = auth.list_operators()
        assert [o["username"] for o in listed] == ["alice", "zed"]
        assert all(set(o) == {"username", "created_at", "last_login"} for o in listed)


class TestConfigPlumbing:
    def test_absent_block_means_disabled(self):
        from config import Config as Cfg

        assert console_auth_enabled(Cfg({})) is False

    def test_enabled_flag_is_read(self, tmp_path):
        assert console_auth_enabled(make_config(tmp_path, enabled=True)) is True
        assert console_auth_enabled(make_config(tmp_path, enabled=False)) is False

    def test_database_is_anchored_to_the_config_file(self, tmp_path):
        (tmp_path / "cfg").mkdir()
        path = tmp_path / "cfg" / "config.yaml"
        path.write_text("operator_auth:\n  enabled: false\n  database: operators.db\n")
        from config import load_config

        cfg = load_config(str(path))
        assert operator_db_path(cfg) == str(tmp_path / "cfg" / "operators.db")


class TestDisabledIsTheDefaultPath:
    def test_no_token_needed_when_disabled(self, tmp_path):
        assert require_console_operator(make_config(tmp_path, enabled=False)) is None

    def test_disabled_does_not_even_need_the_database(self, tmp_path):
        cfg = make_config(tmp_path, enabled=False)
        assert not os.path.isfile(operator_db_path(cfg))
        assert require_console_operator(cfg) is None


class TestEnabled:
    def test_valid_token_returns_the_username(self, tmp_path):
        cfg = make_config(tmp_path)
        token = create_operator(cfg, "alice")
        assert require_console_operator(cfg, token=token) == "alice"

    def test_wrong_token_is_refused(self, tmp_path):
        cfg = make_config(tmp_path)
        create_operator(cfg, "alice")
        with pytest.raises(ConfigError) as exc:
            require_console_operator(cfg, token="not-the-token")
        assert "rejected" in str(exc.value)

    def test_missing_database_names_the_command_that_fixes_it(self, tmp_path):
        cfg = make_config(tmp_path)
        with pytest.raises(ConfigError) as exc:
            require_console_operator(cfg, token="anything")
        message = str(exc.value)
        assert "--create-operator" in message
        assert str(tmp_path / "operators.db") in message

    def test_token_from_the_environment_is_accepted(self, tmp_path, monkeypatch):
        cfg = make_config(tmp_path)
        token = create_operator(cfg, "alice")
        monkeypatch.setenv(TOKEN_ENV_VAR, token)
        assert require_console_operator(cfg) == "alice"

    def test_explicit_token_beats_the_environment(self, tmp_path, monkeypatch):
        cfg = make_config(tmp_path)
        good = create_operator(cfg, "alice")
        monkeypatch.setenv(TOKEN_ENV_VAR, "wrong")
        assert require_console_operator(cfg, token=good) == "alice"

    def test_config_token_beats_the_environment(self, tmp_path, monkeypatch):
        cfg = make_config(tmp_path)
        token = create_operator(cfg, "alice")
        cfg._data["operator_auth"]["token"] = token
        monkeypatch.setenv(TOKEN_ENV_VAR, "wrong")
        assert require_console_operator(cfg) == "alice"

    def test_non_interactive_without_a_token_fails_rather_than_hanging(self, tmp_path):
        """A headless start with no token must fail; prompting would hang CI."""
        cfg = make_config(tmp_path)
        create_operator(cfg, "alice")
        with pytest.raises(ConfigError) as exc:
            require_console_operator(cfg, interactive=False)
        assert TOKEN_ENV_VAR in str(exc.value)

    def test_interactive_prompt_is_used_when_no_token_is_supplied(self, tmp_path, monkeypatch):
        import getpass

        cfg = make_config(tmp_path)
        token = create_operator(cfg, "alice")
        monkeypatch.setattr(getpass, "getpass", lambda prompt="": token)
        assert require_console_operator(cfg, interactive=True) == "alice"

    def test_prompt_hitting_eof_is_a_clean_error(self, tmp_path, monkeypatch):
        import getpass

        cfg = make_config(tmp_path)
        create_operator(cfg, "alice")

        def eof(prompt=""):
            raise EOFError

        monkeypatch.setattr(getpass, "getpass", eof)
        with pytest.raises(ConfigError):
            require_console_operator(cfg, interactive=True)


class TestCreateOperatorCli:
    def test_create_operator_writes_into_the_configured_database(self, tmp_path):
        cfg = make_config(tmp_path)
        token = create_operator(cfg, "bob")
        assert OperatorAuth(operator_db_path(cfg)).authenticate(token) == "bob"

    def test_create_operator_creates_the_parent_directory(self, tmp_path):
        cfg = Config({"operator_auth": {"enabled": True, "database": str(tmp_path / "nested" / "o.db")}})
        create_operator(cfg, "bob")
        assert os.path.isfile(tmp_path / "nested" / "o.db")


class TestNoWireChange:
    """The implant channel must be untouched by console authentication."""

    def test_handler_does_not_import_the_operator_auth_module(self):
        import ast
        import pathlib

        from c2.server import handler

        source = pathlib.Path(handler.__file__).read_text()
        imported = set()
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.ImportFrom):
                imported.add(node.module or "")
            elif isinstance(node, ast.Import):
                imported.update(a.name for a in node.names)
        assert not any("operator_auth" in name for name in imported), (
            "console auth must not reach the request handler: that is where the wire "
            "protocol would change"
        )

    def test_client_does_not_import_the_operator_auth_module(self):
        import pathlib

        from c2.client import client as client_mod

        source = pathlib.Path(client_mod.__file__).read_text()
        assert "operator_auth" not in source
