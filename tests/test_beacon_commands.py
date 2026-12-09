"""Jittered sleep bounds and shell helpers."""
import time

import pytest

from c2.client.beacon import jittered_sleep
from c2.client.commands import change_directory, run_shell_command


class TestJitteredSleep:
    def test_zero_base_returns_immediately(self):
        start = time.monotonic()
        jittered_sleep(0, 20)
        assert time.monotonic() - start < 0.05

    def test_negative_base_returns_immediately(self):
        start = time.monotonic()
        jittered_sleep(-5, 20)
        assert time.monotonic() - start < 0.05

    def test_sleeps_at_least_the_jitter_floor(self):
        # base 0.2 with 20% jitter -> 0.16s floor; give the timer some slack.
        start = time.monotonic()
        jittered_sleep(0.2, 20)
        assert time.monotonic() - start >= 0.14

    def test_never_sleeps_below_a_tenth_of_a_second(self):
        # max(0.1, actual) guards against a zero/negative draw.
        start = time.monotonic()
        jittered_sleep(0.01, 100)
        assert time.monotonic() - start >= 0.09

    @pytest.mark.parametrize("base,percent", [(1.0, 0), (2.0, 50), (0.5, 100)])
    def test_completes_within_a_sane_upper_bound(self, base, percent):
        start = time.monotonic()
        jittered_sleep(base, percent)
        elapsed = time.monotonic() - start
        upper = base * (1 + percent / 100.0) + 0.15
        assert elapsed <= upper


class TestRunShellCommand:
    def test_captures_stdout(self):
        assert "hello" in run_shell_command("echo hello")

    def test_captures_stderr(self):
        # stderr is redirected into stdout, so a failure message still comes back.
        assert run_shell_command("ls /nonexistent-path-xyz").strip()

    def test_nonzero_exit_does_not_raise(self):
        run_shell_command("exit 1")  # must not raise

    def test_returns_str(self):
        assert isinstance(run_shell_command("true"), str)


class TestChangeDirectory:
    def test_valid_directory(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        ok, msg = change_directory(str(tmp_path))
        assert ok is True
        assert msg == str(tmp_path)

    def test_missing_directory(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        ok, msg = change_directory("/nonexistent-dir-xyz")
        assert ok is False
        assert "not found" in msg

    def test_file_instead_of_directory(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        target = tmp_path / "afile"
        target.write_text("x")
        ok, msg = change_directory(str(target))
        assert ok is False
        assert "not a directory" in msg
