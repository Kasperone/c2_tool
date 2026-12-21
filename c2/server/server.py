"""C2 team server: threaded HTTP listener plus operator console."""
import sqlite3
import sys
import threading
from os import makedirs, path

from config import Config, ConfigError, ensure_config, get_port
from config.profile_handler import load_profile, resolve_profile_name
from c2.logging.activity_log import ActivityLog
from c2.server.handler import C2Handler, ThreadedHTTPServer
from c2.server.operator_auth import require_console_operator
from c2.server.sessions import DEFAULT_PRUNE_SECONDS, SessionManager
from c2.transport.mtls import server_ssl_context_from_config
from c2.transport.selection import (
    TRANSPORT_WEBSOCKET,
    transport_type,
    websocket_path,
    websocket_port,
)

try:
    from inputimeout import TimeoutOccurred, inputimeout
except ImportError:  # optional convenience; plain input() still works without it
    inputimeout = None
    TimeoutOccurred = None


def run_server(
    config: str | Config | None = None,
    host: str | None = None,
    port: int | None = None,
    profile: str | None = None,
    token: str | None = None,
) -> None:
    """Bind the HTTP listener, serve requests in the background, run the console in the foreground."""
    cfg = ensure_config(config)

    network = cfg.get("network") or {}
    bind_address = host if host is not None else (network.get("bind_address") or "")
    listen_port = get_port(cfg, port)

    if not cfg.get("encryption", {}).get("key"):
        raise ConfigError("config is missing encryption.key")

    # Authenticate the console before touching the filesystem or binding a port:
    # a rejected operator should not leave a half-open listener or a fresh
    # database behind. Off unless `operator_auth.enabled` says otherwise, so the
    # loopback study setup is unchanged.
    operator = require_console_operator(cfg, token=token)

    # Resolve the transport before binding anything: an unknown value, an
    # unparseable ws_port, or a collision with the HTTP port must fail here
    # rather than after a listener is already open.
    transport = transport_type(cfg)
    ws_listen_port = websocket_port(cfg) if transport == TRANSPORT_WEBSOCKET else None
    # A port of 0 asks the OS for a free one, so two zeroes are two sockets.
    if ws_listen_port and ws_listen_port == listen_port:
        raise ConfigError(
            f"transport.ws_port ({ws_listen_port}) must differ from network.port "
            f"({listen_port}): the stdlib HTTP server cannot upgrade a connection "
            "to WebSocket, so the two listeners need their own sockets."
        )

    server_cfg = cfg.get("server") or {}
    storage = server_cfg.get("storage_dir") or "incoming"
    if not path.isdir(storage):
        try:
            makedirs(storage, exist_ok=True)
        except OSError as exc:
            raise ConfigError(f"cannot create storage_dir '{storage}': {exc}") from exc

    log_cfg = cfg.get("logging") or {}
    activity_log = None
    if log_cfg.get("enabled"):
        configured_db = log_cfg.get("database") or "c2_activity.db"
        # Resolve against the config file, not the CWD, so `client report` (which
        # uses the same rule) finds what the server wrote regardless of where
        # either process was started from.
        db_path = cfg.resolve_path(configured_db)
        try:
            activity_log = ActivityLog(db_path)
        except (OSError, sqlite3.Error) as exc:
            raise ConfigError(f"cannot open logging database '{db_path}': {exc}") from exc

    session_mgr = SessionManager(
        activity_log=activity_log,
        auto_switch_on_new_session=bool(server_cfg.get("auto_switch_on_new_session", False)),
        auto_switch_quiet_seconds=_auto_switch_quiet_seconds(cfg, server_cfg),
    )

    profile_name = resolve_profile_name(profile, cfg)
    parsed_profile = None
    if profile_name:
        parsed_profile = load_profile(profile_name)
        print(f"Loaded C2 profile: {parsed_profile.get('profile', {}).get('name', profile_name)}")

    C2Handler.config = cfg
    C2Handler.session_mgr = session_mgr
    C2Handler.activity_log = activity_log
    C2Handler.profile = parsed_profile
    C2Handler.uri_map = None  # Reset on each start

    # Build the TLS context before binding so a missing or unreadable certificate
    # fails with a clear message instead of leaving a half-open listener behind.
    ssl_context = server_ssl_context_from_config(cfg)
    scheme = "https" if ssl_context is not None else "http"

    try:
        httpd = ThreadedHTTPServer((bind_address, listen_port), C2Handler)
    except OSError as exc:
        hint = " - ports below 1024 need root; try --port 8080" if listen_port < 1024 else ""
        raise ConfigError(
            f"cannot listen on {bind_address or '0.0.0.0'}:{listen_port}: {exc}{hint}"
        ) from exc

    # Wrap the listening socket, not the per-request connection: wrapping here
    # means the TLS handshake happens before a single byte of HTTP is parsed, so
    # an unauthenticated peer never reaches C2Handler.
    if ssl_context is not None:
        httpd.socket = ssl_context.wrap_socket(httpd.socket, server_side=True)

    bound_host, bound_port = httpd.server_address[:2]
    suffix = ", mutual TLS required" if ssl_context else ""
    print(f"C2 server listening on {bound_host or '0.0.0.0'}:{bound_port} ({scheme}{suffix})")
    if operator is not None:
        print(f"Operator console authenticated as {operator}")
        if activity_log:
            activity_log.log_event("operator_login", f"operator={operator}")

    # transport.type selects the *command channel*. The HTTP listener above is
    # always bound, in both modes, because file transfer and the mTLS-wrapped
    # endpoints stay HTTP; with "websocket" the implant simply stops polling it
    # for commands.
    ws_server = None
    if transport == TRANSPORT_WEBSOCKET:
        from c2.transport.websocket import (  # lazy: only needed in this mode
            WebSocketServer,
            require_websockets,
        )

        require_websockets()
        ws_listen = ws_listen_port
        try:
            ws_server = WebSocketServer(
                cfg.encryption.key,
                session_mgr,
                activity_log=activity_log,
                path=websocket_path(cfg),
                ssl_context=ssl_context,
            )
            ws_bound_port = ws_server.start(bind_address, ws_listen)
        except OSError as exc:
            httpd.shutdown()
            httpd.server_close()
            hint = " - a transport.ws_port below 1024 needs root" if ws_listen < 1024 else ""
            raise ConfigError(
                f"cannot listen for websocket on {bind_address or '0.0.0.0'}:{ws_listen}: "
                f"{exc}{hint}"
            ) from exc
        ws_scheme = "wss" if ssl_context is not None else "ws"
        print(
            f"WebSocket command channel on {ws_scheme}://{bound_host or '0.0.0.0'}:"
            f"{ws_bound_port}{websocket_path(cfg)}"
        )

    if activity_log:
        print(f"Activity logging to {activity_log.db_path}")
        activity_log.log_event("server_start", f"port={bound_port}")

    serve_thread = threading.Thread(target=httpd.serve_forever, name="c2-http", daemon=True)
    serve_thread.start()
    print("Operator console: type 'help' for commands; anything else is queued for the active implant.")

    try:
        if _operator_loop(cfg, session_mgr, activity_log, operator=operator):
            # stdin closed (daemon/redirect): keep serving until interrupted.
            serve_thread.join()
    except KeyboardInterrupt:
        print()
    finally:
        print("Server shutting down.")
        if ws_server is not None:
            ws_server.stop()
        httpd.shutdown()
        httpd.server_close()
        serve_thread.join(timeout=5)
        if activity_log:
            activity_log.log_event("server_stop")


def _auto_switch_quiet_seconds(cfg: Config, server_cfg: dict) -> float:
    """How quiet the active session must be before a new implant takes over.

    Explicit `server.auto_switch_quiet_seconds` wins. Otherwise derive it from
    the beacon: two full sleep intervals plus jitter, so a session that simply
    has not polled yet is never considered dead. With the 60 s default that is
    ~144 s, comfortably past the point where the console already warns.
    """
    explicit = server_cfg.get("auto_switch_quiet_seconds")
    if explicit is not None:
        try:
            value = float(explicit)
        except (TypeError, ValueError):
            raise ConfigError(
                f"server.auto_switch_quiet_seconds must be a number, got {explicit!r}"
            ) from None
        if value < 0:
            raise ConfigError("server.auto_switch_quiet_seconds must not be negative")
        return value

    beacon = cfg.get("beacon") or {}
    sleep = beacon.get("sleep_seconds", 60)
    jitter = beacon.get("jitter_percent", 0)
    try:
        sleep = float(sleep)
    except (TypeError, ValueError):
        sleep = 60.0
    try:
        jitter = float(jitter)
    except (TypeError, ValueError):
        jitter = 0.0
    return max(sleep, 0.0) * (1.0 + jitter / 100.0) * 2.0


def _run_console_report(activity_log: ActivityLog | None, argument: str) -> str:
    """Run `activity_report` against the database this server is writing.

    The module is invoked rather than reimplemented: one report implementation,
    two entry points, the same rule `kill_session()` and `record_output()` follow
    across transports. `--db` carries the path the server already resolved, so
    the console reports on the file it is actually writing whatever the module's
    own fallbacks would have picked.

    Returns the text to print. Never raises: a broken database, or a module that
    will not import, must not take the console down with it.
    """
    if activity_log is None:
        return (
            "  Activity logging is disabled (logging.enabled is false in the config),\n"
            "  so there is no database to report on."
        )
    try:
        from c2.modules import activity_report

        return activity_report.run(argument.split() + ["--db", activity_log.db_path])
    except Exception as exc:  # noqa: BLE001 - the console must survive a bad database
        return f"  Report failed: {exc}"


def _operator_loop(
    cfg: Config,
    session_mgr: SessionManager,
    activity_log: ActivityLog | None,
    operator: str | None = None,
) -> bool:
    """Read operator input. Returns True when stdin closed, False on an explicit exit."""
    server_cfg = cfg.get("server") or {}
    input_timeout = server_cfg.get("input_timeout")
    keep_alive = server_cfg.get("keep_alive_cmd")
    interactive = sys.stdin.isatty()
    # inputimeout needs a selectable (TTY) stdin; a pipe or /dev/null raises OSError.
    use_timeout = bool(input_timeout and inputimeout and interactive)

    while True:
        announced = session_mgr.take_auto_switch()
        if announced is not None:
            previous, new = announced
            print(
                f"  auto-switched from session {previous} to {new}: "
                "the previous one had gone quiet (server.auto_switch_on_new_session)"
            )
        account = session_mgr.client_account or "operator"
        hostname = session_mgr.client_hostname or "server"
        # With authentication on, the prompt carries who is typing; that is the
        # only attribution the console has, since the activity log is per session.
        who = f"{operator} " if operator else ""
        prompt = f"{who}{account}@{hostname}:{session_mgr.active_cwd}$ " if interactive else ""

        if use_timeout:
            try:
                command = inputimeout(prompt=prompt, timeout=input_timeout)
            except TimeoutOccurred:
                command = keep_alive or ""
                if not command:
                    continue
            except EOFError:
                print("\nstdin closed - serving headless, press Ctrl-C to stop.")
                return True
            except OSError:
                # stdin is not selectable after all; fall back to blocking input().
                use_timeout = False
                continue
        else:
            try:
                command = input(prompt)
            except EOFError:
                print("\nstdin closed - serving headless, press Ctrl-C to stop.")
                return True

        command = command.strip()
        if not command:
            continue

        if command in ("exit", "quit"):
            return False

        if command in ("help", "?"):
            print("  sessions        list connected implants")
            print("  use <id>        make an implant the active session")
            print("  kill <id>       drop a session and its queue (does not signal the implant)")
            print(f"  prune [secs]    drop sessions quiet longer than N seconds (default {DEFAULT_PRUNE_SECONDS:.0f})")
            print("  report [mode]   report on this server's activity log")
            print("                  modes: all (default), sessions, commands, timeline, export")
            print("  exit            stop the server")
            print("  <anything else> queue a command for the active implant")
            continue

        if command == "report" or command.startswith("report "):
            print(_run_console_report(activity_log, command[len("report"):].strip()))
            continue

        if command == "sessions":
            if not session_mgr.sessions:
                print("  no sessions yet")
            for sid, client in session_mgr.sessions.items():
                marker = " *" if sid == session_mgr.active_session_id else ""
                age = session_mgr.seconds_since_seen(sid)
                idle = f"  (last beacon {age:.0f}s ago)" if age is not None else ""
                queued = session_mgr.pending_count(sid)
                depth = f"  [{queued} queued]" if queued else ""
                print(f"  {sid}: {client}{marker}{idle}{depth}")
            continue

        if command.startswith("kill") and len(command.split()) == 2:
            parts = command.split()
            try:
                target = int(parts[1])
            except ValueError:
                # `kill $(pidof foo)` and friends are shell commands; leave them alone.
                target = None
            if target is not None:
                if session_mgr.kill_session(target, reason="operator kill"):
                    print(f"Dropped session {target}")
                    if session_mgr.sessions:
                        print(f"Active session is now {session_mgr.active_session_id}")
                    else:
                        print("No sessions left")
                    continue
                # Not a session id, so it is almost certainly a pid: fall through
                # and queue it for the implant rather than swallowing it.
                print(f"No session {target}; queuing it as a shell command for the implant")

        if command == "prune" or command.startswith("prune "):
            parts = command.split()
            if len(parts) > 2:
                print("Usage: prune [seconds]")
                continue
            threshold = DEFAULT_PRUNE_SECONDS
            if len(parts) == 2:
                try:
                    threshold = float(parts[1])
                    if threshold < 0:
                        raise ValueError
                except ValueError:
                    print("Usage: prune [seconds]   (a non-negative number)")
                    continue
            removed = session_mgr.prune(threshold)
            if not removed:
                print(f"Nothing to prune (no session quiet for more than {threshold:.0f}s)")
            for sid, client, age in removed:
                print(f"  dropped {sid}: {client} (quiet {age:.0f}s)")
            if removed:
                if session_mgr.sessions:
                    print(f"Active session is now {session_mgr.active_session_id}")
                else:
                    print("No sessions left")
            continue

        if command.startswith("use "):
            try:
                new_sid = int(command.split()[1])
                if new_sid in session_mgr.sessions:
                    session_mgr.active_session_id = new_sid
                    session_mgr.client_account, session_mgr.client_hostname = (
                        session_mgr.get_client_parts(new_sid)
                    )
                    print(f"Switched to session {new_sid}")
                    if activity_log:
                        activity_log.log_event("session_switch", f"session_id={new_sid}")
                else:
                    print(f"Session {new_sid} not found")
            except (IndexError, ValueError):
                print("Usage: use <session_id>")
            continue

        depth = session_mgr.queue_command(command)
        suffix = f" (queue depth {depth})" if depth > 1 else ""
        print(f"  queued for session {session_mgr.active_session_id}: {command}{suffix}")
        age = session_mgr.seconds_since_seen(session_mgr.active_session_id)
        if age is None and session_mgr.sessions:
            print("  note: the active session has never beaconed; use 'sessions' to pick a live one")
        elif age is not None and age > 120:
            print(f"  note: active session last beaconed {age:.0f}s ago; if the implant restarted,"
                  " run 'sessions' and 'use <new id>'")
        # No special case for `client kill` here: resetting the active id would
        # leave the command queued for a session the console no longer addresses,
        # so it would never be delivered. The handler drops the session when the
        # implant actually picks the command up.
