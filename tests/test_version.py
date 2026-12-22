"""`--version` on every entry point, and the one place the number comes from (#87).

`pyproject.toml` is the only file in the tree that names a version. The entry points
read it back through `importlib.metadata`, so an installed build cannot report a
number the package metadata disagrees with, and a checkout that was never installed
reports `unknown` instead of raising `PackageNotFoundError`.

Nothing here needs the package installed: the resolver is exercised through a patched
`importlib.metadata.version`, and the entry points are called in-process, so both the
installed and the checkout path are covered on a bare clone.
"""
import ast
import importlib
import importlib.metadata
import pathlib
import subprocess
import sys

import pytest

try:  # 3.11+
    import tomllib
except ModuleNotFoundError:  # 3.10: the project's floor
    try:
        import tomli as tomllib  # type: ignore[no-redef]
    except ModuleNotFoundError as exc:
        raise ImportError(
            "these tests read `pyproject.toml` and need `tomllib` (3.11+) or `tomli`. "
            "`tomli` is declared in the `[dev]` extra, so install `-e '.[dev]'`; the "
            "check must fail loudly rather than skip, or it is inert on 3.10."
        ) from exc

from c2 import version as version_module

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
PYPROJECT = REPO_ROOT / "pyproject.toml"
ENTRY_POINTS = ("run_server", "run_client", "generate_payload")

# What each entry point calls once it starts for real. `--version` must exit before
# any of them, so every name here is replaced with a call that fails the test.
STARTS = {
    "run_server": ("load_config", "run_server"),
    "run_client": ("load_config", "run_client"),
    "generate_payload": ("load_config", "generate_payload", "generate_ps_stager"),
}


@pytest.fixture(scope="module")
def pyproject() -> dict:
    return tomllib.loads(PYPROJECT.read_text())


def _forbid(monkeypatch, module, names) -> None:
    """Make every `name` on `module` raise, so a started entry point fails loudly."""

    def refuse(*args, **kwargs):
        raise AssertionError("--version must exit before this is called")

    for name in names:
        monkeypatch.setattr(module, name, refuse)


def _print_calls(path: pathlib.Path, function_name: str) -> list[str]:
    """Every operator-facing write inside the named function, as unparsed source text.

    Covers both `print(...)` and `console.say(...)`: #98 routes the server's output
    through a prompt-aware writer, so the banner is a `say()` call there. Matching on
    the call rather than on the writer keeps this test about *where* the version
    appears, not about which function happens to emit it.
    """
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    functions = [
        node
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name == function_name
    ]
    assert functions, f"no function or method named {function_name!r} in {path}"

    def is_write(call: ast.Call) -> bool:
        if isinstance(call.func, ast.Name):
            return call.func.id == "print"
        if isinstance(call.func, ast.Attribute):
            return call.func.attr in ("say", "write", "print")
        return False

    return [
        " ".join(ast.unparse(arg) for arg in node.args)
        for function in functions
        for node in ast.walk(function)
        if isinstance(node, ast.Call) and is_write(node)
    ]


class TestResolver:
    def test_reports_the_installed_distribution_version(self, monkeypatch):
        monkeypatch.setattr(
            version_module.importlib.metadata, "version", lambda name: "1.2.3"
        )
        assert version_module.get_version() == "1.2.3"

    def test_missing_metadata_is_unknown_not_an_exception(self, monkeypatch):
        """`tests/` imports the modules from a checkout, so this path is real."""

        def missing(name):
            raise importlib.metadata.PackageNotFoundError(name)

        monkeypatch.setattr(version_module.importlib.metadata, "version", missing)
        assert version_module.get_version() == "unknown"

    def test_only_the_not_installed_error_is_swallowed(self, monkeypatch):
        """Any other metadata failure is a defect and must not be hidden as "unknown"."""

        def broken(name):
            raise RuntimeError("metadata is corrupt")

        monkeypatch.setattr(version_module.importlib.metadata, "version", broken)
        with pytest.raises(RuntimeError, match="metadata is corrupt"):
            version_module.get_version()

    def test_the_label_names_the_distribution_and_the_version(self, monkeypatch):
        monkeypatch.setattr(
            version_module.importlib.metadata, "version", lambda name: "1.2.3"
        )
        assert version_module.version_label() == "c2-tool 1.2.3"

    def test_the_distribution_name_is_the_one_pyproject_declares(self, pyproject):
        assert version_module.DISTRIBUTION_NAME == pyproject["project"]["name"]


class TestTheVersionCannotDrift:
    def test_the_installed_metadata_matches_pyproject(self, pyproject):
        """On an install this is an equality check; on a bare clone it pins the fallback."""
        declared = pyproject["project"]["version"]
        reported = version_module.get_version()
        if reported == version_module.UNKNOWN_VERSION:
            with pytest.raises(importlib.metadata.PackageNotFoundError):
                importlib.metadata.version(pyproject["project"]["name"])
        else:
            assert reported == declared, (
                f"the installed distribution says {reported!r} but pyproject.toml "
                f"declares {declared!r}; reinstall (`pip install -e .`) after a bump"
            )

    def test_no_python_file_hardcodes_the_version(self, pyproject):
        """The issue's own check: `grep -rn "0\\.1\\.0" --include=*.py .` finds nothing.

        Read as string constants rather than raw text: a version such as `1.0` would
        otherwise match every `timeout=1.0` in the tree.
        """
        declared = pyproject["project"]["version"]
        sources = [
            path
            for package in ("c2", "config", "payloads")
            for path in (REPO_ROOT / package).rglob("*.py")
        ]
        sources += [REPO_ROOT / f"{name}.py" for name in ENTRY_POINTS]
        offenders = []
        for path in sources:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Constant) and isinstance(node.value, str):
                    if declared in node.value:
                        offenders.append(str(path.relative_to(REPO_ROOT)))
                        break
        assert not offenders, (
            f"the version {declared!r} is hardcoded in {offenders}; pyproject.toml is "
            "the only file allowed to name it"
        )


class TestEntryPointFlags:
    @pytest.mark.parametrize("name", ENTRY_POINTS)
    def test_version_exits_zero_and_prints_the_label(self, monkeypatch, capsys, name):
        module = importlib.import_module(name)
        _forbid(monkeypatch, module, STARTS[name])

        with pytest.raises(SystemExit) as exit_info:
            module.main(["--version"])

        assert exit_info.value.code == 0
        out = capsys.readouterr().out
        assert out.strip() == version_module.version_label()

    @pytest.mark.parametrize("name", ENTRY_POINTS)
    def test_the_unknown_fallback_reaches_every_entry_point(
        self, monkeypatch, capsys, name
    ):
        module = importlib.import_module(name)
        _forbid(monkeypatch, module, STARTS[name])

        def missing(distribution):
            raise importlib.metadata.PackageNotFoundError(distribution)

        monkeypatch.setattr(version_module.importlib.metadata, "version", missing)
        with pytest.raises(SystemExit) as exit_info:
            module.main(["--version"])

        assert exit_info.value.code == 0
        assert capsys.readouterr().out.strip() == "c2-tool unknown"

    @pytest.mark.parametrize("name", ENTRY_POINTS)
    def test_version_wins_over_an_unreadable_config(self, monkeypatch, capsys, name):
        """The flag must answer before the config is resolved, not after it fails."""
        module = importlib.import_module(name)
        _forbid(monkeypatch, module, STARTS[name])

        with pytest.raises(SystemExit) as exit_info:
            module.main(["--config", "/nonexistent/config.yaml", "--version"])

        assert exit_info.value.code == 0
        assert capsys.readouterr().out.strip() == version_module.version_label()

    @pytest.mark.parametrize("name", ENTRY_POINTS)
    def test_help_advertises_the_flag(self, monkeypatch, capsys, name):
        module = importlib.import_module(name)
        _forbid(monkeypatch, module, STARTS[name])

        with pytest.raises(SystemExit) as exit_info:
            module.main(["--help"])

        assert exit_info.value.code == 0
        assert "--version" in capsys.readouterr().out

    def test_every_console_script_answers_version(self, monkeypatch, pyproject):
        """A console script is an entry point too: `c2-server --version` must work."""
        scripts = pyproject["project"]["scripts"]
        assert scripts, "pyproject.toml declares no console scripts"
        for name, target in sorted(scripts.items()):
            module_name, _, function_name = target.partition(":")
            module = importlib.import_module(module_name)
            _forbid(monkeypatch, module, STARTS[module_name])
            function = getattr(module, function_name)
            with pytest.raises(SystemExit) as exit_info:
                function(["--version"])
            assert exit_info.value.code == 0, name


class TestTheScriptItself:
    def test_run_server_version_from_an_empty_directory(self, tmp_path):
        """End to end: the real script, no config in sight, exit status 0."""
        result = subprocess.run(
            [sys.executable, str(REPO_ROOT / "run_server.py"), "--version"],
            cwd=tmp_path,
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == version_module.version_label()
        assert "listening" not in result.stdout


class TestBannersCarryTheVersion:
    """The issue asks for it where an operator looks: listen address, connected line."""

    def test_the_server_prints_it_with_the_listen_address(self):
        calls = _print_calls(REPO_ROOT / "c2" / "server" / "server.py", "run_server")
        matching = [call for call in calls if "listening on" in call]
        assert matching, "no 'listening on' banner in run_server()"
        assert any("version_label()" in call for call in matching), matching

    def test_the_client_prints_it_on_connect(self):
        calls = _print_calls(REPO_ROOT / "c2" / "client" / "client.py", "run_client")
        matching = [call for call in calls if "connected to" in call]
        assert matching, "no 'connected to' line in run_client()"
        assert any("version_label()" in call for call in matching), matching

    def test_the_websocket_connected_line_prints_it_too(self):
        calls = _print_calls(REPO_ROOT / "c2" / "transport" / "websocket.py", "connect")
        matching = [call for call in calls if "connected to" in call]
        assert matching, "no 'connected to' line in WebSocketClient.connect()"
        assert any("version_label()" in call for call in matching), matching
