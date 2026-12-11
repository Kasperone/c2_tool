"""`multi_op` is a standalone lab server, and the docs must say so (#44).

`AsyncC2Server` keeps its own in-memory session table and never touches
`SessionManager`, so "multi-operator" in this module means "several operators on
*this* server". Earlier help text called it a drop-in multi-operator server and
claimed `server start` returned once the server was up — it actually blocks in
`web.run_app()` until shutdown, which stalls the implant's beacon loop.

These tests pin the honest wording and the isolation, because both are easy to
undo by accident while editing a docstring.
"""
import ast
import pathlib

import pytest

from c2.modules import multi_op

SOURCE = pathlib.Path(multi_op.__file__).read_text()


def _imported_names() -> set[str]:
    """Every name this module actually imports, at any nesting depth."""
    names: set[str] = set()
    for node in ast.walk(ast.parse(SOURCE)):
        if isinstance(node, ast.Import):
            names.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            names.add(node.module or "")
            names.update(alias.name for alias in node.names)
    return names


class TestHelpTextIsHonest:
    def test_bare_call_says_it_is_standalone(self):
        out = multi_op.run([])
        assert "standalone" in out.lower()
        assert "team server" in out.lower()

    def test_help_no_longer_claims_shared_state(self):
        """The old docstring said "shared session state"; it has none."""
        module_doc = multi_op.__doc__ or ""
        assert "shared session state" not in module_doc.lower()

    def test_docstring_warns_that_start_blocks(self):
        module_doc = (multi_op.__doc__ or "").lower()
        assert "block" in module_doc, (
            "the docstring must warn that `server start` blocks the implant's beacon loop"
        )

    def test_start_returns_a_stopped_message_not_a_started_one(self, monkeypatch):
        """run_app() blocks to completion, so "started" would be a lie on return."""
        class FakeServer:
            def __init__(self, host, port):
                pass

            def start(self):
                return None  # pretend it ran and shut down

        monkeypatch.setattr(multi_op, "web", object())  # satisfies the aiohttp check
        monkeypatch.setattr(multi_op, "AsyncC2Server", FakeServer)
        monkeypatch.setattr(multi_op, "_async_server", None)

        out = multi_op.run(["server", "start", "127.0.0.1", "9090"])

        assert "stopped" in out.lower()
        assert "started" not in out.lower()

    def test_blocking_start_resets_the_singleton(self, monkeypatch):
        """After the blocking call returns, a second start must be allowed."""
        class FakeServer:
            def __init__(self, host, port):
                pass

            def start(self):
                return None

        monkeypatch.setattr(multi_op, "web", object())
        monkeypatch.setattr(multi_op, "AsyncC2Server", FakeServer)
        monkeypatch.setattr(multi_op, "_async_server", None)

        multi_op.run(["server", "start", "127.0.0.1", "9090"])
        assert multi_op._async_server is None


class TestSharesNoStateWithTheTeamServer:
    def test_module_never_imports_session_manager(self):
        imported = _imported_names()
        assert not any("SessionManager" in name for name in imported), (
            "if multi_op ever shares SessionManager, the docs must stop calling it "
            "standalone — and it needs a test proving the sharing works"
        )

    def test_module_never_imports_the_session_or_logging_packages(self):
        imported = _imported_names()
        assert "c2.server.sessions" not in imported
        assert not any("c2.logging" in name for name in imported), imported

    def test_server_keeps_its_own_session_table(self):
        assert "_sessions" in SOURCE and "_commands" in SOURCE

    @pytest.mark.skipif(multi_op.web is None, reason="aiohttp not installed")
    def test_two_instances_do_not_share_sessions(self):
        first = multi_op.AsyncC2Server("127.0.0.1", 9091)
        second = multi_op.AsyncC2Server("127.0.0.1", 9092)
        first._sessions[1] = {"hostname": "one"}
        assert second._sessions == {}
