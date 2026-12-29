"""Tests for the shared platform data-processing interface (#109-#111).

They run on Linux without Windows DLLs, a keyring, or real browser databases:
platform selection is driven through `sys.platform` and the Win32 DPAPI binding
is replaced by a fake `ctypes.windll`.  Integration tests drive both
`browser_cookies` and `credharvest` through the shared interface, including the
existing fallback output when decryption is unavailable.
"""

import base64
import ctypes
import sqlite3
import sys

import pytest

from c2.modules import _platform_data, browser_cookies, credharvest


class _FakeKernel32:
    def __init__(self):
        self.freed = []

    def LocalFree(self, pointer):
        self.freed.append(pointer)
        return 0


class _FakeCrypt32:
    def __init__(self, plaintext: bytes | None = None):
        self.plaintext = plaintext
        self.seen_inputs: list[bytes] = []
        self._buffers: list[ctypes.Array] = []

    def CryptUnprotectData(
        self,
        pDataIn,
        _description,
        _entropy,
        _reserved,
        _prompt,
        _flags,
        pDataOut,
    ):
        blob_in = pDataIn._obj
        self.seen_inputs.append(ctypes.string_at(blob_in.pbData, blob_in.cbData))
        if self.plaintext is None:
            return 0
        payload = self.plaintext
        buffer = ctypes.create_string_buffer(payload, len(payload))
        self._buffers.append(buffer)
        blob_out = pDataOut._obj
        blob_out.cbData = len(payload)
        blob_out.pbData = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char))
        return 1


class _FakeWinDLL:
    def __init__(self, plaintext: bytes | None = None):
        self.crypt32 = _FakeCrypt32(plaintext)
        self.kernel32 = _FakeKernel32()


@pytest.fixture
def win32(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")


class TestStatusContract:
    @pytest.mark.parametrize("platform_name", ["linux", "darwin", "sunos"])
    def test_platforms_without_a_backend_are_unsupported(self, monkeypatch, platform_name):
        monkeypatch.setattr(sys, "platform", platform_name)

        result = _platform_data.unprotect(b"ciphertext")

        assert result.status is _platform_data.UnprotectStatus.UNSUPPORTED
        assert not result.ok
        assert result.value is None
        assert platform_name in result.reason

    @pytest.mark.parametrize("data", [None, "", b"", "not-bytes", 123])
    def test_invalid_input_is_reported_without_raising(self, data):
        result = _platform_data.unprotect(data)

        assert result.status is _platform_data.UnprotectStatus.INVALID
        assert not result.ok
        assert result.value is None
        assert result.reason

    def test_bytes_like_inputs_are_accepted(self, monkeypatch):
        monkeypatch.setattr(sys, "platform", "linux")

        for value in (bytearray(b"abc"), memoryview(b"abc")):
            result = _platform_data.unprotect(value)
            assert result.status is _platform_data.UnprotectStatus.UNSUPPORTED

    def test_status_compares_equal_to_its_string_value(self, monkeypatch):
        monkeypatch.setattr(sys, "platform", "linux")

        assert _platform_data.unprotect(b"x").status == "unsupported"


class TestWindowsBackend:
    def test_dpapi_success_returns_decoded_text(self, win32, monkeypatch):
        fake = _FakeWinDLL(plaintext="café".encode())
        monkeypatch.setattr(_platform_data.ctypes, "windll", fake, raising=False)

        result = _platform_data.unprotect(b"protected-blob")

        assert result.status is _platform_data.UnprotectStatus.OK
        assert result.ok
        assert result.value == "café"
        assert fake.crypt32.seen_inputs == [b"protected-blob"]
        assert len(fake.kernel32.freed) == 1

    def test_dpapi_rejection_is_unavailable(self, win32, monkeypatch):
        fake = _FakeWinDLL(plaintext=None)
        monkeypatch.setattr(_platform_data.ctypes, "windll", fake, raising=False)

        result = _platform_data.unprotect(b"not-a-legacy-blob")

        assert result.status is _platform_data.UnprotectStatus.UNAVAILABLE
        assert not result.ok
        assert result.value is None
        assert "rejected" in result.reason

    def test_missing_windll_is_unavailable(self, win32, monkeypatch):
        monkeypatch.delattr(ctypes, "windll", raising=False)

        result = _platform_data.unprotect(b"ciphertext")

        assert result.status is _platform_data.UnprotectStatus.UNAVAILABLE
        assert not result.ok
        assert "windll" in result.reason

    def test_missing_dpapi_functions_are_unavailable(self, win32, monkeypatch):
        monkeypatch.setattr(_platform_data.ctypes, "windll", object(), raising=False)

        result = _platform_data.unprotect(b"ciphertext")

        assert result.status is _platform_data.UnprotectStatus.UNAVAILABLE
        assert "bindings" in result.reason

    def test_unexpected_backend_error_is_contained(self, win32, monkeypatch):
        def boom(_data):
            raise OSError("DPAPI crashed")

        monkeypatch.setattr(_platform_data, "_dpapi_unprotect", boom)

        result = _platform_data.unprotect(b"ciphertext")

        assert result.status is _platform_data.UnprotectStatus.UNAVAILABLE
        assert "DPAPI crashed" in result.reason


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


def _make_chrome_logins(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE logins (origin_url TEXT, username_value TEXT, password_value BLOB)"
    )
    conn.executemany("INSERT INTO logins VALUES (?, ?, ?)", rows)
    conn.commit()
    conn.close()


class TestBrowserCookiesIntegration:
    def test_windows_success_returns_plaintext(self, win32, monkeypatch, tmp_path):
        fake = _FakeWinDLL(plaintext=b"plain-cookie")
        monkeypatch.setattr(_platform_data.ctypes, "windll", fake, raising=False)
        monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
        _make_chrome_cookies(
            tmp_path / "Google/Chrome/User Data/Default/Cookies",
            [("example.test", "sid", b"legacy-dpapi", 0, 1)],
        )

        out = browser_cookies.harvest_chrome()

        assert "plain-cookie" in out
        assert base64.b64encode(b"legacy-dpapi").decode() not in out

    def test_windows_unavailable_keeps_base64_fallback(self, win32, monkeypatch, tmp_path):
        fake = _FakeWinDLL(plaintext=None)
        monkeypatch.setattr(_platform_data.ctypes, "windll", fake, raising=False)
        monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
        blob = b"modern-aes-gcm-blob"
        _make_chrome_cookies(
            tmp_path / "Google/Chrome/User Data/Default/Cookies",
            [("example.test", "sid", blob, 0, 1)],
        )

        out = browser_cookies.harvest_chrome()

        assert base64.b64encode(blob).decode() in out

    def test_linux_keeps_base64_fallback(self, monkeypatch, tmp_path):
        monkeypatch.setattr(sys, "platform", "linux")
        monkeypatch.setenv("HOME", str(tmp_path))
        blob = b"linux-ciphertext"
        _make_chrome_cookies(
            tmp_path / ".config/google-chrome/Default/Cookies",
            [("example.test", "sid", blob, 0, 1)],
        )

        out = browser_cookies.harvest_chrome()

        assert base64.b64encode(blob).decode() in out


class TestCredharvestIntegration:
    def test_windows_success_returns_plaintext(self, win32, monkeypatch, tmp_path):
        fake = _FakeWinDLL(plaintext=b"hunter2")
        monkeypatch.setattr(_platform_data.ctypes, "windll", fake, raising=False)
        monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
        _make_chrome_logins(
            tmp_path / "Google/Chrome/User Data/Default/Login Data",
            [("https://example.test", "alice", b"legacy-dpapi")],
        )

        out = credharvest.harvest_chrome()

        assert "alice | hunter2" in out
        assert "[encrypted]" not in out

    def test_windows_unavailable_keeps_encrypted_marker(self, win32, monkeypatch, tmp_path):
        fake = _FakeWinDLL(plaintext=None)
        monkeypatch.setattr(_platform_data.ctypes, "windll", fake, raising=False)
        monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
        _make_chrome_logins(
            tmp_path / "Google/Chrome/User Data/Default/Login Data",
            [("https://example.test", "alice", b"twelve bytes")],
        )

        out = credharvest.harvest_chrome()

        assert "alice | [encrypted] 12 bytes" in out

    def test_non_bytes_password_value_does_not_crash(self):
        assert credharvest._format_password_value(None) == "[encrypted] 0 bytes"
        assert credharvest._format_password_value("text") == "[encrypted] 0 bytes"
