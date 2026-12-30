# Contributing

This is a teaching repo. The goal is code a learner can follow, so clarity beats
cleverness.

**Authorized use only.** See the safety section in [README.md](README.md).

## Setup

```bash
git clone https://github.com/Kasperone/c2_tool && cd c2_tool
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.lock.txt          # reproducible: exact pins, resolved tree
pip install --no-deps -e .                    # the package itself
```

### Which dependency file to edit

| File | Role | Do you edit it? |
|---|---|---|
| `pyproject.toml` | **Source of truth.** `requires-python`, core deps, extras | Yes — this is the only file you edit |
| `requirements.lock.txt` | Generated pin of core + `[dev]`, with the whole transitive tree | No — regenerate it (below) |
| `requirements.txt` | Loose path: bare names, no versions, for a quick "just make it run" | Only if the core dependency list itself changes |

Add or bump a dependency in `pyproject.toml`, then regenerate the lock:

```bash
pip install pip-tools
# Compile on the FLOOR interpreter (3.10), not on your own 3.12:
python3.10 -m piptools compile --extra dev --strip-extras \
    --output-file requirements.lock.txt pyproject.toml
```

**The compile interpreter is part of the pin.** `pip-compile` resolves for the Python
that runs it, so compiling on 3.12 picks releases that only support 3.11+ — that is
exactly how `pycparser==3.12` (Requires-Python `>=3.11`) got into a repo declaring
`requires-python = ">=3.10"`, which made the lock uninstallable on the floor. With no
3.10 on hand, `uv` fetches one and compiles under it in a single command
(`--no-project` keeps `uv` from writing its own `uv.lock` next to the file):

```bash
uv run --no-project --python 3.10 --with pip-tools pip-compile \
    --extra dev --strip-extras --output-file requirements.lock.txt pyproject.toml
```

Compiling on 3.10 also pins the backports 3.10 needs and 3.12 does not
(`exceptiongroup`, and `typing-extensions` via `cryptography`), so the one lock serves
both ends of the range. It is also what keeps `coverage` installable: 7.17 and later
declare `Requires-Python >=3.11`, so a 3.12 compile would pin a version that cannot
install on the floor — the same trap as `pycparser==3.12`, one release later.

CI has a `tests on the lockfile` job that installs from `requirements.lock.txt` on
**both 3.10 and 3.12**, runs `pip check`, and then the suite, so a pin that cannot be
installed on the floor fails CI rather than a learner's machine.
`tests/test_lockfile.py` fails if `pyproject.toml` declares something the lock does not
pin, or if a lock pin falls below a declared floor. That check is static on purpose: a
"recompile and diff" job would go red whenever an unrelated transitive package
published a release, which teaches people to ignore it.

`requirements.txt` still works for the minimal path, but `pyproject.toml` is the
source of truth — it declares `requires-python = ">=3.10"` and the optional extras
(`[console]`, `[multiop]`, `[websocket]`, `[clipboard]`, `[keylogger]`, `[webcam]`,
`[build]`, `[dev]`, plus `[all]`, which carries every runtime extra).

A floor is a claim about what the code actually uses, so raising one is not a
bookkeeping edit: CI's `websocket-floor` job installs exactly the `websockets` version
declared and runs the transport tests, then downgrades below it to confirm the library
is refused rather than silently retried as an unreachable server. If a floor is wrong,
that job is where it shows.

## Before you open a PR

```bash
python -m pytest -q                      # must pass; 830 passed, 33 skipped (~9s bare)
python -m pytest --cov                   # the same suite plus coverage; the floor in pyproject.toml is enforced
python -m ruff check .                   # must pass; pyflakes + E9, real defects only
python scripts/mypy_baseline.py --check  # must pass; type checks against the checked-in baseline
python -m compileall -q c2 config payloads legacy run_server.py run_client.py generate_payload.py
python run_server.py --port 8080         # then, in another shell:
python run_client.py --host 127.0.0.1 --port 8080 --sleep 1
```

### Coverage

`python -m pytest --cov` measures `c2/` and `config/` — the shipped package and its
config loader — and prints a per-file table with the line ranges no test reached.
`[tool.coverage.run]` in `pyproject.toml` states that scope once, so the bare `--cov`
above is the whole command; CI runs the same thing on the 3.12 leg and appends the
table to the job summary, so the number is visible on a PR without opening the log.

The tree measures **55.7%**, and `[tool.coverage.report].fail_under = 55.4` fails the
build below it.

**The floor is under the measurement by more than a rounding step, on purpose.** This
tree is not measured identically on every host: six statements depend on the machine
rather than the tests — whether `connect_ex` raises or returns a refusal (`portscan`),
and whether `/var/run/docker.sock` exists (`privesc_detect`) — and readings have come
back 0.13 points apart. A floor within a rounding step of the measurement would make
the gate answer "which machine ran this" instead of "did coverage drop". The current
floor of 55.4 against a measured 55.66% (displayed 55.7%) leaves a margin of 0.26
points — about 13 of the 5,079 measured statements. Coverage rounds to one decimal
before the comparison, so the gate trips below 55.35%: about 16 statements have to newly go
dark to fail it. That is above the six-statement host band and far less than a
module losing its tests.

It is a ratchet: **raise it when the number rises.** It sat at 46.8 until #99 added
`c2/version.py` and moved the total up, then at 47.7 until the browser-data tests took
the total to 50.56% and the floor to 50.3, then at 51.3 when the shared platform-data
interface (#109) took it to 51.59, and now at 55.4 when the response-shaping (#121)
and result-delivery (#136-#140) work took it to 55.66. The tree now measures 55.7%
against that 55.4 floor; a floor left behind stops ratcheting. If a change legitimately
lowers the total, lower it in the same PR and say why.

**Do not "fix" a low per-file number by deleting its tests.** Several modules are
gated on a platform or a privilege a Linux CI runner does not have:
`screenshot` (GDI on Windows, `screencapture` on macOS), `keylogger` (Windows GAI,
`/dev/input` on Linux, Accessibility permission on macOS), `webcam_capture` (a camera
device) and `browser_cookies` (DPAPI on Windows). A low number there is a fact about
the runner, not about the tests, and those lines stay in the measurement on purpose —
they are how you tell code that is dead *on CI* from code that is dead *everywhere*.
The floor is on the total, not per file, so none of them gates the build on its own.

`ruff` is part of the `[dev]` extra. It runs with the pyflakes rules only, so a
clean run means no undefined names, unused imports or unused locals — not a style
verdict. `ruff format` is not run across the tree; a reformat buries the real diff.

`mypy` is part of `[dev]` too, pinned exactly because its messages are the interface
the baseline is written against. It does **not** run clean, and the gate does not ask
it to: `mypy_baseline.txt` lists the known findings and
`python scripts/mypy_baseline.py --check` fails only on a finding that is *not* in
that file, or on an entry that no longer reproduces. So a new type error is your
problem to fix, and a fixed one means deleting its line. Regenerate the file with
`python scripts/mypy_baseline.py --update` **and read the diff** — a new line there
is a new defect, not a formality.

The check is reproducible because `[tool.mypy]` sets `no_site_packages` (otherwise
the count follows whichever extras you happen to have installed — `websockets` alone
adds about forty findings), plus `python_version = "3.10"` and `platform = "linux"`.
It targets the whole tree, `legacy/`, `scripts/` and `tests/` included.

The loopback run matters: unit tests cannot catch a broken entry point or a
mismatched encoder, and both have happened here. Confirm a session registers, a
command dispatches, and output comes back before you push.

## Branches and commits

- Branch from `main`; use a descriptive name (`fix/…`, `feat/…`, `docs/…`).
- Keep a PR to one concern. Doc and code changes in the same PR are fine when the
  doc describes the code.
- Write commit messages that explain *why*. "Fix bug" is not a message.
- **Never commit as `agent@cursor.com` or `cursoragent@cursor.com`.** Both are shared
  addresses claimed by unrelated GitHub accounts, so commits render as a stranger's
  contributions. See `AGENTS.md` → Commit Identity for the detail.

## Code conventions

- Python 3.10+; use `int | None` unions rather than `Optional[int]`.
- Type annotations on public functions. `mypy` is wired up and gated against
  `mypy_baseline.txt` (see "Before you open a PR"), so a new annotation error fails
  CI while the known findings stay listed.
- The server uses stdlib `http.server`; `multi_op` and the WebSocket transport are the
  only async code.
- All crypto goes through `create_cipher()` in `c2/crypto/encryption.py`.
- Wrap network and I/O in `try/except` and report the error to the operator. The
  client must never die on a network error.
- Comments explain *why*, not *what*. Do not narrate code.

## Adding a module

Drop a file in `c2/modules/` exposing:

```python
def run(args: list[str]) -> str:
    """Entry point. args[0] is the first argument after the module name."""
    ...
```

Then wire the command in `c2/client/client.py` and document it in `README.md` and
`USER_GUIDE.md`. If it needs a third-party package, add it to an extra in
`pyproject.toml`, not to the core `dependencies`.

## Status honesty

`FEATURE_ROADMAP.md` marks every feature **wired**, **library-only**, or **absent**.
If you wire something up, update that table in the same PR — and the status table at
the top of `README.md`. Half-wired features presented as working are the one thing
this repo has been burned by.
