#!/usr/bin/env bash
# Create the c2_tool label taxonomy, then label any matching issues that exist.
#
# Run this with YOUR gh auth (the maintainer account). The Cursor app cannot create
# labels (403 Resource not accessible by integration) or edit issues, so it does not
# run this itself.
#
#   gh auth status                      # confirm you are Kasperone
#   bash scripts/create-roadmap-labels.sh --dry-run
#   bash scripts/create-roadmap-labels.sh
#
# Idempotent: labels are created only if missing (an existing one is edited to match,
# so a colour change here is applied rather than ignored), and issues are labelled by
# exact title, so a re-run labels nothing twice.
#
# Labelling is scoped to OPEN issues by default. The 14 closed issues are `Done`, so
# backfilling them is cosmetic history rather than a working label set; pass
# --backfill-closed if you want it.
#
# The repo ships only the nine GitHub defaults and no issue has ever used one, so
# there is no existing convention to preserve. `bug`, `enhancement` and
# `documentation` are reused as the type dimension rather than duplicated.
set -euo pipefail

REPO="${REPO:-Kasperone/c2_tool}"
PROJECT="${PROJECT:-2}"
DRY_RUN=0
BACKFILL_CLOSED=0

for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY_RUN=1 ;;
    --backfill-closed) BACKFILL_CLOSED=1 ;;
    -h|--help)
      # Print the leading comment block, not a hardcoded line range: the header
      # changed once already and a fixed range cut a sentence in half.
      awk 'NR>1 && /^#/ {sub(/^# ?/, ""); print; next} NR>1 {exit}' "$0"
      echo
      echo "Options: --dry-run          show what would change, write nothing"
      echo "         --backfill-closed  also label closed issues (cosmetic history)"
      exit 0
      ;;
    *) echo "unknown argument: $arg" >&2; exit 2 ;;
  esac
done

command -v gh >/dev/null || { echo "gh CLI not found" >&2; exit 1; }
command -v jq >/dev/null || { echo "jq not found (needed for matching)" >&2; exit 1; }
gh auth status >/dev/null 2>&1 || { echo "gh not authenticated" >&2; exit 1; }

echo "Repo: $REPO"
[ "$DRY_RUN" -eq 1 ] && echo "DRY RUN — nothing will be written"
echo

# ---------------------------------------------------------------- 1. definitions
#
# name|colour|description
#
# `area:*` is one label per subsystem rather than one per directory: five cover the
# tree without a label existing for every subpackage. `priority:*` is a label rather
# than a board custom field because the board has no Priority field, labels are
# queryable, and they survive export.
#
# Colours avoid the default red used by `bug` so "this is a bug" and "this is urgent"
# stay visually distinct.

LABELS=$(cat <<'DEFS'
area:server|1d76db|Console, sessions, handler, operator auth
area:client|0075ca|Beacon loop, dispatch, commands, PTY
area:modules|5319e7|Post-exploitation modules in c2/modules
area:transport|006b75|HTTP, WebSocket, mTLS, SOCKS
area:tooling|fbca04|pyproject, lock, extras, CI
priority:p1|b60205|Breaks something a user can see
priority:p2|d93f0b|Wanted and worth doing; nothing broken
priority:p3|fef2c0|Tidying, docs accuracy, dead code
DEFS
)

existing=$(gh label list --repo "$REPO" --limit 200 --json name -q '.[].name' 2>/dev/null || true)

created=0
updated=0
while IFS='|' read -r name colour desc; do
  [ -z "$name" ] && continue
  if printf '%s\n' "$existing" | grep -Fxq "$name"; then
    if [ "$DRY_RUN" -eq 1 ]; then
      echo "  would update  $name"
    else
      gh label edit "$name" --repo "$REPO" --color "$colour" --description "$desc" >/dev/null
      echo "  updated  $name"
    fi
    updated=$((updated + 1))
  else
    if [ "$DRY_RUN" -eq 1 ]; then
      echo "  would create  $name  #$colour  $desc"
    else
      gh label create "$name" --repo "$REPO" --color "$colour" --description "$desc" >/dev/null
      echo "  created  $name  #$colour"
    fi
    created=$((created + 1))
  fi
done <<< "$LABELS"

echo
echo "Labels: $created created, $updated present."

# ---------------------------------------------------------------- 2. apply to issues
#
# Title -> labels. Only exact titles, because issues are write-once for the Cursor app
# and a fuzzy match would label the wrong thing. Anything not listed here is skipped.
#
# Type dimension uses the existing defaults (`bug` / `enhancement` / `documentation`)
# rather than a `type:` namespace, so the two cannot drift apart.

MAPPING=$(cat <<'MAP'
File upload has no size limit and 200s before decrypting|bug,area:server,priority:p1
Client ignores SIGTERM, leaving PTY children and SOCKS procs|bug,area:client,priority:p1
activity_report cannot find its database (no override, CWD-relative path)|bug,area:modules,priority:p2
Nothing enforces the type annotations AGENTS.md promises|enhancement,area:tooling,priority:p2
No module in c2/modules has a test|enhancement,area:tooling,priority:p2
Retire the legacy c2_server.py / c2_client.py / settings.py pair|enhancement,area:tooling,priority:p3
Log cd results so activity_report stops under-reporting|bug,area:server,priority:p2
Session lifecycle: prune dead implants, optional auto-switch to newest|enhancement,area:server,priority:p2
Add a dependency lockfile|enhancement,area:tooling,priority:p2
multi_op and the real server share no state|documentation,area:modules,priority:p3
--ps-shellcode emits a download stager, not shellcode — rename it|documentation,area:tooling,priority:p2
Operator authentication on the real team server|enhancement,area:server,priority:p2
Decide the fate of the library-only transports (mTLS / WebSocket / domain fronting)|enhancement,area:transport,priority:p1
Wire or delete domain fronting, the last half-wired transport|enhancement,area:transport,priority:p1
The server console has no `report` command, so `activity_report` is unreachable where it works|enhancement,area:server,priority:p1
Windows `client screenshot` uploads a corrupt file when Pillow is absent|bug,area:modules,priority:p1
Add mypy to CI with an explicit baseline, and correct the "~60 findings" claim|enhancement,area:tooling,priority:p2
No coverage measurement, so "579 tests" says nothing about what is exercised|enhancement,area:tooling,priority:p2
Dynamic module loading (`execute_from_source`) still has 0 callers|enhancement,area:modules,priority:p3
`hide_in_headers` / `hide_in_cookies` are YAML keys with 0 Python reads|documentation,area:transport,priority:p3
Delete three superseded cursor/* remote branches|documentation,area:tooling,priority:p3
`browser_cookies` returns base64 on Linux/macOS where it could decrypt|enhancement,area:modules,priority:p2
`credharvest` cannot decrypt Chrome passwords even on Windows, though `browser_cookies` already has DPAPI|enhancement,area:modules,priority:p2
Console output interleaves with typing, and nothing serialises stdout|bug,area:server,priority:p2
No entry point reports its version|enhancement,area:tooling,priority:p3
`screenshot.encode_base64` has zero callers|area:modules,priority:p3,good first issue
`AGENTS.md` still lists `packages.microsoft.gpg` as a live stray file|documentation,area:tooling,priority:p3,good first issue
MAP
)

issues_file=$(mktemp)
trap 'rm -f "$issues_file"' EXIT
# Open only by default. The 14 closed issues are `Done`, so labelling them is
# cosmetic history; `--backfill-closed` opts into it.
STATE="open"
[ "$BACKFILL_CLOSED" -eq 1 ] && STATE="all"
gh issue list --repo "$REPO" --state "$STATE" --limit 200 --json number,title,labels \
  > "$issues_file" 2>/dev/null || echo '[]' > "$issues_file"

labelled=0
while IFS='|' read -r title labels; do
  [ -z "$title" ] && continue
  num=$(jq -r --arg t "$title" '.[] | select(.title == $t) | .number' "$issues_file" | head -1)
  if [ -z "$num" ]; then
    continue
  fi
  if [ "$DRY_RUN" -eq 1 ]; then
    echo "  would label  #$num  $labels"
  else
    gh issue edit "$num" --repo "$REPO" --add-label "$labels" >/dev/null
    echo "  labelled  #$num  $labels"
  fi
  labelled=$((labelled + 1))
done <<< "$MAPPING"

echo
if [ "$BACKFILL_CLOSED" -eq 1 ]; then
  echo "Issues labelled: $labelled (open and closed)."
else
  echo "Issues labelled: $labelled open; closed issues skipped (--backfill-closed to include)."
fi

cat <<NEXT

Next:
  - On the board, the built-in Labels field mirrors issue labels, so these show up on
    each card once the item is added to project $PROJECT.
  - Filter with:  is:issue label:priority:p1
  - If you would rather have a Priority / Area single-select on the board itself,
    create the field and it can be populated from these labels later.
NEXT
