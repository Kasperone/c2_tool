"""The operator console: session commands must not shadow shell commands.

`kill` and `prune` are the session-lifecycle commands added for #40. The trap
they carry is that `kill 1234` is also a perfectly ordinary thing to type at an
implant, so the console may only claim a line when the argument really is a
session id; everything else has to be queued as a shell command as before.
"""
import builtins

import pytest

from c2.server.server import _auto_switch_quiet_seconds, _operator_loop
from c2.server.sessions import SessionManager


def feed(monkeypatch, lines):
    """Replace input() with a scripted stdin that ends in EOF."""
    scripted = iter(list(lines))

    def fake_input(prompt=""):
        try:
            return next(scripted)
        except StopIteration:
            raise EOFError from None

    monkeypatch.setattr(builtins, "input", fake_input)


def run_console(monkeypatch, capsys, session_mgr, lines, config):
    feed(monkeypatch, lines)
    closed = _operator_loop(config, session_mgr, None)
    return closed, capsys.readouterr().out


class TestKillCommand:
    def test_kill_drops_a_session(self, monkeypatch, capsys, minimal_config):
        mgr = SessionManager()
        mgr.register_client("a@h@1")
        mgr.register_client("b@h@2")
        _, out = run_console(monkeypatch, capsys, mgr, ["kill 2"], minimal_config)
        assert "Dropped session 2" in out
        assert 2 not in mgr.sessions

    def test_kill_unknown_id_is_queued_as_a_shell_command(self, monkeypatch, capsys, minimal_config):
        """`kill 4242` at a real implant must reach it, not vanish in the console."""
        mgr = SessionManager()
        mgr.register_client("a@h@1")
        _, out = run_console(monkeypatch, capsys, mgr, ["kill 4242"], minimal_config)
        assert "queued for session 1: kill 4242" in out
        assert mgr.dequeue_command() == "kill 4242"

    def test_kill_with_a_non_numeric_argument_is_queued(self, monkeypatch, capsys, minimal_config):
        mgr = SessionManager()
        mgr.register_client("a@h@1")
        _, out = run_console(monkeypatch, capsys, mgr, ["kill -9 $(pidof x)"], minimal_config)
        assert "queued for session 1: kill -9 $(pidof x)" in out

    def test_kill_usage_on_a_bare_word_is_still_queued(self, monkeypatch, capsys, minimal_config):
        """`kill` alone is a shell usage error; the implant should report it."""
        mgr = SessionManager()
        mgr.register_client("a@h@1")
        run_console(monkeypatch, capsys, mgr, ["kill"], minimal_config)
        assert mgr.dequeue_command() == "kill"

    def test_kill_reports_the_new_active_session(self, monkeypatch, capsys, minimal_config):
        mgr = SessionManager()
        mgr.register_client("a@h@1")
        mgr.register_client("b@h@2")
        mgr.active_session_id = 2
        _, out = run_console(monkeypatch, capsys, mgr, ["kill 2"], minimal_config)
        assert "Active session is now 1" in out

    def test_kill_of_the_last_session_says_so(self, monkeypatch, capsys, minimal_config):
        mgr = SessionManager()
        mgr.register_client("only@h@1")
        _, out = run_console(monkeypatch, capsys, mgr, ["kill 1"], minimal_config)
        assert "No sessions left" in out


class TestPruneCommand:
    def test_prune_reports_what_it_dropped(self, monkeypatch, capsys, minimal_config):
        mgr = SessionManager()
        mgr.register_client("stale@h@1")
        mgr.last_seen[1] -= 1000
        _, out = run_console(monkeypatch, capsys, mgr, ["prune"], minimal_config)
        assert "dropped 1: stale@h@1" in out
        assert mgr.sessions == {}

    def test_prune_accepts_an_explicit_threshold(self, monkeypatch, capsys, minimal_config):
        mgr = SessionManager()
        mgr.register_client("quiet@h@1")
        mgr.last_seen[1] -= 50
        _, out = run_console(monkeypatch, capsys, mgr, ["prune 10"], minimal_config)
        assert "dropped 1: quiet@h@1" in out

    def test_prune_says_when_there_is_nothing_to_do(self, monkeypatch, capsys, minimal_config):
        mgr = SessionManager()
        mgr.register_client("live@h@1")
        _, out = run_console(monkeypatch, capsys, mgr, ["prune"], minimal_config)
        assert "Nothing to prune" in out

    def test_prune_rejects_a_non_numeric_threshold(self, monkeypatch, capsys, minimal_config):
        mgr = SessionManager()
        mgr.register_client("live@h@1")
        _, out = run_console(monkeypatch, capsys, mgr, ["prune soon"], minimal_config)
        assert "Usage: prune [seconds]" in out
        assert list(mgr.sessions) == [1]

    def test_prune_rejects_a_negative_threshold(self, monkeypatch, capsys, minimal_config):
        mgr = SessionManager()
        mgr.register_client("live@h@1")
        _, out = run_console(monkeypatch, capsys, mgr, ["prune -5"], minimal_config)
        assert "Usage: prune [seconds]" in out

    def test_prune_of_everything_does_not_claim_a_new_active_session(
        self, monkeypatch, capsys, minimal_config
    ):
        """Removing the last session must not print "Active session is now 1"."""
        mgr = SessionManager()
        mgr.register_client("only@h@1")
        mgr.last_seen[1] -= 1000
        _, out = run_console(monkeypatch, capsys, mgr, ["prune"], minimal_config)
        assert "No sessions left" in out
        assert "Active session is now" not in out


class TestSessionsListing:
    def test_sessions_marks_the_active_one_and_shows_queued_work(
        self, monkeypatch, capsys, minimal_config
    ):
        mgr = SessionManager()
        mgr.register_client("a@h@1")
        mgr.register_client("b@h@2")
        mgr.queue_command("whoami", session_id=2)
        _, out = run_console(monkeypatch, capsys, mgr, ["sessions"], minimal_config)
        assert "1: a@h@1 *" in out
        assert "2: b@h@2" in out and "[1 queued]" in out


class TestAutoSwitchNotice:
    def test_console_announces_an_automatic_switch_once(self, monkeypatch, capsys, minimal_config):
        mgr = SessionManager(auto_switch_on_new_session=True, auto_switch_quiet_seconds=0)
        mgr.register_client("a@h@1")
        mgr.last_seen[1] -= 10
        mgr.register_client("b@h@2")
        _, out = run_console(monkeypatch, capsys, mgr, ["sessions"], minimal_config)
        assert "auto-switched from session 1 to 2" in out
        assert mgr.take_auto_switch() is None


class TestHelp:
    def test_help_lists_the_new_commands(self, monkeypatch, capsys, minimal_config):
        _, out = run_console(monkeypatch, capsys, SessionManager(), ["help"], minimal_config)
        assert "kill <id>" in out
        assert "prune [secs]" in out


class TestAuthenticatedPrompt:
    def test_prompt_carries_the_operator_name(self, monkeypatch, capsys, minimal_config):
        """With auth on, the prompt is the only place that says who is typing.

        `input()` is scripted here, so the prompt argument is what is checked.
        """
        seen = []
        scripted = iter(["exit"])

        def fake_input(prompt=""):
            seen.append(prompt)
            try:
                return next(scripted)
            except StopIteration:
                raise EOFError from None

        monkeypatch.setattr(builtins, "input", fake_input)
        monkeypatch.setattr("sys.stdin.isatty", lambda: True)
        mgr = SessionManager()
        mgr.register_client("deploy@box@1")
        _operator_loop(minimal_config, mgr, None, operator="alice")
        assert seen and seen[0] == "alice deploy@box:~$ "

    def test_no_operator_means_the_old_prompt(self, monkeypatch, capsys, minimal_config):
        seen = []
        scripted = iter(["exit"])

        def fake_input(prompt=""):
            seen.append(prompt)
            try:
                return next(scripted)
            except StopIteration:
                raise EOFError from None

        monkeypatch.setattr(builtins, "input", fake_input)
        monkeypatch.setattr("sys.stdin.isatty", lambda: True)
        mgr = SessionManager()
        mgr.register_client("deploy@box@1")
        _operator_loop(minimal_config, mgr, None)
        assert seen and seen[0] == "deploy@box:~$ "


class TestAutoSwitchThreshold:
    def test_explicit_server_key_wins(self, minimal_config):
        minimal_config._data["server"]["auto_switch_quiet_seconds"] = 42
        assert _auto_switch_quiet_seconds(minimal_config, minimal_config.get("server")) == 42

    def test_default_derives_from_the_beacon_interval(self):
        from config import Config

        cfg = Config({"beacon": {"sleep_seconds": 60, "jitter_percent": 20}, "server": {}})
        # two full jittered intervals: 60 * 1.2 * 2
        assert _auto_switch_quiet_seconds(cfg, {}) == pytest.approx(144.0)

    def test_a_junk_beacon_section_still_yields_a_usable_number(self):
        from config import Config

        cfg = Config({"beacon": {"sleep_seconds": "fast"}, "server": {}})
        assert _auto_switch_quiet_seconds(cfg, {}) == pytest.approx(120.0)

    def test_a_negative_override_is_refused(self):
        from config import Config
        from config.config import ConfigError

        with pytest.raises(ConfigError):
            _auto_switch_quiet_seconds(Config({"server": {}}), {"auto_switch_quiet_seconds": -1})

    def test_a_junk_override_is_refused(self):
        from config import Config
        from config.config import ConfigError

        with pytest.raises(ConfigError):
            _auto_switch_quiet_seconds(Config({"server": {}}), {"auto_switch_quiet_seconds": "soon"})
