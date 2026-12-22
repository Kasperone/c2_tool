#!/usr/bin/env python3
"""Gate `mypy` on a checked-in baseline instead of on a number in the prose (#79).

`mypy` cannot go green on this tree without a heroic cleanup: the handler's
class-attribute assignments and the `Config` unions need real restructuring. That is
why the gate is a baseline rather than a clean run — new findings fail, the known ones
do not block, and every fix ratchets the baseline down.

Two rules make the baseline meaningful, and both live in `pyproject.toml`:

* `no_site_packages` — otherwise the count depends on which extras happen to be
  installed. `websockets` alone adds about forty findings, so a baseline compiled on
  one machine would fail on the other and in CI.
* `python_version` / `platform` — the target, not the interpreter running mypy, decides
  which branches are checked. Pinning both keeps `mypy` on a 3.12 laptop and on the
  3.10 CI leg in agreement.

`mypy` itself is pinned exactly in the `[dev]` extra, because its messages are its
interface: a new release can reword a finding and invalidate every baseline line.

    python scripts/mypy_baseline.py --check     # what CI runs
    python scripts/mypy_baseline.py --update    # after fixing or accepting findings

`--check` fails on a finding that is not in the baseline *and* on an entry that no
longer reproduces, so the file cannot quietly describe a tree that no longer exists.
"""
import argparse
import collections
import json
import pathlib
import subprocess
import sys

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
BASELINE = REPO_ROOT / "mypy_baseline.txt"

HEADER = """\
# Known mypy findings, one line per finding, sorted (#79).
#
# Format: `path:code: message`. Line numbers are deliberately absent — they move
# with every unrelated edit, which would turn this into a file nobody can review.
#
# `python scripts/mypy_baseline.py --check` fails on a finding missing here and on
# an entry that no longer reproduces, so fixing one means deleting its line.
# Regenerate with `python scripts/mypy_baseline.py --update`, and read the diff:
# a new line is a new defect, not a formality.
"""


def normalize(record: dict) -> str:
    """One finding as a stable line: path, error code and message, never a line number."""
    message = " ".join(str(record["message"]).split())
    return f"{record['file']}:{record['code']}: {message}"


def parse_baseline(text: str) -> list[str]:
    return [line for line in text.splitlines() if line.strip() and not line.startswith("#")]


def compare(current: list[str], baseline: list[str]) -> tuple[list[str], list[str]]:
    """(findings the baseline does not know, baseline entries that no longer reproduce).

    Both sides are multisets: `ad_enum.py` repeats one `var-annotated` message three
    times, and a fourth copy is a new finding even though the text is not new.
    """
    current_counts = collections.Counter(current)
    baseline_counts = collections.Counter(baseline)
    new = sorted((current_counts - baseline_counts).elements())
    stale = sorted((baseline_counts - current_counts).elements())
    return new, stale


def run_mypy() -> list[str]:
    """Run the configured check (`files` and the determinism knobs come from pyproject)."""
    completed = subprocess.run(
        [sys.executable, "-m", "mypy", "--output", "json"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
    )
    findings: list[str] = []
    parsed_any = False
    for line in completed.stdout.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        parsed_any = True
        record = json.loads(line)
        if record.get("severity") == "error":
            findings.append(normalize(record))
    # Exit 1 with no JSON is not "zero findings": it is mypy missing, a bad config, or
    # a crash. Treating that as a clean run would make the gate silently inert.
    if not parsed_any and completed.returncode != 0:
        sys.stderr.write(completed.stdout)
        sys.stderr.write(completed.stderr)
        raise SystemExit(
            "mypy produced no findings and failed to run (exit "
            f"{completed.returncode}). Is it installed? It is in the `[dev]` extra: "
            '`pip install -e ".[dev]"`.'
        )
    if completed.returncode not in (0, 1):
        sys.stderr.write(completed.stderr)
        raise SystemExit(f"mypy failed (exit {completed.returncode})")
    return sorted(findings)


def check(current: list[str]) -> int:
    baseline = parse_baseline(BASELINE.read_text())
    new, stale = compare(current, baseline)
    if not new and not stale:
        print(
            f"mypy: {len(current)} findings, every one of them in "
            f"{BASELINE.name} ({len(baseline)} known)"
        )
        return 0
    if new:
        print(f"mypy: {len(new)} finding(s) that {BASELINE.name} does not know about:")
        for finding in new:
            print(f"  + {finding}")
        print("Fix them, or accept them with `python scripts/mypy_baseline.py --update`.")
    if stale:
        print(f"mypy: {len(stale)} baseline entry/entries that no longer reproduce:")
        for finding in stale:
            print(f"  - {finding}")
        print("Good news — delete them with `python scripts/mypy_baseline.py --update`.")
    return 1


def update(current: list[str]) -> int:
    BASELINE.write_text(HEADER + "\n".join(current) + "\n")
    print(f"wrote {len(current)} findings to {BASELINE.name}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compare mypy's output to a checked-in baseline.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="fail on new or stale entries (default)")
    mode.add_argument("--update", action="store_true", help="rewrite the baseline from mypy's output")
    args = parser.parse_args(argv)
    current = run_mypy()
    return update(current) if args.update else check(current)


if __name__ == "__main__":
    raise SystemExit(main())
