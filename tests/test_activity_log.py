"""ActivityLog: schema, command/output pairing, and report queries."""
import pytest

from c2.logging.activity_log import ActivityLog


@pytest.fixture
def log(tmp_path):
    return ActivityLog(str(tmp_path / "test.db"))


class TestSchema:
    def test_tables_created(self, log):
        conn = log._get_conn()
        names = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert {"sessions", "commands", "events"} <= names

    def test_disabled_log_writes_nothing(self, tmp_path):
        log = ActivityLog(str(tmp_path / "off.db"), enabled=False)
        log.log_command(1, "cmd", output="out")
        assert log.get_session_history() == []
        assert log.get_events() == []


class TestSessions:
    def test_log_session_stores_parts(self, log):
        log.log_session(1, "user@host@123", hostname="host", account="user")
        rows = log._get_conn().execute("SELECT * FROM sessions").fetchall()
        assert len(rows) == 1
        assert rows[0]["account"] == "user"
        assert rows[0]["hostname"] == "host"

    def test_log_session_is_idempotent_and_keeps_first_seen(self, log):
        log.log_session(1, "user@host@123")
        first = log._get_conn().execute("SELECT first_seen FROM sessions").fetchone()["first_seen"]
        log.log_session(1, "user@host@123")
        rows = log._get_conn().execute("SELECT * FROM sessions").fetchall()
        assert len(rows) == 1
        assert rows[0]["first_seen"] == first


class TestCommandOutputPairing:
    def test_log_command_returns_row_id(self, log):
        row_id = log.log_command(1, "whoami")
        assert isinstance(row_id, int)

    def test_output_attaches_to_the_command(self, log):
        log.log_command(1, "whoami")
        assert log.attach_output(1, "root") is True
        rows = log._get_conn().execute("SELECT command, output FROM commands").fetchall()
        assert len(rows) == 1
        assert rows[0]["command"] == "whoami"
        assert rows[0]["output"] == "root"

    def test_no_detached_row_is_created(self, log):
        """Regression guard: output used to be a separate row with command=''."""
        log.log_command(1, "id")
        log.attach_output(1, "uid=0")
        commands = [r["command"] for r in log._get_conn().execute("SELECT command FROM commands")]
        assert commands == ["id"]

    def test_output_matches_the_oldest_unanswered_command(self, log):
        log.log_command(1, "first")
        log.log_command(1, "second")
        log.attach_output(1, "out-of-first")
        rows = log._get_conn().execute("SELECT command, output FROM commands ORDER BY id").fetchall()
        assert rows[0]["output"] == "out-of-first"
        assert rows[1]["output"] == ""

    def test_attach_by_explicit_id(self, log):
        first = log.log_command(1, "a")
        log.log_command(1, "b")
        assert log.attach_output(1, "for-a", command_id=first) is True
        rows = log._get_conn().execute("SELECT command, output FROM commands ORDER BY id").fetchall()
        assert rows[0]["output"] == "for-a"
        assert rows[1]["output"] == ""

    def test_attach_with_nothing_pending_returns_false(self, log):
        assert log.attach_output(1, "orphan") is False

    def test_attach_is_per_session(self, log):
        log.log_command(1, "one")
        log.log_command(2, "two")
        log.attach_output(2, "for-two")
        rows = log._get_conn().execute("SELECT command, output FROM commands ORDER BY id").fetchall()
        assert rows[0]["output"] == ""
        assert rows[1]["output"] == "for-two"

    def test_second_output_goes_to_the_next_command(self, log):
        log.log_command(1, "a")
        log.log_command(1, "b")
        log.attach_output(1, "out-a")
        log.attach_output(1, "out-b")
        rows = log._get_conn().execute("SELECT command, output FROM commands ORDER BY id").fetchall()
        assert [(r["command"], r["output"]) for r in rows] == [("a", "out-a"), ("b", "out-b")]


class TestQueries:
    def test_get_session_history(self, log):
        log.log_command(1, "one")
        log.log_command(2, "two")
        history = log.get_session_history(session_id=1)
        assert [h["command"] for h in history] == ["one"]

    def test_get_session_history_without_filter(self, log):
        log.log_command(1, "one")
        log.log_command(2, "two")
        assert len(log.get_session_history()) == 2

    def test_get_events(self, log):
        log.log_event("server_start", "port=8080")
        events = log.get_events()
        assert events[0]["event_type"] == "server_start"
        assert events[0]["detail"] == "port=8080"
