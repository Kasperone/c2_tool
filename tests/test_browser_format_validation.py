"""Validation tests for browser encrypted-value formats (#104)."""

import base64

import pytest

from c2.modules import _browser_formats, browser_cookies
from c2.modules._platform_data import UnprotectResult, UnprotectStatus


class TestFormatRecognition:
    @pytest.mark.parametrize("prefix", [b"v10", b"v11"])
    def test_v10_and_v11_are_recognised(self, prefix):
        validation = _browser_formats.validate_encrypted_value(prefix + b"ciphertext")

        expected = (
            _browser_formats.BlobFormat.V10
            if prefix == b"v10"
            else _browser_formats.BlobFormat.V11
        )
        assert validation.format is expected
        assert validation.valid
        assert validation.is_versioned
        assert not validation.is_legacy
        assert validation.value == prefix + b"ciphertext"

    def test_legacy_unversioned_blob_is_recognised(self):
        validation = _browser_formats.validate_encrypted_value(b"dpapi-blob")

        assert validation.format is _browser_formats.BlobFormat.LEGACY
        assert validation.valid
        assert validation.is_legacy
        assert not validation.is_versioned

    @pytest.mark.parametrize("data", [bytearray(b"legacy"), memoryview(b"legacy")])
    def test_bytes_like_inputs_are_normalised_to_bytes(self, data):
        validation = _browser_formats.validate_encrypted_value(data)

        assert validation.valid
        assert validation.format is _browser_formats.BlobFormat.LEGACY
        assert validation.value == b"legacy"


class TestInvalidInput:
    @pytest.mark.parametrize("data", [None, "", "text", 123, object()])
    def test_non_bytes_input_is_malformed_without_raising(self, data):
        validation = _browser_formats.validate_encrypted_value(data)

        assert validation.format is _browser_formats.BlobFormat.MALFORMED
        assert not validation.valid
        assert validation.value is None
        assert validation.reason

    @pytest.mark.parametrize("data", [b"", bytearray(), memoryview(b"")])
    def test_empty_input_is_rejected(self, data):
        validation = _browser_formats.validate_encrypted_value(data)

        assert validation.format is _browser_formats.BlobFormat.EMPTY
        assert not validation.valid
        assert validation.value == b""
        assert "empty" in validation.reason

    @pytest.mark.parametrize("prefix", [b"v10", b"v11"])
    def test_prefix_without_ciphertext_is_malformed(self, prefix):
        validation = _browser_formats.validate_encrypted_value(prefix)

        assert validation.format is (
            _browser_formats.BlobFormat.V10
            if prefix == b"v10"
            else _browser_formats.BlobFormat.V11
        )
        assert not validation.valid
        assert "no ciphertext" in validation.reason

    def test_unknown_version_prefix_is_unsupported(self):
        validation = _browser_formats.validate_encrypted_value(b"v12something")

        assert validation.format is _browser_formats.BlobFormat.UNSUPPORTED
        assert not validation.valid
        assert "v12" in validation.reason


class TestBrowserCookiesSafety:
    def test_empty_and_malformed_values_do_not_crash(self):
        assert browser_cookies._decrypt_chrome_cookie(b"") == ""
        assert browser_cookies._decrypt_chrome_cookie(None) == ""
        assert browser_cookies._decrypt_chrome_cookie("not-bytes") == ""

    def test_versioned_blob_falls_back_to_base64_without_calling_dpapi(
        self, monkeypatch
    ):
        def fail_if_called(_data):
            raise AssertionError("v10 blob must not be sent to legacy DPAPI")

        monkeypatch.setattr(browser_cookies, "unprotect", fail_if_called)
        blob = b"v10ciphertext"

        assert browser_cookies._decrypt_chrome_cookie(blob) == base64.b64encode(blob).decode()

    def test_legacy_blob_uses_shared_unprotect_success(self, monkeypatch):
        monkeypatch.setattr(
            browser_cookies,
            "unprotect",
            lambda _data: UnprotectResult(UnprotectStatus.OK, value="plain"),
        )

        assert browser_cookies._decrypt_chrome_cookie(b"legacy-blob") == "plain"

    def test_legacy_blob_falls_back_when_unprotect_is_unavailable(self, monkeypatch):
        monkeypatch.setattr(
            browser_cookies,
            "unprotect",
            lambda _data: UnprotectResult(
                UnprotectStatus.UNAVAILABLE, reason="DPAPI rejected"
            ),
        )
        blob = b"legacy-blob"

        assert browser_cookies._decrypt_chrome_cookie(blob) == base64.b64encode(blob).decode()
