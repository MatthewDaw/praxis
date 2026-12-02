#!/bin/bash
# deploy-kit.sh STAGING ROOT [WHY]: the install discipline for every pipeline change (rows 84, 100, 101).
#   1 refuse a staging copy with macOS resource forks (._*) or a non-executable script
#   2 run the replay test ON THE STAGING COPY (REPLAY_TEST_ARGS narrows it, e.g. "-k sc_gate"); a failure installs nothing
#   3 back up every file it replaces to ROOT/shared/deploy-backups/<ts>/ and check the backup is complete
#   4 move each staged file into ROOT/bin atomically (copy to a temp name, then mv; modes kept)
#   5 append ONE ops-notes line naming the backup and the exact undo command
set -euo pipefail
STAGING=$(cd "${1:?staging dir}" && pwd); ROOT=${2:?runner root}; WHY=${3:-kit update}
BIN=$ROOT/bin; TS=$(date +%Y%m%dT%H%M%S); BAK=$ROOT/shared/deploy-backups/$TS
die() { echo "deploy-kit: $*" >&2; exit 1; }
bad=$(cd "$STAGING" && find . -name '._*' -o -name '.DS_Store' | head -3)
[ -z "$bad" ] || die "staging has macOS metadata files ($bad); copy without resource forks (COPYFILE_DISABLE=1)"
for f in "$STAGING"/*.sh "$STAGING"/*.py; do
  [ -e "$f" ] || continue
  head -1 "$f" | grep -q '^#!' && { [ -x "$f" ] || die "$(basename "$f") lost its exec bit"; }
done
# shellcheck disable=SC2086
python3 "$STAGING/replay-test.py" --bindir "$STAGING" ${REPLAY_TEST_ARGS:-} > "$STAGING/.replay.log" 2>&1 \
  || die "replay-test failed on the staging copy; nothing installed: $(grep -m1 'replay-test: FAIL' "$STAGING/.replay.log" || tail -3 "$STAGING/.replay.log")"
mkdir -p "$BIN" "$BAK"
files=$(cd "$STAGING" && find . -type f ! -path '*/__pycache__/*' ! -name '.replay.log' | sed 's#^\./##' | sort)
for f in $files; do
  [ -e "$BIN/$f" ] && { mkdir -p "$BAK/$(dirname "$f")"; cp -p "$BIN/$f" "$BAK/$f"; }
done
for f in $files; do
  [ -e "$BIN/$f" ] && { cmp -s "$BIN/$f" "$BAK/$f" || die "backup of $f is incomplete; nothing installed"; }
done
for f in $files; do
  mkdir -p "$BIN/$(dirname "$f")"
  cp -p "$STAGING/$f" "$BIN/$f.deploy-tmp" && mv -f "$BIN/$f.deploy-tmp" "$BIN/$f"
done
mkdir -p "$ROOT/shared"
echo "$(date +%Y-%m-%dT%H:%M:%S%z) deployed kit from $STAGING ($WHY): $(echo $files | wc -w | tr -d ' ') files, replay-test passed. Undo: cp -pR $BAK/. $BIN/" >> "$ROOT/shared/ops-notes.md"
echo "deployed; backup $BAK"
