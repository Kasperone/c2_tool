# C2 Tool — Technical Reference (AGENTS.md)

## Overview

Modular Python C2 framework with YAML config, plugin system, multiple transports, and
post-exploitation modules. Built from a flat-file HTTP C2 into a package-structured system.

**Authorized penetration testing and educational purposes only.**

## Architecture

```
c2_tool/
├── config/
│   ├── default.yaml          # Main config (ports, keys, beacon, logging, mTLS, profile)
│   ├── config.py             # YAML loader + Config class with attribute access
│   ├── profile_handler.py    # Malleable profile: rotated headers, URI building
│   └── profiles/             # Per-profile YAML (jquery_cdn, amazon_cdn, ...)
├── c2/
│   ├── client/
│   │   ├── client.py         # Main loop: beacon, command dispatch, module calls
│   │   ├── beacon.py         # jittered_sleep()
│   │   ├── commands.py       # run_shell_command(), change_directory()
│   │   └── pty_shell.py      # PTYSession: persistent shell via pty.fork()
│   ├── server/
│   │   ├── server.py         # run_server(): handler, session mgr, logging, operator console
│   │   ├── handler.py        # C2Handler (BaseHTTPRequestHandler) with profile-aware routing
│   │   ├── console.py        # Console: the one serialised, prompt-aware output path (#86)
│   │   ├── operator_auth.py  # console token auth (opt-in, console only, no wire change)
│   │   └── sessions.py       # SessionManager: state, command queue, kill/prune, auto-switch
│   ├── transport/
│   │   ├── mtls.py           # CA/cert generation, SSL contexts, pinning — wired via mtls.enabled
│   │   ├── selection.py      # transport.type: "http" | "websocket" (port, path, URL)
│   │   ├── socks_proxy.py    # SOCKS5 proxy (SOCKSProxy + Tunnel)
│   │   └── websocket.py      # WebSocketClient + WebSocketServer (synchronous)
│   ├── modules/
│   │   ├── loader.py         # ModuleLoader: name-based import from this directory
│   │   ├── _platform_data.py # Shared unprotect() interface for protected browser data
│   │   ├── portscan.py       # TCP connect scan, port ranges, service detection
│   │   ├── credharvest.py    # Chrome/Edge creds, SSH keys, WiFi, shell history
│   │   ├── screenshot.py     # Cross-platform capture (GDI, screencapture, scrot)
│   │   ├── keylogger.py      # Windows GAK / Linux evdev / macOS pynput
│   │   ├── rportfwd.py       # ReverseForward + TunnelPair (bidirectional relay)
│   │   ├── persistence.py    # cron, systemd, registry Run, scheduled tasks
│   │   ├── p2p_pivot.py      # PivotNode: TCP chaining between implants
│   │   ├── dns_tunnel.py     # DNSTunnelServer/Client: TXT record tunnel
│   │   ├── multi_op.py         # AsyncC2Server (aiohttp) + OperatorAuth — standalone lab server
│   │   ├── enum_local.py     # Local recon: OS, user, network, processes, security products
│   │   ├── browser_cookies.py  # Session cookie theft: Chrome, Firefox, Edge, Brave
│   │   ├── clipboard_monitor.py  # Clipboard read, credential detection, watch mode
│   │   ├── host_discovery.py   # ARP scan + ICMP ping sweep
│   │   ├── privesc_detect.py   # SUID/SGID, sudo misconfigs, Docker escape, kernel CVEs
│   │   ├── webcam_capture.py   # Photo/video from system cameras
│   │   ├── ad_enum.py          # AD domain recon: users, groups, computers, GPOs
│   │   ├── scripting_api.py    # Alias storage + multi-step command execution
│   │   └── activity_report.py  # Session stats, command reports, timeline export
│   ├── crypto/
│   │   └── encryption.py     # create_cipher() — Fernet factory
│   ├── logging/
│   │   └── activity_log.py   # ActivityLog: SQLite sessions/commands/events
│   └── version.py            # get_version()/version_label() — --version, read from metadata
├── payloads/
│   └── generator.py          # PyInstaller wrapper + PowerShell stager
├── run_server.py             # Server entry point
├── run_client.py             # Client entry point
├── generate_payload.py       # Payload generation CLI
├── requirements.txt
│
└── legacy/                   # Original single-file version, archived for reading
    ├── README.md             # What it is, why it moved, how to run it (unsupported)
    ├── c2_server.py          # Original monolithic server (binds port 80)
    ├── c2_client.py          # Original monolithic client
    ├── encryption.py         # Original import-time cipher from settings.KEY
    └── settings.py           # Original hardcoded settings
```

## Communication Protocol

| Direction | Method | Path (default) | Purpose |
|-----------|--------|---------------|---------|
| Client→Server | GET | `/book?isbn=<client_id>` | Poll for command |
| Client→Server | GET | `/author?name=<filepath>` | Download file |
| Client→Server | PUT | `/reviews/<filename>` | Upload file |
| Client→Server | POST | `/inventory` | Command output |
| Client→Server | POST | `/title` | CWD update (also recorded as a command result) |

Paths are overridden by malleable profiles (`config/profiles/*.yaml`).
With a profile active, URIs look like `/ajax/libs/jquery/3.7.1/jquery.min.js?v=abc123`.

## Command Protocol

Every client-side command is prefixed with `client`:

| Command | Action |
|---------|--------|
| `client download <path>` | Transfer file from server to client |
| `client upload <path>` | Transfer file from client to server |
| `client zip <path>` | AES-encrypt file (zip+LZMA) |
| `client unzip <path>` | Decrypt zip |
| `client kill` | Terminate implant |
| `client sleep <secs>` | Pause polling |
| `client pty start` | Start persistent PTY shell |
| `client pty close` | Close PTY |
| `client pty <cmd>` | Send command to PTY |
| `client persist cron\|systemd\|registry\|task` | Install persistence |
| `client socks start [port]` | Start SOCKS5 proxy on implant |
| `client socks stop` | Stop SOCKS5 proxy |
| `client scan <host> [ports] [timeout]` | TCP port scan |
| `client screenshot [path]` | Capture screen and auto-upload |
| `client enum [all\|os\|user\|network\|processes\|security]` | Local system enumeration |
| `client cookies [all\|chrome\|firefox\|edge\|brave\|domain <domain>]` | Browser cookie extraction |
| `client clipboard [monitor|watch [secs]|stop|status]` | Clipboard monitoring |
| `client host_discovery [all|arp|icmp|subnets]` | ARP/ICMP host discovery |
| `client privesc [all|suid|sudo|capabilities|kernel|docker]` | Privesc detection |
| `client webcam [list|capture|record]` | Webcam photo/video capture |
| `client ad_enum [all|domain|users|groups|computers|gpo|trusts|acl]` | AD enumeration |
| `client alias [create|list|remove]` | Alias management |
| `client exec <name> [args...]` | Execute alias/script |
| `client report` | Answers that reports live on the server; use the console `report` verb |
| `client keylog start\|stop\|dump\|status` | Keylogger |
| `client credharvest all\|ssh\|chrome\|history\|wifi` | Credential harvesting |
| `client rportfwd create <id> <lport> <rhost> <rport>` | Reverse port forward |
| `client rportfwd remove <id>` | Close tunnel |
| `client rportfwd list` | Show active tunnels |
| `client p2p create_pivot <name> <host> <port>` | P2P pivot node |
| `client p2p create_leaf <name> <pivot_host> <port>` | P2P leaf node |
| `client dns server start <domain> <key>` | DNS tunnel server |
| `client dns client query <domain> <key> <sid> <data>` | DNS tunnel client |
| `client multiop server start [host] [port]` | Standalone async lab server — separate from the team server; blocks the implant, see `USER_GUIDE.md` |
| `client multiop operator create <username>` | Create operator token (standalone server only) |
| `client module <name> [args...]` | Execute arbitrary module |
| `cd <dir>` | Change directory (no prefix) |
| `<any other text>` | Shell command (no prefix) |

Server-side commands (operator console):
- `sessions` — list connected sessions, with last-beacon age and queued-command count
- `use <id>` — switch active session
- `kill <id>` — drop a session and its queue (does not signal the implant); a
  non-session numeric argument is queued to the implant as `kill <pid>`
- `prune [secs]` — drop sessions quiet longer than N seconds (default 300)
- `report [all|sessions|commands|timeline|export]` — report on this server's activity
  log. Calls `activity_report.run()` with the database path the server already
  resolved, so there is one implementation with two entry points. `client report`
  cannot do this: the database is on the server, so the implant answers by naming
  this verb instead
- `help` / `?` — show the console commands
- `exit` / `quit` — stop the server (Ctrl-C also works; closing stdin serves headless)
- Anything else is queued for the active session's next beacon

## Session Model

`SessionManager` (c2/server/sessions.py) holds all state:
- `sessions` dict: {session_id: client_string}
- `pending_commands` dict: {session_id: [command, ...]} — FIFO list, appended by the
 operator and popped on each beacon. Guarded by `self.lock`; `queue_command()` returns
 the depth so the console can report it
- `last_seen` dict: {session_id: monotonic timestamp} — powers the `(last beacon Ns ago)` column
- `active_session_id`, `active_cwd`, `client_account`, `client_hostname`

Session ids are `account@hostname@epoch`, so every implant restart is a new id and the
old one is dead. `kill_session(session_id)` and `prune(max_age_seconds)` remove the
whole record (name, timestamp and queue) — nothing in them signals an implant, which
is what `client kill` is for. When the removed session was the active one the manager
moves to the newest live session, or back to the id-1 sentinel when none are left.
`server.auto_switch_on_new_session` (default false) makes a newly registered implant
active when the old active one has been quiet longer than
`server.auto_switch_quiet_seconds`; that threshold is derived from the beacon interval
when unset. The switch is reported through `take_auto_switch()`, which the console
polls, so the HTTP thread never prints.

The server no longer blocks on `input()` during an HTTP request. Commands are
queued asynchronously and delivered when the implant next beacons in.

## Config System

`config/default.yaml` is the runtime config. Key sections:

```yaml
network:
  port: 8080
  bind_address: ""
  c2_server: "localhost"
beacon:
  sleep_seconds: 60
  jitter_percent: 20
server:
  storage_dir: "incoming"
  max_upload_bytes: 67108864   # 64 MiB; 0 or null = unlimited (risky)
  input_timeout: null
  keep_alive_cmd: "date +%R"
  auto_switch_on_new_session: false   # follow a new implant when the active one is quiet
  auto_switch_quiet_seconds: null     # null derives it from the beacon interval
logging:
  enabled: true
  database: "c2_activity.db"
persistence: { systemd_service_name: "sysupdate", task_name: "SystemHealthMonitor" }  # names for `client persist`; method is the operator command
transport: { type: "http", ws_port: 8765, ws_path: "/ws" }  # type: http | websocket
operator_auth: { enabled: false, database: "operators.db", token: null }
mtls: { enabled: false, ca_cert: null, server_cert: null, pinned_server_fingerprint: null, ... }
profile: null              # or "jquery_cdn" / "amazon_cdn"
payload: { output_format: "exe", ... }
```

Load at runtime: `from config import load_config; cfg = load_config("config.yaml")`
Access via attribute: `cfg.beacon.sleep_seconds`, `cfg.network.port`, etc.

A loaded `Config` remembers the file it came from (`cfg.source_path`). Every
relative path in the config — notably `logging.database`, `operator_auth.database`
and `server.storage_dir` — must be resolved with `cfg.resolve_path(value)`, which
anchors them to the config file's directory. The server and `activity_report` both
use it, so the writer and the reader agree no matter which directory each process
was started from. `run_server()` resolves `server.storage_dir` before creating it
and stores that absolute path on the config the handler reads, so uploads land in
the directory beside the config file.

## Operator Authentication

`c2/server/operator_auth.py`. **Opt-in and console-only.**

- `operator_auth.enabled: true` makes `run_server()` authenticate the operator before
  it creates the storage dir or binds a port, so a rejected operator leaves nothing
  behind. Token precedence: `--token` → `operator_auth.token` → `$C2_OPERATOR_TOKEN` →
  interactive `getpass` prompt. `ConfigError` (exit 2) otherwise.
- `run_server.py --create-operator <username>` prints the token once and stores only
  its SHA-256 digest; `--list-operators` shows names and last logins, never tokens.
  `operator_auth.database` resolves against the config file like `logging.database`.
- **The implant channel is not authenticated.** A valid `encryption.key`
  is still the only credential an implant presents; `handler.py` and the client do not
  import the module, and `tests/test_operator_auth.py` pins that with an AST check.
  Authenticating implants is a protocol change on both sides, so it belongs in its own
  coordinated change rather than an add-on to this one.
- Default `false` on purpose: the two-terminal loopback walkthrough in `README.md` must
  keep working with no token.

## Version Reporting

`c2/version.py` is the only place the version is resolved, and `pyproject.toml` is the
only file that names it.

- `get_version()` calls `importlib.metadata.version("c2-tool")` and returns
  `"unknown"` when the distribution is not installed — a checkout run without
  `pip install -e .`, and a PyInstaller payload, which bundles no `.dist-info`. Only
  `PackageNotFoundError` is swallowed; any other metadata failure is a real defect.
- `version_label()` formats `c2-tool <version>` for the banners.
- `--version` is wired on all three entry points and on the `c2-server` / `c2-client` /
  `c2-payload` console scripts (`action="version"`), so it prints and exits 0 during
  argument parsing, before the config is read or a port is bound.
- The server's listen line and the client's "connected to …" line (HTTP and WebSocket
  alike) carry the label, so a bug report can name the build.
- Do not hardcode the number anywhere: `tests/test_version.py` greps the shipping tree
  for the string `pyproject.toml` declares and fails on a hit. It also pins the
  `unknown` fallback through a patched metadata lookup, so the test needs nothing
  installed.

There is deliberately no `protocol` constant. The wire format is the Fernet envelope on
the existing paths; recording a version for it is a change to both sides, not a
bookkeeping edit (see "Do Not" in `.cursorrules`).

## Malleable Profiles

Profiles in `config/profiles/*.yaml` define:
- `uri_pattern` — base path for each request type
- `uri_random_suffix` — append `?v=random6` per request
- Header dicts with `_rotation` lists (User-Agent, Accept-Language, Referer)
- `post_key` for POST request form fields
- `response_status`, `response_headers`, `response_body` — shape server replies for
  that request type. `response_status` applies to success replies only (error codes
  such as 400/404/413 stay truthful); `response_body` is a decoy used only when the
  protocol has no payload of its own (the poll token and file bytes still win).
  `http.default_response` shapes replies to paths that match no endpoint.

Both directions read the profile through `config/profile_handler.py`: client-side
`build_request_headers()` / `build_uri()` and server-side `build_response_headers()` /
`build_server_response()`. Every server reply goes through `C2Handler._http_response()`,
which emits the shaped status, headers, `Content-Length` and body. With no profile the
handler keeps its bare status-only replies.

The HTTP verb is fixed by the protocol (GET for poll and file download, POST for
output/cwd, PUT for upload); the handler's `do_GET`/`do_POST`/`do_PUT` routing enforces
one verb per path. Profiles shape URIs and headers only — there is no `method:` key.

Activate via `profile: jquery_cdn` in default.yaml or `C2_PROFILE` env var.

## Transports

`transport.type` selects the **command channel**; both entry points read it, so the two
sides cannot disagree.

| Value | What happens |
|---|---|
| `http` (default) | The implant polls `GET <request uri>` every `beacon.sleep_seconds` |
| `websocket` | The implant holds one connection open on `transport.ws_port`; each connection thread drains the shared `SessionManager` queue between `recv()` timeouts |

- The HTTP listener is **always bound**, in both modes, because file transfer and the
  mTLS-wrapped endpoints stay HTTP. `websocket` therefore adds a port rather than
  replacing one, and the server refuses `transport.ws_port == network.port` because the
  stdlib HTTP server cannot upgrade a connection in place.
- `mtls.enabled` independently upgrades either channel to TLS. It cannot be combined with
  `http.proxy` (the proxy would terminate TLS and drop the client certificate and pin).
- Selection lives in `c2/transport/selection.py`, kept dependency-free so the server can
  validate config and fail before binding, and can defer importing the optional
  `websockets` package until the answer is actually "websocket".
- Both paths share the semantics, not just the envelope: `client kill` goes through
  `SessionManager.kill_session()` and results go through `record_output()` on either
  transport.
- Domain fronting was removed rather than left half-wired — see `FEATURE_ROADMAP.md` →
  Fixed #12. A `domain_fronting:` block only means something with an implementation and
  a test that does not need a CDN you control.

## Plugin System

Modules live in `c2/modules/`. Each must expose:

```python
def run(args: list[str]) -> str:
    ...
```

One loading path: **`ModuleLoader.load_module(name)`** imports from
`c2/modules/<name>.py`, and `ModuleLoader.execute(name, args)` wraps it. `execute_from_source()`
and `load_from_server()` were deleted in #81 (see `FEATURE_ROADMAP.md` → Fixed #16):
no endpoint ever served module source, so they were arbitrary-code-execution surface
with 0 callers. Modules are loaded from `c2/modules/` by name.

Built-in modules (18, plus the loader): portscan, credharvest, screenshot, keylogger,
rportfwd, p2p_pivot, dns_tunnel, multi_op, persistence, enum_local, browser_cookies,
clipboard_monitor, host_discovery, privesc_detect, webcam_capture, ad_enum,
scripting_api, activity_report

`_platform_data.py` is a private shared helper rather than a dispatchable module. Its
`unprotect(data)` returns an `UnprotectResult` with status `ok`, `unavailable`,
`unsupported` or `invalid`; `browser_cookies` and `credharvest` use it so platform data
handling lives in one place. Windows DPAPI covers legacy Chrome blobs only; Linux/macOS
key derivation is not implemented, and modern AES-GCM blobs stay `unavailable`.

`persistence` is the exception to the `run()` convention: it exposes
`persist_cron` / `persist_systemd` / `persist_registry_run` /
`persist_scheduled_task` and is driven by the `client persist` command rather than
`client module`.

## Activity Logging

`c2/logging/activity_log.py` — SQLite backend with three tables:

- `sessions` — session_id, client_name, hostname, account, first_seen, last_seen
- `commands` — session_id, timestamp, command, output, status. One row per command:
  `log_command()` returns its row id and `attach_output()` fills in the output on that
  same row (matching the oldest unanswered command for the session, since commands
  dequeue FIFO and the wire format carries no id). Both POST endpoints go through
  `C2Handler._log_response()`; a `cd` answers on `/title`, and if that POST were not
  recorded the row would stay output-less and the next response would pair with it,
  silently shifting every later result onto the wrong command.
- `events` — session_id, timestamp, event_type, detail

Thread-safe via `threading.local()` connection per thread.

## Conventions

- Python 3.10+ (uses `int | None` union syntax, `match` statements where applicable)
- Type annotations on public functions. **Enforced in CI:** `ruff check .` with the
  pyflakes rules (`F`) plus `E9` — undefined names, unused imports and locals, broken
  `%`-format strings, shadowed imports. Cosmetic rules are off, and
  `ruff format` is not run.
- **Type checking is a ratchet, not a clean run.** `mypy` runs in CI against a
  checked-in baseline: `python scripts/mypy_baseline.py --check` fails on a finding
  that is not in `mypy_baseline.txt` and on an entry that no longer reproduces, so
  fixing one means deleting its line. Run that command for the current count — this
  file deliberately does not restate it, because the prose number is exactly what
  went stale before (#79). `[tool.mypy]` in `pyproject.toml` sets `no_site_packages`
  (without it the count follows whichever extras are installed: `websockets` alone
  adds about forty findings), `python_version = "3.10"` and `platform = "linux"`.
  `mypy` is pinned exactly in `[dev]` because its messages are the interface the
  baseline is written against. The handler's class-attribute assignments and the
  `Config` unions are the two clusters worth carving out first; read the diff before
  adding a line to the baseline.
- YAML for config (never Python constants)
- **Coverage is measured and gated.** `python -m pytest --cov` covers `c2/` and
  `config/` — scope in `[tool.coverage.run]`, so the bare flag is the whole command —
  and `[tool.coverage.report].fail_under` in `pyproject.toml` fails the run below
  51.3% against a measured 54.4%. Treat it as a ratchet: the floor only moves up, and
  a change that legitimately lowers the total lowers the number in the same PR and
  says why. **The floor sits below the measurement by more than a rounding step
  because the measurement is host-dependent:** six statements in `portscan` (whether
  `connect_ex` raises) and `privesc_detect` (whether `/var/run/docker.sock` exists)
  depend on the machine, and readings have come back 0.13 points apart. A tighter floor
  would fail on the host rather than on the code. The gate is on the total, never per
  file, because `screenshot`, `keylogger`, `webcam_capture` and `browser_cookies` are
  gated on Windows, macOS or root and a low number there describes the runner. Their
  lines stay measured on purpose: that is how code dead *on CI* is distinguished from
  code dead *everywhere*. `pytest-cov` is a `[dev]` dependency, and the 3.10 CI leg
  runs without `--cov` so the suite is also proven to pass with no coverage installed.
- The server is stdlib `http.server` + threading
- aiohttp is used only by `multi_op`, a standalone lab server that shares nothing with
  `c2/server/server.py`
- Each module is self-contained with a `run()` entry point
- `legacy/` is archived reference only: it stays in `compileall` so it does not rot
  silently, and new code reads config from `config/default.yaml`.

## Pitfalls

- Fernet key must be ≤32 bytes before padding. `pad_key()` fills with `P`.
- Fernet key is base64-encoded internally after padding — `urlsafe_b64encode(pad_key(KEY).encode())`.
- Client identifies as `user@hostname@epoch` — epoch means each restart creates a new session.
- File uploads use `path.basename()` sanitization — prevents path traversal from implant.
- Uploads are capped by `server.max_upload_bytes` (default 64 MiB) and refused with
  `413` **before** the body is read — an unbounded `Content-Length` is an OOM. Bodies are
  decrypted before writing to a `.part` file and `os.replace()`d into place, so a failed
  upload never leaves a truncated file. The POST path (`/inventory`, `/title`) shares
  the same cap and the same header guards: non-numeric or negative lengths are `400`,
  invalid UTF-8 is `400`, and `200` is only sent after the body decrypts. The GET
  download path (`/author`) shares the same cap: `os.path.getsize()` is checked
  before `f.read()`, and a file over the limit is refused with `413` rather than
  read into memory. The implant reports a `413` download as a distinct refusal.
- `INPUT_TIMEOUT` + `KEEP_ALIVE_CMD` mitigate Azure/hosting idle-connection kills (~4min).
- **Operator output has exactly one path: `c2.server.console`.** `ThreadingMixIn` gives
  every HTTP request its own thread, `serve_forever` has one, each WebSocket connection
  has one, and the console blocks in `input()` on another — so a bare `print()` lets two
  of them interleave *within* one message, and an implant's answer lands in the middle
  of the prompt (#86). `console.say()` is one lock and one write per logical message;
  `console.begin_prompt()` / `end_prompt()` bracket the blocking read, so a message
  arriving while the operator is at the prompt is emitted on a clean line with the
  prompt redrawn under it. Server-side code emits through `say()`; a multi-line reply
  goes in one string with newlines, so another thread cannot split the lines. The
  client's prints are its own console (the implant has no operator prompt) and are out
  of scope. Pinned by
  `tests/test_console_output.py` and `tests/test_console.py::TestConsoleOutputIsSerialised`.
  `console.py` imports only `sys`/`threading`, so the handler, the WebSocket server and
  the console all share it without an import cycle.
- SOCKS proxy requires the implant to have network access to the target segment.
- All implant exits (`client kill`, Ctrl-C, `SIGTERM`, `SIGHUP`) go through
  `_shutdown_resources()` in `c2/client/client.py` plus a module-level `atexit` hook.
  The atexit closure is what catches a PTY created later by `client pty start`, and
  wrapping the beacon loop in `try/finally` bypasses it.
- The `client <word>` dispatch chain in `run_client()` slices with
  `command[len("client <word>"):]`. A numeric offset breaks it: five branches used one
  that did not match their prefix, so modules received `['rd', 'status']` instead of
  `['status']` and silently answered with the usage line. `tests/test_dispatch.py`
  parses the dispatcher and evaluates the real slice expressions, so it catches both a
  reintroduced literal and a prefix that shadows a longer one.
- `scripting_api` takes its verb as `argv[0]`: `client alias list` must dispatch as
  `["alias", "list"]` and `client exec run` as `["exec", "run"]`. Those two branches
  prepend the verb back after stripping the `client ` prefix.
- DNS tunnel requires DNS server to delegate the tunnel domain to the implant host.
- P2P pivot requires the pivot implant to have bidirectional TCP access to both team server and leaf implants.
- Persistence modules (systemd, registry) typically require elevated privileges.
- mTLS is wired but opt-in (`mtls.enabled`). Certificates need `openssl` to generate, but
  serving them does not. Two traps: a leaf certificate needs a **subjectAltName** matching
  the host the client dials, or verification fails with a confusing "IP address mismatch";
  and leaf keys below 2048 bits are refused outright by OpenSSL 3 (`EE_KEY_TOO_SMALL`).
  `mtls.setup_certs()` gets both right. mTLS cannot be combined with `http.proxy` — the
  client raises rather than silently dropping the client certificate and the pin.
- WebSocket transport requires `websockets` **>= 15.0** (the floor in `pyproject.toml`).
  `websockets.sync` exists from 11.0, but `sync.client.connect()` only accepts
  `ping_interval`/`ping_timeout` from 15.0: 11–12 reject them outright, 13–14 swallow them
  in `**kwargs` and raise inside `create_connection()`. Either way the client reported it
  as "cannot reach the server" and retried forever.
  `require_websockets()` checks the signature at connect time and raises a `ConfigError`
  naming the installed version. CI's `websocket-floor` job installs exactly the declared
  floor and then one release below it. `tests/test_websocket_transport.py::TestVersionFloor`
  covers the floor.
- The two transports share their semantics. `client kill` over WebSocket calls
  `SessionManager.kill_session()` — the same call the HTTP handler makes — because
  popping `sessions` alone leaks the pending queue and leaves `active_session_id`
  pointing at a dead id. Same rule for output: both paths go through
  `record_output()`. `tests/test_websocket_transport.py` pins the parity.
- Multi-operator async server requires `aiohttp` (added to requirements.txt).
- Modules reach optional dependencies lazily and report the install hint instead of
  raising: `clipboard_monitor` needs `pyperclip` (the `[clipboard]` extra), `multi_op`
  needs `aiohttp` (the `[multiop]` extra). The implant answers a command even on a host
  missing the extra. Both are declared in `pyproject.toml` and in
  `requirements.txt`; `tests/test_packaging.py` parses every shipped import and fails if
  one is in no dependency list, or if an extra is missing from `all`.
- `requirements.lock.txt` must be compiled **on the floor interpreter (3.10)**, not on
  3.12. `pip-compile` resolves for the Python that runs it, so a 3.12 compile pinned
  `pycparser==3.12` (Requires-Python `>=3.11`) into a repo whose `requires-python` is
  `>=3.10`; the lock then failed with "Could not find a version that satisfies the
  requirement pycparser==3.12" on 3.10, and a `pip-compile -U` on 3.12 silently restores
  it. Compiling on 3.10 keeps `pycparser==3.11` plus the 3.10-only backports
  (`exceptiongroup`, `typing-extensions`), and the single lock then installs on both.
  CI's `tests on the lockfile` job runs on 3.10 and 3.12 with `pip check`; one
  interpreter would not catch this.
- Keylogger on Linux may need root or `input` group access to `/dev/input/event*`.
- Keylogger on macOS requires Accessibility permissions for pynput.
- Windows Chrome blobs: `browser_cookies` and `credharvest` both call the shared
  `c2.modules._platform_data.unprotect()` interface. It decrypts legacy DPAPI blobs
  (`CryptUnprotectData`) on Windows; `browser_cookies` falls back to base64 for anything
  else, including modern AES-GCM cookies whose key is stored in `Local State`, and
  `credharvest` reports passwords as `[encrypted] N bytes`. Linux and macOS return
  `unsupported` because key derivation is not implemented, and there is no dedicated
  macOS helper. Browser-data processing imports only the standard library (`sqlite3`,
  `base64`, `tempfile`, `ctypes` for Windows DPAPI); it does not use `keyring`, and
  `cryptography` is only imported by `c2/crypto/encryption.py` for transport.

## Security Sensitivities

- **Never commit real keys** — KEY and ZIP_PASSWORD are placeholders
- `incoming/` directory receives uploaded files — gitignore it
- Scratch files (`temp.py`, `*.tmp`) — already covered by `.gitignore`
- `c2_activity.db` — contains all captured outputs — gitignore it
- `operators.db` — operator console tokens (SHA-256 digests) — gitignore it
- Certificate files (`*.crt`, `*.key`) — gitignore all

## Commit Identity

**Never commit as `agent@cursor.com` or `cursoragent@cursor.com`.** Both are shared
Cursor agent addresses that have been claimed by unrelated GitHub accounts
(`mnaumanofficial13-svg` and `cursoragent`). Commits carrying them render as that
stranger's contributions — including the `Co-authored-by` trailer GitHub appends when
squashing a PR, which put another account's name on this repo's headline commit on
2026-12-09 and had to be rewritten.

Use the repository's configured identity instead, which is already set to the
maintainer:

```bash
git config user.name "Kasper Kosecki"
git config user.email "kosecki.kasper@gmail.com"
```

The agent's co-author hook appends the same person as a `Co-authored-by` trailer, so
nothing is lost by not setting a bot identity.

`.mailmap` does **not** solve this: GitHub ignores it for the contributor list and the
commit-UI co-author rendering. The commit identity is the only thing that matters.

