"""`client report` must find the activity log wherever it was written.

Regression tests for #45. `_get_db_path()` used to return the raw config string
`"c2_activity.db"`, so the path resolved against the process CWD: running
`client report` from any directory other than the server's printed "No activity
log database found" and looked like an empty log. `C2_ACTIVITY_DB` was read
nowhere.
"""

import pytest

from c2.modules import activity_report
from config import load_config


def _make_db(path, command="echo hi", output="hi\n") -> None:
    """Create a real ActivityLog database with one session and one command."""
    from c2.logging.activity_log import ActivityLog

    log = ActivityLog(str(path))
    log.log_session(1, "user@host@123", hostname="host", account="user")
    row_id = log.log_command(1, command)
    log.attach_output(1, output, row_id)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    """No stray override from the developer's shell."""
    monkeypatch.delenv(activity_report.ENV_DB, raising=False)
    monkeypatch.delenv("C2_CONFIG", raising=False)


@pytest.fixture
def config_dir(tmp_path):
    """A config file and its database living side by side, as they should."""
    directory = tmp_path / "cfg"
    directory.mkdir()
    cfg_path = directory / "config.yaml"
    cfg_path.write_text(
        "network:\n  port: 8080\n"
        "encryption:\n  key: test-key\n"
        "logging:\n  enabled: true\n  database: \"c2_activity.db\"\n"
    )
    _make_db(directory / "c2_activity.db")
    return directory


class TestDatabaseResolution:
    def test_env_override_wins(self, tmp_path, monkeypatch):
        target = tmp_path / "elsewhere.db"
        _make_db(target)
        monkeypatch.setenv(activity_report.ENV_DB, str(target))
        assert activity_report._get_db_path() == str(target)

    def test_db_flag_wins_over_the_environment(self, tmp_path, monkeypatch):
        """The explicit flag is what the server console passes; it must not lose
        to a `C2_ACTIVITY_DB` left in the operator's shell."""
        monkeypatch.setenv(activity_report.ENV_DB, str(tmp_path / "env.db"))
        assert activity_report._get_db_path(str(tmp_path / "flag.db")) == str(tmp_path / "flag.db")

    def test_env_override_still_wins_with_no_flag(self, tmp_path, monkeypatch):
        monkeypatch.setenv(activity_report.ENV_DB, str(tmp_path / "env.db"))
        assert activity_report._get_db_path() == str(tmp_path / "env.db")

    def test_db_flag_is_honoured(self, tmp_path):
        assert activity_report._get_db_path("/explicit/path.db") == "/explicit/path.db"

    def test_relative_config_path_resolves_against_the_config_file(self, config_dir, tmp_path, monkeypatch):
        """The whole bug: CWD must not matter."""
        elsewhere = tmp_path / "some" / "other" / "place"
        elsewhere.mkdir(parents=True)
        monkeypatch.chdir(elsewhere)
        monkeypatch.setenv("C2_CONFIG", str(config_dir / "config.yaml"))

        resolved = activity_report._get_db_path()
        assert resolved == str(config_dir / "c2_activity.db")

    def test_absolute_config_path_is_left_alone(self, tmp_path, monkeypatch):
        cfg_path = tmp_path / "config.yaml"
        absolute_db = tmp_path / "logs" / "custom.db"
        cfg_path.write_text(
            f"network:\n  port: 8080\nencryption:\n  key: k\n"
            f"logging:\n  enabled: true\n  database: \"{absolute_db}\"\n"
        )
        monkeypatch.setenv("C2_CONFIG", str(cfg_path))
        assert activity_report._get_db_path() == str(absolute_db)

    def test_falls_back_to_the_cwd_when_there_is_no_config(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        # No config.yaml here and none in $C2_CONFIG: load_config() still finds the
        # bundled default, whose logging.database resolves next to default.yaml.
        # So assert the fallback only when loading genuinely fails.
        monkeypatch.setattr(
            "config.load_config", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("no config")),
            raising=True,
        )
        assert activity_report._get_db_path() == str(tmp_path / "c2_activity.db")


class TestMissingFileMessage:
    def test_names_the_path_it_tried(self, tmp_path):
        missing = tmp_path / "nope.db"
        out = activity_report.run(["sessions", "--db", str(missing)])
        assert "No activity log database at" in out
        assert str(missing) in out

    def test_all_mode_names_the_path_too(self, tmp_path):
        missing = tmp_path / "nope.db"
        out = activity_report.run(["--db", str(missing)])
        assert str(missing) in out


class TestReportsReadTheDatabase:
    def test_sessions_report_sees_the_row(self, config_dir, monkeypatch):
        monkeypatch.setenv("C2_CONFIG", str(config_dir / "config.yaml"))
        out = activity_report.run(["sessions"])
        assert "Total sessions: 1" in out
        assert "host" in out

    def test_commands_report_sees_the_row(self, config_dir, monkeypatch):
        monkeypatch.setenv("C2_CONFIG", str(config_dir / "config.yaml"))
        out = activity_report.run(["commands"])
        assert "Total commands executed: 1" in out
        assert "echo hi" in out

    def test_timeline_report_sees_the_row(self, config_dir, monkeypatch):
        monkeypatch.setenv("C2_CONFIG", str(config_dir / "config.yaml"))
        assert "echo hi" in activity_report.run(["timeline"])

    def test_env_override_points_a_report_at_another_file(self, config_dir, tmp_path, monkeypatch):
        other = tmp_path / "other.db"
        _make_db(other, command="whoami", output="root\n")
        monkeypatch.setenv(activity_report.ENV_DB, str(other))
        out = activity_report.run(["commands"])
        assert "whoami" in out
        assert "echo hi" not in out

    def test_db_flag_beats_the_config(self, config_dir, tmp_path, monkeypatch):
        other = tmp_path / "flag.db"
        _make_db(other, command="uname -a", output="Linux\n")
        monkeypatch.setenv("C2_CONFIG", str(config_dir / "config.yaml"))
        out = activity_report.run(["commands", "--db", str(other)])
        assert "uname -a" in out
        assert "echo hi" not in out


class TestArgumentParsing:
    def test_mode_and_db_in_either_order(self):
        assert activity_report._parse_args(["--db", "/x", "sessions"]) == ("sessions", "/x", None)
        assert activity_report._parse_args(["sessions", "--db", "/x"]) == ("sessions", "/x", None)

    def test_db_equals_form(self):
        assert activity_report._parse_args(["--db=/x"]) == (None, "/x", None)

    def test_db_without_a_path_is_an_error(self):
        mode, db, err = activity_report._parse_args(["sessions", "--db"])
        assert err and "--db needs a path" in err

    def test_two_modes_is_an_error(self):
        _, _, err = activity_report._parse_args(["sessions", "commands"])
        assert err and "Unexpected argument" in err

    def test_empty_args_default_to_all_mode(self):
        assert activity_report._parse_args([]) == (None, None, None)


class TestConfigSourcePath:
    def test_loaded_config_remembers_its_file(self, config_dir, monkeypatch):
        monkeypatch.chdir(config_dir)
        cfg = load_config(str(config_dir / "config.yaml"))
        assert cfg.source_path == str(config_dir / "config.yaml")

    def test_section_access_keeps_the_source_path(self, config_dir):
        cfg = load_config(str(config_dir / "config.yaml"))
        assert cfg.logging.source_path == str(config_dir / "config.yaml")

    def test_resolve_path_uses_the_config_directory(self, config_dir, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        cfg = load_config(str(config_dir / "config.yaml"))
        assert cfg.resolve_path("c2_activity.db") == str(config_dir / "c2_activity.db")
        assert cfg.resolve_path("../up.db") == str(tmp_path / "up.db")

    def test_hand_built_config_has_no_source_and_uses_cwd(self, tmp_path, monkeypatch):
        from config import Config

        monkeypatch.chdir(tmp_path)
        assert Config({}).resolve_path("x.db") == str(tmp_path / "x.db")


class TestServerWritesWhereTheReportLooks:
    def test_server_creates_the_db_next_to_the_config(self, config_dir, tmp_path, monkeypatch):
        """Writer and reader must agree, so the server resolves the same way."""
        from c2.logging.activity_log import ActivityLog

        monkeypatch.chdir(tmp_path)
        cfg = load_config(str(config_dir / "config.yaml"))
        db_path = cfg.resolve_path(cfg.get("logging", {}).get("database"))

        ActivityLog(db_path)  # this is what run_server() does with the same value
        assert (config_dir / "c2_activity.db").exists()
        assert not (tmp_path / "c2_activity.db").exists()

        monkeypatch.setenv("C2_CONFIG", str(config_dir / "config.yaml"))
        assert activity_report._get_db_path() == db_path
