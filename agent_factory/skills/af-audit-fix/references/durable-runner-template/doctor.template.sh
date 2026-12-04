#!/usr/bin/env bash
# TEMPLATE doctor, minimal (owner 2026-12-04): three questions, permission to do anything needed, no other context.
# A lock (one doctor at a time), the engine choice, the prompt and nothing else, and a 45-minute cap per run.
# <prefix>-doctor.timer starts the next run 5 minutes after this one ends. Installed by install-units.sh (doctor_kit.py).
# Set DOCTOR_A (the run directory). Nothing is injected into the prompt: no header, plan, flags, history or deadline.
set -uo pipefail
A=${DOCTOR_A:?set DOCTOR_A to the run directory}
SH=$A/shared; C=${DOCTOR_DIR:-$A/doctor}
DLOG=$C/doctor.log; RLOG=$C/doctor-runs.log
RUN_ID="dr-$(date +%Y%m%dT%H%M%S)"; RD=$C/runs/$RUN_ID
stamp() { date +%Y-%m-%dT%H:%M:%S%z; }

mkdir -p "$SH"
exec 9>>"$SH/doctor.lock"
if ! flock -n 9; then echo "$(stamp) $RUN_ID SKIPPED: another doctor holds the lock" >>"$RLOG"; exit 0; fi

DENG=$(python3 "$A/bin/engine.py" resolve doctor 2>/dev/null || echo claude)
case "$DENG" in codex) ;; *) DENG=claude;; esac
MODEL=${DOCTOR_MODEL:-opus}
case "$MODEL" in sonnet|opus) ;; *) MODEL=opus;; esac
mkdir -p "$RD"; touch "$DLOG"
cp "$C/doctor-prompt.md" "$RD/prompt.md"

echo "$(stamp) $RUN_ID started engine=$DENG" >>"$RLOG"
export HOME=${HOME:?} PATH=$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin
export CLAUDE_CONFIG_DIR=$A/claude-auth DISABLE_AUTOUPDATER=1 DISABLE_TELEMETRY=1
export GIT_AUTHOR_NAME=${GIT_AUTHOR_NAME:-doctor} GIT_AUTHOR_EMAIL=${GIT_AUTHOR_EMAIL:-doctor@localhost} GIT_COMMITTER_NAME=${GIT_COMMITTER_NAME:-doctor} GIT_COMMITTER_EMAIL=${GIT_COMMITTER_EMAIL:-doctor@localhost}
export XDG_RUNTIME_DIR=${XDG_RUNTIME_DIR:-/run/user/$(id -u)}
export DBUS_SESSION_BUS_ADDRESS=${DBUS_SESSION_BUS_ADDRESS:-unix:path=$XDG_RUNTIME_DIR/bus}
cd "$A"
WRAP=()
[ "$DENG" = codex ] && WRAP=(python3 "$A/bin/engine.py" run --role doctor --engine codex --)
timeout --kill-after=60 ${DOCTOR_TIMEOUT_S:-2700} "${WRAP[@]}" $HOME/.local/bin/claude -p --model "$MODEL" --output-format stream-json --verbose \
  --dangerously-skip-permissions --no-session-persistence --strict-mcp-config --mcp-config '{"mcpServers":{}}' \
  --disable-slash-commands --tools Bash,Read,Write,Edit,Glob,Grep \
  <"$RD/prompt.md" >"$RD/events.jsonl" 2>"$RD/stderr.log"
rc=$?
echo "$(stamp) $RUN_ID ended rc=$rc" >>"$RLOG"
exit 0
