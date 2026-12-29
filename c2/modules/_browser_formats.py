"""Validation and format recognition for browser-protected values (#104).

Chromium-family databases store encrypted values in two broad layouts:

* **Versioned blobs** start with the ASCII identifiers ``v10`` or ``v11``
  followed by ciphertext. Modern Chrome uses ``v10`` (AES-CBC on older Linux
  setups; AES-GCM with a key from ``Local State`` on Windows/macOS). These are
  recognised here so callers do not pass them to the legacy DPAPI path by
  mistake. Decryption of these blobs is not implemented in this project.
* **Legacy blobs** have no version prefix. On Windows these are the raw DPAPI
  blobs that ``c2.modules._platform_data.unprotect()`` can attempt to decrypt.

Validation is deliberately separate from platform-specific decryption. Empty,
non-bytes, prefix-only, and unknown ``vNN`` inputs are rejected without raising
so harvesting a malformed database row cannot crash the module.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


PREFIX_V10 = b"v10"
PREFIX_V11 = b"v11"
KNOWN_PREFIXES = (PREFIX_V10, PREFIX_V11)


class BlobFormat(str, Enum):
    """Recognised encrypted-value layouts."""

    V10 = "v10"
    V11 = "v11"
    LEGACY = "legacy"
    EMPTY = "empty"
    MALFORMED = "malformed"
    UNSUPPORTED = "unsupported"


@dataclass(frozen=True)
class BlobValidation:
    """Result of validating one browser-protected value.

    ``valid`` means the value is bytes-like, non-empty, and has a recognised
    layout. For valid versioned blobs ``format`` is :attr:`BlobFormat.V10` or
    :attr:`BlobFormat.V11`; callers should keep the base64 fallback because the
    project does not implement their key derivation. Only
    :attr:`BlobFormat.LEGACY` values are candidates for the platform
    ``unprotect()`` interface.
    """

    format: BlobFormat
    valid: bool
    value: bytes | None = None
    reason: str = ""

    @property
    def is_legacy(self) -> bool:
        """Whether this is an unversioned blob eligible for platform unprotect()."""
        return self.valid and self.format is BlobFormat.LEGACY

    @property
    def is_versioned(self) -> bool:
        """Whether this is a recognised Chrome v10/v11 blob."""
        return self.valid and self.format in (BlobFormat.V10, BlobFormat.V11)


def _looks_like_version_prefix(data: bytes) -> bool:
    """Whether the first three bytes are ASCII ``vNN``."""
    return len(data) >= 3 and data[:1] == b"v" and data[1:3].isdigit()


def validate_encrypted_value(data: object) -> BlobValidation:
    """Validate and classify a browser ``encrypted_value``/``password_value``.

    Args:
        data: Raw value read from SQLite; normally ``bytes`` (or ``None``).

    Returns:
        A :class:`BlobValidation`. Invalid inputs never raise; ``value`` is the
        normalised bytes when ``data`` was bytes-like, otherwise ``None``.
    """
    if not isinstance(data, (bytes, bytearray, memoryview)):
        return BlobValidation(
            format=BlobFormat.MALFORMED,
            valid=False,
            value=None,
            reason="protected value must be bytes-like",
        )

    raw = bytes(data)
    if not raw:
        return BlobValidation(
            format=BlobFormat.EMPTY,
            valid=False,
            value=raw,
            reason="protected value is empty",
        )

    if raw.startswith(PREFIX_V10) or raw.startswith(PREFIX_V11):
        prefix = raw[:3]
        fmt = BlobFormat.V10 if prefix == PREFIX_V10 else BlobFormat.V11
        if len(raw) == 3:
            return BlobValidation(
                format=fmt,
                valid=False,
                value=raw,
                reason=f"{prefix.decode('ascii')} prefix has no ciphertext",
            )
        return BlobValidation(format=fmt, valid=True, value=raw)

    if _looks_like_version_prefix(raw):
        identifier = raw[:3].decode("ascii", errors="replace")
        return BlobValidation(
            format=BlobFormat.UNSUPPORTED,
            valid=False,
            value=raw,
            reason=f"unsupported Chrome encryption prefix: {identifier}",
        )

    return BlobValidation(format=BlobFormat.LEGACY, valid=True, value=raw)
