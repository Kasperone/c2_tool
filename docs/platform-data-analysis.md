# Platform-Specific Data Processing Analysis (#108)

This review covers `c2/modules/browser_cookies.py`, `c2/modules/credharvest.py`,
and the shared helper they already use, `c2/modules/_platform_data.py`. It
records duplication and refactoring opportunities only; no functionality is
changed.

## Current structure

* `browser_cookies.py` discovers Chrome/Chromium, Edge, Brave, and Firefox
  databases per platform, snapshots SQLite files, queries cookies, and decodes
  Chromium `encrypted_value` blobs.
* `credharvest.py` snapshots Chrome/Edge `Login Data` databases and formats
  saved-login rows, alongside unrelated SSH, history, and WiFi collectors.
* `_platform_data.py` owns the shared `unprotect()` contract. Its only
  platform-specific backend is Windows DPAPI (`ctypes.windll.crypt32`); Linux,
  macOS, and unknown platforms return consistent status results.

## Duplicated or reusable functionality

### 1. SQLite snapshot/cleanup (`_snapshot_db`)

Both modules define a nearly identical context manager:

* `browser_cookies._snapshot_db()` uses the temporary prefix `c2_cookies_`.
* `credharvest._snapshot_db()` uses the temporary prefix `c2_credharvest_`.

Both copy the live database with `shutil.copy2()` into a private
`tempfile.TemporaryDirectory`, open a SQLite connection, close the connection in
`finally`, and delete the directory on exit. This protects against locked browser
databases and avoids fixed paths under `/tmp`.

**Opportunity:** move one implementation into a shared helper (for example
`_browser_db.py` or `_platform_data.py`) parameterised by temp prefix or a module
label, and keep thin `_snapshot_db` aliases if existing tests/imports need them.

### 2. Chromium cookie harvesting

`browser_cookies.py` repeats the same query, snapshot, decode, and output loop
three times:

* `harvest_chrome()`
* `harvest_edge()`
* `harvest_brave()`

The differences are the browser label, candidate database paths, and the header
string (`Chrome DB`, `Edge DB`, `Brave DB`). Domain filtering and the
`host_key LIKE ?` query are copied each time.

**Opportunity:** extract `_harvest_chromium_cookies(label, candidates,
domain_filter)` and leave the public `harvest_*()` functions as small path
selectors. That would remove the risk of one browser branch drifting from the
others.

### 3. Platform path selection

Each public harvester repeats `if sys.platform == "linux" / "darwin" / "win32"`
branching to build candidate paths. `browser_cookies` has separate copy for
Chrome, Edge, Brave, and Firefox; `credharvest` has another for Chrome/Edge.

**Opportunity:** centralise a `{platform: {browser: [paths...]}}` resolver (for
example `_browser_paths.py`) and let both modules consume the resulting list.
Keep unsupported-platform messages unchanged for compatibility.

### 4. Shared decoding/fallback status

`browser_cookies._decrypt_chrome_cookie()` and
`credharvest._format_password_value()` both call `unprotect()`, preserve their
own fallback (`base64` versus `[encrypted] N bytes`), and need the same
non-OK result handling. They are intentionally different output formats, but
the status-to-message logic can be shared if diagnostics grow.

**Opportunity:** add a small shared result formatter only if both modules need
identical diagnostics; keep the output markers module-specific.

## Platform-specific dependencies

* **Standard library only** in both harvesters: `sqlite3`, `os`, `shutil`,
  `tempfile`, `base64`, `sys`, `contextlib`, `collections.abc`, `typing`.
* **Windows only:** `ctypes` / `ctypes.wintypes` in `_platform_data.py` for the
  DPAPI `CryptUnprotectData` call. Missing Win32 bindings become
  `Unavailable`, not an exception.
* **No third-party browser-data dependency:** neither module imports
  `cryptography`, `keyring`, or a browser automation package. `cryptography` is
  used by `c2/crypto/encryption.py` for transport encryption only.
* **macOS:** no dedicated helper exists; the generic path falls through to
  `_platform_data.unprotect()`, which reports `unsupported`.

## Potential refactoring order

1. Extract the shared SQLite snapshot helper (lowest risk, removes exact
   duplication, keeps existing tests green with aliases).
2. Parameterise the three Chromium cookie harvesters into one implementation.
3. Centralise platform candidate paths once the browser harvesters share a
   loop.
4. Revisit shared diagnostic formatting after the validation/diagnostics issues
   settle.

No existing functionality is changed by this document.
