"""The mypy gate must be a gate, not a number in a docstring (#79).

`mypy` cannot run clean on this tree yet, so `scripts/mypy_baseline.py` compares its
output to `mypy_baseline.txt`. Three properties make that honest, and each is pinned
here because each has already gone wrong somewhere else in this repo's history:

* the comparison is a multiset, so a *second* copy of an existing finding fails;
* a stale entry fails too, or the file stops describing the tree;
* the baseline is actually in step with the tree, so CI cannot be the first to know.

The tests that run mypy are skipped when it is absent, in the same spirit as the
optional-extra tests: a bare `pip install -e .` must still be able to run the suite.
"""
import importlib.util
import pathlib
import sys

import pytest

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import mypy_baseline  # noqa: E402

HAS_MYPY = importlib.util.find_spec("mypy") is not None
needs_mypy = pytest.mark.skipif(
    not HAS_MYPY, reason='mypy is not installed; it is in the [dev] extra: pip install -e ".[dev]"'
)


class TestCompare:
    def test_a_new_finding_fails(self):
        new, stale = mypy_baseline.compare(["a.py:arg-type: boom"], [])
        assert new == ["a.py:arg-type: boom"]
        assert stale == []

    def test_a_missing_entry_is_stale(self):
        new, stale = mypy_baseline.compare([], ["a.py:arg-type: boom"])
        assert new == []
        assert stale == ["a.py:arg-type: boom"]

    def test_an_identical_pair_is_clean(self):
        assert mypy_baseline.compare(["a.py:arg-type: boom"], ["a.py:arg-type: boom"]) == ([], [])

    def test_a_duplicate_of_a_known_finding_is_new(self):
        """`ad_enum.py` repeats one message three times; a fourth is still a new finding.

        A set comparison would call this clean, which is exactly the hole that would
        let a copy-paste regression through.
        """
        known = ["c2/modules/ad_enum.py:var-annotated: Need type annotation for \"lines\""]
        current = known * 4
        new, stale = mypy_baseline.compare(current, known)
        assert new == known * 3
        assert stale == []

    def test_fixing_one_of_a_repeated_finding_is_stale(self):
        """The other direction: three known copies minus one must be reported."""
        known = ["a.py:var-annotated: need"] * 3
        new, stale = mypy_baseline.compare(known[:2], known)
        assert new == []
        assert stale == ["a.py:var-annotated: need"]


class TestNormalize:
    def test_line_numbers_are_not_part_of_a_finding(self):
        """Otherwise every unrelated edit above a known finding rewrites the baseline."""
        first = {"file": "a.py", "line": 10, "code": "arg-type", "message": "boom"}
        second = {"file": "a.py", "line": 99, "code": "arg-type", "message": "boom"}
        assert mypy_baseline.normalize(first) == mypy_baseline.normalize(second)

    def test_whitespace_in_a_message_is_collapsed(self):
        record = {"file": "a.py", "line": 1, "code": "misc", "message": "two\n  lines"}
        assert mypy_baseline.normalize(record) == "a.py:misc: two lines"


class TestBaselineFile:
    def test_baseline_is_checked_in(self):
        assert mypy_baseline.BASELINE.is_file(), (
            "mypy_baseline.txt is missing; regenerate it with "
            "`python scripts/mypy_baseline.py --update`"
        )

    def test_baseline_has_no_line_numbers(self):
        """A `path:12: code:` line would mean the format drifted from `normalize()`."""
        for line in mypy_baseline.parse_baseline(mypy_baseline.BASELINE.read_text()):
            path, _, rest = line.partition(":")
            assert path.endswith(".py"), f"baseline entry does not start with a path: {line}"
            assert not rest.split(":", 1)[0].isdigit(), f"line number in baseline entry: {line}"

    def test_baseline_is_sorted(self):
        entries = mypy_baseline.parse_baseline(mypy_baseline.BASELINE.read_text())
        assert entries == sorted(entries), "baseline is unsorted; regenerate with --update"


class TestConfigMakesTheBaselinePortable:
    """The two settings the baseline depends on, read from the real `pyproject.toml`."""

    @pytest.fixture(scope="class")
    @classmethod
    def mypy_config(cls) -> dict:
        try:  # 3.11+
            import tomllib
        except ModuleNotFoundError:  # 3.10: the project's floor
            import tomli as tomllib

        return tomllib.loads((REPO_ROOT / "pyproject.toml").read_text())["tool"]["mypy"]

    def test_site_packages_are_ignored(self, mypy_config):
        """The count follows the installed extras without this, so the baseline breaks.

        `websockets` alone adds about forty findings, which is why the setting is not
        optional: a baseline compiled on one install would fail on the other.
        """
        assert mypy_config.get("no_site_packages") is True

    def test_target_is_the_floor_interpreter(self, mypy_config):
        assert mypy_config.get("python_version") == "3.10"

    def test_platform_is_pinned(self, mypy_config):
        """The same tree reports 77 findings on win32 and 84 on darwin."""
        assert mypy_config.get("platform") == "linux"

    def test_every_shipped_target_is_checked(self, mypy_config):
        files = mypy_config["files"]
        for target in ("c2", "config", "payloads", "legacy", "scripts", "tests"):
            assert target in files, f"{target} is not type-checked: {files}"

    def test_mypy_is_pinned_exactly_in_the_dev_extra(self, mypy_config):
        """Its messages are the interface a baseline is written against."""
        try:
            import tomllib
        except ModuleNotFoundError:
            import tomli as tomllib

        pyproject = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text())
        dev = pyproject["project"]["optional-dependencies"]["dev"]
        mypy_specs = [spec for spec in dev if spec.split("==")[0].split(">=")[0].strip() == "mypy"]
        assert mypy_specs, f"mypy is not in the [dev] extra: {dev}"
        assert "==" in mypy_specs[0], (
            f"mypy must be pinned exactly, not {mypy_specs[0]!r}: a new release can "
            "reword a finding and invalidate the whole baseline"
        )


@needs_mypy
class TestTheTreeMatchesTheBaseline:
    def test_no_new_and_no_stale_findings(self):
        """The check CI runs, run here too — so a local `pytest` catches it first."""
        current = mypy_baseline.run_mypy()
        baseline = mypy_baseline.parse_baseline(mypy_baseline.BASELINE.read_text())
        new, stale = mypy_baseline.compare(current, baseline)
        assert not new, (
            f"mypy reports findings absent from mypy_baseline.txt: {new}. Fix them, or "
            "accept them with `python scripts/mypy_baseline.py --update` and read the diff."
        )
        assert not stale, (
            f"mypy_baseline.txt lists findings that no longer reproduce: {stale}. "
            "Delete them with `python scripts/mypy_baseline.py --update`."
        )
