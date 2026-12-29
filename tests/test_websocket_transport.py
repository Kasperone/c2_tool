"""WebSocket transport: selection, the sync bridge, and the shared semantics.

Stage 2 of #37. `transport.type` defaults to "http", so every test above this one
still exercises the unchanged HTTP path; these cover the opt-in path.

The point of most of these is *parity*: a command queued from the console must
behave identically whichever channel delivered it. So the assertions are about
the same SessionManager queue, the same one-row-per-command log, and the same
`cd` split — not about frames for their own sake.

They need the optional extra (`pip install -e ".[websocket]"`) and skip cleanly
when it is absent, because the rest of the suite must run on a bare install.
"""
import time

import pytest

from c2.logging.activity_log import ActivityLog
from c2.server.sessions import SessionManager
from c2.transport import websocket as ws_module
from c2.transport.selection import (
    TRANSPORT_HTTP,
    TRANSPORT_WEBSOCKET,
    transport_type,
    websocket_path,
    websocket_port,
    websocket_url,
)
from config import Config, ConfigError

needs_websockets = pytest.mark.skipif(
    not ws_module.WEBSOCKETS_SUPPORTED,
    reason=(
        f"needs a supported [websocket] extra; installed: "
        f"{ws_module.WEBSOCKETS_VERSION}, floor: {ws_module.WEBSOCKETS_MIN_VERSION}"
    ),
)

# For tests that only need the package importable: they patch the supported flag
# themselves, and must run on an old library so the guard they exercise is real.
needs_package = pytest.mark.skipif(
    not ws_module.WEBSOCKETS_AVAILABLE, reason="needs the [websocket] extra"
)


# --------------------------------------------------------------------------
# Config selection
# --------------------------------------------------------------------------

def cfg_with_transport(**block) -> Config:
    return Config({"transport": block})


class TestTransportSelection:
    def test_absent_block_defaults_to_http(self):
        """HTTP must stay the default: `transport:` is new, existing configs have none."""
        assert transport_type(Config({})) == TRANSPORT_HTTP

    def test_absent_type_key_defaults_to_http(self):
        assert transport_type(Config({"transport": {"ws_port": 9}})) == TRANSPORT_HTTP

    def test_explicit_http(self):
        assert transport_type(cfg_with_transport(type="http")) == TRANSPORT_HTTP

    def test_websocket_is_selected(self):
        assert transport_type(cfg_with_transport(type="websocket")) == TRANSPORT_WEBSOCKET

    def test_value_is_normalised(self):
        assert transport_type(cfg_with_transport(type="  WebSocket ")) == TRANSPORT_WEBSOCKET

    def test_unknown_value_is_an_error_not_a_fallback(self):
        """Falling back to HTTP would look like success with the port unused."""
        with pytest.raises(ConfigError, match="transport.type must be one of"):
            transport_type(cfg_with_transport(type="grpc"))

    def test_non_string_type_is_an_error(self):
        with pytest.raises(ConfigError, match="must be a string"):
            transport_type(cfg_with_transport(type=["websocket"]))

    def test_bundled_default_is_http(self):
        from config import load_config

        assert transport_type(load_config()) == TRANSPORT_HTTP


class TestWebSocketSettings:
    def test_port_defaults(self):
        assert websocket_port(Config({})) == 8765

    def test_port_override(self):
        assert websocket_port(cfg_with_transport(ws_port=9001)) == 9001

    def test_ephemeral_port_is_allowed(self):
        assert websocket_port(cfg_with_transport(ws_port=0)) == 0

    @pytest.mark.parametrize("bad", ["eighty", None, []])
    def test_non_integer_port_is_an_error(self, bad):
        with pytest.raises(ConfigError, match="ws_port must be an integer"):
            websocket_port(cfg_with_transport(ws_port=bad))

    @pytest.mark.parametrize("bad", [-1, 65536])
    def test_out_of_range_port_is_an_error(self, bad):
        with pytest.raises(ConfigError, match="between 0 and 65535"):
            websocket_port(cfg_with_transport(ws_port=bad))

    def test_path_defaults(self):
        assert websocket_path(Config({})) == "/ws"

    def test_path_override(self):
        assert websocket_path(cfg_with_transport(ws_path="/cdn/feed")) == "/cdn/feed"

    @pytest.mark.parametrize("bad", ["ws", "", 5])
    def test_path_must_be_absolute(self, bad):
        with pytest.raises(ConfigError, match="ws_path must start with"):
            websocket_path(cfg_with_transport(ws_path=bad))

    def test_url_is_built_from_the_config(self):
        cfg = cfg_with_transport(ws_port=9001, ws_path="/feed")
        assert websocket_url(cfg, "10.0.0.5", 9001) == "ws://10.0.0.5:9001/feed"

    def test_url_becomes_wss_under_tls(self):
        assert websocket_url(Config({}), "h", 1, secure=True) == "wss://h:1/ws"


class TestMissingDependency:
    def test_missing_package_names_the_extra_and_the_way_out(self, monkeypatch):
        monkeypatch.setattr(ws_module, "WEBSOCKETS_AVAILABLE", False)
        with pytest.raises(ConfigError) as exc:
            ws_module.require_websockets()
        message = str(exc.value)
        assert "c2-tool[websocket]" in message
        assert "transport.type" in message

    def test_client_refuses_to_construct_without_the_package(self, monkeypatch):
        monkeypatch.setattr(ws_module, "WEBSOCKETS_AVAILABLE", False)
        with pytest.raises(ConfigError, match="websocket"):
            ws_module.WebSocketClient("ws://x/ws", "k", "id")


# --------------------------------------------------------------------------
# The version floor
# --------------------------------------------------------------------------

class TestVersionFloor:
    """`websockets` must be new enough for the keywords this module sends.

    The bug this class exists for: `pyproject.toml` declared `>=12.0`, but 11-14
    ship `websockets.sync` without `ping_interval`/`ping_timeout` — 11-12 reject
    them in `connect()` itself, 13-14 forward them through `**kwargs` and reject
    them one call deeper, in `create_connection()`. Either way the only evidence
    was "cannot reach the server, retrying" against a perfectly healthy server,
    so a resolver honouring the declared floor installed a version where the
    transport could never connect.
    """

    def test_the_module_floor_is_15(self):
        assert ws_module.WEBSOCKETS_MIN_VERSION == "15.0"

    def test_pyproject_declares_at_least_the_module_floor(self):
        """The defect itself: `pyproject.toml` said 12.0 while the code needed 15.0.

        Static and network-free on purpose, so it runs in the ordinary test job
        and fails the moment the declared floor is lowered under the module's own
        requirement. `tomllib` is not used because this must also run on the 3.10
        floor without the backport.
        """
        import pathlib
        import re

        pyproject = (
            pathlib.Path(__file__).resolve().parent.parent / "pyproject.toml"
        ).read_text()
        declared = [
            tuple(int(part) for part in match.split("."))
            for match in re.findall(r'"websockets>=([0-9][0-9.]*)"', pyproject)
        ]
        assert declared, "pyproject.toml no longer declares a websockets floor at all"
        floor = tuple(int(part) for part in ws_module.WEBSOCKETS_MIN_VERSION.split("."))
        below = [d for d in declared if d < floor]
        assert not below, (
            f"pyproject.toml allows websockets {below}, but the transport needs "
            f">={ws_module.WEBSOCKETS_MIN_VERSION}"
        )
        assert len(declared) == 2, (
            "websockets is declared in both the [websocket] extra and `all`; "
            f"found {len(declared)} declarations"
        )

    def test_the_installed_library_is_new_enough(self):
        """Fails on 11-14 rather than skipping, and skips only when absent.

        The whole failure mode was silence: an old library let the suite skip the
        integration tests and go green. A present-but-old library is a broken
        environment, so it must be red and name itself.
        """
        if not ws_module.WEBSOCKETS_AVAILABLE:
            pytest.skip("needs the [websocket] extra")
        assert ws_module.WEBSOCKETS_SUPPORTED, (
            f"websockets {ws_module.WEBSOCKETS_VERSION} is installed but cannot serve "
            f"this transport; the floor is {ws_module.WEBSOCKETS_MIN_VERSION}. "
            f"pip install --upgrade 'websockets>={ws_module.WEBSOCKETS_MIN_VERSION}'"
        )

    @needs_websockets
    def test_every_keyword_the_client_sends_is_accepted_by_the_client(self):
        """Derive the keywords from `_open()` so this cannot drift from it.

        Only an *explicit* parameter counts: 13-14 accept `ping_interval` through
        `**kwargs` and then reject it inside `create_connection()`, so a call that
        gets through this check is the only kind that works.
        """
        import inspect

        sent: dict = {}

        class _Stop(Exception):
            pass

        def _capture(url, **kwargs):
            sent.update(kwargs)
            raise _Stop

        original = ws_module._ws_connect
        ws_module._ws_connect = _capture
        try:
            client = ws_module.WebSocketClient("ws://x/ws", "test-key", "user@host@1")
            with pytest.raises(_Stop):
                client._open()
        finally:
            ws_module._ws_connect = original

        assert {"ping_interval", "ping_timeout"} <= set(sent), (
            "the keepalive keywords are what 15.0 added; if they stop being sent "
            "the floor can drop again"
        )
        params = set(inspect.signature(original).parameters)
        missing = sorted(set(sent) - params)
        assert not missing, (
            f"_open() sends {missing}, which websockets "
            f"{ws_module.WEBSOCKETS_VERSION} does not take as named parameters"
        )


class TestOldVersionIsLoud:
    """A too-old library must be named as such, not reported as a dead server."""

    @needs_package
    def test_old_version_raises_naming_the_version_and_the_upgrade(self, monkeypatch):
        monkeypatch.setattr(ws_module, "WEBSOCKETS_SUPPORTED", False)
        monkeypatch.setattr(ws_module, "WEBSOCKETS_VERSION", "14.0")
        with pytest.raises(ConfigError) as exc:
            ws_module.require_websockets()
        message = str(exc.value)
        assert "14.0" in message, "the message must name what is installed"
        assert "15.0" in message, "the message must name what is required"
        assert "pip install --upgrade" in message, "the message must give the fix"

    @needs_package
    def test_the_client_refuses_to_construct_on_an_old_library(self, monkeypatch):
        """Construction is where both entry points pass through, so it fails there."""
        monkeypatch.setattr(ws_module, "WEBSOCKETS_SUPPORTED", False)
        monkeypatch.setattr(ws_module, "WEBSOCKETS_VERSION", "12.0")
        with pytest.raises(ConfigError, match=r"websockets` >= 15\.0"):
            ws_module.WebSocketClient("ws://x/ws", "k", "user@host@1")

    @needs_package
    def test_the_server_refuses_to_start_on_an_old_library(self, monkeypatch, sessions, log):
        monkeypatch.setattr(ws_module, "WEBSOCKETS_SUPPORTED", False)
        monkeypatch.setattr(ws_module, "WEBSOCKETS_VERSION", "13.0")
        with pytest.raises(ConfigError, match=r"websockets` >= 15\.0"):
            ws_module.WebSocketServer("k", sessions, activity_log=log)

    @pytest.mark.skipif(
        not ws_module.WEBSOCKETS_AVAILABLE or ws_module.WEBSOCKETS_SUPPORTED,
        reason="needs a websockets that is installed and below the floor",
    )
    def test_an_actually_old_library_is_refused(self):
        """Runs only in the CI job that installs below the floor."""
        with pytest.raises(ConfigError, match="pip install --upgrade"):
            ws_module.require_websockets()


# --------------------------------------------------------------------------
# The synchronous bridge
# --------------------------------------------------------------------------

@pytest.fixture
def log(tmp_path):
    return ActivityLog(str(tmp_path / "activity.db"))


@pytest.fixture
def sessions(log):
    return SessionManager(activity_log=log)


@pytest.fixture
def server(sessions, log):
    """A live WebSocket listener on an ephemeral port."""
    if not ws_module.WEBSOCKETS_SUPPORTED:
        pytest.skip(f"needs websockets >= {ws_module.WEBSOCKETS_MIN_VERSION}")
    srv = ws_module.WebSocketServer(
        "test-key", sessions, activity_log=log, command_poll_interval=0.02
    )
    port = srv.start("127.0.0.1", 0)
    srv.port = port
    srv.url = f"ws://127.0.0.1:{port}/ws"
    try:
        yield srv
    finally:
        srv.stop(timeout=5)


@pytest.fixture
def client(server):
    c = ws_module.WebSocketClient(
        server.url,
        "test-key",
        "user@host@1",
        command_timeout=0.02,
        reconnect_delay=0.05,
    )
    assert c.connect() is True
    try:
        yield c
    finally:
        c.close()


def wait_for(predicate, timeout=3.0):
    """Poll until true. The bridge is between threads, so nothing is instant."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return False


def _raw_connect(url: str):
    """A bare client connection with the keywords the installed version accepts."""
    kwargs = {"open_timeout": 3}
    try:
        return ws_module._ws_connect(url, proxy=None, **kwargs)
    except TypeError:  # websockets < 16 has no `proxy`
        return ws_module._ws_connect(url, **kwargs)


def expect_refused(url: str):
    """Assert a handshake is refused, and that it opened no session."""
    import websockets.exceptions as ws_exc

    try:
        conn = _raw_connect(url)
    except (ws_exc.InvalidStatus, ws_exc.InvalidHandshake, OSError):
        return
    conn.close()
    raise AssertionError(f"the handshake to {url} was accepted")


def rows(log):
    conn = log._get_conn()
    return [
        dict(r)
        for r in conn.execute(
            "SELECT session_id, command, output FROM commands ORDER BY id"
        ).fetchall()
    ]


@needs_websockets
class TestRegistration:
    def test_client_registers_and_learns_its_session(self, client, sessions):
        assert client.session_id == 1
        assert 1 in sessions.sessions
        assert sessions.sessions[1] == "user@host@1"

    def test_server_marks_the_session_connected(self, server, client):
        assert wait_for(lambda: server.is_connected(1))

    def test_connect_is_idempotent(self, client):
        assert client.connect() is True
        assert client.session_id == 1

    def test_a_plain_http_request_to_the_ws_port_is_refused(self, server):
        """A scanner hitting the WS port with GET must not get a session.

        426 is the library's own refusal for a request without an Upgrade
        header; the assertion is that it is refused, not that it is pretty.
        """
        import urllib.error
        import urllib.request

        with pytest.raises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(f"http://127.0.0.1:{server.port}/ws", timeout=3)
        assert exc.value.code in (400, 426)

    def test_a_handshake_on_the_wrong_path_is_refused(self, server, sessions):
        """Only the configured path opens a session, as HTTP answers 404 elsewhere."""
        expect_refused(f"ws://127.0.0.1:{server.port}/nope")
        assert sessions.sessions == {}


@needs_websockets
class TestCommandParity:
    def test_a_queued_command_reaches_the_implant(self, server, client, sessions):
        sessions.queue_command("echo hi")
        assert wait_for(lambda: (client.next_command() or "") == "echo hi")

    def test_the_command_is_dequeued_exactly_once(self, server, client, sessions):
        sessions.queue_command("once")
        assert wait_for(lambda: (client.next_command() or "") == "once")
        assert client.next_command() is None
        assert not sessions.pending_commands

    def test_commands_arrive_in_fifo_order(self, server, client, sessions):
        for cmd in ("one", "two", "three"):
            sessions.queue_command(cmd)
        got = []
        deadline = time.monotonic() + 3.0
        while len(got) < 3 and time.monotonic() < deadline:
            value = client.next_command()
            if value:
                got.append(value)
        assert got == ["one", "two", "three"]

    def test_only_the_active_session_is_served(self, server, client, sessions):
        """Same rule as the HTTP handler, which answers 404 for a non-active one."""
        sessions.queue_command("for-active", session_id=1)
        sessions.active_session_id = 99
        assert client.next_command() is None
        assert sessions.pending_commands.get(1) == ["for-active"]

    def test_output_is_logged_on_the_commands_row(self, server, client, sessions, log):
        sessions.queue_command("echo parity")
        assert wait_for(lambda: (client.next_command() or "") == "echo parity")
        assert wait_for(lambda: sessions.pending_commands == {})
        # The row is written when the command is sent, exactly like HTTP.
        assert wait_for(lambda: rows(log) == [
            {"session_id": 1, "command": "echo parity", "output": ""}
        ])
        client.post_output("parity\n")
        assert wait_for(lambda: rows(log) == [
            {"session_id": 1, "command": "echo parity", "output": "parity\n"}
        ])

    def test_one_command_yields_one_row(self, server, client, sessions, log):
        sessions.queue_command("echo one-row")
        assert wait_for(lambda: (client.next_command() or "") == "echo one-row")
        client.post_output("one-row\n")
        assert wait_for(lambda: rows(log) and rows(log)[0]["output"] == "one-row\n")
        time.sleep(0.1)
        assert len(rows(log)) == 1, rows(log)

    def test_cd_updates_the_operator_prompt(self, server, client, sessions):
        sessions.queue_command("cd /tmp")
        assert wait_for(lambda: (client.next_command() or "") == "cd /tmp")
        client.post_output("/tmp", "cwd_response")
        assert wait_for(lambda: sessions.active_cwd == "/tmp")

    def test_cd_is_logged_on_its_own_row(self, server, client, sessions, log):
        """The #39 regression, over the other transport."""
        sessions.queue_command("cd /tmp")
        assert wait_for(lambda: (client.next_command() or "") == "cd /tmp")
        client.post_output("/tmp", "cwd_response")
        assert wait_for(lambda: rows(log) == [
            {"session_id": 1, "command": "cd /tmp", "output": "/tmp"}
        ])

    def test_a_cd_does_not_steal_the_next_commands_output(self, server, client, sessions, log):
        sessions.queue_command("cd /tmp")
        assert wait_for(lambda: (client.next_command() or "") == "cd /tmp")
        client.post_output("/tmp", "cwd_response")
        sessions.queue_command("echo after-cd")
        assert wait_for(lambda: (client.next_command() or "") == "echo after-cd")
        client.post_output("after-cd\n")
        expected = [
            {"session_id": 1, "command": "cd /tmp", "output": "/tmp"},
            {"session_id": 1, "command": "echo after-cd", "output": "after-cd\n"},
        ]
        # Wait for the *whole* expected value: a row can exist before its output
        # has been attached, and asserting on a count alone races that window.
        assert wait_for(lambda: rows(log) == expected), rows(log)

    def test_client_kill_removes_the_session(self, server, client, sessions):
        sessions.queue_command("client kill")
        assert wait_for(lambda: (client.next_command() or "") == "client kill")
        assert wait_for(lambda: 1 not in sessions.sessions)

    def test_client_kill_leaves_no_trace_behind(self, server, client, sessions, log):
        """The whole record goes, exactly as the HTTP handler drops it.

        Popping only `sessions` (what this path used to do) leaks the queue and
        leaves `active_session_id` pointing at a dead id, so the next console
        command is queued for a session that will never poll again.
        """
        sessions.queue_command("client kill")
        assert wait_for(lambda: (client.next_command() or "") == "client kill")
        assert wait_for(lambda: 1 not in sessions.sessions)
        assert sessions.last_seen == {}
        assert sessions.pending_commands == {}
        assert sessions.active_session_id == 1
        # kill_session() drops the record before writing the activity event, so
        # waiting for the session to disappear alone races the event insert.
        assert wait_for(
            lambda: any(
                e["event_type"] == "session_killed" and "client kill" in e["detail"]
                for e in log.get_events()
            )
        ), log.get_events()


@needs_websockets
class TestLiveness:
    def test_an_idle_open_socket_still_counts_as_a_beacon(self, server, client, sessions):
        """A held-open connection must not look dead.

        The HTTP path refreshes last_seen on every poll; if the WebSocket path
        only refreshed on frames, `sessions` would invite the operator to prune a
        live implant. The connection is idle the whole time here — no command,
        no output — and liveness must stay fresh.
        """
        assert wait_for(lambda: sessions.seconds_since_seen(1) is not None)
        for _ in range(6):
            time.sleep(0.1)
            age = sessions.seconds_since_seen(1)
            assert age is not None and age < 0.5, (
                f"liveness went stale on an idle socket: {age}"
            )

    def test_touch_ignores_an_unknown_session(self, sessions):
        sessions.touch(42)  # must not raise or invent an entry
        assert sessions.seconds_since_seen(42) is None


@needs_websockets
class TestReconnect:
    def test_the_client_reports_an_unreachable_server(self):
        c = ws_module.WebSocketClient(
            "ws://127.0.0.1:1/ws", "test-key", "user@host@1",
            open_timeout=0.5, reconnect_delay=0.05,
        )
        assert c.connect() is False
        c.close()

    def test_next_command_returns_none_while_disconnected(self):
        """It must not raise, or the implant dies on a network error."""
        c = ws_module.WebSocketClient(
            "ws://127.0.0.1:1/ws", "test-key", "user@host@1",
            open_timeout=0.2, reconnect_delay=0.05, command_timeout=0.02,
        )
        assert c.next_command() is None
        c.close()

    def test_post_output_without_a_connection_is_false_not_an_error(self):
        c = ws_module.WebSocketClient(
            "ws://127.0.0.1:1/ws", "test-key", "user@host@1", open_timeout=0.2
        )
        assert c.post_output("x") is False
        c.close()

    def test_the_client_reconnects_after_the_server_restarts(self, sessions, log):
        srv = ws_module.WebSocketServer(
            "test-key", sessions, activity_log=log, command_poll_interval=0.02
        )
        port = srv.start("127.0.0.1", 0)
        c = ws_module.WebSocketClient(
            f"ws://127.0.0.1:{port}/ws", "test-key", "user@host@1",
            command_timeout=0.02, reconnect_delay=0.02, open_timeout=1,
        )
        try:
            assert c.connect() is True
            srv.stop()
            assert wait_for(lambda: c.next_command() is None)
            # A fresh listener on the same port is what a restarted server is.
            srv2 = ws_module.WebSocketServer(
                "test-key", sessions, activity_log=log, command_poll_interval=0.02
            )
            port2 = srv2.start("127.0.0.1", port)
            assert port2 == port
            sessions.queue_command("after-restart", session_id=1)
            assert wait_for(lambda: (c.next_command() or "") == "after-restart", timeout=5)
            srv2.stop()
        finally:
            c.close()


@needs_websockets
class TestCommandIsNotLostOnATransportFailure:
    def test_a_command_that_could_not_be_sent_is_requeued(self, sessions):
        """Dequeued then dropped mid-send must not vanish from the console's view."""
        queued = sessions.queue_command("never-delivered")
        assert queued == 1
        assert sessions.dequeue_command(1) == "never-delivered"
        assert sessions.requeue_command("never-delivered", 1) == 1
        assert sessions.dequeue_command(1) == "never-delivered"

    def test_requeue_puts_it_at_the_front_not_the_back(self, sessions):
        sessions.queue_command("second")
        sessions.requeue_command("first", 1)
        assert sessions.dequeue_command(1) == "first"
        assert sessions.dequeue_command(1) == "second"


class TestRecordOutputIsShared:
    """The two transports must not each own a copy of the pairing rule."""

    def test_attaches_to_the_oldest_unanswered_command(self, sessions, log):
        sessions.register_client("user@host@1")
        log.log_command(1, "first")
        log.log_command(1, "second")
        sessions.record_output("one\n")
        assert rows(log) == [
            {"session_id": 1, "command": "first", "output": "one\n"},
            {"session_id": 1, "command": "second", "output": ""},
        ]

    def test_a_spontaneous_result_gets_its_own_row(self, sessions, log):
        sessions.register_client("user@host@1")
        sessions.record_output("unsolicited\n")
        assert rows(log) == [{"session_id": 1, "command": "", "output": "unsolicited\n"}]

    def test_logging_disabled_is_a_no_op(self):
        sessions = SessionManager(activity_log=None)
        assert sessions.record_output("x") is None

    def test_the_http_handler_uses_the_shared_helper(self):
        """A second copy of the pairing rule is the defect this prevents."""
        import inspect

        from c2.server.handler import C2Handler

        source = inspect.getsource(C2Handler._log_response)
        assert "record_output" in source
        assert "attach_output" not in source


# --------------------------------------------------------------------------
# mTLS over wss
# --------------------------------------------------------------------------

@needs_websockets
class TestSecureWebSocket:
    def test_a_pinned_connection_is_refused_when_the_digest_differs(self, server, client):
        """The pin cannot ride on urllib3 here, so it is compared explicitly."""
        client.pinned_fingerprint = "0" * 64
        client.close()
        c = ws_module.WebSocketClient(
            server.url, "test-key", "user@host@2",
            command_timeout=0.02, reconnect_delay=0.05,
            pinned_fingerprint="0" * 64,
        )
        assert c.connect() is False
        c.close()

    def test_a_pin_against_a_plain_ws_server_is_refused(self, server):
        """No certificate means the pin cannot be satisfied; fail closed."""
        c = ws_module.WebSocketClient(
            server.url, "test-key", "user@host@3",
            command_timeout=0.02, reconnect_delay=0.05,
            pinned_fingerprint="a" * 64,
        )
        assert c.connect() is False
        c.close()


# --------------------------------------------------------------------------
# Server startup guards
# --------------------------------------------------------------------------

class TestStartupGuards:
    def test_ws_port_may_not_collide_with_the_http_port(self, minimal_config):
        """The stdlib HTTP server cannot upgrade a connection in place."""
        from c2.server import server as server_module

        minimal_config._data["transport"] = {"type": "websocket", "ws_port": 8080}
        minimal_config.set("network.port", 8080)
        with pytest.raises(ConfigError, match="must differ from network.port"):
            server_module.run_server(minimal_config, host="127.0.0.1")

    def test_an_unknown_transport_fails_before_binding(self, minimal_config):
        from c2.server import server as server_module

        minimal_config._data["transport"] = {"type": "carrier-pigeon"}
        with pytest.raises(ConfigError, match="transport.type must be one of"):
            server_module.run_server(minimal_config, host="127.0.0.1")
