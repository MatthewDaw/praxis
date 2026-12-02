#!/bin/bash
# One bounded headless overseer turn (started hourly by the timer and by watchdog wires). Builds a facts block,
# runs the model with overseer-prompt.md, and verifies the report line it was required to append.
# Config (env): AUDIT_RUNNER_ROOT, AUDIT_UNIT_PREFIX, OVERSEER_CMD (the model CLI invocation reading the prompt on
# stdin, e.g. 'claude -p --model opus --permission-mode bypassPermissions' or 'codex exec --ignore-user-config -').
set -u
ROOT=${AUDIT_RUNNER_ROOT:?}; U=${AUDIT_UNIT_PREFIX:?}; SH=$ROOT/shared
exec 9>"$SH/overseer.lock"; flock -n 9 || exit 0
RUN_ID=ov-$(date +%Y%m%dT%H%M%S); RUN_DIR=$SH/overseer/$RUN_ID; mkdir -p "$RUN_DIR"
WHY=""; if [ -f "$SH/overseer-trigger.json" ]; then mv "$SH/overseer-trigger.json" "$RUN_DIR/trigger.json"; WHY=$(cat "$RUN_DIR/trigger.json"); fi
{
  [ -n "$WHY" ] && echo "WHY THIS RUN STARTED: $WHY"
  echo "== status"; python3 "$ROOT/bin/pipeline_core.py" --root "$ROOT" status 2>&1 | head -40
  echo "== blockers"; python3 "$ROOT/bin/pipeline_core.py" --root "$ROOT" blockers 2>&1 | head -30
  echo "== memory"; free -m | head -2
  echo "== disk"; df -h / /mnt/c 2>/dev/null
  echo "== units"; systemctl --user list-units "$U-*" --all --no-legend --plain | head -60
  echo "== watchdog.log"; tail -n 30 "$SH/watchdog.log" 2>/dev/null
  echo "== recent decisions"; tail -n 20 "$SH/decisions.jsonl" 2>/dev/null | cut -c1-300
  echo "== last overseer reports"; grep -A7 ' REPORT ' "$SH/overseer.log" 2>/dev/null | tail -n 24
  echo "== ops-notes tail"; tail -n 8 "$SH/ops-notes.md" 2>/dev/null | cut -c1-400
} > "$RUN_DIR/facts.txt"
before=$(grep -c " $RUN_ID REPORT " "$SH/overseer.log" 2>/dev/null || true)
python3 - "$ROOT/bin/overseer-prompt.md" "$RUN_DIR/facts.txt" "$RUN_ID" "$RUN_DIR" "$ROOT" "$U" > "$RUN_DIR/prompt.md" <<'PY'
import sys, time
tpl, facts, rid, rdir, root, u = sys.argv[1:]
t = open(tpl).read()
for k, v in {"{{RUN_ID}}": rid, "{{NOW}}": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "{{RUN_DIR}}": rdir, "{{ROOT}}": root,
             "{{PREFIX}}": u, "{{FACTS}}": open(facts).read()}.items():
    t = t.replace(k, v)
print(t)
PY
echo "$(date +%Y-%m-%dT%H:%M:%S%z) $RUN_ID started ${WHY:+(trigger: ${WHY:0:200})}" >> "$SH/overseer.log"
timeout 2580 bash -c "$OVERSEER_CMD" < "$RUN_DIR/prompt.md" > "$RUN_DIR/transcript.txt" 2>&1
rc=$?
# The report is mandatory and must carry a verdict; a run that wrote none (or an empty verdict) is itself an incident.
after=$(grep -c " $RUN_ID REPORT verdict=[A-Z]" "$SH/overseer.log" 2>/dev/null || true)
if [ "${after:-0}" -le "${before:-0}" ]; then
  echo "$(date +%Y-%m-%dT%H:%M:%S%z) $RUN_ID REPORT verdict=MISSING rc=$rc (the overseer wrote no valid report; see $RUN_DIR)" >> "$SH/overseer.log"
  echo "$(date +%Y-%m-%dT%H:%M:%S%z) overseer $RUN_ID wrote no valid report (rc $rc)" >> "$SH/ALERT"
fi
