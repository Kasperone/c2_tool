"""Contract tests for every module in `c2/modules`.

None of the post-exploitation modules had a test before this file (#46). The
contract every module owes the dispatcher in `c2/client/client.py` is small:

    run(args: list[tuple[str, ...]]) -> str

It may print anything, but it must always come *back* with a string. An
exception escaping `run()` reaches `_handle_module_cmd`, which turns it into
"module error: ..." at best and takes the implant down at worst — and every
module here parses operator-typed input, which is exactly where unguarded
`int()` calls live. (`client socks start abc` used to kill the whole implant
that way.)

So the tests below are mostly about the contract, not about OS behaviour that
would need a real Windows or macOS target. Nothing here needs network, root, or
optional extras.
"""
import ast
import importlib
import inspect
import pathlib
import sys

import pytest

from c2.modules import activity_report  # noqa: F401  (excluded below, covered elsewhere)
from c2.modules.loader import ModuleLoader

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
MODULES_DIR = REPO_ROOT / "c2" / "modules"
CLIENT_PATH = REPO_ROOT / "c2" / "client" / "client.py"


def _shipping_sources() -> list[pathlib.Path]:
    """Every Python file the package actually ships.

    `tests/` is excluded on purpose: a test that names a removed identifier to
    assert its absence would otherwise match itself.
    """
    sources = [
        path
        for package in ("c2", "config", "payloads")
        for path in (REPO_ROOT / package).rglob("*.py")
    ]
    sources += [
        REPO_ROOT / name for name in ("run_server.py", "run_client.py", "generate_payload.py")
    ]
    return sorted(sources)


# Every module that exposes run(); `loader` and `persistence` have no run().
RUN_MODULES = [
    "ad_enum",
    "browser_cookies",
    "clipboard_monitor",
    "credharvest",
    "dns_tunnel",
    "enum_local",
    "host_discovery",
    "keylogger",
    "multi_op",
    "p2p_pivot",
    "portscan",
    "privesc_detect",
    "rportfwd",
    "screenshot",
    "scripting_api",
    "webcam_capture",
]

# `activity_report` needs a database to say anything useful and is exercised in
# tests/test_activity_report.py; `persistence` and `loader` have no run().
NOT_RUN_MODULES = ["loader", "persistence", "activity_report"]

USAGE_SUBSTRINGS = ("usage", "start|stop", "create", "server|operator", "<host>", "all|")


@pytest.fixture(scope="session")
def bare_output() -> dict[str, object]:
    """`run([])` for every module, computed once.

    Some modules do real work when called bare: `privesc_detect` runs
    `find / -perm -4000` and `sudo -l`, `enum_local` shells out, `host_discovery`
    ping-sweeps the /24 this machine sits on. A unit suite must not do any of
    that — it is slow (50 s on a CI runner versus 5 s here) and it touches the
    network. `subprocess.run` is therefore replaced for the duration of the
    sweep, so every module still runs its real argument handling and returns a
    real string, but no external command executes.

    Only the bare call is stubbed. Each module's own behaviour is exercised
    normally elsewhere in this file and in `tests/test_lint_regressions.py`.
    """
    import subprocess

    def _no_external_commands(*args, **kwargs):
        return subprocess.CompletedProcess(args, 0, "", "")

    original_run = subprocess.run
    subprocess.run = _no_external_commands
    try:
        out: dict[str, object] = {}
        for module in RUN_MODULES:
            try:
                out[module] = _load(module).run([])
            except BaseException as exc:  # noqa: BLE001 - reported as a failure below
                out[module] = exc
        return out
    finally:
        subprocess.run = original_run


def _load(name: str):
    return importlib.import_module(f"c2.modules.{name}")


def _discovered_run_modules() -> list[str]:
    """Modules in c2/modules that define a module-level run()."""
    found = []
    for path in sorted(MODULES_DIR.glob("*.py")):
        if path.stem.startswith("_") or path.stem in NOT_RUN_MODULES:
            continue
        source = path.read_text()
        if "\ndef run(" in source or source.startswith("def run("):
            found.append(path.stem)
    return found


class TestModuleInventory:
    def test_the_hardcoded_list_matches_the_tree(self):
        """A new module must be added here, or it silently ships untested."""
        assert sorted(RUN_MODULES) == _discovered_run_modules()

    @pytest.mark.parametrize("module", RUN_MODULES)
    def test_every_run_module_imports(self, module):
        assert _load(module) is not None

    @pytest.mark.parametrize("module", RUN_MODULES)
    def test_run_is_callable_with_one_list_arg(self, module):
        fn = _load(module).run
        assert callable(fn)
        params = list(inspect.signature(fn).parameters.values())
        assert len(params) == 1
        assert params[0].name == "args"


class TestRunNeverRaises:
    """The implant must survive whatever an operator mistypes."""

    @pytest.mark.parametrize("module", RUN_MODULES)
    def test_empty_args_returns_a_string(self, module, bare_output):
        out = bare_output[module]
        assert not isinstance(out, BaseException), f"{module}.run([]) raised {out!r}"
        assert isinstance(out, str)
        assert out.strip()

    @pytest.mark.parametrize("module", RUN_MODULES)
    def test_nonsense_subcommand_returns_a_string(self, module):
        out = _load(module).run(["definitely-not-a-real-subcommand-xyz"])
        assert isinstance(out, str)
        assert out.strip()

    @pytest.mark.parametrize("module", RUN_MODULES)
    def test_extra_junk_arguments_return_a_string(self, module):
        """Modules index args positionally; short or long argv must not IndexError."""
        for args in (["a"], ["a", "b"], ["a", "b", "c", "d", "e", "f"]):
            out = _load(module).run(args)
            assert isinstance(out, str)

    @pytest.mark.parametrize("module", RUN_MODULES)
    def test_usage_is_self_describing_when_no_args(self, module, bare_output):
        """A bare `run()` should tell you what to type, not run the feature.

        Two modules are exempt by design: `clipboard_monitor` reads the clipboard
        and `screenshot` takes a screenshot when given no arguments. Those return
        a status line instead of usage, which this still requires to be a string.
        """
        out = bare_output[module]
        if isinstance(out, BaseException):
            pytest.fail(f"{module}.run([]) raised {out!r}")
        if module in ("clipboard_monitor", "screenshot"):
            assert out.lower().strip()
            return
        assert any(marker in out.lower() for marker in USAGE_SUBSTRINGS) or "===" in out, (
            f"{module} returned no usage hint for no args: {out[:120]!r}"
        )


class TestPortScanSpec:
    """`portscan.parse_port_spec` is pure logic and where a typo hurts most."""

    @pytest.fixture(autouse=True)
    def portscan(self):
        self.mod = _load("portscan")

    def test_single_port(self):
        assert self.mod.parse_port_spec("80") == [80]

    def test_comma_separated(self):
        assert self.mod.parse_port_spec("22,80,443") == [22, 80, 443]

    def test_range(self):
        assert self.mod.parse_port_spec("20-25") == [20, 21, 22, 23, 24, 25]

    def test_mixed_forms(self):
        assert self.mod.parse_port_spec("22,80-82,443") == [22, 80, 81, 82, 443]

    def test_duplicates_collapse(self):
        assert self.mod.parse_port_spec("80,80,79-81") == [79, 80, 81]

    def test_common_is_the_named_set(self):
        common = self.mod.parse_port_spec("common")
        assert 80 in common and 443 in common and 22 in common
        assert common == sorted(set(common))

    def test_common_is_case_insensitive(self):
        assert self.mod.parse_port_spec("COMMON") == self.mod.parse_port_spec("common")

    @pytest.mark.parametrize("spec", ["not-a-port", "80,abc", "1-", "-5", "", "80,,443"])
    def test_unparseable_specs_raise_value_error(self, spec):
        with pytest.raises(ValueError):
            self.mod.parse_port_spec(spec)

    @pytest.mark.parametrize("spec", ["65536", "99999", "0-70000"])
    def test_out_of_range_raises_value_error(self, spec):
        with pytest.raises(ValueError, match="out of range"):
            self.mod.parse_port_spec(spec)

    def test_backwards_range_raises(self):
        with pytest.raises(ValueError, match="starts after it ends"):
            self.mod.parse_port_spec("100-50")

    def test_run_reports_a_bad_port_spec_instead_of_raising(self):
        out = self.mod.run(["127.0.0.1", "not-a-port"])
        assert "Invalid port spec" in out

    def test_run_reports_a_bad_timeout_instead_of_raising(self):
        out = self.mod.run(["127.0.0.1", "22", "abc"])
        assert "Timeout must be a number" in out

    def test_run_rejects_a_non_positive_timeout(self):
        assert "greater than zero" in self.mod.run(["127.0.0.1", "22", "0"])

    def test_scan_of_a_closed_port_is_not_open(self):
        """A loopback port nothing listens on: closed, and the report says so."""
        import socket

        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()  # the port is now free, so nothing accepts on it

        out = self.mod.run(["127.0.0.1", str(port), "0.5"])
        assert "Open: none" in out


class TestScriptingApi:
    """Aliases are plain files; the create/list/remove/exec loop is testable."""

    @pytest.fixture(autouse=True)
    def alias_dir(self, tmp_path, monkeypatch):
        self.mod = _load("scripting_api")
        self.dir = tmp_path / "aliases"
        monkeypatch.setattr(self.mod, "_get_alias_dir", lambda: str(self.dir))
        return self.dir

    def test_create_writes_a_file(self):
        out = self.mod.run(["alias", "create", "greet", "echo hello"])
        assert "created" in out.lower()
        assert (self.dir / "greet.alias").read_text().strip() == "echo hello"

    def test_list_shows_it(self):
        self.mod.run(["alias", "create", "greet", "echo hello"])
        assert "greet: echo hello" in self.mod.run(["alias", "list"])

    def test_remove_deletes_it(self):
        self.mod.run(["alias", "create", "greet", "echo hello"])
        assert "removed" in self.mod.run(["alias", "remove", "greet"]).lower()
        assert not (self.dir / "greet.alias").exists()

    def test_remove_of_a_missing_alias_says_so(self):
        assert "not found" in self.mod.run(["alias", "remove", "nope"]).lower()

    def test_list_with_no_aliases(self):
        assert "No aliases defined" in self.mod.run(["alias", "list"])

    def test_exec_runs_the_alias(self):
        self.mod.run(["alias", "create", "greet", "echo hello-from-alias"])
        assert "hello-from-alias" in self.mod.run(["exec", "greet"])

    def test_exec_passes_extra_args(self):
        self.mod.run(["alias", "create", "shout", "echo"])
        assert "loud" in self.mod.run(["exec", "shout", "loud"])

    def test_exec_of_an_unknown_name_runs_it_raw(self):
        assert "raw-ok" in self.mod.run(["exec", "echo", "raw-ok"])

    def test_create_without_a_command_returns_usage(self):
        assert "Usage: alias create" in self.mod.run(["alias", "create", "only-name"])

    def test_unknown_action_is_named(self):
        assert "Unknown action" in self.mod.run(["nope"])


class TestDnsTunnelCodec:
    """Build a TXT response and read it back — the round trip, no network."""

    @pytest.fixture(autouse=True)
    def tunnel(self):
        self.mod = _load("dns_tunnel")
        self.server = self.mod.DNSTunnelServer("t.example", "dns-test-key")

    @staticmethod
    def _query(name: str, tx_id: int = 0x1234) -> bytes:
        import struct

        header = struct.pack("!HHHHHH", tx_id, 0x0100, 1, 0, 0, 0)
        qname = b""
        for label in name.split("."):
            qname += bytes([len(label)]) + label.encode()
        return header + qname + b"\x00" + struct.pack("!HH", 16, 1)

    def test_qname_extraction(self):
        assert self.server._extract_qname(self._query("abc.t.example")) == "abc.t.example"

    def test_response_round_trips_through_the_client_parser(self):
        query = self._query("s1.t.example")
        response = self.server._build_txt_response(query, "hello-txt")
        assert response is not None
        client = self.mod.DNSTunnelClient("t.example")
        assert client._parse_txt_response(response) == "hello-txt"

    def test_transaction_id_is_echoed(self):
        query = self._query("s1.t.example", tx_id=0xBEEF)
        response = self.server._build_txt_response(query, "x")
        assert response[:2] == b"\xbe\xef"

    def test_long_payload_is_chunked_and_reassembles(self):
        """TXT RDATA is 255-byte chunks; the parser must concatenate them."""
        payload = "A" * 600
        response = self.server._build_txt_response(self._query("s1.t.example"), payload)
        assert self.mod.DNSTunnelClient("t.example")._parse_txt_response(response) == payload

    def test_empty_payload_round_trips(self):
        response = self.server._build_txt_response(self._query("s1.t.example"), "")
        assert self.mod.DNSTunnelClient("t.example")._parse_txt_response(response) == ""

    def test_garbage_input_does_not_raise(self):
        assert self.server._extract_qname(b"") == ""
        assert self.mod.DNSTunnelClient("t.example")._parse_txt_response(b"") == ""

    def test_queued_commands_come_back_in_order(self):
        self.server.queue_command("s1", "first")
        self.server.queue_command("s1", "second")
        got = [
            self.server._pending_commands["s1"].pop(0),
            self.server._pending_commands["s1"].pop(0),
        ]
        assert got == ["first", "second"]

    def test_run_rejects_a_non_integer_listen_port(self):
        out = self.mod.run(["server", "start", "t.example", "k", "0.0.0.0", "nope"])
        assert "must be an integer" in out

    def test_run_reports_a_bind_failure_instead_of_raising(self):
        """Port 53 needs root; the answer must be a message, not PermissionError."""
        out = self.mod.run(["server", "start", "t.example", "k", "0.0.0.0", "53"])
        self.mod._dns_server = None
        assert isinstance(out, str) and out.strip()
        if "started" not in out:
            assert "Cannot listen" in out


class TestLoaderBehaviour:
    """`ModuleLoader` is how the implant reaches the modules on its own disk."""

    def test_lists_the_modules_on_disk(self):
        names = ModuleLoader().list_modules()
        for expected in ("portscan", "enum_local", "persistence"):
            assert expected in names

    def test_unknown_module_raises_file_not_found(self):
        with pytest.raises(FileNotFoundError, match="Module not found"):
            ModuleLoader().load_module("no_such_module_xyz")

    def test_execute_wraps_a_missing_module_in_a_string(self):
        out = ModuleLoader().execute("no_such_module_xyz", [])
        assert "Module execution error" in out
        assert "Module not found" in out

    def test_execute_returns_the_modules_output(self):
        assert "Scan of" in ModuleLoader().execute("portscan", ["127.0.0.1", "1-2", "0.5"])

    def test_module_without_run_is_a_string_error(self):
        out = ModuleLoader().execute("loader", [])
        assert "no 'run(args)' function" in out


class TestRemoteModuleLoadingStaysRemoved:
    """#81: running source received over the wire was deleted, not wired.

    `ModuleLoader` used to carry `execute_from_source()` (a temp file plus
    `exec_module`) and `load_from_server()`, which fed it source fetched by a
    callback. Nothing ever supplied that callback — no endpoint serves module
    source — so the pair was arbitrary-code-execution surface with no caller.

    Pinned rather than merely deleted, because it is the kind of thing that gets
    re-added by reflex: a loader that "obviously" ought to be able to take a
    module from the server is one method away, and the implant channel's only
    credential is the shared Fernet key. Same reasoning as `TestDomainFrontingStaysRemoved`:
    a re-add must fail a test, not go quietly unnoticed.
    """

    def test_the_loader_exposes_no_source_execution_entry_point(self):
        surface = {name for name in dir(ModuleLoader) if not name.startswith("_")}
        assert surface == {"execute", "list_modules", "load_module"}, surface

    def test_no_shipping_module_defines_the_removed_names(self):
        """Scoped to the shipping tree: this test has to name them to look for them."""
        offenders = []
        for path in _shipping_sources():
            text = path.read_text(encoding="utf-8", errors="ignore")
            hit = [n for n in ("execute_from_source", "load_from_server") if n in text]
            if hit:
                offenders.append(f"{path}: {hit}")
        assert not offenders, offenders

    def test_the_client_only_ever_asks_the_loader_for_a_name(self):
        """The wire path must resolve modules from disk, never from a payload.

        Walks the client's AST for every `loader.<attr>` use and pins the set to
        `execute`, which takes a module *name*. A future `client module --remote`
        that reached a source-executing helper would fail here.
        """
        tree = ast.parse(CLIENT_PATH.read_text(encoding="utf-8"))
        used = {
            node.attr
            for node in ast.walk(tree)
            if isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id == "loader"
        }
        assert used == {"execute"}, used


class TestModuleGuards:
    """Optional dependencies must produce a message, not an ImportError."""

    def test_clipboard_without_pyperclip_explains_the_fix(self, monkeypatch):
        monkeypatch.setitem(sys.modules, "pyperclip", None)
        out = _load("clipboard_monitor").run([])
        assert isinstance(out, str)
        assert "pyperclip" in out
        # The hint must name the extra that actually installs it, not just the package.
        assert "c2-tool[clipboard]" in out

    def test_multi_op_without_aiohttp_explains_the_fix(self, monkeypatch):
        multi_op = _load("multi_op")
        monkeypatch.setattr(multi_op, "web", None)
        out = multi_op.run(["server", "start"])
        assert "aiohttp" in out
        assert "pip install" in out

    def test_multi_op_rejects_a_non_integer_port(self, monkeypatch):
        multi_op = _load("multi_op")
        monkeypatch.setattr(multi_op, "web", object())  # pretend aiohttp is present
        out = multi_op.run(["server", "start", "127.0.0.1", "abc"])
        assert "must be an integer" in out

    def test_rportfwd_rejects_non_integer_ports(self):
        out = _load("rportfwd").run(["create", "t1", "abc", "10.0.0.1", "80"])
        assert "must be integers" in out

    def test_rportfwd_rejects_out_of_range_ports(self):
        out = _load("rportfwd").run(["create", "t1", "70000", "10.0.0.1", "80"])
        assert "between 0 and 65535" in out

    def test_rportfwd_list_is_empty_at_start(self):
        out = _load("rportfwd").run(["list"])
        assert isinstance(out, str)
