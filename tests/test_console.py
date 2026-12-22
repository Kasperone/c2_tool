"""The operator console: session commands must not shadow shell commands.

`kill` and `prune` are the session-lifecycle commands added for #40. The trap
they carry is that `kill 1234` is also a perfectly ordinary thing to type at an
implant, so the console may only claim a line when the argument really is a
session id; everything else has to be queued as a shell command as before.
"""
import builtins

import pytest

from c2.server.console import ERASE_LINE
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
        assert "report [mode]" in out


class TestConsoleReport:
    """`report` at the console must reach the module with the server's own database."""

    def _log(self, path):
        from c2.logging.activity_log import ActivityLog

        log = ActivityLog(str(path))
        log.log_session(1, "user@host@123", hostname="host", account="user")
        row_id = log.log_command(1, "echo hi")
        log.attach_output(1, "hi\n", row_id)
        return log

    def test_report_reaches_the_module_with_the_resolved_db(
        self, monkeypatch, capsys, minimal_config, tmp_path
    ):
        db = tmp_path / "c2_activity.db"
        log = self._log(db)
        feed(monkeypatch, ["report commands"])
        _operator_loop(minimal_config, SessionManager(), log)
        out = capsys.readouterr().out
        assert "echo hi" in out
        assert "Total commands executed: 1" in out

    def test_bare_report_defaults_to_all_mode(
        self, monkeypatch, capsys, minimal_config, tmp_path
    ):
        log = self._log(tmp_path / "c2_activity.db")
        feed(monkeypatch, ["report"])
        _operator_loop(minimal_config, SessionManager(), log)
        out = capsys.readouterr().out
        assert "=== Session Summary ===" in out
        assert "=== Command Statistics ===" in out

    def test_the_env_var_cannot_redirect_the_console(
        self, monkeypatch, capsys, minimal_config, tmp_path
    ):
        """`$C2_ACTIVITY_DB` outranks `--db` in the module, so the console's own
        database would lose to a stray env var. `--db` is passed explicitly; this
        pins that the console still reads the server's file."""
        real = tmp_path / "real.db"
        log = self._log(real)
        other = tmp_path / "other.db"
        self._log(other).log_command(1, "from-the-env-db")
        monkeypatch.setenv("C2_ACTIVITY_DB", str(other))

        feed(monkeypatch, ["report commands"])
        _operator_loop(minimal_config, SessionManager(), log)
        out = capsys.readouterr().out
        # The env database has the extra command; the server's has exactly one.
        assert "Total commands executed: 1" in out
        assert "from-the-env-db" not in out

    def test_an_unknown_mode_prints_usage_and_keeps_the_console(
        self, monkeypatch, capsys, minimal_config, tmp_path
    ):
        """A bad subcommand must not crash the loop: the next line still runs."""
        log = self._log(tmp_path / "c2_activity.db")
        mgr = SessionManager()
        mgr.register_client("a@h@1")
        feed(monkeypatch, ["report nonsense", "sessions"])
        _operator_loop(minimal_config, mgr, log)
        out = capsys.readouterr().out
        assert "Unknown mode: nonsense" in out
        assert "1: a@h@1" in out

    def test_report_with_logging_disabled_says_so(
        self, monkeypatch, capsys, minimal_config
    ):
        feed(monkeypatch, ["report"])
        _operator_loop(minimal_config, SessionManager(), None)
        out = capsys.readouterr().out
        assert "logging.enabled is false" in out

    def test_a_broken_database_does_not_take_the_console_down(
        self, monkeypatch, capsys, minimal_config, tmp_path
    ):
        bad = tmp_path / "not-a-db.db"
        bad.write_text("this is not sqlite")

        class FakeLog:
            db_path = str(bad)

        mgr = SessionManager()
        mgr.register_client("a@h@1")
        feed(monkeypatch, ["report commands", "sessions"])
        _operator_loop(minimal_config, mgr, FakeLog())  # type: ignore[arg-type]
        out = capsys.readouterr().out
        assert "1: a@h@1" in out

    def test_export_writes_next_to_the_database_not_into_the_package(
        self, monkeypatch, capsys, minimal_config, tmp_path
    ):
        """From the server, the old default wrote into the source checkout."""
        db = tmp_path / "c2_activity.db"
        log = self._log(db)
        feed(monkeypatch, ["report export"])
        _operator_loop(minimal_config, SessionManager(), log)
        out = capsys.readouterr().out
        expected = tmp_path / ".reports"
        assert str(expected) in out
        assert list(expected.glob("activity_report_*.json"))


class TestAuthenticatedPrompt:
    def test_prompt_carries_the_operator_name(self, monkeypatch, capsys, minimal_config):
        """With auth on, the prompt is the only place that says who is typing.

        The console writes the prompt itself (so it can redraw it under an
        asynchronous message), so the output stream is what is checked.
        """
        feed(monkeypatch, ["exit"])
        monkeypatch.setattr("sys.stdin.isatty", lambda: True)
        mgr = SessionManager()
        mgr.register_client("deploy@box@1")
        _operator_loop(minimal_config, mgr, None, operator="alice")
        assert "alice deploy@box:~$ " in capsys.readouterr().out

    def test_no_operator_means_the_old_prompt(self, monkeypatch, capsys, minimal_config):
        feed(monkeypatch, ["exit"])
        monkeypatch.setattr("sys.stdin.isatty", lambda: True)
        mgr = SessionManager()
        mgr.register_client("deploy@box@1")
        _operator_loop(minimal_config, mgr, None)
        out = capsys.readouterr().out
        assert "deploy@box:~$ " in out
        assert "alice" not in out

    def test_headless_console_writes_no_prompt(self, monkeypatch, capsys, minimal_config):
        """A redirected stdin has no operator watching a prompt, so none is printed."""
        feed(monkeypatch, ["sessions"])
        monkeypatch.setattr("sys.stdin.isatty", lambda: False)
        mgr = SessionManager()
        mgr.register_client("deploy@box@1")
        _operator_loop(minimal_config, mgr, None)
        assert "deploy@box:~$" not in capsys.readouterr().out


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


class TestConsoleOutputIsSerialised:
    """Every console write goes through `c2.server.console` (#86).

    A command that prints several lines used to be several `print()` calls, so
    an implant's answer could land between them. Each of these pins one message
    per command: the fake stream counts writes, and one message is one write.
    """

    @staticmethod
    def _writer(monkeypatch, tty=False):
        from conftest import FakeStream
        from c2.server import console as console_module
        from c2.server.console import Console

        stream = FakeStream(tty=tty)
        monkeypatch.setattr(console_module, "default_console", Console(stream))
        return stream

    def test_help_is_one_message(self, monkeypatch, minimal_config):
        stream = self._writer(monkeypatch)
        feed(monkeypatch, ["help", "exit"])
        _operator_loop(minimal_config, SessionManager(), None)
        assert stream.text.count("sessions        list connected implants") == 1
        assert len(stream.writes) == 1, f"help wrote {len(stream.writes)} times, expected one message"

    def test_sessions_is_one_message(self, monkeypatch, minimal_config):
        stream = self._writer(monkeypatch)
        mgr = SessionManager()
        mgr.register_client("a@h@1")
        mgr.register_client("b@h@2")
        feed(monkeypatch, ["sessions", "exit"])
        _operator_loop(minimal_config, mgr, None)
        assert "1: a@h@1 *" in stream.text and "2: b@h@2" in stream.text
        assert len(stream.writes) == 1

    def test_prune_is_one_message(self, monkeypatch, minimal_config):
        stream = self._writer(monkeypatch)
        mgr = SessionManager()
        mgr.register_client("stale@h@1")
        mgr.register_client("stale2@h@2")
        mgr.last_seen[1] -= 1000
        mgr.last_seen[2] -= 1000
        feed(monkeypatch, ["prune", "exit"])
        _operator_loop(minimal_config, mgr, None)
        assert "dropped 1: stale@h@1" in stream.text
        assert "dropped 2: stale2@h@2" in stream.text
        assert len(stream.writes) == 1

    def test_a_queued_command_is_one_message(self, monkeypatch, minimal_config):
        stream = self._writer(monkeypatch)
        mgr = SessionManager()
        mgr.register_client("a@h@1")
        feed(monkeypatch, ["whoami", "exit"])
        _operator_loop(minimal_config, mgr, None)
        assert "queued for session 1: whoami" in stream.text
        assert len(stream.writes) == 1

    def test_the_prompt_is_armed_before_each_read_and_disarmed_after(
        self, monkeypatch, minimal_config
    ):
        """A message arriving between reads must not be given a prompt to redraw."""
        from conftest import FakeStream
        from c2.server import console as console_module
        from c2.server.console import Console

        stream = FakeStream(tty=True)
        monkeypatch.setattr(console_module, "default_console", Console(stream))
        monkeypatch.setattr("sys.stdin.isatty", lambda: True)

        armed_during_read = []
        scripted = iter(["sessions", "exit"])

        def fake_input(prompt=""):
            armed_during_read.append(console_module.default_console._prompt)
            try:
                return next(scripted)
            except StopIteration:
                raise EOFError from None

        monkeypatch.setattr(builtins, "input", fake_input)
        mgr = SessionManager()
        mgr.register_client("deploy@box@1")
        _operator_loop(minimal_config, mgr, None)

        assert armed_during_read == ["deploy@box:~$ ", "deploy@box:~$ "]
        # After the loop no prompt is armed: nothing can redraw a prompt that is
        # no longer on screen.
        assert console_module.default_console._prompt == ""

    def test_an_asynchronous_message_lands_on_its_own_line(self, monkeypatch, minimal_config):
        """The issue's scenario: implant output while the operator is typing."""
        from conftest import FakeStream
        from c2.server import console as console_module
        from c2.server.console import Console

        stream = FakeStream(tty=True)
        monkeypatch.setattr(console_module, "default_console", Console(stream))
        monkeypatch.setattr("sys.stdin.isatty", lambda: True)
        mgr = SessionManager()
        mgr.register_client("deploy@box@1")

        scripted = iter(["exit"])

        def fake_input(prompt=""):
            # The operator is "typing" and an HTTP thread answers.
            console_module.say("whoami output")
            try:
                return next(scripted)
            except StopIteration:
                raise EOFError from None

        monkeypatch.setattr(builtins, "input", fake_input)
        _operator_loop(minimal_config, mgr, None)

        assert stream.text.endswith(
            "deploy@box:~$ " + ERASE_LINE + "whoami output\n" + "deploy@box:~$ "
        ), repr(stream.text)
