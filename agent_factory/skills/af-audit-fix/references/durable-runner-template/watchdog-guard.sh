#!/bin/bash
# The second, independent liveness layer. The watchdog touches shared/watchdog.heartbeat every pass; this guard (its own
# timer, its own unit, no shared code with the watchdog) restarts the watchdog when that heartbeat is stale, and the
# watchdog restarts this guard when guard.heartbeat is stale. Neither can fail silently. It also restores a watchdog
# script that no longer parses (an agent edited it badly) from the newest backup.
set -u
ROOT=${AUDIT_RUNNER_ROOT:?set AUDIT_RUNNER_ROOT}; U=${AUDIT_UNIT_PREFIX:?set AUDIT_UNIT_PREFIX}
SH=$ROOT/shared; now=$(date +%s)
touch "$SH/guard.heartbeat"
[ -f "$SH/run-complete.json" ] && exit 0
hb=$(stat -c %Y "$SH/watchdog.heartbeat" 2>/dev/null || echo 0); age=$(( now - hb ))
log() { echo "$(date +%Y-%m-%dT%H:%M:%S%z) ACTION wire=watchdog-guard $*" | tee -a "$SH/watchdog.log"; }
if [ "$(systemctl --user is-active "$U-watchdog.timer")" != active ] || [ "$age" -gt 180 ]; then
  log "watchdog heartbeat ${age}s old; restarting its timer"
  systemctl --user kill --signal=SIGKILL "$U-watchdog.service" 2>/dev/null
  systemctl --user reset-failed "$U-watchdog.service" 2>/dev/null
  systemctl --user enable --now "$U-watchdog.timer" 2>/dev/null; systemctl --user restart "$U-watchdog.timer"
  echo "$(date +%Y-%m-%dT%H:%M:%S%z) watchdog restarted by guard (heartbeat ${age}s old)" >> "$SH/ALERT"
fi
if ! python3 -c 'import ast,sys; ast.parse(open(sys.argv[1]).read())' "$ROOT/bin/watchdog_wires.py" 2>/dev/null; then
  bak=$(ls -t "$SH"/deploy-backups/*/watchdog_wires.py 2>/dev/null | head -1)
  if [ -n "$bak" ]; then cp -p "$bak" "$ROOT/bin/watchdog_wires.py"; log "watchdog_wires.py did not parse; restored $bak"
  else log "watchdog_wires.py does not parse and no backup exists"; fi
  echo "$(date +%Y-%m-%dT%H:%M:%S%z) watchdog_wires.py unparsable" >> "$SH/ALERT"
fi
