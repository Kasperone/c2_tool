"""The coverage gate must be wired, scoped and honest (#80).

`fail_under` only does anything if three separate things stay true, and each has a
failure mode that looks like success:

* the config is where `pytest --cov` reads it, so the CI step is the bare flag rather
  than a list that can drift from the config;
* the scope covers the shipped code and excludes `tests/`, because a suite that
  measures itself is always green;
* `pytest-cov` is a `[dev]` dependency and in the lock, or a clean install has no
  `--cov` to run.

None of this needs coverage installed: it reads `pyproject.toml` the same way the
lockfile and packaging checks do.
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
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "tests.yml"

# The total the tree measured when the floor was set, and the companion to
# `fail_under`. It is the *lower* of the readings: this tree is not measured identically
# on every host, because six statements in `portscan` (whether `connect_ex` raises) and
# `privesc_detect` (whether `/var/run/docker.sock` exists) depend on the machine rather
# than the tests. The floor has to clear that band or it fails on the host instead of on
# the code, which is why the bounds below allow for it. It is a constant rather than a
# live measurement because this file must run without `coverage` installed, which is
# what keeps it honest on a bare `pip install -e .`. Raise it with `fail_under` when
# coverage rises — it last moved from 51.6 to 55.7 when the response-shaping (#121)
# and result-delivery (#136-#140) work landed (the GET download cap, the upload and
# result-delivery reporting, and the quiet-404 / key-mismatch handler fixes).
MEASURED_TOTAL = 55.7
# Observed host-to-host spread in points. Any floor inside this band would be decided
# by the runner, so the floor must sit at least this far below the measurement.
HOST_SPREAD = 0.13


@pytest.fixture(scope="module")
def pyproject() -> dict:
    return tomllib.loads(PYPROJECT.read_text())


def _normalize(name: str) -> str:
    """PEP 503 normalisation, so `PyYAML` and `pyyaml` compare equal."""
    return re.sub(r"[-_.]+", "-", name).lower()


def _requirement_name(spec: str) -> str:
    match = re.match(r"\s*([A-Za-z0-9][A-Za-z0-9._-]*)", spec)
    assert match, f"cannot parse requirement {spec!r}"
    return _normalize(match.group(1))


class TestScope:
    def test_coverage_config_exists(self, pyproject):
        assert "coverage" in pyproject["tool"], (
            "[tool.coverage.*] is absent, so `pytest --cov` has no scope and no floor. "
            "The gate in CI would then cover whatever pytest happened to import."
        )

    def test_scope_is_the_shipped_package_and_config(self, pyproject):
        source = pyproject["tool"]["coverage"]["run"]["source"]
        assert source == ["c2", "config"], (
            f"coverage scope is {source!r}; it should be ['c2', 'config']. A wider scope "
            "counts files no test can reach (payloads/, the entry-point scripts) and a "
            "narrower one lets a package go unmeasured."
        )

    def test_scope_excludes_the_tests(self, pyproject):
        """A suite that measures itself passes by construction."""
        source = pyproject["tool"]["coverage"]["run"]["source"]
        assert "tests" not in source, (
            "tests/ is in the coverage scope; the tests would then be measuring "
            "themselves, which is always green and says nothing."
        )

    def test_every_scoped_package_is_a_declared_package(self, pyproject):
        """A typo in the scope silently measures nothing, and 0/0 reads as 100%."""
        packages = set(pyproject["tool"]["setuptools"]["packages"])
        for name in pyproject["tool"]["coverage"]["run"]["source"]:
            assert name in packages, (
                f"{name!r} is in the coverage scope but not in "
                f"[tool.setuptools].packages, so the report would be empty for it."
            )


class TestFloor:
    def test_a_floor_is_set(self, pyproject):
        report = pyproject["tool"]["coverage"]["report"]
        assert "fail_under" in report, (
            "no fail_under, so coverage is a report rather than a gate; #80 asks for "
            "a floor that fails the build."
        )

    def test_the_floor_is_a_percentage_not_a_per_file_demand(self, pyproject):
        floor = pyproject["tool"]["coverage"]["report"]["fail_under"]
        assert 0 < floor < 100, (
            f"fail_under={floor} is not a usable percentage. 100 would fail on the "
            "platform-gated modules forever; 0 gates nothing."
        )

    def test_the_floor_is_just_under_the_measured_value(self, pyproject):
        """A floor far below the measurement is slack; one inside the host spread is flaky.

        Both bounds matter. Too low and the ratchet is not ratcheting; too high and the
        gate is decided by which machine ran the suite, because the measurement itself
        moves about 0.13 points between Linux hosts. This is the assertion to edit when
        coverage rises: raise the floor and `MEASURED_TOTAL` together.
        """
        floor = pyproject["tool"]["coverage"]["report"]["fail_under"]
        assert floor <= MEASURED_TOTAL - HOST_SPREAD, (
            f"fail_under={floor} is within the {HOST_SPREAD}-point host spread of the "
            f"measured {MEASURED_TOTAL}%, so a slower or differently-equipped runner "
            "could fail the build without coverage having dropped."
        )
        assert MEASURED_TOTAL - floor <= 1.0, (
            f"fail_under={floor} is more than a point below the measured "
            f"{MEASURED_TOTAL}%; raise it so the ratchet stays tight."
        )

    def test_precision_does_not_hide_a_small_drop(self, pyproject):
        """The floor compares at `precision` digits, so too few would round a drop away."""
        precision = pyproject["tool"]["coverage"]["report"]["precision"]
        assert 0 < precision <= 2, (
            f"precision={precision} is too coarse for a floor in the forties: at 0 a "
            "whole point of coverage could disappear without the gate noticing."
        )

    def test_missing_lines_are_reported(self, pyproject):
        """The report has to say *what* is unexercised, not just a percentage."""
        assert pyproject["tool"]["coverage"]["report"]["show_missing"] is True


class TestTheDependencyIsInstalled:
    def test_pytest_cov_is_a_dev_dependency(self, pyproject):
        extras = pyproject["project"]["optional-dependencies"]
        dev = {_requirement_name(spec) for spec in extras["dev"]}
        assert "pytest-cov" in dev, (
            "pytest-cov is not in [dev], so `pip install -e '.[dev]'` has no --cov and "
            "the CI step would fail with an unrecognised argument."
        )

    def test_pytest_cov_is_in_the_lock(self):
        pins = {}
        for line in LOCKFILE.read_text().splitlines():
            match = re.match(r"^([A-Za-z0-9][A-Za-z0-9._-]*)==([^\s;]+)", line)
            if match:
                pins[_normalize(match.group(1))] = match.group(2)
        assert "pytest-cov" in pins, "pytest-cov is in [dev] but absent from the lock."
        # `coverage` is pytest-cov's own dependency, so the lock has to carry it too;
        # `--no-deps` in the `locked` CI job makes a missing transitive pin fatal.
        assert "coverage" in pins, "coverage (pytest-cov's dependency) is not in the lock."

    def test_pytest_cov_is_not_in_the_runtime_extras(self, pyproject):
        """It is test tooling: an implant install must not pull a coverage hook."""
        extras = pyproject["project"]["optional-dependencies"]
        for extra in ("all", "console", "multiop", "websocket", "clipboard"):
            names = {_requirement_name(spec) for spec in extras[extra]}
            assert "pytest-cov" not in names, f"pytest-cov leaked into [{extra}]"


class TestCiRunsIt:
    def test_ci_passes_the_cov_flag(self):
        workflow = WORKFLOW.read_text()
        assert "--cov" in workflow, (
            "the workflow never passes --cov, so the floor in pyproject.toml is never "
            "evaluated and coverage would only exist on a developer's machine."
        )

    def test_the_summary_is_published(self):
        """The number has to be readable on a PR, not only in a downloaded log."""
        workflow = WORKFLOW.read_text()
        assert "GITHUB_STEP_SUMMARY" in workflow, (
            "nothing writes to $GITHUB_STEP_SUMMARY, so the coverage table is only in "
            "the job log. #80 asks for the number where a reader can see it."
        )

    def test_only_one_leg_measures_coverage(self):
        """Two legs would give the floor two numbers to satisfy, one of them invisible."""
        workflow = WORKFLOW.read_text()
        # Match the flag as passed to pytest, not the word inside a comment or the
        # `--cov-report` forms, which mention it too.
        invocations = re.findall(r"python -m pytest[^\n]*", workflow)
        measuring = [line for line in invocations if re.search(r"--cov\b(?!-)", line)]
        assert len(measuring) == 1, (
            f"coverage is measured by {len(measuring)} pytest invocations "
            f"({measuring}); `fail_under` should compare against a single, documented "
            "number."
        )
