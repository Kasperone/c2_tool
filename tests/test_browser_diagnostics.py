"""Diagnostics for Linux/browser cookie fallbacks (#105)."""

import base64
import sqlite3
import sys

import pytest

from c2.modules import _platform_data, browser_cookies


def _make_chrome_cookies(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE cookies "
        "(host_key TEXT, name TEXT, encrypted_value BLOB, expires_utc INTEGER, is_secure INTEGER)"
    )
    conn.executemany("INSERT INTO cookies VALUES (?, ?, ?, ?, ?)", rows)
    conn.commit()
    conn.close()


@pytest.fixture
def linux_home(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("HOME", str(tmp_path))
    return tmp_path


class TestLinuxDiagnostics:
    def test_chrome_reports_unavailable_decryption_and_keeps_base64(
        self, linux_home
    ):
        blob = b"linux-ciphertext"
        _make_chrome_cookies(
            linux_home / ".config/google-chrome/Default/Cookies",
            [("example.test", "sid", blob, 0, 1)],
        )

        out = browser_cookies.harvest_chrome()

        assert "Chrome DB:" in out
        assert "diagnostic: decryption unavailable" in out
        assert "no decryption backend for linux" in out
        assert "not plaintext" in out
        assert f"example.test [HTTPS] | sid = {base64.b64encode(blob).decode()}" in out

    def test_edge_and_brave_also_report_diagnostics(self, linux_home):
        blob = b"blob"
        _make_chrome_cookies(
            linux_home / ".config/microsoft-edge/Default/Cookies",
            [("edge.test", "a", blob, 0, 0)],
        )
        _make_chrome_cookies(
            linux_home / ".config/BraveSoftware/Brave-Browser/Default/Cookies",
            [("brave.test", "b", blob, 0, 0)],
        )

        assert "diagnostic: decryption unavailable" in browser_cookies.harvest_edge()
        assert "diagnostic: decryption unavailable" in browser_cookies.harvest_brave()

    def test_invalid_data_is_reported_separately_from_unavailable(self, linux_home):
        _make_chrome_cookies(
            linux_home / ".config/google-chrome/Default/Cookies",
            [
                ("empty.test", "empty", b"", 0, 0),
                ("null.test", "null", None, 0, 0),
            ],
        )

        out = browser_cookies.harvest_chrome()

        assert "invalid protected value" in out
        assert "protected data is empty" in out
        assert "protected data must be bytes-like" in out
        assert "decryption unavailable" not in out

    def test_success_has_no_diagnostic(self, monkeypatch, tmp_path):
        monkeypatch.setattr(sys, "platform", "win32")
        monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
        monkeypatch.setattr(_platform_data, "_dpapi_unprotect", lambda _data: b"plain")
        _make_chrome_cookies(
            tmp_path / "Google/Chrome/User Data/Default/Cookies",
            [("example.test", "sid", b"legacy", 0, 0)],
        )

        out = browser_cookies.harvest_chrome()

        assert "sid = plain" in out
        assert "diagnostic:" not in out

    def test_unsupported_platform_output_is_unchanged(self, monkeypatch):
        monkeypatch.setattr(sys, "platform", "sunos")

        assert browser_cookies.harvest_chrome() == "Unsupported platform"
