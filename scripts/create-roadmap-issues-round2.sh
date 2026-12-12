#!/usr/bin/env bash
# Create the second round of c2_tool roadmap issues: 8 more, from the audit at
# 8f56603. Companion to `docs/roadmap-board-round-2.md`, which holds the same
# bodies as prose if you would rather paste them by hand.
#
# Run this with YOUR gh auth (the maintainer account). The Cursor app can create
# issues but cannot edit, close or delete them, so it deliberately does not run this
# and issues are therefore write-once — read every body with --dry-run first.
#
#   gh auth status                      # confirm you are Kasperone
#   bash scripts/create-roadmap-issues-round2.sh --dry-run
#   bash scripts/create-roadmap-issues-round2.sh
#
# Idempotent-ish: it skips any title that already exists, so a re-run after a partial
# failure picks up where it stopped.
set -euo pipefail

REPO="${REPO:-Kasperone/c2_tool}"
DRY_RUN=0

for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY_RUN=1 ;;
    -h|--help)
      sed -n '2,15p' "$0" | sed 's/^# \{0,1\}//'
      echo "Options: --dry-run  show what would be created, write nothing"
      exit 0
      ;;
    *) echo "unknown argument: $arg" >&2; exit 2 ;;
  esac
done

command -v gh >/dev/null || { echo "gh CLI not found" >&2; exit 1; }
command -v jq >/dev/null || { echo "jq not found (needed for duplicate detection)" >&2; exit 1; }
gh auth status >/dev/null 2>&1 || { echo "gh not authenticated" >&2; exit 1; }

BODY_DIR=$(mktemp -d)
EXISTING_FILE=$(mktemp)
trap 'rm -rf "$BODY_DIR"; rm -f "$EXISTING_FILE"' EXIT
gh issue list --repo "$REPO" --state all --limit 200 --json number,title \
  > "$EXISTING_FILE" 2>/dev/null || echo "[]" > "$EXISTING_FILE"

created=0
skipped=0

create_issue() {
  local title="$1"
  local body_file="$2"

  local existing
  existing=$(jq -r --arg t "$title" '.[] | select(.title == $t) | .number' \
    "$EXISTING_FILE" 2>/dev/null | head -1 || true)

  if [ -n "$existing" ]; then
    echo "  skip   #$existing  $title"
    skipped=$((skipped + 1))
    return 0
  fi

  if [ "$DRY_RUN" -eq 1 ]; then
    echo "  would create  $title"
    echo "       body: $(wc -l < "$body_file") lines, $(wc -c < "$body_file") bytes"
    created=$((created + 1))
    return 0
  fi

  local url
  url=$(gh issue create --repo "$REPO" --title "$title" --body-file "$body_file")
  echo "  created  $url"
  created=$((created + 1))
}

echo "Repo: $REPO"
[ "$DRY_RUN" -eq 1 ] && echo "DRY RUN — nothing will be written"
echo

# ---------------------------------------------------------------- 1. console report

title1='The server console has no `report` command, so `activity_report` is unreachable where it works'
body1="$BODY_DIR/1.md"
cat > "$body1" <<'BODY'
## Problem

`activity_report` reads the SQLite log the **server** wrote, so it only produces anything
on the server host. The only way to invoke it is `client report`, which dispatches the
module **on the implant** (`c2/client/client.py:451-452`):

```python
elif command.startswith("client report"):
    _handle_module_cmd("activity_report", command[len("client report"):], post_output)
```

The implant has no copy of the server's database, so `client report` always answers
"no activity log database at …". The server console, which *does* have the database open,
has no `report` verb at all — its dispatch is four branches:

| Line | Branch |
|---|---|
| `c2/server/server.py:291` | `sessions` |
| `:303` | `kill <id>` |
| `:322` | `prune [secs]` |
| `:348` | `use <id>` |

Everything else is queued to the active implant, so typing `report` at the console sends
the word `report` to the implant as a shell command.

## Why it matters

The docs tell the reader to do something that is not possible:

- `README.md:329-330` — "`client report` runs on the implant, so it cannot see the
  server's database — **read reports on the server side**."
- `README.md:392` — same, under "Known gaps".
- `USER_GUIDE.md:674-683` — "run it where the database is", with three
  `python3 -c "from c2.modules import activity_report; ..."` one-liners as the recipe.

So the advertised workflow is a hand-written `python -c` against a module, on the server
host, while the server that owns the DB is already running and has the path resolved.
That is the exact case where an operator wants it as a console command.

## Suggested fix

Add a console verb that calls the existing module rather than reimplementing it:

```
report [all|sessions|commands|timeline|export]
```

- `run_server()` already has `activity_log` in scope and resolved the DB path with
  `cfg.resolve_path(...)` (`c2/server/server.py:73-81`), so the console can pass that
  path through `--db` and reuse `activity_report.run([mode, "--db", db_path])`.
- Do not fork the report logic: one implementation, two entry points, the same rule the
  two transports follow for `kill_session()` / `record_output()`.
- Add it to the `help` block at `c2/server/server.py:283-287`.
- `client report` should then say plainly that it is the wrong end of the connection and
  name the console command, instead of printing a path it looked for on the implant.

## Definition of done

- `report` works at the operator console and prints the same output as
  `activity_report.run([...])` on the server host.
- `help` lists it.
- A test asserts the console verb reaches `activity_report` with the resolved DB path,
  and that an unknown subcommand returns the module's usage rather than crashing the
  console loop.
- `README.md`, `USER_GUIDE.md` and `FEATURE_ROADMAP.md:128` stop describing the gap, or
  describe what remains.

## Notes

`activity_report.run()` already accepts `--db PATH` (`c2/modules/activity_report.py:60-83`),
so no new plumbing is needed in the module. The `export` mode writes into
`c2/client/.reports` next to the module (`:299-302`) — check that is a sane location when
invoked from the server, or give it a server-side default.
BODY

# ---------------------------------------------------------------- 2. screenshot

title2='Windows `client screenshot` uploads a corrupt file when Pillow is absent'
body2="$BODY_DIR/2.md"
cat > "$body2" <<'BODY'
## Problem

On Windows the screenshot path captures pixels with GDI, then tries Pillow and falls back
to writing the raw buffer:

```python
# c2/modules/screenshot.py:106-111
try:
    from PIL import Image
    img = Image.frombytes("RGBA", (width, height), buf, "raw", "BGRA")
    img.save(output_path, "PNG")
except ImportError:
    # Write raw BMP as fallback (not ideal but works without Pillow)
    with open(output_path, "wb") as f:
        f.write(buf)
```

The fallback writes **`GetDIBits` output, which is raw pixel data**, not a BMP file. A
real `.bmp` begins with a 14-byte `BITMAPFILEHEADER` starting `b"BM"`; this module never
constructs one — grepping for `BITMAPFILEHEADER`, `bfType` or `"BM"` finds nothing.

The default output name is `.png` (`c2/modules/screenshot.py:18-21`):

```python
output_path = os.path.join(tempfile.gettempdir(), f"screencap_{os.getpid()}.png")
```

So on a Windows host without Pillow the file is **raw BGRA pixels with a `.png`
extension** — not a PNG and not a BMP. `client screenshot` then encrypts and uploads it,
and the operator gets an unopenable file with no error anywhere.

The comment "works without Pillow" is the defect in one line.

## Evidence that this is reachable on a stock install

Pillow is in **no** dependency list — not `dependencies`, not any extra, not
`requirements.txt` (`tests/test_packaging.py` allow-lists it explicitly as
"never required"). A clean `pip install "c2-tool[all]"` therefore has no `PIL`:

```
$ python -c "import importlib.util; print(importlib.util.find_spec('PIL'))"
None
```

`cv2` *is* installed by `[all]` but `screenshot.py` never imports it.

## Options

**A. Write a real BMP.** Prepend a `BITMAPFILEHEADER` (14 bytes, `bfType=b"BM"`,
`bfSize`, `bfOffBits=54`) to the existing `BITMAPINFOHEADER` + pixel buffer, and name the
fallback file `.bmp`. Correct, dependency-free, ~15 lines.

**B. Declare Pillow.** Add `screenshot = ["Pillow>=10"]` and put it in `[all]`, then make
the fallback a clear error instead of a silent corrupt file.

**C. Refuse.** Report "Pillow is required for screenshots on Windows" and change nothing
else.

## Recommendation

**A**, with **C** as the error path if writing the header fails. A screenshot that is
silently corrupt is worse than a screenshot that refuses: it looks like success on both
ends. A also keeps the module dependency-free, which is the stated shape for every module
in `AGENTS.md` ("the implant must answer a command even on a host missing the extra").

Optionally do **B** as well for quality, but A must land regardless.

## Definition of done

- The Windows fallback writes a file that an image viewer opens, or returns an explicit
  error naming Pillow.
- The output filename's extension matches the actual content.
- A test asserts the fallback's first two bytes are `b"BM"` when Pillow is absent. The
  Windows GDI path cannot run on CI, so factor the "write a BMP from an RGB buffer"
  step into a pure function that takes bytes and a size, and test that directly — the
  same technique `tests/test_lint_regressions.py` uses for the other Windows-only code.
- `FEATURE_ROADMAP.md` Phase 3 row for `screenshot` mentions the requirement.
BODY

# ---------------------------------------------------------------- 3. mypy

title3='Add mypy to CI with an explicit baseline, and correct the "~60 findings" claim'
body3="$BODY_DIR/3.md"
cat > "$body3" <<'BODY'
## Problem

`AGENTS.md:303-307` says type annotations are enforced by `ruff` (pyflakes + `E9`) and
that "**Not enforced:** a type checker. `mypy --ignore-missing-imports` still reports
~60 findings". Three other places repeat the same number:

- `FEATURE_ROADMAP.md:161` — "still finds ~60 issues"
- `FEATURE_ROADMAP.md:251` — "reports about sixty findings"
- `FEATURE_ROADMAP.md:283` — "No type checker yet: … still finds ~60 issues"

The real number is **93 errors in 21 files**, measured on `main` @ `8f56603`:

```
$ python -m mypy --ignore-missing-imports .
Found 93 errors in 21 files (checked 77 source files)
```

Of those, **84 are in shipped code** (`c2/` 82, `payloads/` 2), 3 are in the archived
`legacy/`, and 6 are in `tests/`. The hot spots:

| File | Errors |
|---|---|
| `c2/server/sessions.py` | 12 |
| `c2/server/server.py` | 11 |
| `c2/transport/websocket.py` | 10 |
| `c2/server/handler.py` | 8 |
| `c2/modules/browser_cookies.py` | 8 |

So the docs understate the debt by about a third, and every reader who checks will
disagree with all four files at once. That is the same failure mode as the stale test
counts fixed in #71.

## Why the count is not the point

A number in prose rots. The useful thing is a **gate** that cannot rot. Right now a new
type error can land in any PR and nothing notices; the prose is the only signal, and it
is already wrong.

Some of these are not cosmetic. For example:

```
c2/client/client.py:584: error: Argument 1 to "capture_screenshot" has incompatible
type "str | None"; expected "str"  [arg-type]
```

`_handle_screenshot` passes `output_path`, which is `None` when the operator types
`client screenshot` with no argument, into a function annotated `str`. It happens to work
because the callee handles `None`, but the annotation says otherwise — either the
annotation or the call site is wrong.

## Options

**A. Add mypy to CI with a `[[tool.mypy.overrides]]` section that ignores the current 93
and ratchets down.** Explicit baseline, no prose number, each ignored module removed as
it is fixed. Costs one CI job (~20 s).

**B. Fix the 93, then add mypy with no baseline.** Cleanest end state, larger PR, and
several of the findings are the handler's class-attribute assignments that need real
restructuring.

**C. Drop the claim entirely** and say only "annotations are used but not checked".

## Recommendation

**A.** It makes the promise checkable without a heroic cleanup, and it removes every
"~60" from the docs in favour of a number the config owns. `Config` unions and the
handler's class attributes are the two clusters worth carving out first.

Whichever is chosen, the four "~60" claims must be corrected in the same PR — leaving
them while adding a gate would be the third time this number has been wrong.

## Definition of done

- `mypy` runs in CI on 3.12 (and passes), or the "not enforced" claim is removed from
  all four places.
- No file states a findings count that is not produced by a command in that same file.
- `CONTRIBUTING.md` "Before you open a PR" lists the new command if it is required
  locally.
BODY

# ---------------------------------------------------------------- 4. coverage

title4='No coverage measurement, so "579 tests" says nothing about what is exercised'
body4="$BODY_DIR/4.md"
cat > "$body4" <<'BODY'
## Problem

There is no coverage tooling anywhere in the repo — not in `pyproject.toml`, not in
`requirements.txt`, not in `.github/workflows/tests.yml`, and no `.coveragerc` /
`setup.cfg` / `tox.ini`. `grep -rn "cov" .github/workflows/tests.yml pyproject.toml`
returns nothing.

The counts the docs advertise (579 tests, ~21 s) measure how many assertions run, not
what they reach. The suite is genuinely broad — every module has a contract test since
#46, and the transports have parity tests — but "broad" is an impression, not something
anyone can check.

This matters more than usual here because several modules are platform-gated and can
only ever be partly exercised on a Linux CI runner. A coverage report is the honest way
to show which lines are dead on CI versus dead everywhere.

## Suggested approach

- Add `pytest-cov` to `[dev]`, regenerate the lock (the diff will be more than one
  package — that is expected this time).
- Emit `--cov=c2 --cov=config --cov-report=term-missing` in CI as a **report, not a
  gate** at first. A percentage threshold invites writing tests for the number, which is
  exactly the wrong incentive, and the platform-gated modules would make any single
  threshold misleading.
- Post the summary as a job annotation or a PR comment if it can be done without a
  token, otherwise keep it in the job log.
- Once the baseline is visible, decide deliberately whether to gate on
  `--cov=c2/server` (the code every operator runs) rather than the whole tree.

## Definition of done

- `pip install -e ".[dev]"` provides coverage and `python -m pytest --cov` works
  locally.
- CI prints per-file coverage including the missing line ranges.
- `CONTRIBUTING.md` says how to run it.
- No threshold is enforced until the baseline has been read once.

## Notes

Do not gate the platform-gated modules (`screenshot`, `keylogger`, `webcam_capture`,
`browser_cookies` Windows paths) on coverage — a low number there is a fact about the
runner, not about the tests. Say so in the config or the docs so the next person does
not "fix" it by deleting the module tests.
BODY

# ---------------------------------------------------------------- 5. dynamic loading

title5='Dynamic module loading (`execute_from_source`) still has 0 callers'
body5="$BODY_DIR/5.md"
cat > "$body5" <<'BODY'
## Problem

`FEATURE_ROADMAP.md:88` marks this **library-only**: `execute_from_source()` exists with
0 callers, and the client loads modules from disk only. That is still exactly true.

`ModuleLoader` (`c2/modules/loader.py`) offers three entry points:

| Method | Callers outside `loader.py` |
|---|---|
| `execute(name, args)` | the client dispatch |
| `execute_from_source(source, args)` | **tests only** |
| `load_from_server(module_name, server_callback)` | **none at all** |

`load_from_server` (`:98`) is the only method that would make this a *feature* rather
than a library: it calls `execute_from_source` with source fetched from the server. No
server-side endpoint serves module source, so the callback can never be supplied.

## Why it is unresolved rather than broken

Running operator-supplied Python on the implant is a real capability and a real hazard:
it bypasses every review the module loader otherwise implies, and there is no
authentication on the implant channel beyond the Fernet key. The roadmap already records
that the temp-file leak was fixed (`:88`).

## Options

**A. Wire it.** Add a server endpoint that returns module source, keyed by name, and a
`client module <name> --remote` path that uses `load_from_server`. Needs a decision on
whether arbitrary source is acceptable at all, and should probably be off by default.

**B. Delete `load_from_server`** and keep `execute_from_source` as an explicitly
internal helper with a test, documenting it as "not reachable from the wire".

**C. Leave it marked library-only.**

## Recommendation

**B**, unless there is a concrete need for remote module delivery. Half-wired transport
code is what #37 spent three PRs clearing out; `load_from_server` is the same shape in a
smaller place. If A is wanted, it deserves its own design note first, because it changes
the trust model of the implant channel.

## Definition of done

- Either an end-to-end path exists and has a test that serves source and executes it, or
  `load_from_server` is gone and `FEATURE_ROADMAP.md:88` says what remains.
- `AGENTS.md` "Plugin System" describes the loading paths it actually offers.
BODY

# ---------------------------------------------------------------- 6. data block

title6='`hide_in_headers` / `hide_in_cookies` are YAML keys with 0 Python reads'
body6="$BODY_DIR/6.md"
cat > "$body6" <<'BODY'
## Problem

`config/profiles/jquery_cdn.yaml:72-74` carries a `data:` block:

```yaml
data:
  hide_in_headers: false  # If true, hide data in custom headers instead of URL/body
  hide_in_cookies: false  # If true, hide data in Cookie header
```

Neither key is read by any Python file — `grep -rn "hide_in_headers\|hide_in_cookies"
--include=*.py .` returns 0 matches. Setting either to `true` changes nothing.

`FEATURE_ROADMAP.md:44` records this as **absent** ("YAML keys with **0 Python reads**"),
and `.cursorrules` warns agents not to treat the profile `data:` block as working. Both
are correct, which means the keys exist only to mislead.

The `jquery_cdn` profile is the worked example a reader copies, so the misleading keys
sit in the most-read file.

## Options

**A. Wire it.** Have the client put the Fernet payload in a custom header or a `Cookie:`
value when the flag is set, and have the handler read it from there. This changes the
wire format on both sides and interacts with the profile/`post_key` machinery, so it
needs coordinated client + server changes and the same kind of parity test the two
transports have.

**B. Delete the block** from the profile and from any doc that mentions it, exactly as
the `domain_fronting:` block was deleted in #67.

**C. Keep it and comment it as unread** in the YAML itself.

## Recommendation

**B.** Same reasoning as #67: an unimplemented knob in the example config is worse than no
knob, because the reader cannot tell which parts of the profile are real. Deletion is
reversible and the config is in git history. If data-in-header hiding is wanted later, it
should arrive with a design note and a test, not as a leftover key.

## Definition of done

- Either the keys are read on both sides and tested, or they are gone.
- `.cursorrules` no longer needs the "do not treat the `data:` block as working" warning,
  or the warning still matches what is in the file.
- `FEATURE_ROADMAP.md:44` updated to match.
BODY

# ---------------------------------------------------------------- 7. stale branches

title7='Delete three superseded cursor/* remote branches'
body7="$BODY_DIR/7.md"
cat > "$body7" <<'BODY'
## Problem

Three remote branches are fully superseded by `main`. Each one's tree differs from
`main` only by *removing* work that has since landed, or by carrying an earlier draft of
something already merged:

| Branch | Tip | State |
|---|---|---|
| `cursor/stale-doc-numbers-7b3d` | `80ff039` | the doc-count fix that landed on `main` as `2628459` (#71) |
| `cursor/websockets-floor-4f56` | `b07e575` | the below-floor CI work that landed as `097c933` (#70) |
| `cursor/websocket-transport-6b5b` | `23b6435` | the synchronous transport that landed as `5536a62` (#65) |

Verified with `git log --oneline origin/main..origin/cursor/<branch>`: these commits are
not ancestors of `main` because each was squashed, but the **tree** diff against `main`
shows no work that is missing — only deletions relative to current `main` (for example,
`cursor/stale-doc-numbers-7b3d` would delete `tests/test_packaging.py`, which `main` now
has).

Keeping them means `git branch -r` misleads the next person into thinking there is
unmerged work, and a stray `git merge` would revert landed fixes.

## Definition of done

```
git push origin --delete \
  cursor/stale-doc-numbers-7b3d \
  cursor/websockets-floor-4f56 \
  cursor/websocket-transport-6b5b
```

No code change, no PR. Confirm each with the tree diff above before deleting — a squash
makes ancestry look like unmerged work, which is exactly how a real unmerged branch would
look too.
BODY

# ---------------------------------------------------------------- 8. cookie decrypt

title8='`browser_cookies` returns base64 on Linux/macOS where it could decrypt'
body8="$BODY_DIR/8.md"
cat > "$body8" <<'BODY'
## Problem

`browser_cookies` decrypts Chrome cookies with DPAPI on Windows and returns the ciphertext
base64-encoded everywhere else:

```python
# c2/modules/browser_cookies.py:74-85
def _decrypt_chrome_cookie_linux(encrypted_value: bytes) -> str:
    """Return a Chrome cookie value from Linux.

    Chrome derives its cookie key from the keyring (or the hardcoded "peanuts"
    fallback) and encrypts with AES-128-CBC + PBKDF2. That derivation is not
    implemented here, so the value comes back base64-encoded rather than
    decrypted. Returning the blob is honest; the previous version looked up the
    keyring secret and then discarded it, which made the function appear to
    decrypt.
    """
    return base64.b64encode(encrypted_value).decode()
```

The docstring is accurate and the honesty is a real improvement over the previous
version. But the derivation it calls "not implemented" is about ten lines, and the
library is **already a core dependency**.

macOS takes the same base64 path (`_decrypt_chrome_cookie_macos` equivalent at `:115-119`).

## The derivation is available today

`cryptography` is in `dependencies` (not an extra), and it has everything needed:

```python
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives import hashes

kdf = PBKDF2HMAC(algorithm=hashes.SHA1(), length=16,
                 salt=b"saltysalt", iterations=1)
key = kdf.derive(b"peanuts")
```

Verified on `main` @ `8f56603`:

```
$ python -c "...derive..."
derived key: /WIf5aK0AlOd+hR8qScneA==
AES-CBC available from the core cryptography dep: True
```

`browser_cookies.py` currently imports **no crypto library at all**, which is why the
"keyring or peanuts" comment reads as out of reach — it is not.

## The real shape of the work

- **Linux, no keyring:** Chrome falls back to the literal password `peanuts`,
  PBKDF2-HMAC-SHA1 (`saltysalt`, 1 iteration, 16 bytes), AES-128-CBC with a 16-space IV.
  Straightforward and testable offline.
- **Linux, with a keyring secret** (GNOME Keyring / kwallet): needs the `secret-tool`
  binary or a D-Bus call. Should shell out and fall back to `peanuts` when absent —
  never claim to have used the keyring if it did not.
- **macOS:** PBKDF2-HMAC-SHA1 with 1003 iterations, key from the Keychain
  (`Chrome Safe Storage`), same `saltysalt`/16-space-IV construction. Keychain access
  prompts the user, so this may legitimately stay unimplemented — but say so in the
  message rather than returning an opaque blob.
- Chrome ≥ v80 prefixed values with a `v10`/`v11` tag that must be stripped before
  decrypting; the current code does not look for it.

## Recommendation

Implement Linux/`peanuts` first — it is the common default on a headless or freshly
imaged host, needs no keyring, and is fully unit-testable by encrypting a known plaintext
in the test and asserting the round-trip. Leave macOS and keyring-backed Linux as explicit
"needs X" messages.

## Definition of done

- `_decrypt_chrome_cookie_linux` returns plaintext for a `v10`-tagged value encrypted with
  the `peanuts` key, proven by a test that builds the ciphertext itself.
- The `v10`/`v11` prefix is stripped before decryption.
- A host without a keyring still works (no `secret-tool` needed for the default path).
- Anything still undecryptable says why: no keyring, macOS Keychain, malformed blob.
- `FEATURE_ROADMAP.md` Phase 3 `browser_cookies` row and `FEATURE_ROADMAP.md` known-defect
  item 3 updated together — that item currently says the Linux path "now says so
  explicitly", which will stop being the whole truth.

## Notes

This is a real capability change for a post-exploitation module, not cosmetic: session
cookies are replayable credentials. Consider whether the honest-but-blunt base64 output
was a deliberate scope limit rather than a gap — if so, close this as by-design and put
the reason in the module docstring instead.
BODY

create_issue "$title1" "$body1"
create_issue "$title2" "$body2"
create_issue "$title3" "$body3"
create_issue "$title4" "$body4"
create_issue "$title5" "$body5"
create_issue "$title6" "$body6"
create_issue "$title7" "$body7"
create_issue "$title8" "$body8"

echo
echo "Done: $created created, $skipped skipped."

cat <<'NEXT'

Next: add them to the board. The "Item added to project" workflow files a new issue
straight into Backlog. Suggested column by priority:

  Ready      #1 console report, #2 screenshot BMP, #3 mypy baseline, #7 stale branches
  Backlog    #4 coverage, #5 dynamic loading, #6 data block, #8 cookie decrypt

Then close #7 immediately if you run its git command first — it is a one-liner, not a PR.
NEXT
