"""The command dispatcher must hand each module the arguments the operator typed.

Regression test for the argument mangling in `run_client()`'s dispatch chain.
Branches sliced the command string at a hardcoded offset that did not always
match the prefix length, so modules received mangled argv:

    "client clipboard status"    ->  args = ["rd", "status"]
    "client host_discovery all"  ->  args = ["ry", "all"]
    "client privesc suid"        ->  args = ["sc", "suid"]

Nothing crashed, so nothing noticed: `client clipboard status` quietly answered
with the generic usage line instead of "Watch: stopped".

`client alias` and `client exec` had a second variant of the same bug — they
stripped the prefix but never put back the verb that `scripting_api` expects,
so the module saw `["list"]` where it wanted `["alias", "list"]`.

Deriving the offset with `len(prefix)` removes the first class of bug. This file
parses the dispatch table out of the source and evaluates the real slice/concat
expressions, so it tests what ships rather than a copy of it.
"""
import ast
import pathlib
import re

import pytest

from c2.client import client as client_module

CLIENT_PATH = pathlib.Path(client_module.__file__)


def _branches() -> list[tuple[str, str, ast.expr]]:
    """(prefix, module, argument-expression) for every module dispatch branch."""
    source = CLIENT_PATH.read_text()
    tree = ast.parse(source)
    run_client = next(
        n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "run_client"
    )
    found = []
    for node in ast.walk(run_client):
        if not isinstance(node, ast.If):
            continue
        test = node.test
        if not (
            isinstance(test, ast.Call)
            and getattr(test.func, "attr", None) == "startswith"
            and isinstance(test.args[0], ast.Constant)
        ):
            continue
        prefix = test.args[0].value
        for stmt in node.body:
            if isinstance(stmt, ast.If):
                continue
            if not isinstance(stmt, ast.Expr) or not isinstance(stmt.value, ast.Call):
                continue
            call = stmt.value
            if getattr(call.func, "id", None) != "_handle_module_cmd":
                continue
            found.append((prefix, call.args[0].value, call.args[1]))
    return found


def _evaluate(node: ast.expr, command: str):
    """Evaluate the small slice/concat expressions the dispatcher is allowed to use."""
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name) and node.id == "command":
        return command
    if isinstance(node, ast.Call) and getattr(node.func, "attr", None) == "strip":
        return _evaluate(node.func.value, command).strip()
    if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "len":
        return len(_evaluate(node.args[0], command))
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return _evaluate(node.left, command) + _evaluate(node.right, command)
    if isinstance(node, ast.Subscript):
        index = node.slice
        assert isinstance(index, ast.Slice), "the dispatcher must slice the command"
        start = 0 if index.lower is None else _evaluate(index.lower, command)
        stop = None if index.upper is None else _evaluate(index.upper, command)
        target = _evaluate(node.value, command)
        return target[start:] if stop is None else target[start:stop]
    raise AssertionError(f"unexpected dispatch expression: {ast.dump(node)}")


def _resolve(command: str) -> tuple[str, list[str]] | None:
    """Apply the dispatch table to a command, exactly as `run_client()` would."""
    for prefix, module, arg_expr in _branches():
        if not command.startswith(prefix):
            continue
        rest = _evaluate(arg_expr, command)
        return module, (rest.split() if rest.strip() else [])
    return None


class TestNoHardcodedSlices:
    def test_every_dispatch_derives_the_offset_from_the_prefix(self):
        """A literal `command[N:]` in the dispatch chain is the bug that shipped."""
        source = CLIENT_PATH.read_text()
        offenders = [
            line.strip()
            for line in source.splitlines()
            if "_handle_module_cmd(" in line and re.search(r"command\[\d", line)
        ]
        assert not offenders, (
            "hardcoded slice offsets in the command dispatcher: "
            f"{offenders}. Use command[len(prefix):] so the offset cannot drift "
            "from the prefix it is meant to strip."
        )

    def test_no_dispatch_slice_uses_a_literal(self):
        """Catches `command[14:]` written across a line break, which the grep misses."""
        tree = ast.parse(CLIENT_PATH.read_text())
        run_client = next(
            n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "run_client"
        )
        checked = 0
        for node in ast.walk(run_client):
            if not (isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Slice)):
                continue
            if not (isinstance(node.value, ast.Name) and node.value.id == "command"):
                continue
            lower = node.slice.lower
            is_len_call = (
                isinstance(lower, ast.Call) and getattr(lower.func, "id", None) == "len"
            )
            assert is_len_call, (
                f"literal slice offset at line {node.lineno}; use len(prefix)"
            )
            checked += 1
        assert checked >= 14, f"only found {checked} dispatcher slices; parse broke"


class TestDispatchTable:
    """Drive each branch's real argument expression."""

    @pytest.mark.parametrize(
        "command,module,expected",
        [
            ("client scan 127.0.0.1 22", "portscan", ["127.0.0.1", "22"]),
            ("client keylog status", "keylogger", ["status"]),
            ("client credharvest ssh", "credharvest", ["ssh"]),
            ("client rportfwd list", "rportfwd", ["list"]),
            ("client p2p list", "p2p_pivot", ["list"]),
            ("client dns server stop", "dns_tunnel", ["server", "stop"]),
            ("client multiop operator list", "multi_op", ["operator", "list"]),
            ("client enum os", "enum_local", ["os"]),
            ("client cookies chrome", "browser_cookies", ["chrome"]),
            ("client clipboard status", "clipboard_monitor", ["status"]),
            ("client host_discovery all", "host_discovery", ["all"]),
            ("client privesc suid", "privesc_detect", ["suid"]),
            ("client webcam capture /tmp/x.jpg", "webcam_capture", ["capture", "/tmp/x.jpg"]),
            ("client ad_enum users", "ad_enum", ["users"]),
            ("client alias list", "scripting_api", ["alias", "list"]),
            ("client exec run", "scripting_api", ["exec", "run"]),
        ],
    )
    def test_each_branch_splits_cleanly(self, command, module, expected):
        assert _resolve(command) == (module, expected)

    @pytest.mark.parametrize(
        "command,module,expected",
        [
            ("client clipboard stop", "clipboard_monitor", ["stop"]),
            ("client clipboard watch 5", "clipboard_monitor", ["watch", "5"]),
            ("client exec echo hi", "scripting_api", ["exec", "echo", "hi"]),
            ("client alias create greet echo hello", "scripting_api",
             ["alias", "create", "greet", "echo", "hello"]),
        ],
    )
    def test_multi_word_arguments_survive(self, command, module, expected):
        assert _resolve(command) == (module, expected)

    def test_bare_prefix_with_no_arguments_returns_an_empty_list(self):
        module, args = _resolve("client clipboard")
        assert module == "clipboard_monitor"
        assert args == []

    def test_an_unknown_command_does_not_resolve(self):
        assert _resolve("ls -la") is None


class TestPrefixOrdering:
    """A longer prefix must be tested before any prefix it starts with."""

    PREFIXES = [
        "client scan",
        "client screenshot",
        "client keylog",
        "client credharvest",
        "client rportfwd",
        "client p2p",
        "client pty",
        "client dns",
        "client multiop",
        "client enum",
        "client cookies",
        "client clipboard",
        "client host_discovery",
        "client privesc",
        "client webcam",
        "client ad_enum",
        "client alias",
        "client exec",
        "client report",
        "client kill",
        "client sleep ",
        "client module",
        "client persist",
        "client socks",
    ]

    def test_no_prefix_shadows_another(self):
        """If one prefix is a literal prefix of another, the longer must be checked first."""
        source = CLIENT_PATH.read_text()
        positions = {}
        for prefix in self.PREFIXES:
            idx = source.find(f'startswith("{prefix}")')
            if idx >= 0:
                positions[prefix] = idx

        for shorter in self.PREFIXES:
            if shorter not in positions:
                continue
            for longer in self.PREFIXES:
                if shorter == longer or longer not in positions:
                    continue
                if longer.startswith(shorter):
                    assert positions[longer] < positions[shorter], (
                        f"{longer!r} starts with {shorter!r} but is checked after it, "
                        f"so the {longer!r} branch is unreachable"
                    )


class TestModulesReceiveWhatTheDispatcherSends:
    """End-to-end through the real module: does the argv make it to the right branch?"""

    def _dispatch(self, module: str, args: list[str]) -> str:
        from c2.client.client import _handle_module_cmd

        output = []
        _handle_module_cmd(module, " ".join(args), output.append)
        assert len(output) == 1
        return output[0]

    def test_clipboard_status_reaches_the_status_branch(self):
        assert "Watch: stopped" in self._dispatch("clipboard_monitor", ["status"])

    def test_clipboard_stop_reaches_the_stop_branch(self):
        out = self._dispatch("clipboard_monitor", ["stop"])
        assert "stopped" in out.lower()
        assert "Usage: clipboard" not in out

    def test_alias_list_reaches_the_alias_branch(self):
        """The module needs its own verb back: ['alias', 'list'], not ['list']."""
        out = self._dispatch("scripting_api", ["alias", "list"])
        assert "Unknown action" not in out

    def test_bad_port_spec_is_reported_not_raised(self):
        assert "Invalid port spec" in self._dispatch("portscan", ["127.0.0.1", "nope"])


class TestClientReportPointsAtTheConsole:
    """`client report` cannot see the server's database, so it must say where to go."""

    def test_client_report_does_not_run_the_module_on_the_implant(self):
        source = CLIENT_PATH.read_text()
        tree = ast.parse(source)
        run_client = next(
            n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "run_client"
        )
        for node in ast.walk(run_client):
            if not isinstance(node, ast.If):
                continue
            test = node.test
            if not (
                isinstance(test, ast.Call)
                and getattr(test.func, "attr", None) == "startswith"
                and isinstance(test.args[0], ast.Constant)
                and test.args[0].value == "client report"
            ):
                continue
            called = [
                getattr(call.func, "id", None) or getattr(call.func, "attr", None)
                for call in ast.walk(node)
                if isinstance(call, ast.Call)
            ]
            assert "activity_report" not in called, (
                "`client report` still dispatches activity_report on the implant, "
                "which has no server database; it must point at the console verb"
            )
            assert "_handle_module_cmd" not in called
            return
        raise AssertionError("no `client report` branch found in run_client()")

    def test_client_report_output_names_the_console_verb(self):
        """The operator sees the console command, not a path on the implant."""
        source = CLIENT_PATH.read_text()
        branch = source[source.find('command.startswith("client report")'):]
        branch = branch[: branch.find("elif")]
        assert "report [all|sessions|commands|timeline|export]" in branch
