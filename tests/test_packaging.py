"""Every third-party import must be declared in `pyproject.toml`.

`tests/test_modules.py` pins that a *missing* optional dependency produces an install
hint instead of a traceback. It cannot see the other half of the contract: that the
dependency is obtainable from this repository at all. `clipboard_monitor` shipped
importing `pyperclip` while `pip install "c2-tool[all]"` installed nothing that
provides it, so the module's own advice ("pip install pyperclip") was the only way to
get it — and `[all]` was not, in fact, all.

The walk is static (AST over the shipped packages), so it runs on the `.[dev]` install
CI uses and never needs the optional packages present. The mapping from import name to
distribution name is the part no static tool can infer: `yaml` is PyYAML, `cv2` is
opencv-python.
"""
import ast
import pathlib
import re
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

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
PYPROJECT = REPO_ROOT / "pyproject.toml"
REQUIREMENTS_TXT = REPO_ROOT / "requirements.txt"

# The import name is not always the distribution name.
IMPORT_TO_DISTRIBUTION = {
    "yaml": "PyYAML",
    "cv2": "opencv-python",
    "PIL": "Pillow",
}

# Undeclared on purpose: a screenshot prefers PNG via Pillow when it happens to be
# installed and writes a real BMP (header included) when it is not, so nothing has to
# install it.
OPTIONAL_IF_PRESENT = {
    "PIL": "screenshot.py falls back to a valid BMP, so Pillow is never required",
}

# Packages that live in this repository rather than on PyPI.
FIRST_PARTY = {"c2", "config", "payloads", "run_server", "run_client", "generate_payload"}


def _normalize(name: str) -> str:
    """PEP 503 normalisation, so `PyYAML` and `pyyaml` compare equal."""
    return re.sub(r"[-_.]+", "-", name).lower()


def _requirement_name(spec: str) -> str:
    match = re.match(r"\s*([A-Za-z0-9][A-Za-z0-9._-]*)", spec)
    assert match, f"cannot parse requirement {spec!r}"
    return _normalize(match.group(1))


@pytest.fixture(scope="module")
def pyproject() -> dict:
    return tomllib.loads(PYPROJECT.read_text())


def _shipped_sources() -> list[pathlib.Path]:
    sources = [
        path
        for package in ("c2", "config", "payloads")
        for path in (REPO_ROOT / package).rglob("*.py")
    ]
    sources += [
        REPO_ROOT / name
        for name in ("run_server.py", "run_client.py", "generate_payload.py")
    ]
    return sorted(sources)


def _imported_top_level_names() -> dict[str, list[str]]:
    """{top-level import name: [short file path, ...]} for every shipped module."""
    found: dict[str, list[str]] = {}
    for path in _shipped_sources():
        tree = ast.parse(path.read_text(), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [alias.name.split(".")[0] for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                # A relative import is first-party by definition.
                if node.level or not node.module:
                    continue
                names = [node.module.split(".")[0]]
            else:
                continue
            for name in names:
                found.setdefault(name, []).append(str(path.relative_to(REPO_ROOT)))
    return found


def _third_party_imports() -> dict[str, list[str]]:
    return {
        name: files
        for name, files in _imported_top_level_names().items()
        if name not in sys.stdlib_module_names and name not in FIRST_PARTY
    }


def _declared(pyproject_data: dict) -> dict[str, str]:
    """{normalised distribution: extra it comes from} — `core` for the base install."""
    declared = {
        _requirement_name(spec): "core"
        for spec in pyproject_data["project"]["dependencies"]
    }
    for extra, specs in pyproject_data["project"]["optional-dependencies"].items():
        for spec in specs:
            declared.setdefault(_requirement_name(spec), extra)
    return declared


class TestImportsArePackaged:
    def test_every_third_party_import_is_declared(self, pyproject):
        declared = _declared(pyproject)
        problems = []
        for module, files in sorted(_third_party_imports().items()):
            if module in OPTIONAL_IF_PRESENT:
                continue
            distribution = _normalize(IMPORT_TO_DISTRIBUTION.get(module, module))
            if distribution not in declared:
                problems.append(f"{module} (imported by {', '.join(sorted(set(files)))})")
        assert not problems, (
            "these third-party imports are in no list in pyproject.toml, so a clean "
            f"install cannot satisfy them: {problems}. Add each to an extra (and to "
            "`all`), or explain it in OPTIONAL_IF_PRESENT."
        )

    def test_the_scan_actually_finds_the_known_optional_imports(self):
        """A scan that silently matched nothing would pass every assertion above."""
        found = _third_party_imports()
        for module in ("pyperclip", "aiohttp", "websockets", "cv2", "yaml"):
            assert module in found, f"{module} missing from the import scan: {sorted(found)}"


class TestExtrasAgree:
    def test_all_contains_every_other_extra(self, pyproject):
        """`all` is documented as everything, so a new extra must land there too."""
        extras = pyproject["project"]["optional-dependencies"]
        everything = {_requirement_name(spec) for spec in extras["all"]}
        missing = {
            _requirement_name(spec)
            for extra, specs in extras.items()
            if extra not in ("all", "dev")  # [dev] is tooling, not a feature
            for spec in specs
        } - everything
        assert not missing, f"declared in an extra but missing from [all]: {sorted(missing)}"

    def test_pyperclip_is_in_the_clipboard_extra_and_all(self, pyproject):
        """The reported defect: `clipboard_monitor` imports it, `[all]` did not have it."""
        extras = pyproject["project"]["optional-dependencies"]
        assert "clipboard" in extras, sorted(extras)
        for extra in ("clipboard", "all"):
            names = {_requirement_name(spec) for spec in extras[extra]}
            assert "pyperclip" in names, f"[{extra}] does not declare pyperclip: {sorted(names)}"

    def test_requirements_txt_names_are_all_declared(self, pyproject):
        """The loose path must not name a package pyproject.toml has never heard of."""
        declared = _declared(pyproject)
        names = {
            _requirement_name(line)
            for line in REQUIREMENTS_TXT.read_text().splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        }
        assert names, "requirements.txt parsed to nothing"
        assert names <= set(declared), (
            f"requirements.txt names packages absent from pyproject.toml: "
            f"{sorted(names - set(declared))}"
        )
        assert "pyperclip" in names, "requirements.txt dropped pyperclip again"
