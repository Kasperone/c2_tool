"""Shared interface for platform-specific protected-data processing.

Several harvesting modules read blobs that the operating system protects (Chrome
cookies and saved logins, for example).  The platform-specific work belongs in
one place so callers can stay simple and report failure honestly:

* :func:`unprotect` takes a bytes-like protected value and returns an
  :class:`UnprotectResult`.
* A successful call has ``status == UnprotectStatus.OK`` and ``value`` holds the
  decoded text.
* If the current platform has no decryption backend, the status is
  ``UNSUPPORTED``.
* If a backend exists in principle but is missing or rejects the blob at
  runtime, the status is ``UNAVAILABLE``.
* Empty or non-bytes input is ``INVALID`` and never raises.

The Windows backend calls DPAPI (``CryptUnprotectData``) for legacy Chrome
blobs.  Modern Chrome uses AES-GCM with a key stored in ``Local State``; a
direct DPAPI call cannot decrypt those, so they come back ``UNAVAILABLE`` and
callers keep their existing fallback.  Linux and macOS key derivation is not
implemented, so those platforms return ``UNSUPPORTED``.

No third-party dependency is required: the Windows backend resolves the Win32
functions through ``ctypes`` at call time and reports them unavailable when they
are not present.
"""

from __future__ import annotations

import ctypes
import sys
from dataclasses import dataclass
from enum import Enum


class UnprotectStatus(str, Enum):
    """Outcome of a protected-data decryption attempt."""

    OK = "ok"
    UNAVAILABLE = "unavailable"
    UNSUPPORTED = "unsupported"
    INVALID = "invalid"


@dataclass(frozen=True)
class UnprotectResult:
    """Consistent return value from :func:`unprotect`.

    ``value`` is only set when the status is :attr:`UnprotectStatus.OK`;
    ``reason`` carries a human-readable explanation for every non-OK status so
    callers can keep diagnostics accurate without inspecting exceptions.
    """

    status: UnprotectStatus
    value: str | None = None
    reason: str = ""

    @property
    def ok(self) -> bool:
        """Whether decryption succeeded and ``value`` is usable."""
        return self.status is UnprotectStatus.OK


class _DPAPIUnavailable(RuntimeError):
    """The Windows DPAPI call could not be performed in this process."""


def _dpapi_unprotect(data: bytes) -> bytes:
    """Decrypt one legacy DPAPI blob through the Win32 API.

    Raises :class:`_DPAPIUnavailable` when the Win32 bindings are absent or the
    API rejects the blob; callers translate that into an ``UNAVAILABLE`` result.
    """
    from ctypes import wintypes

    windll = getattr(ctypes, "windll", None)
    if windll is None:
        raise _DPAPIUnavailable("ctypes.windll is unavailable on this host")

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [
            ("cbData", wintypes.DWORD),
            ("pbData", ctypes.POINTER(ctypes.c_char)),
        ]

    buffer = ctypes.create_string_buffer(data, len(data))
    blob_in = DATA_BLOB(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char)))
    blob_out = DATA_BLOB()

    try:
        crypt32 = windll.crypt32
        kernel32 = windll.kernel32
        ok = crypt32.CryptUnprotectData(
            ctypes.byref(blob_in),
            None,
            None,
            None,
            None,
            0,
            ctypes.byref(blob_out),
        )
    except AttributeError as exc:
        raise _DPAPIUnavailable(f"Windows DPAPI bindings are unavailable: {exc}") from exc

    if not ok:
        raise _DPAPIUnavailable("CryptUnprotectData rejected the blob")

    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        if blob_out.pbData:
            kernel32.LocalFree(blob_out.pbData)


def _unprotect_windows(data: bytes) -> UnprotectResult:
    """Run the Windows DPAPI backend and normalise its outcome."""
    try:
        decrypted = _dpapi_unprotect(data)
    except _DPAPIUnavailable as exc:
        return UnprotectResult(UnprotectStatus.UNAVAILABLE, reason=str(exc))
    except Exception as exc:  # noqa: BLE001 - a backend failure must not escape
        return UnprotectResult(
            UnprotectStatus.UNAVAILABLE,
            reason=f"Windows DPAPI decryption failed: {exc}",
        )
    return UnprotectResult(
        UnprotectStatus.OK,
        value=decrypted.decode("utf-8", errors="replace"),
    )


def unprotect(data: bytes | bytearray | memoryview | None) -> UnprotectResult:
    """Attempt to decrypt a platform-protected blob.

    Args:
        data: Protected bytes from the operating system or a browser database.

    Returns:
        An :class:`UnprotectResult`.  Callers must not treat ``value`` as
        decrypted text unless :attr:`UnprotectResult.ok` is true; on any failure
        the result has a non-OK status and a ``reason`` describing why.
    """
    if not isinstance(data, (bytes, bytearray, memoryview)):
        return UnprotectResult(
            UnprotectStatus.INVALID,
            reason="protected data must be bytes-like",
        )
    raw = bytes(data)
    if not raw:
        return UnprotectResult(UnprotectStatus.INVALID, reason="protected data is empty")

    if sys.platform == "win32":
        return _unprotect_windows(raw)
    if sys.platform == "linux":
        return UnprotectResult(
            UnprotectStatus.UNSUPPORTED,
            reason="no decryption backend for linux (Linux key derivation is not implemented)",
        )
    if sys.platform == "darwin":
        return UnprotectResult(
            UnprotectStatus.UNSUPPORTED,
            reason="no decryption backend for darwin (macOS key derivation is not implemented)",
        )
    return UnprotectResult(
        UnprotectStatus.UNSUPPORTED,
        reason=f"unsupported platform: {sys.platform}",
    )
