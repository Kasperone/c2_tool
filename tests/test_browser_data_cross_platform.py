"""Cross-platform tests for browser data processing (#106).

The suite runs on Linux without Windows DLLs, a keyring, real browsers, or
root. Platform-specific paths are driven by monkeypatching `sys.platform`,
`HOME`/`LOCALAPPDATA`, `APPDATA`, and a fake `ctypes.windll` where DPAPI is
expected. Synthetic SQLite fixtures use the real schema but no real data.
"""

import base64
import ctypes
import sqlite3
import sys

import pytest

from c2.modules import _platform_data, browser_cookies, credharvest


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


class _FakeKernel32:
    def __init__(self):
        self.freed = []

    def LocalFree(self, pointer):
        self.freed.append(pointer)


class _FakeCrypt32:
    def __init__(self, plaintext):
        self.plaintext = plaintext
        self.inputs = []
        self._buffers = []

    def CryptUnprotectData(
        self, pDataIn, _description, _entropy, _reserved, _prompt, _flags, pDataOut
    ):
        blob_in = pDataIn._obj
        self.inputs.append(ctypes.string_at(blob_in.pbData, blob_in.cbData))
        if self.plaintext is None:
            return 0
        payload = self.plaintext
        buffer = ctypes.create_string_buffer(payload, len(payload))
        self._buffers.append(buffer)
        out = pDataOut._obj
        out.cbData = len(payload)
        out.pbData = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char))
        return 1


class _FakeWinDLL:
    def __init__(self, plaintext=None):
        self.crypt32 = _FakeCrypt32(plaintext)
        self.kernel32 = _FakeKernel32()


@pytest.fixture
def darwin_home(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setenv("HOME", str(tmp_path))
    return tmp_path


@pytest.fixture
def windows_env(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "roaming"))
    return tmp_path


class TestMacOSPaths:
    def test_chrome_cookie_path_and_base64_fallback(self, darwin_home):
        blob = b"mac-ciphertext"
        _make_chrome_cookies(
            darwin_home
            / "Library/Application Support/Google/Chrome/Default/Cookies",
            [("example.test", "sid", blob, 0, 1)],
        )

        out = browser_cookies.harvest_chrome()

        assert "example.test [HTTPS] | sid" in out
        assert base64.b64encode(blob).decode() in out

    def test_edge_and_brave_cookie_paths(self, darwin_home):
        _make_chrome_cookies(
            darwin_home
            / "Library/Application Support/Microsoft Edge/Default/Cookies",
            [("edge.test", "a", b"1", 0, 0)],
        )
        _make_chrome_cookies(
            darwin_home
            / "Library/Application Support/BraveSoftware/Brave-Browser/Default/Cookies",
            [("brave.test", "b", b"2", 0, 0)],
        )

        assert "edge.test" in browser_cookies.harvest_edge()
        assert "brave.test" in browser_cookies.harvest_brave()

    def test_firefox_profile_path_returns_plaintext(self, darwin_home):
        _make_firefox_cookies(
            darwin_home
            / "Library/Application Support/Firefox/Profiles/profile.default/cookies.sqlite",
            [("firefox.test", "sid", "plain-value", 0, 1)],
        )

        out = browser_cookies.harvest_firefox()

        assert "firefox.test" in out
        assert "plain-value" in out

    def test_credharvest_macos_login_path(self, darwin_home):
        _make_chrome_logins(
            darwin_home
            / "Library/Application Support/Google/Chrome/Default/Login Data",
            [("https://example.test", "alice", b"secret-bytes")],
        )

        out = credharvest.harvest_chrome()

        assert "https://example.test" in out
        assert "alice" in out
        assert "[encrypted] 12 bytes" in out


class TestWindowsPaths:
    def test_chrome_dpapi_success_is_decrypted(self, windows_env, monkeypatch):
        fake = _FakeWinDLL(plaintext=b"plain-cookie")
        monkeypatch.setattr(_platform_data.ctypes, "windll", fake, raising=False)
        _make_chrome_cookies(
            windows_env / "local/Google/Chrome/User Data/Default/Cookies",
            [("example.test", "sid", b"legacy-blob", 0, 1)],
        )

        out = browser_cookies.harvest_chrome()

        assert "sid = plain-cookie" in out
        assert fake.crypt32.inputs == [b"legacy-blob"]

    def test_dpapi_rejection_falls_back_to_base64(self, windows_env, monkeypatch):
        fake = _FakeWinDLL(plaintext=None)
        monkeypatch.setattr(_platform_data.ctypes, "windll", fake, raising=False)
        blob = b"modern-aes-gcm"
        _make_chrome_cookies(
            windows_env / "local/Google/Chrome/User Data/Default/Cookies",
            [("example.test", "sid", blob, 0, 0)],
        )

        out = browser_cookies.harvest_chrome()

        assert base64.b64encode(blob).decode() in out

    def test_missing_windll_is_unavailable_and_does_not_crash(
        self, windows_env, monkeypatch
    ):
        monkeypatch.delattr(ctypes, "windll", raising=False)
        blob = b"ciphertext"
        _make_chrome_cookies(
            windows_env / "local/Google/Chrome/User Data/Default/Cookies",
            [("example.test", "sid", blob, 0, 0)],
        )

        result = _platform_data.unprotect(blob)
        out = browser_cookies.harvest_chrome()

        assert result.status == _platform_data.UnprotectStatus.UNAVAILABLE
        assert base64.b64encode(blob).decode() in out

    def test_edge_brave_and_firefox_windows_paths(self, windows_env):
        _make_chrome_cookies(
            windows_env / "local/Microsoft/Edge/User Data/Default/Cookies",
            [("edge.test", "a", b"1", 0, 0)],
        )
        _make_chrome_cookies(
            windows_env / "local/BraveSoftware/Brave-Browser/User Data/Default/Cookies",
            [("brave.test", "b", b"2", 0, 0)],
        )
        _make_firefox_cookies(
            windows_env / "roaming/Mozilla/Firefox/Profiles/p.default/cookies.sqlite",
            [("firefox.test", "sid", "plain", 0, 0)],
        )

        assert "edge.test" in browser_cookies.harvest_edge()
        assert "brave.test" in browser_cookies.harvest_brave()
        assert "plain" in browser_cookies.harvest_firefox()

    def test_credharvest_windows_chrome_login(self, windows_env, monkeypatch):
        fake = _FakeWinDLL(plaintext=None)
        monkeypatch.setattr(_platform_data.ctypes, "windll", fake, raising=False)
        _make_chrome_logins(
            windows_env / "local/Google/Chrome/User Data/Default/Login Data",
            [("https://example.test", "alice", b"secret")],
        )

        out = credharvest.harvest_chrome()

        assert "alice" in out
        assert "[encrypted] 6 bytes" in out


class TestMalformedAndMissingData:
    @pytest.mark.parametrize("blob", [b"", b"v10", b"v11", b"v10cipher", b"v11cipher"])
    def test_empty_and_version_marked_values_do_not_crash(self, blob):
        value = browser_cookies._decrypt_chrome_cookie(blob)

        assert isinstance(value, str)
        assert value == base64.b64encode(blob).decode()

    def test_malformed_sqlite_is_reported_not_raised(self, darwin_home):
        db_path = (
            darwin_home
            / "Library/Application Support/Google/Chrome/Default/Cookies"
        )
        db_path.parent.mkdir(parents=True)
        db_path.write_bytes(b"not a sqlite database")

        out = browser_cookies.harvest_chrome()

        assert "failed" in out

    def test_missing_data_returns_not_found_messages(self, darwin_home):
        assert browser_cookies.harvest_chrome() == (
            "No Chrome/Chromium Cookies database found"
        )
        assert browser_cookies.harvest_firefox() == "No Firefox profile directory found"
        assert credharvest.harvest_chrome() == "No Chrome/Chromium Login Data found"

    def test_non_bytes_password_value_is_handled(self):
        assert credharvest._format_password_value(None) == "[encrypted] 0 bytes"
        assert credharvest._format_password_value("not-bytes") == "[encrypted] 0 bytes"


class TestUnsupportedPlatforms:
    @pytest.mark.parametrize("platform_name", ["sunos", "aix", "cygwin"])
    def test_browser_harvesters_return_unsupported_platform(self, monkeypatch, platform_name):
        monkeypatch.setattr(sys, "platform", platform_name)

        assert browser_cookies.harvest_chrome() == "Unsupported platform"
        assert browser_cookies.harvest_firefox() == "Unsupported platform"
        assert browser_cookies.harvest_edge() == "Unsupported platform"
        assert browser_cookies.harvest_brave() == "Unsupported platform"
        assert credharvest.harvest_chrome() == "Unsupported platform for Chrome harvesting"

    def test_shared_interface_reports_unsupported(self, monkeypatch):
        monkeypatch.setattr(sys, "platform", "sunos")

        result = _platform_data.unprotect(b"ciphertext")

        assert result.status == _platform_data.UnprotectStatus.UNSUPPORTED
        assert not result.ok
        assert "sunos" in result.reason
