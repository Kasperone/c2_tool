# C2 Tool — Feature Status & Roadmap

> Audited 2026-12-10 against `main`. Every status below was checked by
> counting callers in the tree, not by reading intent. Symbols that exist but that
> nothing calls are marked **library-only** — they are reference implementations you
> can read, not features the shipped server or client drives.

## Status key

| Mark | Meaning |
|---|---|
| ✅ **wired** | Reachable from `run_server.py` / `run_client.py` and exercised |
| 🔶 **library-only** | Code exists and is self-consistent, but no caller in the live path |
| ⬜ **absent** | Not implemented |

---

## Phase 1 — Core ✅ WIRED

| # | Feature | Where | Status |
|---|---|---|---|
| 1 | Beaconing with jitter | `c2/client/beacon.py` → `jittered_sleep()` | ✅ ±jitter% per poll |
| 2 | Activity logging | `c2/logging/activity_log.py` → `ActivityLog` | ✅ SQLite, 3 tables |
| 3 | Interactive PTY | `c2/client/pty_shell.py` → `PTYSession` | ✅ `client pty start` |
| 4 | Persistence modules | `c2/modules/persistence.py` | ✅ via `client persist` — note it has no `run()`, it is not a loader plugin. Config only supplies `systemd_service_name` / `task_name`; the four enable flags were unread and are gone (#123) |
| 5 | Payload generation | `payloads/generator.py` | ✅ PyInstaller exe/onefile/onedir + a PS **download-stager**. See caveat below |

**Note on #5:** `--ps-stager` produces `Invoke-WebRequest` + `Start-Process` — a
downloader that fetches and runs an EXE. It is **not** shellcode injection. The flag was
renamed from `--ps-shellcode` (kept as a deprecated alias) so the name stops claiming
otherwise.

---

## Phase 2 — Traffic shaping

| # | Feature | Status | Reality |
|---|---|---|---|
| 6 | Malleable C2 profiles | ✅ wired | `config/profiles/*.yaml`, `build_uri()` |
| 7 | URI + header randomization | ✅ wired | random suffix, UA/lang/referer rotation |
| 8 | **mTLS** | ✅ **wired, opt-in** | `mtls.enabled: true` → `run_server()` wraps its listening socket in an `SSLContext` with `CERT_REQUIRED`, and `run_client()` dials `https://` through a `requests.Session` carrying the client cert. `pinned_server_fingerprint` pins the server. Off by default, so the plain-HTTP path is unchanged. Refuses `http.proxy` |
| 9 | **WebSocket transport** | ✅ **wired, opt-in** | `transport.type: websocket` → `run_server()` stands up a second listener on `transport.ws_port` and `run_client()` holds one socket open; the console still queues into `SessionManager` and both paths share the queue, the log and the `kill_session()` semantics |
| 10 | SOCKS5 proxy | ✅ wired | `client socks start` → `SOCKSProxy` |
| 11 | Data hiding in cookies/headers | ⬜ **absent** | removed in [#82](https://github.com/Kasperone/c2_tool/issues/82): the unread `data:` block (`hide_in_headers` / `hide_in_cookies`) is gone from `jquery_cdn.yaml`. A payload-sized header or `Cookie` value is also a poor carrier — Fernet expands it ~1.33x and the stdlib server answers `431` past ~65 KB, so command output could not travel that way |
| 12 | Response body shaping | ✅ **wired** | `config/profiles/*.yaml` `response_status` / `response_headers` / `response_body` (+ `default_response`), read by `build_server_response()`; `C2Handler._http_response()` is the single path for status, headers, `Content-Length` and body, including encrypted command/file payloads and decoy replies |
| 13 | **Domain fronting** | ⬜ **absent** | removed in [#67](https://github.com/Kasperone/c2_tool/issues/67): the `domain_fronting:` YAML block, its `MAPPING_SECTIONS` entry and the doc references are gone. Most CDNs now refuse a mismatched `Host`, so an implementation that only worked against a CDN you control would be the same half-wired state the block represented |

---

## Phase 3 — Post-exploitation ✅ WIRED

All dispatched from `c2/client/client.py` and reachable from the operator console:

| Module | Command | Notes |
|---|---|---|
| `portscan` | `client scan` | threaded TCP connect |
| `screenshot` | `client screenshot` | GDI / screencapture / scrot; Windows writes PNG via Pillow when present, otherwise a real BMP (`Pillow` is in no dependency list, so the fallback is the normal path) |
| `keylogger` | `client keylog` | Linux needs root or `input` group |
| `credharvest` | `client credharvest` | uses shared `_platform_data.unprotect()`; legacy Windows DPAPI can decrypt, otherwise (Linux/macOS and modern AES-GCM) passwords stay `[encrypted] N bytes` |
| `rportfwd` | `client rportfwd` | reverse port forward |
| `enum_local` | `client enum` | |
| `browser_cookies` | `client cookies` | shared `_platform_data.unprotect()` for legacy Windows DPAPI blobs; Linux/macOS (no dedicated macOS helper) and modern AES-GCM values come back base64-encoded; stdlib-only processing |
| `clipboard_monitor` | `client clipboard` | needs `pyperclip`, which is the `[clipboard]` extra, not a core dependency |
| `host_discovery` | `client host_discovery` | |
| `privesc_detect` | `client privesc` | |
| `webcam_capture` | `client webcam` | needs `opencv-python`, which is the `[webcam]` extra, not a core dependency |
| `ad_enum` | `client ad_enum` | |
| `scripting_api` | `client alias` / `client exec` | |
| `activity_report` | `report` at the operator console | reads the server's database |

All 17 expose `run(args) -> str` and are reached through `ModuleLoader.execute()`.

Every module now has a contract test (`tests/test_modules.py`): `run([])` must
return a usage string rather than raise, nonsense subcommands and junk argv must
not crash, and optional dependencies (`pyperclip`, `aiohttp`) must produce an
install hint instead of an import error. `tests/test_dispatch.py` pins the argv
each `client …` prefix hands to its module.

---

## Phase 4 — Advanced / architecture

| # | Feature | Status | Reality |
|---|---|---|---|
| 14 | P2P / pivot links | ✅ wired | `client p2p` → module owns its own sockets, separate from the beacon |
| 15 | Multi-operator | 🔶 **standalone lab module** | `multi_op.py` runs its own aiohttp server with `OperatorAuth` SQLite. It imports neither `SessionManager` nor the activity log, so it is a second, separate server with its own sessions — not multi-operator on the real one. `server start` also blocks in `web.run_app()`, so it stalls the implant that issues it. Demoted deliberately: sharing state means a sync/async rewrite |
| 16 | DNS tunnelling | ✅ wired | `client dns` → own listener inside the module, separate from the beacon |
| 17 | **Dynamic module loading** (server → client) | ⬜ **deleted** | `execute_from_source()` and `load_from_server()` are gone (#81). Nothing ever supplied the server callback — no endpoint serves module source — so the pair was arbitrary-code-execution surface with 0 callers, on a channel whose only credential is the shared Fernet key. The client resolves modules from `c2/modules/` by name only. See Fixed #16 |
| 18 | Operator authentication | 🔶 **console-only, opt-in** | `operator_auth.enabled: true` makes `run_server.py` require an operator token before the console starts (`--token` / `$C2_OPERATOR_TOKEN` / prompt), with tokens stored as SHA-256 digests in `operators.db`. The implant channel is **not** authenticated — a valid `encryption.key` remains its only credential, and the wire format is unchanged. Off by default so a loopback study setup needs no token |
| 19 | Compiled implant (Go/Rust) | ⬜ absent | not built; the implant is Python |
| 20 | Kill date | ⬜ **absent** | no code |
| 21 | Working-hours restriction | ⬜ **absent** | no code |
| 22 | SaaS channels (Slack/Telegram/Discord/Gists) | ⬜ **absent** | no code |
| 23 | BOF support | ⬜ absent | needs a compiled implant |
| 24 | Remote execution (PsExec/WMI/WinRM/DCOM) | ⬜ **absent** | `wmic` appears only as an *enumeration* call in `ad_enum` / `enum_local` |
| 25 | Token manipulation / pass-the-hash | ⬜ **absent** | no code |
| 26 | In-memory evasion (sleep obfuscation, syscalls, AMSI/ETW) | ⬜ absent | requires native code; pure Python cannot do it |

---

## Fixed

1. ~~**One command per session, silently.**~~ **Fixed.** `pending_commands` now holds
   a FIFO list under the session lock; `queue_command()` returns the resulting depth and
   the console shows `(queue depth N)` when more than one is waiting. Verified live:
   three commands queued back-to-back are all delivered, in order.
2. ~~**Commands and results are unlinked.**~~ **Fixed.** `ActivityLog.log_command()`
   returns its row id and `attach_output()` updates that row, so one command produces
   one row with its output. Verified live: `echo linked-test` → a single row
   `command='echo linked-test' output='linked-test\n'`. The wire format is unchanged —
   the POST carries no id, so the log matches the oldest unanswered command for the
   session, which is correct because commands dequeue FIFO.

3. ~~**SIGTERM killed the implant uncleanly.**~~ **Fixed.** `client kill`, Ctrl-C,
   `SIGTERM` and `SIGHUP` now share one `_shutdown_resources()` path plus an `atexit`
   hook, so a PTY created after `client pty start` and a running SOCKS listener are
   both released. Verified live: exit code `143` (killed by the signal) before, `0`
   after, with the forked shell gone and port 11080 free.

4. ~~**`activity_report` cannot find its database.**~~ **Fixed.** The path is now
   `$C2_ACTIVITY_DB` → `--db` → `logging.database` resolved against the config file's
   directory → CWD, and the not-found message names the path it tried. The server
   resolves the same way, so the writer and the reader agree. Verified live: a server
   started from `/tmp/v45/elsewhere` with a config in `/tmp/v45/cfg` wrote
   `/tmp/v45/cfg/c2_activity.db`, and `activity_report.run(['commands'])` from
   `/tmp/v45/elsewhere` reported the command. Still under-reported at the time because
   `cd` responses go to `/title`; that was fixed separately (see item 7). `client
   report` also runs the module on the implant, which has no server database.
   **Fixed for real in #77:** the operator console now has `report [mode]`, which
   calls the same module with the server's resolved database path, and `client
   report` answers that the database is on the other end instead of printing a path
   it looked for on the implant. `export` writes beside the database rather than into
   `c2/client/.reports`, which from the server meant the source tree.
5. ~~**The dispatcher mangled module arguments.**~~ **Fixed.** Five `client …` branches
   sliced the command at a hardcoded offset that did not match their prefix, so
   `client clipboard status` reached the module as `['rd', 'status']` and quietly
   printed the usage line instead of "Watch: stopped"; `host_discovery`, `privesc`,
   `webcam` and `ad_enum` were wrong the same way. `client alias` / `client exec` also
   dropped the verb `scripting_api` requires, so aliases never worked at all. Every
   offset is now `len(prefix)` and `tests/test_dispatch.py` evaluates the shipped
   slice expressions. Verified live: `client clipboard status` → "Watch: stopped",
   `client privesc suid` → the SUID list, and
   `client alias create` → `client alias list` → `client exec greet` round-trips.
6. ~~**Nothing enforced the annotations or caught dead code.**~~ **Partly fixed.** CI now
   runs `ruff check` with the pyflakes rules (`F`) plus `E9` — undefined names, unused
   imports, unused locals, broken `%`-format strings, shadowed imports. Cosmetic rules
   stay off and `ruff format` is not run. Turning it on first time found 72 findings,
   four of which were real defects; checking the cleaned output by hand found two more
   of the same kind (output parsed as if it were data):
   - `ad_enum._enum_domain()` did `"nltest /dclist:%windom%" % …`, which raises
     `ValueError: unsupported format character 'w'` on **every** Windows host, so the
     domain-controller lookup never ran.
   - `privesc_detect._check_kernel_privesc()` accumulated its CVE findings into a
     `found_vulns` list it then ignored (the same strings were also appended to `lines`,
     so the report happened to be correct). Dead code, now the only path.
   - `socks_proxy` read the client's offered auth methods and then answered "no auth"
     regardless; it now refuses with `0x05 0xFF` when no-auth was not offered.
   - `webcam_capture` imported numpy/PIL purely to check they existed, and had an
     unreachable branch that always returned "requires a camera library".
   - `webcam list` ran `fswebcam --list-devices 2>&1`, and its filter matched the
     substring "found", so on a host without fswebcam it printed
     `/bin/sh: 1: fswebcam: not found` as an available camera.
   - `enum_local` string-matched the output of `sudo -n true 2>&1` to decide whether
     the user had passwordless sudo, so a host with no sudo at all was reported as
     having it. It now uses the exit status.
   - `screenshot` on Windows wrote the raw `GetDIBits` buffer into a `.png` path when
     Pillow was absent — no file header, so the upload opened nowhere. Pillow is in no
     dependency list, which made that the path every stock install took. The fallback
     now writes a real BMP (`encode_bmp()`, `b"BM"` + `BITMAPFILEHEADER` +
     `BITMAPINFOHEADER`) and returns a `.bmp` path, so the name matches the content.
   `mypy` now runs in CI against a checked-in baseline
   (`mypy_baseline.txt`, checked by `scripts/mypy_baseline.py`), so a new type error
   fails the build while the known ones do not block. The count is owned by the file,
   not by this paragraph; see Fixed #14.
7. ~~**Two implementations shipped side by side.**~~ **Fixed.** `c2_server.py`,
   `c2_client.py`, `settings.py` and the root `encryption.py` moved to `legacy/` with a
   `legacy/README.md` explaining they are reference material. The root no longer
   contains a script that fails with `PermissionError` on port 80 for a non-root user,
   and there is no longer a second config source at the top level. Verified: the four
   files still import each other from their new home, `legacy/` is in the CI
   `compileall` targets so it cannot rot silently, and `ruff check .` covers it too.
8. ~~**`cd` results were never attached, and that corrupted later rows.**~~ **Fixed.**
   The premise in the issue was slightly off: the `cd` command *did* get a row (written
   on dequeue), but the `/title` POST never attached its result. That left the row
   permanently output-less, so `attach_output()` paired the **next** command's output
   with it. Driving `cd /tmp` then `echo after-cd` on the previous code produced
   `('cd /tmp', 'after-cd\n')` and `('echo after-cd', '')` — wrong output on the wrong
   command, which is worse than a missing row. `do_POST` now records the `/title`
   branch the same way it records a normal response, so the two pair 1:1 and every
   command keeps its own output:

       (1, 'cd /tmp',      '/tmp')
       (2, 'echo after-cd', 'after-cd\n')
       (3, 'cd /var',      '/var')
9. ~~**No dependency lockfile.**~~ **Fixed.** `requirements.lock.txt` pins the core
   dependencies plus `[dev]` and the whole transitive tree, generated by `pip-compile`
   from `pyproject.toml` **on the 3.10 floor**, so one lock installs on every Python
   version `requires-python` supports. CI's `tests on the lockfile` job installs it on
   both 3.10 and 3.12 and runs `pip check`, and `tests/test_lockfile.py` fails when
   `pyproject.toml` declares something the lock does not pin or a pin falls below a
   declared floor. That check is static on purpose: a
   "recompile and diff" job goes red whenever an unrelated transitive package publishes,
   which teaches people to ignore it. Verified: the lock installs into a clean target
   and the suite passes on it; deleting a declaration from the lock, adding a dependency
   to `pyproject.toml` without regenerating, and lowering a pin all fail the tests.
10. ~~**`multi_op` implied it shared the team server's state.**~~ **Demoted, not fixed.**
    It imports neither `SessionManager` nor the activity log (asserted by AST in
    `tests/test_multi_op_standalone.py`), so calling it "multi-operator" was misleading.
    Module docstring, `run()` help, `USER_GUIDE.md`, `README.md` and `AGENTS.md` now
    describe it as a standalone lab server. While verifying that, `server start` turned
    out to block for the life of the process — `web.run_app()` returns only at shutdown —
    so firing it at an implant stalls that implant's beacon loop and the console loses
    the implant. That is now stated in the docs and the module, and `run()` no longer
    reports "started" for a server that has already stopped. Making the real server
    multi-operator remains a sync/async rewrite.
11. ~~**The real server had no operator authentication at all.**~~ **Fixed for the
    console, opt-in.** `operator_auth.enabled: true` makes `run_server.py` refuse to
    bind until it has an operator token — `--token`, then `operator_auth.token`, then
    `$C2_OPERATOR_TOKEN`, then an interactive prompt when stdin is a terminal. The
    first operator is created out of band with
    `python3 run_server.py --create-operator <username>`, which prints the token once
    and stores only its SHA-256 digest in `operators.db` (anchored to the config
    file's directory). `--list-operators` shows names and last logins, never tokens.
    Verified live: with auth on, a missing database, a wrong token and a headless start
    with no token each fail with an actionable message and exit status 2; with a valid
    token the console comes up "authenticated as alice" and a command still round-trips
    to a live implant.
    **The design decision, stated plainly:** the implant channel is *not*
    authenticated. A valid `encryption.key` remains the only credential an implant
    presents; `c2/server/handler.py` and the client are untouched, so the wire format,
    paths and Fernet envelope are exactly as before. Authenticating implants would
    change the protocol on both sides and is a separate, coordinated change.
    Default is off so a loopback study setup needs no token.
12. ~~**Domain fronting was a config block nothing read.**~~ **Deleted.** `default.yaml`
    carried a `domain_fronting:` block (`enabled`, `cdn_host`, `real_host`,
    `host_header`) and `config.py` listed the section in `MAPPING_SECTIONS` so it was
    validated as a mapping — but no Python file read a single one of its keys, so
    `enabled: true` changed nothing. The block, the allow-list entry and the doc
    references are gone.
    **Why delete rather than wire:** fronting depends on a CDN honouring a `Host` header
    that disagrees with the TLS SNI name, and most CDNs including CloudFront now refuse
    that. An implementation would pass only against a CDN you control, which is the same
    half-wired state in a new place. Deleting is also reversible — the config is in git
    history — whereas a client-side code path with no honest test is not.
13. ~~**`screenshot.encode_base64` was a second transport nothing called.**~~ **Deleted.**
    The helper base64-encoded a file "for transmission" and had **0 callers** — the client
    reads the capture and calls `cipher.encrypt()` itself in `_handle_screenshot()`. Base64
    of a full-resolution screenshot is also ~33% larger than the ciphertext that path
    actually sends, so a reader who wired the helper up would have uploaded more than
    necessary. The function and its now-unused `base64` import are gone; `ruff` confirmed
    the import was unreferenced once the function left. Same reasoning as Fixed #12 —
    deleting is reversible, a half-wired second path is not.
14. ~~**The "~60 mypy findings" claim was unverifiable prose, and nothing gated the
    annotations.**~~ **Fixed in #79.** `mypy` now runs in CI as a **baseline gate**
    rather than a clean run: `mypy_baseline.txt` lists the known findings and
    `python scripts/mypy_baseline.py --check` fails on a finding that is not in it
    *and* on an entry that no longer reproduces, so the file cannot rot and each fix
    ratchets it down. That command prints the current count; no file restates it.
    **The number was never stable enough to put in prose.** The issue measured 93
    errors in 21 files on `8f56603`; that exact figure does not reproduce there today
    — mypy 2.5.0 reports 84 and the 1.8–1.11 series reports 87–89 — because a
    release can reword a message or start checking something new. The count also
    moves with the target and with which extras are installed: `websockets` alone
    adds about forty findings, and `win32` versus `darwin` differ by seven. So
    `[tool.mypy]` pins `no_site_packages`, `python_version = "3.10"` and
    `platform = "linux"`, and `mypy` is pinned exactly in `[dev]`. Every "~60" in
    `AGENTS.md`, `README.md`, `CONTRIBUTING.md` and this file is gone.
    **One real finding fixed on the way:** `capture_screenshot()` was annotated
    `output_path: str` while both call sites pass `str | None` — the bug the issue
    called out as not cosmetic. It now reads `str | None`, which is what it always
    did.
15. ~~**`hide_in_headers` / `hide_in_cookies` were profile keys nothing read.**~~
    **Deleted.** `jquery_cdn.yaml` — the worked example `README.md` tells a reader to
    copy — ended in a `data:` block promising "hide data in custom headers" and "hide
    data in the Cookie header". No Python file read either key, so `true` changed
    nothing. `amazon_cdn.yaml` never had the block. It is gone, and
    `tests/test_profiles.py::TestProfileDataBlockStaysRemoved` fails if it comes back
    in any profile or if a shipping module starts reading the keys.
    **Why delete rather than wire:** the flag names two carriers, and neither suits the
    payload this protocol actually carries. A request header line is capped by
    `http.client._MAXLINE` (64 KiB) and the server answers `431` past it — measured at
    ~70 KB for a custom header and ~66 KB for `Cookie`. Fernet expands plaintext ~1.33x,
    so a header-borne payload tops out near 48 KB of command output, while the body
    path it would replace has only `server.max_upload_bytes` (64 MiB) above it. Worse,
    it is the *response* direction that would need the header: the request direction
    already hides the token in the URI, and the POST body carries output of unbounded
    size. Half-wiring only the poll would be the same misleading state in a new place.
    Same reasoning as Fixed #12: deleting is reversible, a client-side path with no
    honest test is not.
16. ~~**Dynamic module loading was a loader with no transport under it.**~~ **Deleted.**
    `ModuleLoader` carried `execute_from_source(source, args)` — a temp file plus
    `exec_module` — and `load_from_server(name, server_callback)`, which fed it source
    fetched by that callback. Nothing ever supplied the callback: no endpoint serves
    module source, so the pair had **0 callers** outside `loader.py` and a test file.
    Both are gone, along with the `tempfile` import they alone needed; the loader now
    exposes `list_modules()`, `load_module()` and `execute()` and nothing else.
    **Why delete rather than wire:** the "feature" is arbitrary code execution on the
    implant, delivered over a channel that authenticates with a shared Fernet key and
    no operator identity (`operator_auth` covers the console only). Wiring it would
    mean adding an endpoint that ships Python source to an implant, which is a change
    to the trust model, not a small feature — the issue itself says it "deserves its
    own design note first". Deleting is reversible (git history); a half-wired
    remote-code path with no honest test is not, which is the same call Fixed #12 and
    Fixed #13 made.
    `tests/test_modules.py::TestRemoteModuleLoadingStaysRemoved` pins the removal three
    ways: the loader's public surface is exactly the three name-based methods, no
    shipping module mentions either removed name, and the client's AST uses only
    `loader.execute`. All three were verified against a deliberate re-add.

17. ~~**Console output interleaved with typing, and nothing serialised stdout.**~~
    **Fixed in #86.** Every operator-facing write now goes through
    `c2/server/console.py`, which is one lock and one `write()` per logical message.
    The handler's output path, its diagnostics, the WebSocket server's connection
    messages and the whole operator console were converted; `help`, `sessions`,
    `prune` and the kill/use notices each became a single message instead of one
    `print()` per line. `begin_prompt()` / `end_prompt()` bracket the blocking read,
    so a message that arrives while the operator is at the prompt is emitted on a
    clean line with the prompt redrawn under it — the console prints the prompt
    itself and hands `input()` an empty string, so showing the prompt and arming the
    redraw are one locked step and a message cannot print the prompt twice. The
    escape sequence is written only when the stream says it is a tty, so a redirect
    or a pipe gets plain text.
    **What this does not do:** restore the characters the operator had half-typed.
    That needs raw-mode line editing per platform (`termios` versus `msvcrt`), which
    is the cross-platform cost that kept option B out of the issue. The tty line
    discipline still holds the buffer, so Enter submits the whole line — only its
    display is cleared. Verified live in a pty: a message arriving mid-word renders
    as `operator@server:~$ half-typed` / `\r\e[KANSWER1` / `ANSWER2` /
    `operator@server:~$ -rest`, and the implant received `half-typed-rest`.
    **Option C is the shape to grow into** if the console ever stops blocking in
    `input()`; the `say()` call sites are already that seam. Pinned by
    `tests/test_console_output.py` (the writer, including a two-thread contiguity
    test that fails without the lock) and `TestConsoleOutputIsSerialised` in
    `tests/test_console.py` (one message per console command).

18. ~~**No entry point reports its version.**~~ **Fixed in #87.** `pyproject.toml`
    declared `version = "0.1.0"` and nothing read it, so a bug report could not name
    the build and `pip show` was the only place the number appeared. `--version` now
    works on `run_server.py`, `run_client.py`, `generate_payload.py` and the
    `c2-server` / `c2-client` / `c2-payload` console scripts, printing
    `c2-tool <version>` and exiting 0 before the config is read or a port is bound.
    The number comes from `importlib.metadata.version("c2-tool")`, so it is the
    installed metadata rather than a second copy that could drift; a checkout that was
    never installed, and a PyInstaller payload (which bundles no `.dist-info`), report
    `c2-tool unknown` rather than raising `PackageNotFoundError`. The server's listen
    line and the client's "connected to …" line — HTTP and WebSocket both — carry the
    label, which is where an operator looks. No `protocol` constant was invented: the
    wire format is unchanged, and naming a protocol version is a change to both sides.
    Verified live: all six commands print `c2-tool 0.1.0` and exit 0, the same three
    print `c2-tool unknown` with the distribution metadata removed, and a loopback
    run showed the label on both banners.

19. ~~**No coverage measurement, so "579 tests" said nothing about what is exercised.**~~
    **Fixed in #80.** `pytest-cov` is in `[dev]` and the lock, and
    `python -m pytest --cov` measures `c2/` and `config/` with the missing line
    ranges, locally and on CI. The tree measures **55.7%**, and
    `[tool.coverage.report].fail_under = 55.4` makes a drop fail the build — a
    ratchet, not a target. The scope lives in `[tool.coverage.run]` so a bare `--cov`
    is the whole command, and the 3.12 CI leg appends the per-file table to the job
    summary, so the number is visible on a PR without opening a log. The 3.10 leg
    deliberately runs without `--cov`: it proves the suite passes on the floor with
    no coverage installed, and therefore that measuring coverage changes nothing
    about what the tests do. **The issue's suggested "report first, decide on a gate
    later" is honoured in the config rather than by waiting:** the baseline was read
    and the floor set in the same change. **The floor is 0.26 points under the
    measurement, not 0.07, because the measurement is host-dependent:** six statements in
    `portscan` (whether `connect_ex` raises or returns) and `privesc_detect` (whether
    `/var/run/docker.sock` exists) depend on the machine, and readings have come back
    0.13 points apart. A floor inside that band would answer "which runner is this"
    instead of "did coverage drop", so the gate sits below it and still trips on
    anything as large as a module losing its tests. **The floor has ratcheted four
    times:** it was 46.8 against a 47.07% tree and moved to 47.7 when #99 added
    `c2/version.py` and the total rose to 47.96%, moved to 50.3 after the
    browser-data tests took the total to 50.56%, then to 51.3 after the shared
    platform-data interface and its tests took it to 51.59%, and now to 55.4 after
    the response-shaping (#121) and result-delivery (#136-#140) work took it to
    55.66%. The tree now measures
    55.7% against that 55.4 floor — a 0.26-point margin, about 13 of the 5,079
    measured statements. The rounded gate trips below 55.35%, after about 16 statements
    newly go dark. A floor left behind stops ratcheting. The gate is on the **total**,
    not per file, because `screenshot`, `keylogger`, `webcam_capture` and
    `browser_cookies` are gated on Windows, macOS or
    root and their numbers describe the runner; the docs say so, so the next person
    does not "fix" one by deleting its tests.

20. ~~**The persistence config block's four enable flags were read by nothing.**~~
    **Deleted.** `default.yaml` documented `cron`, `systemd`, `registry_run` and
    `scheduled_task` as if they selected behaviour. `_handle_persistence()`
    dispatched on the operator command (`client persist cron|systemd|registry|task`)
    and never consulted those keys; only `systemd_service_name` and `task_name`
    were read. Setting a flag to `true` installed nothing, and `false` prevented
    nothing. The flags are gone, the two name keys stay, and
    `tests/test_config.py::TestPersistenceFlagsStayRemoved` fails if a flag
    returns to the bundled YAML or if shipping code starts reading one.
    **Why delete rather than wire:** persistence is an explicit operator action
    at engagement time, so a config-level enable flag has no moment to act on.
    Same reasoning as Fixed #12 and Fixed #15: deleting is reversible, a
    half-wired block is not.

21. ~~**Every profile carried a `method:` key that no code read.**~~ **Deleted.**
    Both shipped profiles listed `method:` under each of the five request blocks,
    and `USER_GUIDE.md`'s custom-profile example copied it. The client hardcodes
    the verb at each call site (`session.get` / `session.post` / `session.put`)
    and the handler routes by `do_GET` / `do_POST` / `do_PUT`, so editing the
    key changed nothing. The keys are gone, `AGENTS.md` records that the verb is
    fixed by the protocol, and
    `tests/test_profiles.py::TestEveryProfileKeyHasAReader` fails if a shipped
    profile grows a key outside the live contract (or if `method:` comes back).
    **Why delete rather than wire:** a configurable verb is a protocol change on
    both sides — the handler's three `do_*` methods are the routing table — and
    belongs in its own change, not a decorative key. Same call as Fixed #12 and
    Fixed #15.

---

## Known defects still open

1. **Mismatched keys are loud on both sides, not a hang.** The client prints a
   one-shot warning naming `encryption.key` on the first HTTP 400, and the server
   names `encryption.key` once per source address instead of re-dumping the
   undecryptable token on every poll. The implant keeps polling (a key can be
   fixed without redeploying); both consoles now say which side is out of sync.
2. ~~**Each client start is a new session, and the dead one stayed active.**~~ **Fixed.**
   Session ids are still `user@host@epoch`, but the lifecycle is now explicit:
   `sessions` shows last-beacon age and queued-command count, `kill <id>` and
   `prune [secs]` drop a dead session's whole record (name, timestamp, queue), and
   dropping the active one moves the pointer to the newest live session instead of
   leaving commands addressed to a corpse. `server.auto_switch_on_new_session`
   (default `false`) follows a newly registered implant when the old active one has
   been quiet for two jittered beacon intervals. The id-1 sentinel is also no longer
   sticky: a fresh server adopts the first implant that registers. Verified live:
   three restarts produce three sessions that `prune 0` removes, and the next command
   lands on the surviving implant.
3. **`browser_cookies` does not decrypt on Linux or macOS.** Both browser-data
   harvesters now call the shared `c2/modules/_platform_data.py` interface. The Windows
   backend decrypts legacy DPAPI blobs (`CryptUnprotectData`); modern Chrome uses
   AES-GCM with a key stored in `Local State`, so anything else comes back
   `unavailable` and `browser_cookies` falls back to base64. There is no dedicated
   macOS helper and no Linux/macOS key derivation, so those platforms report
   `unsupported`; cookie values come back base64-encoded and `credharvest` passwords
   stay `[encrypted] N bytes`. No third-party dependency is involved: processing uses
   stdlib `sqlite3`/`base64`/`tempfile` and Windows `ctypes`; `keyring` is absent and
   `cryptography` serves transport encryption only.
4. ~~**No type checker in CI.**~~ **Fixed in #79.** `mypy` runs against a checked-in
   baseline (`mypy_baseline.txt`), so a new error fails the build while the known ones
   do not block, and fixing one deletes its line. The clusters the issue named — the
   handler's class-attribute assignments and the `Config` unions — are still the first
   worth carving out. See Fixed #14 for why the count depends on the target and the
   installed extras, and for the command that prints it.

---

## Next, in order

Done on `cursor/dev-scaffolding-493e` (see "Development scaffolding" below):
test suite, `pyproject.toml`, the queue fix, result linking, `LICENSE`,
`CONTRIBUTING.md`, and the `FEATURE_ROADMAP.md` / `.cursorrules` rewrite.

Still open, in priority order:

Nothing. Every transport now either works or is gone: HTTP and WebSocket are both
selectable, mTLS layers on either, and the dead domain-fronting block was deleted
(Fixed #12). What remains is the Phase 4 backlog — the modules and channels listed as
absent above.

New channels start from a design discussion rather than a stub: half-wired code
is what #37 spent three PRs clearing out.

The items this section used to carry are all closed: transports (Fixed #12), session
lifecycle (Fixed #2 — `kill`/`prune`, auto-switch, first-implant adoption) and operator
auth (Phase 4 row 18, Fixed #11).

## Development scaffolding

Added on `cursor/dev-scaffolding-493e` — the repo previously had none of this:

| Thing | State |
|---|---|
| `tests/` | 863 tests, hermetic (no network, no root): 830 passed / 33 skipped on a bare `.[dev]` install (~9 s), 862 passed / 1 skipped with the optional extras (~22 s) |
| CI | `.github/workflows/tests.yml` — `ruff check` (pyflakes + `E9`, defect-only, no formatting), pytest on 3.10 and 3.12 (3.12 also measures coverage against the `fail_under` floor and writes the table to the job summary), `compileall`, a `mypy` job that compares the tree against `mypy_baseline.txt` on 3.10 (new findings fail, known ones do not), a `websocket-floor` job that pins `websockets` to the exact floor `pyproject.toml` declares (and proves the newest release below it is refused), plus a loopback smoke test that asserts a session registers and a command round-trips |
| Packaging | `pyproject.toml` — `requires-python = ">=3.10"`, extras `[console]`, `[multiop]`, `[websocket]`, `[clipboard]`, `[keylogger]`, `[webcam]`, `[build]`, `[dev]` and `[all]` (every runtime extra); console scripts `c2-server`, `c2-client`, `c2-payload`. All six commands take `--version`, read from the installed distribution metadata (Fixed #18) |
| Licence | `LICENSE` — MIT |
| Contributor guide | `CONTRIBUTING.md` — setup, test commands, conventions, commit-identity rule |
| Roadmap | this file, rewritten with verified wired/library-only/absent status |
| Agent rules | `.cursorrules` rewritten — it previously described only the legacy single-file design and told agents `settings.py` was the config source |

Run it:

```bash
pip install -e ".[dev]"
python -m pytest -q
```

The smoke job matters as much as the unit tests: neither the entry-point crash nor the
percent-encoded-token bug showed up in unit tests alone.

---

## Architecture notes

The package (`c2/`, `config/`, `run_*.py`) is the supported design: threaded stdlib
server, YAML config with `--config` / `$C2_CONFIG` precedence, queued commands so the
handler never blocks on `input()`, SQLite logging, and a plugin directory.

Limits worth knowing before designing around them:

- **Python-only implant** — no in-memory evasion, no BOFs, no true shellcode.
- **Transport is chosen once, from config** — `transport.type` selects `http` (default)
  or `websocket`; `mtls.enabled` independently upgrades either one to TLS. The two are
  read once at startup, so switching mid-run needs a restart. There is no third
  transport: domain fronting was deleted rather than left half-wired (see Fixed #12).
- **In-process session state** — restarting the server loses sessions and every pending
  command; only the activity DB survives.
- **Modules ship with the implant, not from the server** — the loader resolves a name
  against `c2/modules/` and there is no wire path that delivers Python source. A new
  module needs a rebuilt payload or a `client download` of the file; the server cannot
  push one (see Fixed #16).
- **The implant channel is not authenticated** — a valid `encryption.key` is the only
  credential an implant presents. Operator-console auth (`operator_auth.enabled`) is
  opt-in and covers the console only, by design.
