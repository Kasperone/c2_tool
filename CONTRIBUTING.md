# Contributing

This is a teaching repo. The goal is code a learner can follow, so clarity beats
cleverness.

**Authorized use only.** See the safety section in [README.md](README.md). Do not add
features whose only purpose is evasion of a specific product, and do not add
pre-built payloads.

## Setup

```bash
git clone https://github.com/Kasperone/c2_tool && cd c2_tool
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
```

`requirements.txt` still works for the minimal path, but `pyproject.toml` is the
source of truth — it declares `requires-python = ">=3.10"` and the optional extras
(`[keylogger]`, `[webcam]`, `[build]`, `[multiop]`, `[websocket]`).

## Before you open a PR

```bash
python -m pytest -q                      # must pass; currently 403 tests, ~6s
python -m ruff check .                   # must pass; pyflakes + E9, real defects only
python -m compileall -q c2 config payloads legacy run_server.py run_client.py generate_payload.py
python run_server.py --port 8080         # then, in another shell:
python run_client.py --host 127.0.0.1 --port 8080 --sleep 1
```

`ruff` is part of the `[dev]` extra. It runs with the pyflakes rules only, so a
clean run means no undefined names, unused imports or unused locals — not a style
verdict. Do not run `ruff format` across the tree; a reformat buries the real diff.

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
- Type annotations on public functions. No type checker is wired up yet; the lint gate
  below covers undefined names and unused code, not annotations.
- **Stdlib only for the server.** No Flask/FastAPI — `http.server` is deliberate.
- **No async in the beacon loop or server core.** The implant is synchronous by
  design; `multi_op` and the WebSocket transport are the only async code.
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
