#!/usr/bin/env bash
# Create the third round of c2_tool roadmap issues: 5 more, from the audit at
# 58d975c. Companion to `docs/roadmap-labels-round-3.md`, which holds the same
# bodies as prose if you would rather paste them by hand.
#
# Run this with YOUR gh auth (the maintainer account). The Cursor app can create
# issues but cannot edit, close or delete them, so it deliberately does not run this
# and issues are therefore write-once — read every body with --dry-run first.
#
#   gh auth status                      # confirm you are Kasperone
#   bash scripts/create-roadmap-labels.sh        # labels first, or --label is ignored
#   bash scripts/create-roadmap-issues-round3.sh --dry-run
#   bash scripts/create-roadmap-issues-round3.sh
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
      sed -n '2,17p' "$0" | sed 's/^# \{0,1\}//'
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

# Labels are created by create-roadmap-labels.sh. If they are absent, gh issue create
# fails with "label not found"; the error is surfaced rather than swallowed.
AVAILABLE_LABELS=$(gh label list --repo "$REPO" --limit 200 --json name -q '.[].name' 2>/dev/null || true)

created=0
skipped=0

create_issue() {
  local title="$1"
  local body_file="$2"
  local labels="$3"

  local existing
  existing=$(jq -r --arg t "$title" '.[] | select(.title == $t) | .number' \
    "$EXISTING_FILE" 2>/dev/null | head -1 || true)

  if [ -n "$existing" ]; then
    echo "  skip   #$existing  $title"
    skipped=$((skipped + 1))
    return 0
  fi

  # Drop any label that does not exist yet instead of failing the whole run.
  # Split on commas only: `good first issue` contains spaces, so a bare
  # `for l in $labels` would shred it into three words.
  local usable=""
  local l
  while IFS= read -r l; do
    [ -z "$l" ] && continue
    if printf '%s\n' "$AVAILABLE_LABELS" | grep -Fxq "$l"; then
      usable="${usable:+$usable,}$l"
    else
      echo "  warn   label '$l' missing; run scripts/create-roadmap-labels.sh first" >&2
    fi
  done < <(printf '%s\n' "$labels" | tr ',' '\n')

  if [ "$DRY_RUN" -eq 1 ]; then
    echo "  would create  $title"
    echo "       labels: ${usable:-none}"
    echo "       body: $(wc -l < "$body_file") lines, $(wc -c < "$body_file") bytes"
    created=$((created + 1))
    return 0
  fi

  local url
  if [ -n "$usable" ]; then
    url=$(gh issue create --repo "$REPO" --title "$title" --body-file "$body_file" \
      --label "$usable")
  else
    url=$(gh issue create --repo "$REPO" --title "$title" --body-file "$body_file")
  fi
  echo "  created  $url"
  created=$((created + 1))
}

echo "Repo: $REPO"
[ "$DRY_RUN" -eq 1 ] && echo "DRY RUN — nothing will be written"
echo

# ---------------------------------------------------------------- 9. credharvest DPAPI

title9='`credharvest` cannot decrypt Chrome passwords even on Windows, though `browser_cookies` already has DPAPI'
body9="$BODY_DIR/9.md"
labels9="enhancement,area:modules,priority:p2"
cat > "$body9" <<'BODY'
## Problem

`client credharvest chrome` reads `Login Data` from the browser's SQLite database and then
prints the password column as a byte count:

```python
# c2/modules/credharvest.py:125
lines.append(f"  {url} | {username} | [encrypted] {len(password_value)} bytes")
```

That is the *only* path — it is not a Windows/Linux split. On a Windows host, where DPAPI
is available and another module in this repo already implements it, `credharvest` still
reports `[encrypted] N bytes`.

`c2/modules/browser_cookies.py:87-115` implements exactly the missing piece:
`CryptUnprotectData` via `ctypes`, with the `DATA_BLOB` structure already declared. The
two modules never share it — `credharvest.py` imports `os`, `sys`, `sqlite3`, `shutil`,
`tempfile` and nothing else; no `ctypes` at all.

## Why it matters

Chrome stores `password_value` the same way it stores cookie values: DPAPI on Windows,
AES with a keyring-derived key on Linux/macOS. The README, `AGENTS.md:375` and
`FEATURE_ROADMAP.md` all currently *excuse* this ("`credharvest` reports passwords as
`[encrypted] N bytes`; `browser_cookies` does implement it for cookies"). That sentence
reads as a platform limitation. It is not — it is a missing shared helper, and the same
repo contains the code.

For a module whose entire purpose is credential harvesting, returning lengths instead of
passwords is the difference between a finding and a hint.

## Options

**A. Extract the DPAPI helper** into something both modules import — for example
`c2/modules/_dpapi.py` with `unprotect(data: bytes) -> str | None`, Windows-only, returning
`None` when unavailable. `browser_cookies` stops carrying its own copy; `credharvest` calls
it and falls back to the current `[encrypted] N bytes` line when it returns `None`.

**B. Duplicate the DPAPI block** into `credharvest`. Works, and the two copies drift.

**C. Leave it and keep the documentation as-is.**

## Recommendation

**A.** The helper already exists once; the cost is moving it, not writing it. It also
sets up issue 8 in the round-2 batch (Linux/macOS cookie decryption) to share the same
key-derivation code path, which is where the real work is.

Keep the `[encrypted] N bytes` fallback for hosts where decryption genuinely cannot work —
that was the right call in `browser_cookies` and should stay.

## Definition of done

- One DPAPI implementation in the tree, used by both `browser_cookies` and `credharvest`.
- `credharvest chrome` returns plaintext passwords on a Windows host, and still returns an
  honest `[encrypted] N bytes` line when DPAPI is unavailable.
- A test exercises the helper boundary without needing Windows — the existing
  `tests/test_lint_regressions.py` technique of forcing `sys.platform` and stubbing the
  ctypes call is the precedent.
- The README / `AGENTS.md` / `FEATURE_ROADMAP.md` sentences that describe this as a
  platform limit are corrected in the same PR.
BODY

# ---------------------------------------------------------------- 10. console output

title10='Console output interleaves with typing, and nothing serialises stdout'
body10="$BODY_DIR/10.md"
labels10="bug,area:server,priority:p2"
cat > "$body10" <<'BODY'
## Problem

The operator console reads a line and blocks:

```python
# c2/server/server.py:270
command = input(prompt)
```

Implant output is printed from an HTTP handler thread, which is running concurrently
because the server is `ThreadingMixIn` (`c2/server/handler.py:15-16`) and `serve_forever`
runs on its own thread (`c2/server/server.py:170`):

```python
# c2/server/handler.py:166-171
def _record_output(self, request_type: str) -> None:
    """Read a response POST, print it, and pair it with its command row."""
    data = self._handle_post_data(request_type)
    print(data)
    self._log_response(data)
```

So a POST can land in the middle of a half-typed console command. `README.md:394` records
this as a known gap ("The operator console is line-at-a-time, so implant output can
interleave with typing"), but it is not tracked as an issue and nothing prevents it.

Two smaller instances of the same root cause:

- `print(data)` writes the whole payload with one `print`, but `data` routinely contains
  newlines, and other handlers use several `print()` calls in a row. With no lock, two
  threads can interleave *within* one logical message even without typing involved.
- `_handle_cmd_request` prints diagnostics on the failure paths
  (`handler.py:106`, `:129`, `:139`, `:148`, ...) from the same threads.

## Why it matters

This is cosmetic in a single-implant lab and genuinely bad in a two- or three-implant
session, which is the case the session model exists for. It is also the kind of thing that
looks like corruption: a command's output appearing inside the prompt makes it hard to
tell whether the implant answered or the server printed something.

## Options

**A. One output lock.** A module-level `threading.Lock` (or a small `console`/`say()`
helper) that every print goes through, so a logical message is atomic. Cheap, does not fix
the *typing* problem but stops messages shredding each other.

**B. A + redraw.** After printing implant output, re-print the prompt and restore whatever
the operator had half-typed. Needs `readline`-level control per platform and is fiddly.

**C. Route output through a queue** drained by the console thread between prompts. Cleanest
conceptually, largest change: `input()` still blocks, so the console thread would need a
timeout loop (which already exists for `keep_alive`).

**D. Nothing.** Keep it documented as a known gap.

## Recommendation

**A now, C if it annoys you.** A is small, testable, and fixes the shredding. B is where the
cross-platform cost explodes for a cosmetic win. C is the right shape if the console ever
grows — it pairs naturally with the `report` verb from round-2 issue 1, which also prints
from the console thread.

Whichever lands, the README line should then say what was fixed and what was not.

## Definition of done

- Two threads printing concurrently cannot interleave within one message.
- A test drives two threads through the helper and asserts each message's lines stay
  contiguous.
- `README.md:394` updated, and `AGENTS.md` notes the rule the same way the two transports
  share `record_output()`.
BODY

# ---------------------------------------------------------------- 11. version

title11='No entry point reports its version'
body11="$BODY_DIR/11.md"
labels11="enhancement,area:tooling,priority:p3"
cat > "$body11" <<'BODY'
## Problem

`pyproject.toml:7` declares `version = "0.1.0"`, and nothing in the tree ever reads it:

```
$ python run_server.py --version
run_server.py: error: unrecognized arguments: --version
$ python run_client.py --version
run_client.py: error: unrecognized arguments: --version
$ python generate_payload.py --version
generate_payload.py: error: unrecognized arguments: --version
```

`grep -rn "0\.1\.0" --include=*.py .` returns nothing. The version reaches an installed
user only as a dist-info directory name.

## Why it matters

Two concrete costs:

- **A bug report cannot say which build it is.** Issue templates, PR bodies and any future
  "works on my machine" thread all have to ask. This file already had to establish the
  commit SHA by hand in several reports.
- **`c2-tool 0.1.0` is the only identity a `pip show` gives**, and the client and server
  must agree on a protocol. There is no place to check that they are the same build.

## Suggested fix

- Add `--version` to the three argparse entry points, reading the installed distribution
  metadata (`importlib.metadata.version("c2-tool")`) rather than hardcoding, so it cannot
  disagree with `pyproject.toml`.
- Fall back to `"unknown"` when the package is not installed (running from a checkout
  without `pip install -e .`), rather than raising `PackageNotFoundError`. `tests/`
  imports the modules directly, so that path is real.
- Print it in the server's startup banner next to the listen address, and in the client's
  "connected to …" line. That is the moment an operator wants to know.
- Consider a `protocol` constant so a future wire change has somewhere to record its
  version. Do **not** invent one now — `AGENTS.md` is explicit that the wire format must
  not change without a coordinated change on both sides.

## Definition of done

- `--version` works on all three entry points, and reports the same string as
  `pyproject.toml`.
- A test asserts it without installing anything, covering the `unknown` fallback.
- `AGENTS.md` and `README.md` mention the flag.
BODY

# ---------------------------------------------------------------- 12. dead helper

title12='`screenshot.encode_base64` has zero callers'
body12="$BODY_DIR/12.md"
labels12="area:modules,priority:p3,good first issue"
cat > "$body12" <<'BODY'
## Problem

`c2/modules/screenshot.py:124` defines a helper nothing calls:

```python
def encode_base64(filepath: str) -> str:
    """Read and base64-encode a file for transmission."""
    with open(filepath, "rb") as f:
        return base64.b64encode(f.read()).decode()
```

`grep -rn "encode_base64" --include=*.py .` returns exactly one line — the `def`. The
module's own `run()` returns a path and a size; the *client* does the encrypting and
uploading (`c2/client/client.py:577-600`), and it reads the file and calls
`cipher.encrypt()` directly.

So `base64` is imported (`screenshot.py:10`) solely to support a dead function.

## Why it matters

Small, but it is a second, different transport for the same bytes living inside a capture
module — the kind of thing a reader finds and reasonably assumes is wired up. Base64 of a
full-resolution screenshot is also ~33% larger than the ciphertext the client actually
sends, so an implementer following the helper would upload more than necessary.

`FEATURE_ROADMAP.md` has been strict about "library-only" code being labelled; a dead
private helper is the same category in miniature.

## Recommendation

Delete both the function and the now-unused `base64` import. If a remote caller ever needs
the bytes, the established path is `cipher.encrypt(...)` in the client, not a helper in a
module.

`ruff` will confirm the import is genuinely unused once the function goes — the same check
that caught the other dead code in #55.

## Definition of done

- `encode_base64` and the `base64` import are gone.
- `ruff check .` and `compileall` still clean, `tests/test_modules.py` still passes (it
  exercises `run()`, not this helper).
BODY

# ---------------------------------------------------------------- 13. stale doc entry

title13='`AGENTS.md` still lists `packages.microsoft.gpg` as a live stray file'
body13="$BODY_DIR/13.md"
labels13="documentation,area:tooling,priority:p3,good first issue"
cat > "$body13" <<'BODY'
## Problem

`AGENTS.md` → Security Sensitivities carries:

```
- `packages.microsoft.gpg` — stray GPG key file, should be gitignored
```

The file is not in the tree. It was added in `b764bfb` and deleted in `339c71f`
("fix: address code review issues (#26)"); `git ls-tree -r HEAD | grep packages.microsoft`
returns nothing, and it is not in `.gitignore` — nor does it need to be, since it is gone.

Same section, one line down:

```
- `temp.py` — scratch file, gitignore candidate
```

`temp.py` is already in `.gitignore:28` and does not exist on disk, so that line is stale
in a milder way: it describes a candidate for something already done.

## Why it matters

`AGENTS.md` is the file agents are told to trust for exactly this sort of fact, and this
section is the security-relevant one. A reader who checks is told two things that are not
true of the current tree; a reader who does not check may add a needless `.gitignore`
entry or go looking for a file that is not there. The `.cursorrules` rewrite in #71 was
the same class of fix — a stale claim in a file agents trust.

The rest of the section is accurate and should stay: `incoming/`, `c2_activity.db`,
`operators.db`, `temp.py` and `*.crt`/`*.key` are all really in `.gitignore`.

## Recommendation

- Delete the `packages.microsoft.gpg` line. It describes a file that no longer exists and
  a risk that was resolved in #26; keeping a warning about it implies the file might
  return.
- Reword the `temp.py` line to past tense, or drop it, since the ignore rule is in place.

Do not restructure the section — the remaining six entries are the useful ones and they
are correct.

## Definition of done

- No stale file named in Security Sensitivities: every path mentioned either exists and is
  ignored, or is not mentioned.
- `grep` for each remaining entry confirms it is in `.gitignore` where the text claims it
  is.
BODY

create_issue "$title9"  "$body9"  "$labels9"
create_issue "$title10" "$body10" "$labels10"
create_issue "$title11" "$body11" "$labels11"
create_issue "$title12" "$body12" "$labels12"
create_issue "$title13" "$body13" "$labels13"

echo
echo "Done: $created created, $skipped skipped."

cat <<'NEXT'

Next: add them to the board. Suggested columns:

  Ready     screenshot.encode_base64 (dead helper), the stale AGENTS.md entry
  Backlog   credharvest DPAPI, console interleaving, version flag

Both Ready items are minutes of work and are labelled `good first issue`.
NEXT
