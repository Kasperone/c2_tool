# Browser Data Storage Formats and Processing Paths (#103)

This document reviews how the browser-data harvesting modules read and process
data on each platform. It records the behaviour in `c2/modules/browser_cookies.py`,
`c2/modules/credharvest.py`, and the shared `c2/modules/_platform_data.py`
interface; it does not change any functionality.

## Data sources

The two modules read SQLite databases copied into a private temporary directory
with `_snapshot_db()` before querying them:

| Module | Browser | Database | Query |
|---|---|---|---|
| `browser_cookies` | Chrome/Chromium | `Cookies` | `cookies(host_key, name, encrypted_value, expires_utc, is_secure)` |
| `browser_cookies` | Edge | `Cookies` | same as Chrome |
| `browser_cookies` | Brave | `Cookies` | same as Chrome |
| `browser_cookies` | Firefox | `cookies.sqlite` | `moz_cookies(host, name, value, expiry, isSecure)` |
| `credharvest` | Chrome/Chromium | `Login Data` | `logins(origin_url, username_value, password_value)` |
| `credharvest` | Edge (Windows) | `Login Data` | same as Chrome |

Firefox stores cookie values in the `value` column as plaintext. Chromium-family
databases store `encrypted_value` (cookies) and `password_value` (logins) as
platform-protected blobs.

## Platform lookup paths

### `browser_cookies`

| Platform | Chrome | Edge | Brave | Firefox |
|---|---|---|---|---|
| Linux | `~/.config/google-chrome/Default/Cookies`, `~/.config/chromium/Default/Cookies`, `~/.config/BraveSoftware/Brave-Browser/Default/Cookies` | `~/.config/microsoft-edge/Default/Cookies` | `~/.config/BraveSoftware/Brave-Browser/Default/Cookies` | `~/.mozilla/firefox/*/cookies.sqlite` |
| macOS | `~/Library/Application Support/Google/Chrome/Default/Cookies` | `~/Library/Application Support/Microsoft Edge/Default/Cookies` | `~/Library/Application Support/BraveSoftware/Brave-Browser/Default/Cookies` | `~/Library/Application Support/Firefox/Profiles/*/cookies.sqlite` |
| Windows | `%LOCALAPPDATA%/Google/Chrome/User Data/Default/Cookies` | `%LOCALAPPDATA%/Microsoft/Edge/User Data/Default/Cookies` | `%LOCALAPPDATA%/BraveSoftware/Brave-Browser/User Data/Default/Cookies` | `%APPDATA%/Mozilla/Firefox/Profiles/*/cookies.sqlite` |

Any other `sys.platform` value returns `Unsupported platform` from the
Chromium and Firefox harvesters.

### `credharvest.harvest_chrome`

| Platform | Candidates |
|---|---|
| Linux | `~/.config/google-chrome/Default/Login Data`, `~/.config/chromium/Default/Login Data`, `~/.config/BraveSoftware/Brave-Browser/Default/Login Data` |
| macOS | `~/Library/Application Support/Google/Chrome/Default/Login Data` |
| Windows | `%LOCALAPPDATA%/Google/Chrome/User Data/Default/Login Data`, `%LOCALAPPDATA%/Microsoft/Edge/User Data/Default/Login Data` |
| Other | `Unsupported platform for Chrome harvesting` |

## Per-platform value handling

All Chromium-family values are passed to the shared
`c2.modules._platform_data.unprotect()` interface. Its result status is one of
`ok`, `unavailable`, `unsupported`, or `invalid`.

### Linux

* There is no Linux decryption helper in the current implementation.
  `unprotect()` returns `unsupported` with the reason
  `no decryption backend for linux (Linux key derivation is not implemented)`.
* `browser_cookies` therefore returns `base64.b64encode(encrypted_value)`.
  `credharvest` reports `[encrypted] N bytes`.
* The module does **not** look up a keyring secret, run PBKDF2, derive an AES key,
  or use an external `keyring` package. The only encoding operation is the
  standard-library `base64` module.

### macOS

* There is no dedicated macOS browser-data helper. The Chromium harvesters do
  not have a separate `_decrypt_chrome_cookie_macos()` path; they share the
  same generic path as Linux.
* `unprotect()` returns `unsupported` with the reason
  `no decryption backend for darwin (macOS key derivation is not implemented)`.
* `browser_cookies` returns base64-encoded ciphertext and `credharvest` returns
  `[encrypted] N bytes`.

### Windows

* `unprotect()` dispatches to `_unprotect_windows()` / `_dpapi_unprotect()`,
  which calls Win32 `CryptUnprotectData` through `ctypes.windll.crypt32`.
* This decrypts **legacy DPAPI** cookie/password blobs. On success,
  `browser_cookies` shows the decrypted text and `credharvest` shows the
  password value.
* Modern Chrome encrypts values with AES-GCM using a key stored in the browser
  profile's `Local State` file (itself DPAPI-protected). The direct DPAPI call
  does not read `Local State` or implement AES-GCM, so those blobs are rejected
  by `CryptUnprotectData` and reported as `unavailable`. `browser_cookies` then
  falls back to base64 and `credharvest` falls back to `[encrypted] N bytes`.
* If `ctypes.windll` or the DPAPI entry points are unavailable, the result is
  `unavailable` with a reason instead of an exception.

### Unsupported platforms

`unprotect()` returns `unsupported` with `unsupported platform: <sys.platform>`.
The per-browser functions return explicit `Unsupported platform` strings before
attempting to open a database.

## Dependencies

Browser-data processing uses only the Python standard library:

* `sqlite3`, `os`, `shutil`, `tempfile`, `base64`, `sys`, `contextlib`,
  `collections.abc`, and `typing` in `browser_cookies` and `credharvest`;
* `ctypes` (including `ctypes.wintypes`) only on the Windows DPAPI path.

Neither `browser_cookies` nor `credharvest` imports `cryptography` or `keyring`.
`cryptography` is a project dependency because `c2/crypto/encryption.py` uses it
for transport encryption (Fernet), not for browser data. No browser-specific
third-party package is required.

## Current limitations

1. Linux key derivation (keyring/`peanuts` fallback, PBKDF2, AES-128-CBC) is not
   implemented; Linux values are encoded, not decrypted.
2. macOS has no dedicated helper and no key derivation; its values are encoded,
   not decrypted.
3. Windows DPAPI handles legacy blobs only. Modern Chrome AES-GCM values from
   `Local State` are not decrypted.
4. `browser_cookies` output that is base64-encoded is ciphertext, not plaintext,
   and cannot be replayed directly as a cookie value.
5. `credharvest` reports unavailable password decryption as `[encrypted] N bytes`
   and never claims decryption succeeded when it did not.
