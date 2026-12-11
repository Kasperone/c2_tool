"""`enum_local` must not claim passwordless sudo it does not have.

Found while checking the lint gate's output by hand: the privilege line was decided
by string-matching `sudo -n true 2>&1`. With `2>&1`, a host that has no `sudo`
binary prints "/bin/sh: 1: sudo: not found" — which contains no "password" — so the
report said "Privilege: sudo (passwordless)". The exit status is the answer, not the
message.
"""
import subprocess

import pytest

from c2.modules import enum_local


class TestPasswordlessSudoDetection:
    def test_success_means_passwordless(self, monkeypatch):
        monkeypatch.setattr(
            enum_local.subprocess,
            "run",
            lambda *a, **k: subprocess.CompletedProcess(a, 0, "", ""),
        )
        assert enum_local._sudo_is_passwordless() is True

    def test_nonzero_exit_means_not_passwordless(self, monkeypatch):
        monkeypatch.setattr(
            enum_local.subprocess,
            "run",
            lambda *a, **k: subprocess.CompletedProcess(a, 1, "", "a password is required"),
        )
        assert enum_local._sudo_is_passwordless() is False

    def test_missing_sudo_binary_is_not_passwordless(self, monkeypatch):
        """The bug: "sudo: not found" contains no "password", so it used to pass."""
        def raise_missing(*a, **k):
            raise FileNotFoundError("sudo")

        monkeypatch.setattr(enum_local.subprocess, "run", raise_missing)
        assert enum_local._sudo_is_passwordless() is False

    def test_shell_not_found_output_is_not_passwordless(self, monkeypatch):
        """With shell=True the message arrives on stdout and rc is 127."""
        monkeypatch.setattr(
            enum_local.subprocess,
            "run",
            lambda *a, **k: subprocess.CompletedProcess(
                a, 127, "/bin/sh: 1: sudo: not found\n", ""
            ),
        )
        assert enum_local._sudo_is_passwordless() is False

    def test_direct_binary_invocation_avoids_the_shell(self, monkeypatch):
        """Passing a list means no shell is involved in the real call."""
        seen = {}

        def capture(argv, **kwargs):
            seen["argv"] = argv
            return subprocess.CompletedProcess(argv, 0, "", "")

        monkeypatch.setattr(enum_local.subprocess, "run", capture)
        enum_local._sudo_is_passwordless()
        assert seen["argv"] == ["sudo", "-n", "true"]


class TestUserReportPrivilegeLine:
    @pytest.mark.skipif(
        enum_local.sys.platform == "win32", reason="id/sudo are POSIX-only"
    )
    def test_report_omits_passwordless_when_sudo_is_unavailable(self, monkeypatch):
        monkeypatch.setattr(enum_local, "_run_cmd", lambda *a, **k: "")
        monkeypatch.setattr(enum_local, "_sudo_is_passwordless", lambda: False)
        monkeypatch.setattr(enum_local.os, "getuid", lambda: 1000)

        out = enum_local._enum_user()
        assert "passwordless" not in out.lower()

    @pytest.mark.skipif(
        enum_local.sys.platform == "win32", reason="id/sudo are POSIX-only"
    )
    def test_report_mentions_passwordless_only_when_true(self, monkeypatch):
        monkeypatch.setattr(enum_local, "_run_cmd", lambda *a, **k: "")
        monkeypatch.setattr(enum_local, "_sudo_is_passwordless", lambda: True)
        monkeypatch.setattr(enum_local.os, "getuid", lambda: 1000)

        assert "passwordless" in enum_local._enum_user().lower()
