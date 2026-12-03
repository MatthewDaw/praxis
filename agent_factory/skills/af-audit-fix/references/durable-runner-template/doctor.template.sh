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

{
  echo "# Header (written by doctor.sh)"
  echo "A=$A | run id: $RUN_ID | now: $(stamp) | you are running as model: $MODEL (reason: $WHY) | engine: $DENG (set per role in shared/engine.json)"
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
export XDG_RUNTIME_DIR=${XDG_RUNTIME_DIR:-/run/user/$(id -u)}
cd "$A"
WRAP=()
[ "$DENG" = codex ] && WRAP=(python3 "$A/bin/engine.py" run --role doctor --engine codex --)
timeout --kill-after=60 ${DOCTOR_TIMEOUT_S:-5400} "${WRAP[@]}" $HOME/.local/bin/claude -p --model "$MODEL" --output-format stream-json --verbose \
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
  { echo "$(stamp) $RUN_ID verdict=STUCK model=$MODEL"
    echo "    found: the doctor ended (rc $rc) without writing its entry; see $RD/result.txt"
    echo "    changed: nothing recorded"; } >>"$DLOG"
fi
echo "$(stamp) ov-$RUN_ID ended rc=$rc" >>"$RLOG"
exit 0
