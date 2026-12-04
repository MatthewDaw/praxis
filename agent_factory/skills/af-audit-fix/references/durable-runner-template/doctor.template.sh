#!/usr/bin/env bash
# TEMPLATE doctor: the ONE AI fixer for every unattended run (<prefix>-doctor.timer, 20 min after the previous run ends; also
# started by the mechanical wires through <prefix>-doctor.service when one trips). Installed by install-units.sh (doctor_kit.py).
# It ALWAYS runs at the top tier (Opus on the Claude engine; the Opus tier on Codex = high reasoning effort): it must out-think
# the pipeline it repairs. DOCTOR_MODEL overrides. Simple prompt (doctor-prompt.md, rendered from doctor-prompt.template.md) + a
# short header. One doctor at a time (flock on shared/doctor.lock). Set DOCTOR_A (the run directory).
set -uo pipefail
A=${DOCTOR_A:?set DOCTOR_A to the run directory}
SH=$A/shared; C=${DOCTOR_DIR:-$A/doctor}
DLOG=$C/doctor.log; RLOG=$C/doctor-runs.log
RUN_ID="dr-$(date +%Y%m%dT%H%M%S)"; RD=$C/runs/$RUN_ID
stamp() { date +%Y-%m-%dT%H:%M:%S%z; }

exec 9>>"$SH/doctor.lock"
if ! flock -n 9; then echo "$(stamp) $RUN_ID SKIPPED: another doctor holds shared/doctor.lock" >>"$RLOG"; exit 0; fi

# Engine switch (engine.py + shared/engine.json): the doctor role runs on Claude unless engine.json says codex. Claude path = the unchanged launch.
DENG=$(python3 "$A/bin/engine.py" resolve doctor 2>/dev/null || echo claude)
case "$DENG" in codex) ;; *) DENG=claude;; esac
python3 "$A/bin/engine.py" reconcile >/dev/null 2>&1 || true
lim=$(python3 -c 'import json,time;print(int(json.load(open("'"$SH"'/claude-limit.json")).get("until",0)-time.time()))' 2>/dev/null || echo 0)
if [ "$DENG" = claude ] && [ "${lim:-0}" -gt 0 ]; then echo "$(stamp) $RUN_ID SKIPPED: Claude usage-limit backoff $((lim / 60)) more min" >>"$RLOG"; exit 0; fi

mkdir -p "$RD"; touch "$DLOG"
TRIG=""
if [ -f "$SH/doctor-trigger.json" ]; then
  mv -f "$SH/doctor-trigger.json" "$RD/trigger.json"
  TRIG=$(python3 -c 'import json,sys;t=json.load(open(sys.argv[1]));print(t.get("kind","")+": "+t.get("reason",""))' "$RD/trigger.json" 2>/dev/null)
fi

# Top tier, always (owner 2026-12-03). The previous-run history is still in the header; there is no cheaper default to escalate from.
MODEL=${DOCTOR_MODEL:-opus}; WHY="top tier by design (codex = high reasoning effort)"
case "$MODEL" in sonnet|opus) ;; *) MODEL=opus;; esac

# STUCK is not a verdict (OK | FIXED | CONTINUING). CONTINUING = a fix underway: the run writes doctor-plan.md and the NEXT run starts at once
# from it. Two CONTINUING (or legacy STUCK) runs in a row on the same blocker (similar found: lines, or both naming a blocker) make the next run a
# BLOCKER-ONLY RUN that must take a DIFFERENT approach than the plan tried.
BLK=$(python3 - "$DLOG" <<'PY'
import re, sys, difflib
runs = []
for l in open(sys.argv[1], errors="ignore").read().splitlines():
    m = re.match(r"^\S+ \S+ verdict=(\w+)", l)
    if m: runs.append({"v": m.group(1), "found": ""})
    elif runs and l.strip().startswith("found:"): runs[-1]["found"] = l.split("found:", 1)[1].strip()
norm = lambda s: re.sub(r"\d+", "#", s.lower())[:200]
KEY = re.compile(r"block|stuck|deadlock|nothing to start|parked|budget|unresolved|cannot start|never start|not resum", re.I)
same = lambda a, b: difflib.SequenceMatcher(None, norm(a), norm(b)).ratio() >= 0.7 or (KEY.search(a) and KEY.search(b))
n = 0
while n < len(runs) and runs[-1 - n]["v"] in ("STUCK", "CONTINUING") and (n == 0 or same(runs[-n]["found"], runs[-1 - n]["found"])):
    n += 1
if n >= 2: print(f"{n}\t{runs[-1]['found'][:300]}")
PY
)
PLAN=""
if [ "$(grep -oE 'verdict=[A-Z]+' "$DLOG" 2>/dev/null | tail -1)" = "verdict=CONTINUING" ] && [ -s "$C/doctor-plan.md" ]; then PLAN=$(head -c 6000 "$C/doctor-plan.md"); fi
T0=$(date +%s)
# 2026-12-04 (owner): an optional deadline. control/deadline.json = {deadline, must_finish[], may_skip, never_skip}; every prompt opens with it.
DEADLINE_HDR=$(python3 - "${DOCTOR_DEADLINE_FILE:-$A/control/deadline.json}" <<'PY'
import json, sys, datetime
try:
    d = json.load(open(sys.argv[1]))
    dl = datetime.datetime.fromisoformat(d["deadline"]); left = dl - datetime.datetime.now(dl.tzinfo)
    m = int(left.total_seconds() // 60)
    print(f"DEADLINE: {d['deadline']} ({'%dh%02dm remaining' % (m // 60, m % 60) if m > 0 else 'PASSED %d min ago: finish the critical items at once' % -m})")
    print("MUST FINISH BY THEN: " + "; ".join(d.get("must_finish") or []))
    print("MAY SKIP: " + str(d.get("may_skip", "")))
    print("NEVER SKIP: " + str(d.get("never_skip", "")))
except Exception:
    pass
PY
)
{
  echo "# Header (written by doctor.sh)"
  echo "A=$A | run id: $RUN_ID | now: $(stamp) | you are running as model: $MODEL (reason: $WHY) | engine: $DENG (set per role in shared/engine.json)"
  if [ -n "$DEADLINE_HDR" ]; then
    echo "$DEADLINE_HDR"
    echo "PLAN BACKWARDS from the deadline (prompt section 0b): check that the remaining work fits, cut or overlap until it does, and record the per-phase time budget and progress in doctor-plan.md and the deadline/forecast/cuts lines in MORNING-REPORT.md."
    echo
  fi
  if [ -n "$PLAN" ]; then
    echo "CONTINUING: the previous run did not finish its fix. Start from ITS PLAN (shared in $C/doctor-plan.md), verify its state first, and continue it now:"
    echo "$PLAN"
    echo "----"
  fi
  if [ -n "$BLK" ]; then
    echo "BLOCKER-ONLY RUN: the last ${BLK%%$'\t'*} doctor runs ended CONTINUING/STUCK on the same blocker: ${BLK#*$'\t'}"
    echo "Spend THIS WHOLE RUN on that blocker (no waste work, no efficiency FLAG work) and take a DIFFERENT approach than the plan above (or the previous runs) tried. STUCK is not a verdict; hard limits never forbid every route. Parked statuses, spent budgets, dependency rules, ordering, deferral, landing, unit restarts, helper turns and running the campaign's next phases yourself are all yours to use (prompt section 0)."
  fi
  [ -n "$TRIG" ] && echo "STARTED BY A WIRE (treat as stalled until proved otherwise): $TRIG"
  echo "Last doctor.log entries:"; tail -n 16 "$DLOG" | cut -c1-300
  echo
  # row 138: the efficiency FLAGs open right now (campaign runs); the prompt requires acting on each one
  EFF=""
  [ -f "$C/campaign.py" ] && EFF=$(timeout 120 python3 "$C/campaign.py" efficiency --flags-only 2>/dev/null | cut -c1-420 | head -n 40)
  echo "Open efficiency FLAGs at start (python3 $C/campaign.py efficiency for the full report):"; echo "${EFF:-(none)}"
  echo
  cat "$C/doctor-prompt.md"
} >"$RD/prompt.md"

lines_before=$(wc -l <"$DLOG")
echo "$(stamp) ov-$RUN_ID started model=$MODEL why=$WHY${TRIG:+ trigger=${TRIG:0:200}}" >>"$RLOG"
export HOME=${HOME:?} PATH=$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin
export CLAUDE_CONFIG_DIR=$A/claude-auth DISABLE_AUTOUPDATER=1 DISABLE_TELEMETRY=1
export GIT_AUTHOR_NAME=${GIT_AUTHOR_NAME:-doctor} GIT_AUTHOR_EMAIL=${GIT_AUTHOR_EMAIL:-doctor@localhost} GIT_COMMITTER_NAME=${GIT_COMMITTER_NAME:-doctor} GIT_COMMITTER_EMAIL=${GIT_COMMITTER_EMAIL:-doctor@localhost}   # row 140: the doctor commits its Praxis ports
# The Codex workspace-write sandbox keeps any path NAMED .git read-only inside a writable root, so a doctor on the Codex engine could not commit its
# Praxis ports. DOCTOR_WRITE_DIRS (colon list, e.g. the port worktree and the git sub-dirs a worktree commit writes: worktrees/<name>, objects, refs, logs)
# is handed to bin/engine.py as ENGINE_ADD_DIRS.
[ -n "${DOCTOR_WRITE_DIRS:-}" ] && export ENGINE_ADD_DIRS="$DOCTOR_WRITE_DIRS${ENGINE_ADD_DIRS:+:$ENGINE_ADD_DIRS}"
export XDG_RUNTIME_DIR=${XDG_RUNTIME_DIR:-/run/user/$(id -u)}
cd "$A"
WRAP=()
[ "$DENG" = codex ] && WRAP=(python3 "$A/bin/engine.py" run --role doctor --engine codex --)
timeout --kill-after=60 ${DOCTOR_TIMEOUT_S:-10500} "${WRAP[@]}" $HOME/.local/bin/claude -p --model "$MODEL" --output-format stream-json --verbose \
  --dangerously-skip-permissions --no-session-persistence --strict-mcp-config --mcp-config '{"mcpServers":{}}' \
  --disable-slash-commands --tools Bash,Read,Write,Edit,Glob,Grep \
  <"$RD/prompt.md" >"$RD/events.jsonl" 2>"$RD/stderr.log"
rc=$?

python3 - "$RD" "$SH" "$MODEL" "$rc" <<'PY'
import json, os, re, sys, time, pathlib, fcntl
rd, sh, model, rc = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2]), sys.argv[3], sys.argv[4]
SECRET_RE = re.compile(r"(sk-[A-Za-z0-9_-]{16,}|(?i:bearer|token|secret|password|passwd|authorization|api[_-]?key)([\"'=: ]+)[A-Za-z0-9._~+/=-]{12,})")
tok = os.environ.get("CLAUDE_CODE_OAUTH_TOKEN")
for name in ("events.jsonl", "stderr.log"):
    p = rd / name
    try:
        t = SECRET_RE.sub("[redacted]", p.read_text(errors="ignore"))
        p.write_text(t.replace(tok, "[redacted]") if tok else t)
    except OSError:
        pass
res = {}
for l in (rd / "events.jsonl").read_text(errors="ignore").splitlines():
    try: e = json.loads(l)
    except ValueError: continue
    if e.get("type") == "result": res = e
cost = float(res.get("total_cost_usd") or 0)
with open(sh / "model-spend.jsonl", "a") as f:
    fcntl.flock(f, fcntl.LOCK_EX)
    f.write(json.dumps({"ts": time.time(), "kind": "doctor", "case": None, "cost": cost, "model": model}, separators=(",", ":")) + "\n")
(rd / "result.txt").write_text(str(res.get("result", "(no result event)")))
json.dump({"rc": rc, "cost": cost, "num_turns": res.get("num_turns"), "is_error": res.get("is_error"), "ended": time.time()}, open(rd / "done.json", "w"), indent=1)
PY
# row 138: an entry must answer every open efficiency FLAG ("flags:" line); a missing answer is recorded for the next run and the owner
if [ -n "${EFF:-}" ] && tail -n +"$((lines_before + 1))" "$DLOG" | grep -q "$RUN_ID verdict=" && ! tail -n +"$((lines_before + 1))" "$DLOG" | grep -q "^ *flags:"; then
  echo "    flags: MISSING -- $(echo "$EFF" | wc -l) efficiency FLAG line(s) were open and this entry does not answer them (fix each or say why it is not waste)" >>"$DLOG"
fi
# row 140 (Make it permanent): a FIXED entry must say what it ported to Praxis (`praxis: <sha>` or `praxis: nothing generic`); a missing line is recorded the same way as flags
if tail -n +"$((lines_before + 1))" "$DLOG" | grep -q "$RUN_ID verdict=FIXED" && ! tail -n +"$((lines_before + 1))" "$DLOG" | grep -q "^ *praxis:"; then
  echo "    praxis: MISSING -- a FIXED entry must port the generic part of its fix to the Praxis worktree and name the commit (or say nothing generic)" >>"$DLOG"
fi
if ! tail -n +"$((lines_before + 1))" "$DLOG" | grep -q "$RUN_ID verdict="; then
  { echo "$(stamp) $RUN_ID verdict=CONTINUING model=$MODEL"
    echo "    found: the doctor ended (rc $rc) without writing its entry; see $RD/result.txt"
    echo "    changed: nothing recorded"; } >>"$DLOG"
fi
# STUCK is rejected (recorded as CONTINUING); a CONTINUING run must leave doctor-plan.md (a fallback is written from its entry when it did not),
# and starts the next run immediately (transient timer: this oneshot is inactive by then, so the same unit and limits apply).
VERD=$(python3 - "$DLOG" "$RUN_ID" "$lines_before" "$C/doctor-plan.md" "$T0" <<'PY'
import os, re, sys
log, rid, before, plan, t0 = sys.argv[1], sys.argv[2], int(sys.argv[3]), sys.argv[4], int(sys.argv[5])
lines = open(log, errors="ignore").read().split("\n")
verd, ix = "", None
for i in range(before, len(lines)):
    m = re.match(r"^(\S+ " + re.escape(rid) + r") verdict=(\w+)(.*)$", lines[i])
    if m:
        verd, ix = m.group(2), i
        if verd == "STUCK":
            lines[i] = f"{m.group(1)} verdict=CONTINUING{m.group(3)}"
            lines.insert(i + 1, "    note: STUCK is not a verdict; recorded as CONTINUING (doctor-plan.md carries the next step)")
            verd = "CONTINUING"
            open(log, "w").write("\n".join(lines))
        break
if verd == "CONTINUING" and not (os.path.exists(plan) and os.path.getmtime(plan) >= t0):
    body = "\n".join(lines[ix:ix + 8])
    open(plan, "w").write("# Plan (written by doctor.sh: the run left none)\nThe previous run ended CONTINUING with this entry; verify its state, then continue it with a different approach if it was already tried:\n" + body + "\n")
print(verd)
PY
)
if [ "$VERD" = CONTINUING ] && [ -n "${DOCTOR_SERVICE:-}" ]; then
  systemd-run --user --quiet --collect --on-active=5s --unit="${DOCTOR_SERVICE%.service}-continue-$(date +%s)" /usr/bin/systemctl --user start "$DOCTOR_SERVICE" >>"$RLOG" 2>&1 \
    && echo "$(stamp) ov-$RUN_ID CONTINUING: next run starts in 5 s from doctor-plan.md" >>"$RLOG"
fi
echo "$(stamp) ov-$RUN_ID ended rc=$rc" >>"$RLOG"
exit 0
