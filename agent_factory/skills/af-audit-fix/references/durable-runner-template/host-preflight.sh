#!/bin/bash
# Phase 0 host readiness: run before discovery starts and after any host restart. Every check here is an outage a
# real run suffered. Exit 0 only when all pass. Config (env):
#   AUDIT_RUNNER_ROOT, AUDIT_UNIT_PREFIX
#   MODEL_SMOKE_CMD   a headless model call that must print PONG, run exactly the way units run it (same env file,
#                     same working directory): catches expired logins, first-run trust/survey dialogs, usage limits
#   PRAXIS_STATUS_CMD the ledger status command for this run (catches an unreachable Praxis before verdicts are lost)
#   WSL_KEEPALIVE_TASK name of the Windows scheduled task that keeps the distro running (WSL only)
#   DISK_LINUX_STOP_GB / DISK_HOST_STOP_GB  the watchdog's disk lines (must sit well below current free space)
set -u
fail=0; ok() { echo "PASS $*"; }; bad() { echo "FAIL $*"; fail=1; }
ROOT=${AUDIT_RUNNER_ROOT:?}; U=${AUDIT_UNIT_PREFIX:?}
# durable units: systemd user manager with linger (units survive logout; tmux/nohup/setsid jobs and a subagent's
# children die with their session)
[ "$(ps -o comm= -p 1)" = systemd ] && ok "systemd is init" || bad "systemd is not PID 1 (WSL: [boot] systemd=true in /etc/wsl.conf)"
loginctl show-user "$USER" -p Linger 2>/dev/null | grep -q yes && ok "linger on" || bad "linger off: loginctl enable-linger $USER"
for t in watchdog guard repair; do
  [ "$(systemctl --user is-enabled "$U-$t.timer" 2>/dev/null)" = enabled ] && ok "$U-$t.timer enabled" || bad "$U-$t.timer not enabled (install-units.sh)"
done
# WSL: the distro idle-suspends without a held session; a Windows task must keep it up (repeat every 5 min,
# never StopOnIdleEnd). An unwatched suspend once stopped everything, Praxis included.
if grep -qi microsoft /proc/version 2>/dev/null; then
  if [ -n "${WSL_KEEPALIVE_TASK:-}" ] && powershell.exe -NoProfile -Command "\$t=Get-ScheduledTask -TaskName '$WSL_KEEPALIVE_TASK' -ErrorAction Stop; if (\$t.Settings.StopIfGoingOnBatteries -or \$t.Settings.IdleSettings.StopOnIdleEnd) { exit 3 }" >/dev/null 2>&1; then
    ok "WSL keepalive task $WSL_KEEPALIVE_TASK present (no stop-on-idle, no stop-on-battery)"
  else bad "WSL keepalive task missing or stops on idle/battery (see durable-local-runner.md)"; fi
  host=$(df -BG --output=avail /mnt/c 2>/dev/null | tail -1 | tr -dc 0-9)
  [ -n "$host" ] && [ "$host" -gt $(( ${DISK_HOST_STOP_GB:-15} * 2 )) ] && ok "host drive ${host} GB free" || bad "host drive ${host:-?} GB free: under twice the ${DISK_HOST_STOP_GB:-15} GB stop line (WSL dies when it fills)"
fi
lin=$(df -BG --output=avail / | tail -1 | tr -dc 0-9)
[ "$lin" -gt $(( ${DISK_LINUX_STOP_GB:-20} * 2 )) ] && ok "Linux filesystem ${lin} GB free" || bad "Linux filesystem ${lin} GB free: under twice the stop line"
# /tmp on tmpfs is RAM: leftovers there are memory nothing reclaims (5.9 GB once)
if [ "$(stat -f -c %T /tmp)" = tmpfs ]; then
  used=$(df -BM --output=used /tmp | tail -1 | tr -dc 0-9)
  [ "$used" -lt 1024 ] && ok "/tmp tmpfs ${used} MB used" || bad "/tmp is tmpfs with ${used} MB used: move leftovers to disk first"
fi
mem=$(awk '/MemAvailable/ {print int($2/1024)}' /proc/meminfo)
[ "$mem" -gt 8000 ] && ok "MemAvailable ${mem} MB" || bad "MemAvailable ${mem} MB: under 8 GB before the run even starts"
if [ -n "${MODEL_SMOKE_CMD:-}" ]; then
  out=$(timeout 180 bash -c "$MODEL_SMOKE_CMD" 2>&1 </dev/null | tail -5)
  echo "$out" | grep -q PONG && ok "model turn answers" || bad "model smoke did not print PONG: ${out:0:200}"
else bad "MODEL_SMOKE_CMD not set"; fi
if [ -n "${PRAXIS_STATUS_CMD:-}" ]; then
  timeout 120 bash -c "$PRAXIS_STATUS_CMD" >/dev/null 2>&1 && ok "Praxis ledger reachable" || bad "Praxis ledger status failed"
else bad "PRAXIS_STATUS_CMD not set"; fi
python3 "$ROOT/bin/replay-test.py" --bindir "$ROOT/bin" >/dev/null 2>&1 && ok "replay-test passes on installed bin" || bad "replay-test fails on installed bin"
exit $fail
