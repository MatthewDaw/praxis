#!/usr/bin/env bash
# TEMPLATE Praxis sync (row 140): the half of "Make it permanent" that needs the network. The doctor runs in a sandbox WITHOUT ~/.ssh, so it can
# only COMMIT its generic ports to a Praxis worktree (branch doctor/ports, tracking origin/main). This script runs OUTSIDE that sandbox
# (<prefix>-praxis-sync.timer, every 30 min) and is the only thing that pushes:
#   1 fetch origin
#   2 rebase doctor/ports onto origin/main            (conflict  -> abort, write a doctor trigger, push nothing)
#   3 re-run the Praxis replay test on the rebased tip (failure   -> write a doctor trigger, push nothing)
#   4 if there are commits: push doctor/ports to origin/main as a FAST-FORWARD (never --force)
#   5 fast-forward the live Praxis checkout (git pull --ff-only), SKIPPING it, with the reason logged, when local edits would conflict
# Every problem becomes $SH/doctor-trigger.json (kind "praxis-sync") so the next doctor run fixes it. Everything is logged to $PRAXIS_SYNC_LOG.
# It never touches uncommitted work: a dirty doctor worktree (the doctor is mid-port) is skipped, and the live checkout is only ever fast-forwarded.
# Env: DOCTOR_A (run directory, required); PRAXIS_WORKTREE (default ~/praxis-doctor); PRAXIS_SERVER (live checkout to fast-forward; optional);
#      PRAXIS_BRANCH (doctor/ports); PRAXIS_REMOTE_BRANCH (main); PRAXIS_TEST_CMD (default: the skill's replay-test.py inside the worktree);
#      PRAXIS_SYNC_LOG (default $DOCTOR_A/doctor/praxis-sync.log); PRAXIS_SYNC_DRY=1 (everything but the push and the pull).
set -uo pipefail
A=${DOCTOR_A:?set DOCTOR_A to the run directory}
SH=$A/shared
W=${PRAXIS_WORKTREE:-$HOME/praxis-doctor}
S=${PRAXIS_SERVER:-}
BR=${PRAXIS_BRANCH:-doctor/ports}
RB=${PRAXIS_REMOTE_BRANCH:-main}
LOG=${PRAXIS_SYNC_LOG:-$A/doctor/praxis-sync.log}
TEST=${PRAXIS_TEST_CMD:-python3 $W/agent_factory/skills/af-audit-fix/references/durable-runner-template/replay-test.py}
export HOME=${HOME:?} PATH=$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin GIT_TERMINAL_PROMPT=0
export GIT_AUTHOR_NAME=${GIT_AUTHOR_NAME:-doctor} GIT_AUTHOR_EMAIL=${GIT_AUTHOR_EMAIL:-doctor@localhost} GIT_COMMITTER_NAME=${GIT_COMMITTER_NAME:-doctor} GIT_COMMITTER_EMAIL=${GIT_COMMITTER_EMAIL:-doctor@localhost}
mkdir -p "$(dirname "$LOG")" "$SH"
stamp() { date +%Y-%m-%dT%H:%M:%S%z; }
log() { echo "$(stamp) $*" >>"$LOG"; }
trigger() {   # a problem the doctor must fix; never clobbers a trigger already waiting
  [ -e "$SH/doctor-trigger.json" ] && { log "trigger already pending; not overwriting"; return; }
  python3 - "$SH/doctor-trigger.json" "$1" <<'PY'
import json, sys
json.dump({"kind": "praxis-sync", "reason": sys.argv[2][:1500]}, open(sys.argv[1], "w"))
PY
  log "wrote doctor trigger: $1"
}

exec 8>>"$SH/praxis-sync.lock"
flock -n 8 || { log "SKIPPED: another sync holds praxis-sync.lock"; exit 0; }
[ -d "$W/.git" ] || [ -f "$W/.git" ] || { log "SKIPPED: no Praxis worktree at $W"; exit 0; }
cd "$W" || exit 0
[ "$(git rev-parse --abbrev-ref HEAD)" = "$BR" ] || { log "SKIPPED: $W is on $(git rev-parse --abbrev-ref HEAD), not $BR"; exit 0; }
if [ -n "$(git status --porcelain --untracked-files=no)" ]; then log "SKIPPED: worktree has uncommitted changes (the doctor is mid-port); next run"; exit 0; fi
if ! out=$(git fetch -q origin 2>&1); then log "fetch FAILED: ${out:0:300}"; trigger "praxis-sync: git fetch origin failed in $W: ${out:0:300}"; exit 0; fi
REMOTE=origin/$RB

if [ "$(git rev-list --count "$REMOTE..HEAD")" -gt 0 ] || [ "$(git rev-list --count "HEAD..$REMOTE")" -gt 0 ]; then
  if ! out=$(git rebase "$REMOTE" 2>&1); then
    git rebase --abort >/dev/null 2>&1
    log "rebase onto $REMOTE CONFLICT; aborted, nothing pushed: ${out:0:300}"
    trigger "praxis-sync: rebasing $BR onto $REMOTE conflicts. Re-port the generic changes on top of the current $REMOTE in $W (git fetch, git rebase $REMOTE, resolve, rerun the replay test, commit). Git said: ${out:0:600}"
    exit 0
  fi
fi
AHEAD=$(git rev-list --count "$REMOTE..HEAD")
if [ "$AHEAD" -gt 0 ]; then
  if ! out=$(bash -c "$TEST" 2>&1); then
    echo "$out" >"$LOG.last-test"
    last=$(echo "$out" | grep -m1 'replay-test: FAIL' || echo "$out" | tail -2 | tr '\n' ' ')
    log "replay test FAILED on the rebased tip ($AHEAD commit(s)); nothing pushed: ${last:0:300}"
    trigger "praxis-sync: the Praxis replay test fails on $BR rebased onto $REMOTE (${last:0:400}). Fix it in $W (full output: $LOG.last-test), commit, do not push."
    exit 0
  fi
  log "replay test passed on the rebased tip ($AHEAD commit(s) ahead of $REMOTE)"
  SUBJECT=$(git log --format=%s "$REMOTE..HEAD" | head -1)
  if [ "${PRAXIS_SYNC_DRY:-0}" = 1 ]; then log "DRY: would push $(git rev-parse --short HEAD) to $REMOTE"
  elif out=$(git push origin "HEAD:refs/heads/$RB" 2>&1); then log "PUSHED $(git rev-parse --short HEAD) to origin/$RB (fast-forward, $AHEAD commit(s)): ${SUBJECT:0:120}"
  else
    log "push FAILED (a race or a rejected non-fast-forward; never forced): ${out:0:300}"
    trigger "praxis-sync: push of $BR to origin/$RB was rejected: ${out:0:400}. Rebase onto the new origin/$RB and let the next sync push."
    exit 0
  fi
  git fetch -q origin >/dev/null 2>&1
else
  log "nothing to push ($BR has no commits beyond $REMOTE)"
fi

# the live checkout: fast-forward only, never over local edits
if [ -n "$S" ] && [ -d "$S/.git" ]; then
  cd "$S" || exit 0
  [ "$(git rev-parse --abbrev-ref HEAD)" = "$RB" ] || { log "live checkout $S is on $(git rev-parse --abbrev-ref HEAD), not $RB; left as is"; exit 0; }
  if [ "${PRAXIS_SYNC_DRY:-0}" = 1 ]; then log "DRY: would fast-forward $S"; exit 0; fi
  if ! out=$(git fetch -q origin 2>&1); then log "live checkout fetch FAILED: ${out:0:200}"; exit 0; fi
  if [ "$(git rev-list --count "HEAD..origin/$RB")" -eq 0 ]; then log "live checkout $S already up to date"; exit 0; fi
  incoming=$(git diff --name-only "HEAD..origin/$RB")
  dirty=$(git status --porcelain | sed 's/^...//')
  clash=$(comm -12 <(echo "$incoming" | sort -u) <(echo "$dirty" | sort -u) | head -5 | tr '\n' ' ')
  if [ -n "$clash" ]; then log "live checkout NOT updated: local edits would conflict with incoming changes to: $clash"; exit 0; fi
  if out=$(git pull --ff-only -q origin "$RB" 2>&1); then log "live checkout $S fast-forwarded to $(git rev-parse --short HEAD)"
  else log "live checkout pull --ff-only FAILED (left as is): ${out:0:300}"; fi
fi
exit 0
