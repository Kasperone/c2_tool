# c2_tool

> A build-it-yourself Command & Control framework in Python, written to understand
> **how a remote-access channel actually works** — from the HTTP request on the wire
> up to the operator console.

> ### 🔧 Status — package entry points work end to end (verified on loopback)
> `run_server.py` + `run_client.py` complete a full beacon → dispatch → output round
> trip on one machine with no root and no external hosts. Everything in the table below
> was observed running, not just read from the source.
>
> | Subsystem | Status |
> |---|---|
> | Server binds and serves | ✅ `python run_server.py --port 8080`; TCP connect confirmed |
> | Client beacon loop | ✅ Session registers, commands dispatch, output posts back |
> | Fernet encryption | ✅ Both directions; a key mismatch now says so instead of hanging |
> | Shell exec / `cd` | ✅ Including cwd tracking and command-result logging on `/title` |
> | File transfer | ✅ `client download` and `client upload` verified with distinct paths |
> | Malleable profiles | ✅ `--profile jquery_cdn` and `$C2_PROFILE`; URIs, header rotation, and server response shaping |
> | Beacon jitter | ✅ ±jitter% sleep between polls |
> | Activity logging | ✅ SQLite rows for sessions and commands; output attaches to the command that produced it |
> | Command queue | ✅ FIFO per session, multiple commands queue in order (console shows queue depth) |
> | Operator console | ✅ `sessions` / `use <id>` / `kill <id>` / `prune` / `report` / `help` / `exit`, headless and TTY |
> | Operator auth | 🔶 **Console-only, opt-in** — `operator_auth.enabled: true` requires a token before the console starts; the implant channel is unchanged (the Fernet key is still its only credential) |
> | Clean shutdown | ✅ `client kill`, Ctrl-C, `SIGTERM` and `SIGHUP` all close the PTY and stop the SOCKS listener |
> | Tests | ✅ 863 tests (830 passed, 33 skipped on a bare install) + a loopback smoke test in CI (Python 3.10 and 3.12) |
> | Plugin modules | ✅ 18 functional modules; `portscan`, `enum_local`, `screenshot`, `report` exercised (17 expose `run()`; `persistence` is driven by `client persist`). `loader.py` is the importer |
> | mTLS | ✅ **Wired** (opt-in) — `mtls.enabled: true` makes the server require a client certificate and the client dial `https://` with the configured CA; `pinned_server_fingerprint` pins the server cert |
> | WebSocket transport | ✅ **Wired** (opt-in) — `transport.type: websocket` makes both sides use the persistent channel; the implant holds one connection open and the server pushes commands down it. HTTP stays bound for file transfer |
> | Legacy `c2_server.py` / `c2_client.py` | ⚠️ Archived under [`legacy/`](legacy/) — the original single-file version, kept for reading, unsupported; binds port 80 from `settings.py` so it needs root |
>
> The 🔶 rows are the honest gaps: that part works but is narrower than the name
> suggests, and the cell says exactly how. See
> [`FEATURE_ROADMAP.md`](FEATURE_ROADMAP.md) for the full build-out plan.

---

## ⚖️ Read this first — legal & safety

**This project is for education and authorized security research only.**

A C2 framework is functionally identical to the tooling used in real intrusions. Building
one is legal almost everywhere; **running it against systems you don't own, or don't have
written authorization to test, is a crime** — unauthorized-access laws apply regardless of
intent, and "it was only a lab" is not a defense.

| Rule | Why |
|---|---|
| 🎯 **Your own machines only** | Test against your own VMs and lab hosts. Never an employer's, a school's, or a borrowed machine. |
| 📄 **Written authorization** | Any test on someone else's equipment needs explicit written permission *first*, scoped to hosts and dates. |
| 🧪 **`localhost` is the default** | The shipped config beacons to `localhost:8080`. Keep it there until you understand every layer. |
| 🔑 **Never ship the placeholder key** | `config/default.yaml` contains `"YOUR KEY"`. Generate a real one for anything beyond a loopback test, and never commit it. |
| 🧹 **Wipe the artifacts** | `c2_activity.db`, `incoming/`, and captured screenshots hold real command output. Delete them when you're done. |

**Jurisdiction matters.** Some countries restrict possession or import of "hacker tools".
Know your local law (e.g. EU: national implementations of Directive 2013/40/EU; US: CFAA
18 U.S.C. §1030; UK: Computer Misuse Act 1990) before you build, carry, or publish this.

By using this repository you accept that the authors are not responsible for misuse.

---

## 🧭 What this project is

Most C2 explanations stop at "the implant polls for commands". This repo exists to show
the layer underneath: **what bytes leave the box, in what shape, and why an operator sees
what they see.**

It is a small, readable, end-to-end system you can run on one laptop:

- a **threaded HTTP server** on the stdlib (`http.server` + `ThreadingMixIn`), no framework
- a **polling implant** that beacons on a jittered interval
- **Fernet (AES-128-CBC + HMAC)** on every payload, so a packet capture shows ciphertext
- **legitimate-looking HTTP paths** (`/book?isbn=`, `/inventory`, `/reviews/…`) so the
  traffic has somewhere to hide
- SQLite **session and command logging** so you can reconstruct an engagement afterwards

The interesting part is that every hop is inspectable. The same request has three
readings — application, wire, and code — and this README walks all three.

### The request flow, in one paragraph

`run_client()` in `c2/client/client.py` builds a URI with `build_uri()`
(`config/profile_handler.py`), encrypts its `user@host@epoch` identity with the Fernet
cipher from `c2/crypto/encryption.py`, and sends `GET /book?isbn=<token>`. On the server,
`C2Handler.do_GET()` routes to `_handle_cmd_request()` (`c2/server/handler.py`), which
decrypts the token, calls `SessionManager.register_client()` (`c2/server/sessions.py`),
and asks `SessionManager.dequeue_command()` for anything the operator queued. It answers
`200` with the encrypted command, or `404` when the queue is empty. The client decrypts
the body, dispatches it — shell commands go through `run_shell_command()`
(`c2/client/commands.py`) — and posts the result back via `post_output()` as
`POST /inventory` with form field `index=<token>`, which `C2Handler.do_POST()` hands to
`_handle_post_data()` to decrypt, print, and pair with its command row via
`ActivityLog.attach_output()`. `cd` answers on `/title` instead, which is how the
operator prompt tracks the working directory — and that path records the result the same
way, so directory changes are in the `commands` table too.

---

## 🔬 Watch it on the wire

This is the part worth the effort. Start the server and client as below, then capture
loopback. With `tcpdump` (needs root and the package installed):

```bash
sudo tcpdump -i lo -A -s0 -n 'tcp port 8080'
```

What an idle beacon looks like — the identity is a Fernet token, so it is opaque and
changes every run (this capture used a plain test config, hence the short UA; the
bundled default sends a Chrome UA from `http.user_agent`):

```
GET /book?isbn=gAAAAABrGI8fIHU1184lFfKaCoQWBucGUx0hJUAGRp-fhT9mkwFFy2MOuLmPFGHxWCQmHu... HTTP/1.1
Host: 127.0.0.1:8080
User-Agent: Mozilla/5.0 (X11; Linux x86_64)
Accept-Encoding: gzip, deflate
Accept: */*
Connection: keep-alive
```

When a command is waiting, the reply carries it encrypted, and the implant answers with
its output on a different path:

```
POST /inventory HTTP/1.1
Host: 127.0.0.1:8080
User-Agent: Mozilla/5.0 (X11; Linux x86_64)
Content-Type: application/x-www-form-urlencoded
Content-Length: 110

index=gAAAAABrGI8pI6z74J42nIVvdsQju3QSJt339r-r8VlTtZLbot9D25XkUfbJK-VmHdw55bRyQP8PVFdk...
```

That `Content-Length: 110` encodes a 12-byte output (`packet-test\n`) after base64 and
one quoted `=` pair. Fernet pads the plaintext to 16-byte blocks before MACing, so the
body grows in steps — measured here: 1–12 bytes of output → 110-byte body, 19–20 bytes →
128, 40 bytes → 146. **Output size leaks through length**, even though the content does
not. Worth seeing once.

The response to the beacon GET was also `404` on the idle polls in this capture (12 of
them) and `200` only for the poll that returned the command; the two output POSTs also
answered `200` — that is the 12/3 split you see in a short run. Idle looks like a plain
miss, not an empty `200`.

Things to notice, because they are the whole lesson:

- **Paths are ordinary-looking.** Nothing says "command". With a profile active the same
  exchange becomes `/ajax/libs/jquery/3.7.1/jquery.min.js?v=9f2a1c&data=…`, which is far
  harder to spot than `/c2/poll`.
- **The body is high-entropy, the headers are not.** A Fernet token is base64 of
  ciphertext; measured on a real token it is 5.3 bits/char out of the 6.0 maximum, and
  the first 16 chars (`gAAAAAB...`) are a fixed version+timestamp prefix. So payload
  inspection gains nothing without the key — but the *shape* (fixed-size blobs on a
  fixed schedule) still gives it away. That is exactly the trade-off real operators
  argue about.
- **The responses are `HTTP/1.0`.** `BaseHTTPRequestHandler` defaults to HTTP/1.0, so
  every reply closes its connection and the `keep-alive` request header is ignored —
  one TCP handshake per beacon. Measured on loopback: 5 beacons produced 5 new
  connections. Note what that costs in connection-rate telemetry.
- **The server lies about itself.** Responses carry
  `Server: Apache/2.4.58 (CentOS)` (`server_version` / `sys_version` on `C2Handler`)
  even though it is a Python stdlib server — and they send no `Content-Length`, so the
  connection close is what delimits the body.
- **`404` is the normal idle answer.** No command queued means "not found", so the
  absence of work looks like an ordinary miss rather than an empty `200`.

Try the same capture with `--profile jquery_cdn` on both sides and compare: the URIs
change, the encryption does not, and the *timing* pattern is identical. That contrast is
the single most useful thing in this repo for understanding detection.

---

## 🚀 Quick start

### Prerequisites

- Python 3.10+ (`int | str` unions are used throughout)
- No root: the default port is **8080**

```bash
git clone https://github.com/Kasperone/c2_tool && cd c2_tool
python3 -m venv .venv && source .venv/bin/activate     # optional
pip install -r requirements.txt    # or requirements.lock.txt for exact pins
```

`requests`, `PyYAML`, `cryptography`, and `pyzipper` are all you need to run the server
and client. `aiohttp`, `websockets`, `inputimeout` and `pyperclip` are for the optional
modules and the console timeout. The WebSocket transport needs `websockets` **15.0 or
newer** — its `sync` client only accepts the keepalive keywords from that release — so
install the extra rather than a bare `pip install websockets` on an old index.

`requirements.txt` lists the names with no versions, which is the friendliest way to get
started. Use `requirements.lock.txt` instead if you want the exact versions this repo's
CI runs against — it pins the core four plus the whole transitive tree, and it is
compiled on the 3.10 floor so it installs on every Python version the project supports
(3.10 and up). Regenerating it is covered in
[`CONTRIBUTING.md`](CONTRIBUTING.md#which-dependency-file-to-edit).

### 1. Start the server

```bash
python3 run_server.py --port 8080
```

```
C2 server listening on 0.0.0.0:8080 (http) - c2-tool 0.1.0
Activity logging to c2_activity.db
Operator console: type 'help' for commands; anything else is queued for the active implant.
operator@server:~$
```

### 2. Start the client in a second terminal

```bash
python3 run_client.py --host 127.0.0.1 --port 8080 --sleep 2
```

```
C2 client beaconing to http://127.0.0.1:8080 every ~2.0s (id you@host@1700000000.0). Press Ctrl-C to stop.
connected to http://127.0.0.1:8080 (polling every ~2.0s, c2-tool 0.1.0)
```

### 3. Drive it from the server console

```
help                  # list the console commands
sessions              # list implants; '*' marks the active one
echo hello            # anything not a console command is queued as a shell command
cd /tmp               # updates the operator prompt via the /title endpoint
client enum os        # run a plugin module
client pty start      # persistent shell that keeps state between commands
exit                  # stop the server (Ctrl-C also works)
```

### Configuration

Both CLIs take `-c/--config PATH` (or a positional path), `--host`, `--port`, and
`--profile NAME`; the client adds `--sleep SECONDS` for a fast local beacon. Resolution
is `--config` → `$C2_CONFIG` → `./config.yaml` → the bundled `config/default.yaml`, and a
path you name explicitly must exist — a typo fails with
`error: config file not found: …` instead of silently loading something else.

All three entry points (`run_server.py`, `run_client.py`, `generate_payload.py`, and the
`c2-server` / `c2-client` / `c2-payload` console scripts) take `--version`. It prints
`c2-tool <version>` and exits 0 without reading the config or binding a port, so it is
safe to ask before anything is running:

```bash
python3 run_server.py --version     # c2-tool 0.1.0
```

The number is read back from the installed distribution metadata
(`importlib.metadata.version("c2-tool")`), so `pyproject.toml` stays the only file that
names it and a bump cannot leave a stale string behind. A checkout that was never
installed — and a PyInstaller payload, which bundles no `.dist-info` — reports
`c2-tool unknown` instead of failing.

### Operator authentication

**Off by default**, and **console-only**. With `operator_auth.enabled: false` — the
shipped default — `run_server.py` behaves exactly as it always has, which is what makes
the two-terminal loopback walkthrough above work without a token.

Turn it on when the server is reachable by anyone you would not hand a shell to:

```bash
python3 run_server.py --create-operator alice   # prints the token once, stores a SHA-256 digest
python3 run_server.py --token <token>           # or export C2_OPERATOR_TOKEN=…, or be prompted
python3 run_server.py --list-operators          # names and last logins, never tokens
```

```yaml
operator_auth:
  enabled: true
  database: "operators.db"   # resolved next to the config file
  token: null                # prefer $C2_OPERATOR_TOKEN; do not commit a token
```

Token precedence is `--token` → `operator_auth.token` → `$C2_OPERATOR_TOKEN` → an
interactive `getpass` prompt. A rejected or missing token is a startup error (exit
status 2) that names the command that fixes it, so it cannot be mistaken for a network
failure.

**What this does not do:** it does not authenticate the implant channel. A valid
`encryption.key` remains the only credential an implant presents, and the wire format,
paths and Fernet envelope are unchanged — `c2/server/handler.py` and the client do not
import the auth module at all (`tests/test_operator_auth.py` pins that). Authenticating
implants too would change the protocol on both sides and is a separate, coordinated
change rather than something to land half-done.

---

## 🗂 Project structure

```
c2/
  client/          Beacon loop, command dispatch, shell, PTY session
  server/          HTTP handler, session state, serialised console output, listener + operator console
  crypto/          Fernet cipher factory (create_cipher)
  logging/         SQLite activity log (sessions / commands / events)
  modules/         18 functional modules (17 expose run) + loader.py
  transport/       mTLS helpers, SOCKS5 proxy, WebSocket transport
config/
  default.yaml     Runtime config: network, beacon, logging, profiles
  profiles/        Malleable profiles (jquery_cdn, amazon_cdn)
  config.py        YAML loader, Config accessor, errors
  profile_handler.py  URI building and per-request header rotation
payloads/          PyInstaller wrapper + PowerShell stager
run_server.py      Server entry point (argparse)
run_client.py      Client entry point (argparse)
generate_payload.py  Payload CLI
legacy/            The original single-file version, archived for reading
  c2_server.py     Legacy monolithic server (binds port 80)
  c2_client.py     Legacy monolithic client
  settings.py      Legacy hardcoded settings
  encryption.py    Legacy import-time cipher built from settings.KEY
```

The package under `c2/` is the supported path. The `legacy/` directory holds the
original single-file version — useful for reading the idea without any package
structure, not for deploying — and [`legacy/README.md`](legacy/README.md) explains why it
was moved out of the root.

---

## 🧩 Modules

Each module in `c2/modules/` is self-contained and exposes `run(args: list[str]) -> str`,
so `client module <name> [args…]` reaches all of them and adding one is a single file.
The two exceptions are `loader.py` (the dynamic importer itself) and `persistence.py`,
which exposes `persist_cron()` / `persist_systemd()` / `persist_registry_run()` /
`persist_scheduled_task()` and is driven by the `client persist` command instead.

| Area | Modules |
|---|---|
| Reconnaissance | `enum_local`, `host_discovery`, `privesc_detect`, `ad_enum`, `portscan` |
| Collection | `screenshot`, `keylogger`, `clipboard_monitor`, `credharvest`, `browser_cookies`, `webcam_capture` |
| Access & movement | `persistence`, `rportfwd`, `p2p_pivot`, `socks_proxy` (transport) |
| Channels | `dns_tunnel`, `multi_op` (standalone lab server — separate sessions) |
| Operator tooling | `scripting_api` (aliases), `activity_report` (engagement reports) |

Being honest about the edges: several modules are Linux-first, `keylogger` needs root or
`input` group access to `/dev/input/event*`, and Chrome data decryption is limited by
the shared `c2/modules/_platform_data.py` interface. `credharvest chrome` and
`browser_cookies` both call its `unprotect()` helper: legacy Windows DPAPI blobs can be
decrypted, while modern Chrome AES-GCM blobs (whose key lives in `Local State`) and
Linux/macOS values remain protected by key derivation that is not implemented here.
There is no dedicated macOS browser-data helper; both non-Windows platforms report
`unsupported` and `browser_cookies` returns base64 ciphertext. `credharvest chrome`
falls back to `[encrypted] N bytes` rather than claiming plaintext. Browser-data
processing needs no third-party package: it uses stdlib `sqlite3`, `tempfile`,
`base64`, and `ctypes` (Windows DPAPI only). `keyring` is not used, and `cryptography`
is a project dependency only for transport encryption (`c2/crypto/encryption.py`).
`activity_report` reads the server's SQLite log, so it runs at the **operator console**
as `report [mode]`, not on the implant.

### Writing a module

```python
def run(args: list[str]) -> str:
    """Entry point. args[0] is the first argument after the module name."""
    if not args:
        return "Usage: my_module <arg>"
    return f"my_module ran with {args[0]}"
```

Drop it in `c2/modules/my_module.py` and call `client module my_module foo`.

### Writing a profile

Profiles live in `config/profiles/*.yaml` and define a URI pattern per request type,
optional `?v=<random>` suffixes, header rotation lists, and response shaping.
`uri_pattern` sets the base path, `uri_random_suffix` appends entropy to defeat URI
fingerprinting, the `*_rotation` blocks pick a value per request, and `post_key` names
the form field that carries the encrypted payload. `response_headers`, `response_body`
and `response_status` shape what the server sends back (with `http.default_response`
for unknown paths), so a profile-shaped request gets a matching reply instead of a bare
status line. Copy `config/profiles/jquery_cdn.yaml` and edit.

---

## 🛠 Development

```bash
pip install -r requirements.lock.txt           # exact pins; or -e ".[dev]" for loose
python -m pytest -q                            # 863 tests; 830 passed / 33 skipped bare, 862 / 1 with the extras
python -m pytest --cov                         # the same suite, plus per-file coverage
python -m ruff check .                         # pyflakes + E9: real defects only
python scripts/mypy_baseline.py --check        # type check against the checked-in baseline
python -m compileall -q c2 config payloads legacy run_server.py run_client.py generate_payload.py
python3 run_server.py --port 8080              # then point a client at it
```

CI runs `ruff` (pyflakes and `E9` only — undefined names, unused imports and locals,
broken `%`-format strings), the tests on Python 3.10 and 3.12, a run installed from
`requirements.lock.txt` on both of those versions, `mypy` against `mypy_baseline.txt` on
3.10, then a loopback smoke test that
asserts a session registers and a command round-trips. A `websocket-floor` job installs
exactly the `websockets` version `pyproject.toml` declares and proves the newest release
below it is refused, so the declared floor cannot drift away from what the transport
needs. Read [CONTRIBUTING.md](CONTRIBUTING.md) before opening a PR.

`ruff` is a defect gate, not a style verdict: no import sorting, no pyupgrade, no
line-length rules, and `ruff format` is not run. Type checking is a gate too, but a
ratcheting one: `mypy` runs in CI against `mypy_baseline.txt`, so a new finding fails
the build while the known ones do not block. `python scripts/mypy_baseline.py --check`
prints the current count and names anything the baseline does not already list; the
annotations are therefore a checked convention, and the baseline only shrinks.

Coverage is measured the same way — a ratchet rather than a target. The 3.12 CI leg runs
`pytest --cov`, which covers `c2/` and `config/` and prints the line ranges no test
reached, and `[tool.coverage.report].fail_under` in `pyproject.toml` fails the build
below 55.4% (the tree measures 55.7%). The floor sits a little under the measurement on
purpose: six statements in `portscan` and `privesc_detect` depend on the host rather
than the tests, so two Linux machines measured this tree 0.13 points apart. A tighter
floor would fail on the host, not on the code. A few modules are gated on Windows, macOS
or root, so their low per-file numbers describe the runner rather than the tests — see
[CONTRIBUTING.md](CONTRIBUTING.md) → Coverage before "fixing" one.

Conventions worth respecting, because the codebase depends on them:

- **The server is stdlib `http.server`;** the implant core is synchronous.
- **All payloads go through the `cipher` object** from `c2/crypto/encryption.py`.
- **Never commit keys.** `default.yaml` holds the placeholder `"YOUR KEY"`.
- **Sanitize upload filenames.** The handler uses `path.basename()` to block traversal.

Read [`AGENTS.md`](AGENTS.md) for architecture decisions and the pitfalls list (Fernet
key length, session identity, idle-connection timeouts), [`USER_GUIDE.md`](USER_GUIDE.md)
for a task-oriented walkthrough, and [`FEATURE_ROADMAP.md`](FEATURE_ROADMAP.md) for what
is built versus planned.

### Known gaps

- The operator console is line-at-a-time. Implant output can no longer interleave with
  typing or with another message — everything the operator sees goes through one
  serialised writer, so a message always starts on a clean line and the prompt is
  redrawn under it — but characters already typed are not redrawn, so the half-typed
  line's *display* is cleared by an out-of-band message. Enter still submits all of it.
  Restoring the typed text needs raw-mode line editing per platform; see
  `FEATURE_ROADMAP.md` → Fixed #17.
- Each client start is a new session, so a restart needs `sessions` → `use <new id>`
  (or `prune` to clear the dead ones, or `server.auto_switch_on_new_session: true` to
  follow the newest implant automatically).
- **The implant channel is not authenticated.** A valid `encryption.key` is the only
  credential an implant presents. Operator-console auth is opt-in and covers the
  console only — see [Operator authentication](#operator-authentication).
- The legacy pair is archived under `legacy/` and still binds port 80 from
  `settings.py`, so it needs root; `legacy/README.md` explains how to run it and why it
  is not the entry point.

---

## 📚 Further reading

- [MITRE ATT&CK — Command and Control (TA0011)](https://attack.mitre.org/tactics/TA0011/)
  — the taxonomy this repo is a toy model of
- [Fernet spec](https://github.com/fernet/spec/blob/master/Spec.md) — what
  `create_cipher()` actually produces
- [RFC 9110 — HTTP semantics](https://www.rfc-editor.org/rfc/rfc9110) — why `/book?isbn=`
  is a perfectly valid request to any middlebox
- Detection counterparts: **Zeek** and **Suricata** for beacon-interval analysis,
  **RITA** for long-connection scoring

## 📜 License

MIT — see [`LICENSE`](LICENSE). Educational use only either way — see the legal box at
the top.
