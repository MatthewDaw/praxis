#!/bin/bash
# lane-stack.sh start|health|stop|status|origin|fixtures LANE [TIP]
# One lane's DISPOSABLE app stack (own database, API, web, ports, sinks), config-driven. The project supplies the
# hooks in $STACK_HOOKS (default $AUDIT_RUNNER_ROOT/stack-hooks.sh; see stack-hooks.example.sh):
#   stack_checkout   put the code at $TIP into $LANE_DIR/target (default: a detached git worktree of $STACK_REPO)
#   stack_db_start   start the lane's database on $PORT_DB (data under $LANE_DIR, never shared)
#   stack_app_start  start API/worker/web in the background on $PORT_API/$PORT_WEB; append every PID to $LANE_DIR/state/pids
#   stack_provision  (optional) create and verify the fixtures (fixture_kit.py readiness --lane $LANE); idempotent: it is
#                    run again on a healthy stack whenever $STACK_FIXTURE_FILES changed since the lane was provisioned (row 119)
#   stack_health     exit 0 only when the stack serves exactly $TIP (e.g. the API's buildId == $TIP), all parts up
#   stack_teardown   (optional) stop the database and anything the hooks started outside state/pids
# Every path a hook writes is under $LANE_DIR (stack-relative config survives a worktree move; row 83). Processes are
# stopped by PID from state/pids, never by pattern (pattern kills hit other agents' work; row 50).
# Ports: $STACK_BASE_PORT + LANE * $STACK_PORTS_PER_LANE + offset (web 0, api 1, db 2, worker 3, extra 4..).
# Exit 0 = done. `start` is idempotent: a healthy stack already at TIP is left alone.
# Lane reservations (row 124): while shared/lane-reservations.json reserves LANE, start|stop|fixtures refuse (exit 3) and touch
# nothing; health|status|origin still answer. Remove the lane's entry to release it.
# `fixtures` (row 122): re-provision a HEALTHY stack in place when $STACK_FIXTURE_FILES changed (a no-op otherwise). Writer
# drivers run it before every writer turn (Pipeline.refresh_repair_fixtures), because the repair stack serves a writer's
# worktree for hours and is never `start`ed again, so a new seed never reached it.
set -euo pipefail
CMD=${1:?usage: lane-stack.sh start|health|stop|status|origin|fixtures LANE [TIP]}; LANE=${2:?lane}; TIP=${3:-}
ROOT=${AUDIT_RUNNER_ROOT:?set AUDIT_RUNNER_ROOT}
STACK_HOOKS=${STACK_HOOKS:-$ROOT/stack-hooks.sh}
STACK_REPO=${STACK_REPO:-$ROOT/repo.git}
STACK_BASE_PORT=${STACK_BASE_PORT:-20000}; STACK_PORTS_PER_LANE=${STACK_PORTS_PER_LANE:-10}
STACK_START_TIMEOUT=${STACK_START_TIMEOUT:-600}
STACK_FIXTURE_FILES=${STACK_FIXTURE_FILES:-$ROOT/fixtures.json}   # what the fixtures are provisioned FROM (space-separated; globs allowed)
LANE_DIR=$ROOT/lanes/$LANE
BASE=$((STACK_BASE_PORT + LANE * STACK_PORTS_PER_LANE))
PORT_WEB=$BASE PORT_API=$((BASE + 1)) PORT_DB=$((BASE + 2)) PORT_WORKER=$((BASE + 3))
ORIGIN=http://127.0.0.1:$PORT_WEB
export ROOT LANE LANE_DIR TIP STACK_REPO PORT_WEB PORT_API PORT_DB PORT_WORKER ORIGIN
case $CMD in start|stop|fixtures)
  if hold=$(python3 "$(dirname "${BASH_SOURCE[0]}")/pipeline_core.py" --root "$ROOT" lane-reserved "$LANE" 2>/dev/null); then
    echo "$(date +%Y-%m-%dT%H:%M:%S%z) lane $LANE: reserved $hold; $CMD refused, nothing touched" >&2; exit 3
  fi ;;
esac
umask 077
mkdir -p "$LANE_DIR"/{state,private,logs,tmp}
log() { echo "$(date +%Y-%m-%dT%H:%M:%S%z) lane $LANE: $*" | tee -a "$LANE_DIR/logs/lane-stack.log" >&2; }

stack_checkout() {
  local wt=$LANE_DIR/target
  if [ -d "$wt" ] && [ "$(git -C "$wt" rev-parse HEAD 2>/dev/null)" = "$TIP" ]; then return 0; fi
  if [ -d "$wt" ]; then git -C "$STACK_REPO" worktree remove --force "$wt" 2>/dev/null || rm -rf "$wt" || true; fi
  git -C "$STACK_REPO" worktree prune || true
  git -C "$STACK_REPO" worktree add -q --detach "$wt" "$TIP" && [ "$(git -C "$wt" rev-parse HEAD)" = "$TIP" ]
}
# Lanes start in parallel; git worktree bookkeeping is not safe under concurrency. A mkdir lock (portable, no flock).
CHECKOUT_LOCK=$ROOT/lanes/.checkout.lock
repo_locked() {
  local rc=0 i
  for i in $(seq 1 600); do mkdir "$CHECKOUT_LOCK" 2>/dev/null && break; sleep 0.2; done
  trap 'rmdir "$CHECKOUT_LOCK" 2>/dev/null || true' EXIT
  "$@" || rc=$?
  rmdir "$CHECKOUT_LOCK" 2>/dev/null || true
  trap - EXIT
  return $rc
}
stack_db_start() { :; }
stack_provision() { :; }
stack_teardown() { :; }
[ -f "$STACK_HOOKS" ] || { log "no stack hooks at $STACK_HOOKS"; exit 2; }
# shellcheck source=/dev/null
. "$STACK_HOOKS"
for f in stack_app_start stack_health; do declare -F "$f" >/dev/null || { log "hook $f missing in $STACK_HOOKS"; exit 2; }; done

kill_pids() {
  local pid
  [ -f "$LANE_DIR/state/pids" ] || return 0
  while read -r pid; do
    [ -n "$pid" ] || continue
    kill -TERM -- "-$pid" 2>/dev/null || kill -TERM "$pid" 2>/dev/null || true
  done < "$LANE_DIR/state/pids"
  sleep 1
  while read -r pid; do
    [ -n "$pid" ] && { kill -KILL -- "-$pid" 2>/dev/null || kill -KILL "$pid" 2>/dev/null || true; }
  done < "$LANE_DIR/state/pids"
  rm -f "$LANE_DIR/state/pids"
}

# shellcheck disable=SC2086
fixture_fingerprint() { { cat $STACK_FIXTURE_FILES 2>/dev/null || true; } | { sha256sum 2>/dev/null || shasum -a 256; } | cut -c1-16; }
fixtures_current() { [ "$(cat "$LANE_DIR/state/fixtures" 2>/dev/null)" = "$(fixture_fingerprint)" ]; }

healthy() {
  [ -f "$LANE_DIR/state/stack-ready" ] && [ "$(cat "$LANE_DIR/state/build" 2>/dev/null)" = "${TIP:-$(cat "$LANE_DIR/state/build" 2>/dev/null)}" ] \
    && TIP=${TIP:-$(cat "$LANE_DIR/state/build")} stack_health
}

case $CMD in
  origin) echo "$ORIGIN" ;;
  status) if healthy; then echo "lane $LANE healthy at $(cat "$LANE_DIR/state/build")"; else echo "lane $LANE down"; exit 1; fi ;;
  health) healthy ;;
  stop)
    kill_pids; stack_teardown; rm -f "$LANE_DIR/state/stack-ready"; log "stopped" ;;
  fixtures)
    healthy || { log "fixtures: lane is not healthy; nothing to refresh"; exit 1; }
    if fixtures_current; then exit 0; fi
    TIP=${TIP:-$(cat "$LANE_DIR/state/build")}
    stack_provision || { log "fixture re-provisioning failed"; exit 1; }
    fixture_fingerprint > "$LANE_DIR/state/fixtures"; log "fixtures changed: re-provisioned in place" ;;
  start)
    [ -n "$TIP" ] || { log "start needs a TIP"; exit 2; }
    if healthy; then
      if fixtures_current; then log "already serving ${TIP:0:12}"; exit 0; fi
      # A new fixture seed must reach a stack that stays up (a recheck lane reused across sweeps never re-provisioned, row 119)
      stack_provision || { log "fixture re-provisioning failed"; exit 1; }
      fixture_fingerprint > "$LANE_DIR/state/fixtures"; log "fixtures changed: re-provisioned, serving ${TIP:0:12}"; exit 0
    fi
    kill_pids; rm -f "$LANE_DIR/state/stack-ready"
    repo_locked stack_checkout || { log "checkout of ${TIP:0:12} failed"; exit 1; }
    stack_db_start
    stack_app_start
    echo "$TIP" > "$LANE_DIR/state/build"
    t0=$(date +%s)
    until stack_health; do
      if [ $(( $(date +%s) - t0 )) -ge "$STACK_START_TIMEOUT" ]; then
        log "did not become healthy serving ${TIP:0:12} in ${STACK_START_TIMEOUT}s"; kill_pids; stack_teardown; exit 1
      fi
      sleep 1
    done
    stack_provision || { log "fixture provisioning failed"; kill_pids; stack_teardown; exit 1; }
    fixture_fingerprint > "$LANE_DIR/state/fixtures"
    touch "$LANE_DIR/state/stack-ready"; log "ready at $ORIGIN serving ${TIP:0:12}" ;;
  *) log "unknown command $CMD"; exit 2 ;;
esac
