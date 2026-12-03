# Doctor (required for every unattended run)

Every unattended run (af-audit-fix, af-build on the remote host, af-clean over a large repo, a debt or cleanup campaign) gets ONE
AI fixer, the doctor, installed and enabled by default. The owner never configures it again: the template, the units and the
rules live in `durable-runner-template/` (`doctor.template.sh`, `doctor-prompt.template.md`, `doctor_kit.py`, `systemd/PREFIX-doctor.*`).

## What it does, every run

It asks three questions and, for every "yes", builds the fix itself, fully, in the same run (it does not just report):

1. **Is it not running?** Crashed or failed units, a stale heartbeat, parked or stuck items, crash-looping turns, nothing landed for an hour.
2. **Is it not running as fast as it normally does?** Landings and chunks per hour, turn and gate durations, revert rate, concurrency
   used versus allowed, idle lanes and slots, compared with the recent past (its previous runs are in its header).
3. **Is there a clear source of waste?** Found from first principles, not from a checklist: measure where wall-clock time and cost
   actually go (per-turn and per-gate durations, wait and idle time, tokens per landed change) and challenge each big or frequent step:
   skip, cache, share, batch, parallelize, make cheaper, or do once. The known patterns in the prompt (per-chunk base re-runs that
   should be cached per sha, gates heavier than the risk, tiny chunks, serial ordering, perfection gates, RAM `/tmp` junk, dev
   servers where a built app would do, retry loops, activity-based watchers, full `node_modules` copies, duplicate media) are
   calibration examples ONLY; a run that only re-checks them has not answered the question. A new kind of waste is appended to the
   prompt's example list and to the lessons ledger.

It judges by **outcomes** (landed shas, metric deltas, items changing state), never by activity: turns running, timers firing and
logs growing are not progress. `OK` means work landed since the last run, pace is normal and no waste was found; `FIXED` and
`STUCK` (a problem it could not fix, with what it tried) are the other verdicts, appended to `doctor/doctor.log`.

## Authority and limits

Full authority to edit pipeline code, prompts and config, land ready work behind its gates, split or re-queue items, restart units,
clean regenerable junk and finish a stuck item itself. Hard limits: never push git, never delete data, branches or audit evidence,
never print secrets, never touch other projects, the Praxis API or protected services, no host reboot, no lifting a deliberate
pause except through the run's own resume step; owner product rules stand.
Every change goes through: staging copy, tests (`replay-test.py --bindir <staging>`), verified backup, re-read then atomic install,
an ops-notes line with an UNDO command, a lessons line; then it verifies the change took effect and measures the speedup.

## How it runs

- Always the top tier: Opus on the Claude engine, the Opus tier (Codex at high reasoning effort) on the Codex engine
  (`shared/engine.json` role `doctor`; repeated engine failures flip it to the other engine with a logged fallback).
- A systemd user timer wakes it 20 minutes after the previous run ends (`OnUnitInactiveSec=20min`); up to 90 minutes of runtime
  (`RuntimeMaxSec=95min`, `timeout 5400`), `MemoryMax=6G`. A `flock` on `shared/doctor.lock` keeps one doctor at a time.
- The mechanical wires (`watchdog_wires.py`, a campaign watcher) write `shared/doctor-trigger.json` and start the doctor unit; they
  stay model-free, so they keep working when the AI is down.
- Configuration is `doctor.json` (project name, goal, spec files, status commands, protected services, extra questions); the
  prompt is rendered from `doctor-prompt.template.md` by `doctor_kit.py` and then belongs to the run (the doctor evolves its example list).

## Install it (default; part of the unattended-run steps of all three skills)

```bash
# audit runner: install-units.sh installs the doctor and enables <prefix>-doctor.timer (NO_DOCTOR=1 is the only opt-out)
bash durable-runner-template/install-units.sh ROOT PREFIX REPAIR_CMD LANE_CMD BOOT_CMD MODEL_ENV_FILE
# any other unattended run (af-build runtime, af-clean over a big repo, a campaign): the same kit, standalone
python3 durable-runner-template/doctor_kit.py install --root ROOT --prefix PREFIX --enable --env-file MODEL_ENV_FILE
# then edit ROOT/doctor.json (goal, status commands), delete ROOT/doctor/doctor-prompt.md and re-run install to re-render
```

Verify: `systemctl --user list-timers '*-doctor.timer'`, start the unit once by hand (`systemctl --user start PREFIX-doctor.service`)
and read the appended `doctor/doctor.log` entry. The replay test `sc_doctor_template` fails when the prompt loses a question, the
outcome rule or the new-waste wording, when the units stop being 20 min / 95 min / 6 GB, or when a skill stops pointing here.
