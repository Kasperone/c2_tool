"""Behavioural tests for the two browser-data harvesting modules.

They drive the Linux paths against synthetic SQLite databases in `tmp_path`,
so they run on the Linux CI without a browser, a keyring, or root. They also
pin the two defects that used to hide behind the low coverage of these
files: `harvest_all()` dropped a whole browser when any of its output happened
to contain the substring "No ", and the DB snapshots used fixed names under
`/tmp` and were not cleaned up when a query failed.
"""
import sqlite3
import sys
import tempfile

import pytest

from c2.modules import browser_cookies, credharvest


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


def _make_firefox_cookies(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE moz_cookies "
        "(host TEXT, name TEXT, value TEXT, expiry INTEGER, isSecure INTEGER)"
    )
    conn.executemany("INSERT INTO moz_cookies VALUES (?, ?, ?, ?, ?)", rows)
    conn.commit()
    conn.close()


def _make_chrome_logins(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE logins (origin_url TEXT, username_value TEXT, password_value BLOB)"
    )
    conn.executemany("INSERT INTO logins VALUES (?, ?, ?)", rows)
    conn.commit()
    conn.close()


@pytest.fixture
def clean_tmp(monkeypatch, tmp_path):
    """Point `tempfile` at a private directory so snapshot cleanup is observable."""
    private_tmp = tmp_path / "tmp"
    private_tmp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(private_tmp))
    return private_tmp


@pytest.fixture
def linux_home(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("HOME", str(tmp_path))
    return tmp_path


class TestHarvestAllFiltering:
    def test_a_cookie_containing_the_text_no_is_not_dropped(self, linux_home, clean_tmp):
        _make_chrome_cookies(
            linux_home / ".config/google-chrome/Default/Cookies",
            [("example.test", "No Such Cookie", b"ciphertext", 0, 1)],
        )

        out = browser_cookies.harvest_all()

        assert "=== Chrome ===" in out
        assert "No Such Cookie" in out
        assert "No cookies found in any browser" not in out

    def test_missing_browsers_are_still_reported_as_empty(self, linux_home, clean_tmp):
        assert browser_cookies.harvest_all() == "No cookies found in any browser"


class TestBrowserSnapshots:
    def test_chrome_harvest_reads_a_snapshot_and_cleans_it(
        self, linux_home, clean_tmp
    ):
        _make_chrome_cookies(
            linux_home / ".config/google-chrome/Default/Cookies",
            [("example.test", "sid", b"abc", 0, 1)],
        )

        out = browser_cookies.harvest_chrome()

        assert "example.test" in out
        assert "sid" in out
        assert list(clean_tmp.iterdir()) == []

    def test_chrome_domain_filter(self, linux_home, clean_tmp):
        _make_chrome_cookies(
            linux_home / ".config/google-chrome/Default/Cookies",
            [
                ("keep.example", "a", b"1", 0, 0),
                ("drop.other", "b", b"2", 0, 0),
            ],
        )

        out = browser_cookies.harvest_chrome(domain_filter="keep")

        assert "keep.example" in out
        assert "drop.other" not in out

    def test_malformed_chrome_db_reports_failure_and_cleans_up(
        self, linux_home, clean_tmp
    ):
        db_path = linux_home / ".config/google-chrome/Default/Cookies"
        db_path.parent.mkdir(parents=True)
        db_path.write_bytes(b"not a sqlite database")

        out = browser_cookies.harvest_chrome()

        assert "failed" in out
        assert list(clean_tmp.iterdir()) == []

    def test_firefox_returns_plaintext_cookie_value(self, linux_home, clean_tmp):
        _make_firefox_cookies(
            linux_home / ".mozilla/firefox/profile.default/cookies.sqlite",
            [("example.test", "sid", "plain-value", 0, 1)],
        )

        out = browser_cookies.harvest_firefox()

        assert "plain-value" in out
        assert list(clean_tmp.iterdir()) == []

    def test_unsupported_platform_is_not_a_cookie_result(self, monkeypatch, clean_tmp):
        monkeypatch.setattr(sys, "platform", "sunos")

        assert browser_cookies.harvest_all() == "No cookies found in any browser"
        assert browser_cookies.run(["chrome"]) == "Unsupported platform"


class TestCredharvestSnapshot:
    def test_chrome_logins_are_reported_and_snapshot_is_cleaned(
        self, linux_home, clean_tmp
    ):
        _make_chrome_logins(
            linux_home / ".config/google-chrome/Default/Login Data",
            [("https://example.test", "alice", b"secret-bytes")],
        )

        out = credharvest.harvest_chrome()

        assert "https://example.test" in out
        assert "alice" in out
        assert "[encrypted] 12 bytes" in out
        assert list(clean_tmp.iterdir()) == []

    def test_malformed_login_data_reports_failure_and_cleans_up(
        self, linux_home, clean_tmp
    ):
        db_path = linux_home / ".config/google-chrome/Default/Login Data"
        db_path.parent.mkdir(parents=True)
        db_path.write_bytes(b"not a sqlite database")

        out = credharvest.harvest_chrome()

        assert "failed" in out
        assert list(clean_tmp.iterdir()) == []

    def test_missing_login_data_reports_not_found(self, linux_home, clean_tmp):
        assert credharvest.harvest_chrome() == "No Chrome/Chromium Login Data found"


def test_snapshot_db_removes_its_directory_even_on_error(clean_tmp, tmp_path):
    db = tmp_path / "sample.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE t (x INTEGER)")
    conn.commit()
    conn.close()

    with pytest.raises(sqlite3.DatabaseError):
        with browser_cookies._snapshot_db(str(db)) as snap:
            snap.execute("SELECT * FROM missing_table")

    assert list(clean_tmp.iterdir()) == []
    assert clean_tmp.exists()
