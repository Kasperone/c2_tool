"""Clean shutdown of the implant: SIGTERM/SIGINT/SIGHUP, `client kill` and atexit.

Regression tests for #48. The implant used to close its PTY only on `client kill`,
so a SIGTERM (what systemd, docker and most supervisors send) killed the process
outright, orphaning the forked shell and leaving the SOCKS listener bound.
"""
import ast
import inspect
import signal

import pytest

from c2.client import client as client_module


class FakePTY:
    def __init__(self, raise_on_close: Exception | None = None):
        self.close_calls = 0
        self._raise = raise_on_close

    def close(self) -> None:
        self.close_calls += 1
        if self._raise is not None:
            raise self._raise


class FakeSocks:
    def __init__(self, raise_on_stop: Exception | None = None):
        self.stop_calls = 0
        self._raise = raise_on_stop

    def stop(self) -> None:
        self.stop_calls += 1
        if self._raise is not None:
            raise self._raise


@pytest.fixture(autouse=True)
def restore_signal_handlers():
    """Put the process's real handlers back so the test suite keeps its SIGINT."""
    saved = {
        name: signal.getsignal(getattr(signal, name))
        for name in ("SIGTERM", "SIGINT", "SIGHUP")
    }
    try:
        yield
    finally:
        for name, handler in saved.items():
            signal.signal(getattr(signal, name), handler)


@pytest.fixture(autouse=True)
def reset_socks_proxy():
    before = client_module._socks_proxy
    client_module._socks_proxy = None
    try:
        yield
    finally:
        client_module._socks_proxy = before


class TestSignalHandlers:
    def test_installs_a_handler_for_every_terminating_signal(self):
        client_module._install_shutdown_handlers()
        for name in ("SIGTERM", "SIGINT", "SIGHUP"):
            assert signal.getsignal(getattr(signal, name)) is not signal.SIG_DFL

    def test_handler_raises_keyboard_interrupt(self):
        client_module._install_shutdown_handlers()
        handler = signal.getsignal(signal.SIGTERM)
        # Raising KeyboardInterrupt is what unwinds the beacon loop into the
        # `except KeyboardInterrupt` in run_client.main().
        with pytest.raises(KeyboardInterrupt):
            handler(signal.SIGTERM, None)

    def test_same_handler_is_used_for_all_three_signals(self):
        client_module._install_shutdown_handlers()
        handlers = {
            signal.getsignal(getattr(signal, name))
            for name in ("SIGTERM", "SIGINT", "SIGHUP")
        }
        assert len(handlers) == 1

    def test_swallows_signal_from_a_non_main_thread(self):
        """signal.signal only works on the main thread; that must not be fatal."""
        import threading

        errors: list[BaseException] = []

        def worker():
            try:
                client_module._install_shutdown_handlers()
            except BaseException as exc:  # noqa: BLE001 - we assert nothing escapes
                errors.append(exc)

        thread = threading.Thread(target=worker)
        thread.start()
        thread.join(timeout=5)
        assert errors == []


class TestShutdownResources:
    def test_closes_the_pty_it_is_given(self):
        pty = FakePTY()
        client_module._shutdown_resources(pty)
        assert pty.close_calls == 1

    def test_stops_the_socks_proxy(self):
        socks = FakeSocks()
        client_module._socks_proxy = socks
        client_module._shutdown_resources(None)
        assert socks.stop_calls == 1

    def test_clears_the_socks_proxy_so_a_second_stop_cannot_happen(self):
        socks = FakeSocks()
        client_module._socks_proxy = socks
        client_module._shutdown_resources(None)
        assert client_module._socks_proxy is None

    def test_is_idempotent(self):
        """atexit runs after `client kill` already cleaned up; twice must be safe."""
        pty = FakePTY()
        socks = FakeSocks()
        client_module._socks_proxy = socks

        client_module._shutdown_resources(pty)
        client_module._shutdown_resources(pty)

        assert pty.close_calls == 2  # the object is asked twice, harmless
        assert socks.stop_calls == 1  # the global was cleared, so only once

    def test_tolerates_no_pty_and_no_socks(self):
        client_module._shutdown_resources(None)  # must not raise

    @pytest.mark.parametrize("exc", [OSError("dead fd"), ValueError("closed")])
    def test_swallows_pty_close_failures(self, exc):
        client_module._shutdown_resources(FakePTY(raise_on_close=exc))

    def test_swallows_socks_stop_failures(self):
        client_module._socks_proxy = FakeSocks(raise_on_stop=RuntimeError("boom"))
        client_module._shutdown_resources(None)  # must not raise


SHUTDOWN = "_shutdown_resources"


def _called_names(node: ast.AST) -> set[str]:
    """Names of every plain function called inside `node`."""
    names = set()
    for sub in ast.walk(node):
        if isinstance(sub, ast.Call) and isinstance(sub.func, ast.Name):
            names.add(sub.func.id)
    return names


@pytest.fixture(scope="module")
def run_client_fn() -> ast.FunctionDef:
    tree = ast.parse(inspect.getsource(client_module))
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == "run_client":
            return node
    raise AssertionError("run_client not found")


class TestEveryExitPathSharesOneImplementation:
    """`client kill`, SIGTERM and atexit must not each grow their own cleanup."""

    def test_client_kill_uses_shutdown_resources(self, run_client_fn):
        kill_branches = [
            node
            for node in ast.walk(run_client_fn)
            if isinstance(node, ast.If)
            and "client kill" in ast.get_source_segment(
                inspect.getsource(client_module), node.test
            )
        ]
        assert kill_branches, "no `client kill` branch found in run_client"
        for branch in kill_branches:
            assert SHUTDOWN in _called_names(branch), (
                "`client kill` must call _shutdown_resources, not its own cleanup"
            )

    def test_signal_and_atexit_path_uses_shutdown_resources(self, run_client_fn):
        atexit_calls = [
            node
            for node in ast.walk(run_client_fn)
            if isinstance(node, ast.Call)
            and getattr(node.func, "attr", None) == "register"
            and getattr(node.func.value, "id", None) == "atexit"
        ]
        assert len(atexit_calls) == 1, "run_client must register exactly one atexit hook"
        assert SHUTDOWN in _called_names(atexit_calls[0]), (
            "the atexit hook must call _shutdown_resources so a PTY created after "
            "`client pty start` is closed on SIGTERM too"
        )

    def test_run_client_installs_the_signal_handlers(self, run_client_fn):
        assert "_install_shutdown_handlers" in _called_names(run_client_fn)
