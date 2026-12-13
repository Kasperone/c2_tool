"""`requirements.lock.txt` must stay in step with `pyproject.toml` (#43).

The lock pins the transitive tree so two learners installing months apart get the
same thing. That only helps if the lock is regenerated when the dependency list
changes — and nothing about adding a line to `pyproject.toml` reminds you to.

This is deliberately a static check, not a "recompile and diff" CI step: a diff
against PyPI would fail whenever an unrelated transitive package published a
release, which trains people to ignore it. What actually goes wrong is a new
dependency (or a raised floor) that never made it into the lock, and that is
catchable without the network.
"""
import pathlib
import re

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
LOCKFILE = REPO_ROOT / "requirements.lock.txt"


def _normalize(name: str) -> str:
    """PEP 503 normalisation, so `PyYAML` and `pyyaml` compare equal."""
    return re.sub(r"[-_.]+", "-", name).lower()


def _requirement_name(spec: str) -> str:
    match = re.match(r"\s*([A-Za-z0-9][A-Za-z0-9._-]*)", spec)
    assert match, f"cannot parse requirement {spec!r}"
    return _normalize(match.group(1))


def _requirement_floor(spec: str) -> tuple[int, ...] | None:
    """The `>=X.Y.Z` lower bound, as a tuple, or None when the spec has none."""
    match = re.search(r">=\s*([0-9][0-9.]*)", spec)
    if not match:
        return None
    return tuple(int(part) for part in match.group(1).rstrip(".").split("."))


def _version_tuple(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split(".") if part.isdigit())


@pytest.fixture(scope="module")
def pyproject() -> dict:
    return tomllib.loads(PYPROJECT.read_text())


@pytest.fixture(scope="module")
def locked() -> dict[str, str]:
    """{normalised name: pinned version} from the lockfile."""
    pins = {}
    for line in LOCKFILE.read_text().splitlines():
        match = re.match(r"^([A-Za-z0-9][A-Za-z0-9._-]*)==([^\s;]+)", line)
        if match:
            pins[_normalize(match.group(1))] = match.group(2)
    return pins


def _declared(pyproject_data: dict) -> list[str]:
    """Core dependencies plus the `dev` extra, which is what the lock covers."""
    declared = list(pyproject_data["project"]["dependencies"])
    declared += list(pyproject_data["project"]["optional-dependencies"]["dev"])
    return declared


class TestLockfileExists:
    def test_lockfile_is_present(self):
        assert LOCKFILE.is_file(), (
            "requirements.lock.txt is missing; regenerate it on the floor "
            "interpreter with `python3.10 -m piptools compile --extra dev "
            "--strip-extras --output-file requirements.lock.txt pyproject.toml`"
        )

    def test_lockfile_is_not_empty(self, locked):
        assert len(locked) > 5, f"only {len(locked)} pins parsed from the lock"

    def test_lock_pins_exact_versions(self, locked):
        """Every entry must be `name==version`, not a range."""
        for name, version in locked.items():
            assert re.match(r"^[0-9]", version), f"{name} is not pinned to a version: {version!r}"


class TestLockMatchesPyproject:
    def test_every_declared_dependency_is_locked(self, pyproject, locked):
        missing = [
            _requirement_name(spec)
            for spec in _declared(pyproject)
            if _requirement_name(spec) not in locked
        ]
        assert not missing, (
            f"declared in pyproject.toml but absent from requirements.lock.txt: {missing}. "
            "Regenerate the lock."
        )

    def test_locked_version_satisfies_the_declared_floor(self, pyproject, locked):
        """A raised floor without regenerating the lock must fail here."""
        problems = []
        for spec in _declared(pyproject):
            name = _requirement_name(spec)
            floor = _requirement_floor(spec)
            if floor is None or name not in locked:
                continue
            pinned = _version_tuple(locked[name])
            if pinned < floor[: len(pinned)]:
                problems.append(f"{name}: pyproject wants >={floor}, lock has {locked[name]}")
        assert not problems, problems

    def test_the_four_core_dependencies_are_present(self, pyproject, locked):
        """The four the README tells a learner to install must be in the lock."""
        for name in ("cryptography", "requests", "pyyaml", "pyzipper"):
            assert name in locked, f"{name} missing from the lock"
            assert _normalize(name) in {
                _requirement_name(spec) for spec in pyproject["project"]["dependencies"]
            }

    def test_transitive_dependencies_are_locked_too(self, locked):
        """A lock with only direct deps is not reproducible; these come via requests."""
        for name in ("certifi", "urllib3", "idna", "charset-normalizer"):
            assert name in locked, f"transitive dependency {name} is not pinned"


class TestLockIsCompiledOnTheFloor:
    """The compile interpreter decides the pins, so it must be the floor.

    `pip-compile` resolves for the Python running it. Compiling on 3.12 pinned
    `pycparser==3.12` (Requires-Python `>=3.11`), so `pip install -r
    requirements.lock.txt` failed outright on 3.10 with "Could not find a version
    that satisfies the requirement pycparser==3.12" — in a repo whose
    `requires-python` is `>=3.10`. Compiling on the floor keeps one lock that
    installs across the supported range.
    """

    HEADER_RE = re.compile(r"autogenerated by pip-compile with Python (\d+)\.(\d+)")

    def test_header_names_the_requires_python_floor(self, pyproject):
        match = self.HEADER_RE.search(LOCKFILE.read_text())
        assert match, (
            "requirements.lock.txt has no `autogenerated by pip-compile with Python "
            "X.Y` header, so the compiling interpreter cannot be checked. Regenerate "
            "it without `--no-header`."
        )
        compiled = (int(match.group(1)), int(match.group(2)))
        floor_match = re.search(
            r">=\s*([0-9][0-9.]*)", pyproject["project"]["requires-python"]
        )
        assert floor_match, "pyproject.toml has no `>=X.Y` requires-python floor"
        floor = _version_tuple(floor_match.group(1))[:2]
        assert compiled == floor, (
            f"requirements.lock.txt was compiled on Python {compiled[0]}.{compiled[1]} "
            f"but the project supports {floor[0]}.{floor[1]}+. `pip-compile` resolves "
            "for the interpreter running it, so a newer one pins releases that refuse "
            "to install on the floor. Recompile on "
            f"Python {floor[0]}.{floor[1]}: `python{floor[0]}.{floor[1]} -m piptools "
            "compile --extra dev --strip-extras --output-file requirements.lock.txt "
            "pyproject.toml`."
        )
