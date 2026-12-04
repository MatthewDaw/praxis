# Doctor (required for every unattended run)

Every unattended run (af-audit-fix, af-build on the remote host, af-clean over a large repo, a debt or cleanup campaign) gets ONE
AI fixer, the doctor, installed and enabled by default (`NO_DOCTOR=1` is the only opt-out). Files in `durable-runner-template/`:
`doctor.template.sh`, `doctor-prompt.template.md`, `doctor_kit.py`, `systemd/PREFIX-doctor.*`.

## The design: three questions, permission, nothing else (owner 2026-12-04)

The whole prompt is:

1. Is it running?
2. Is it running as fast as it should?
3. Can it run faster?

plus one permission line ("You have permission to do anything needed to get the job running again and running faster. Do it now, in this run.")
and one log line (append what it found and did to `doctor/doctor.log`). That is all.

- `doctor.sh` is a lock (`flock` on `shared/doctor.lock`, one doctor at a time), the engine choice (`shared/engine.json` role `doctor`, Claude unless it
  says codex), the prompt file and nothing else, and a 45-minute run cap (`timeout 2700`, unit `RuntimeMaxSec=45min`).
- `<prefix>-doctor.timer` starts the next run 5 minutes after the last one ends (`OnUnitInactiveSec=5min`).
- Nothing is injected into the prompt: no header, no previous log entries, no plan, no efficiency flags, no deadline, no trigger text. The kit has three
  fields only (`project`, `run_dir`, `doctor_dir`).

**Why so small.** The earlier doctor carried a long prompt (waste hunting checklists, a mandatory efficiency report, safety ceremony, porting duties) and a
header of injected context (history, flags, trigger, plan). It repeatedly stalled, over-restricted itself, and crashed itself under that weight. A model
told it may do anything needed to get the job running does the job; a model handed a rulebook spends its run satisfying the rulebook. Detail belongs in the
run's own tooling (efficiency reports, watchdog wires), which the doctor can read when it decides it needs them. Do not add questions, headers or checks back.
Replay: `sc_doctor_template` asserts the prompt is exactly the three questions and the permission line, that `doctor.sh` hands the model that prompt
byte for byte, and that the lock, the 45-minute cap and the 5-minute timer are present.

**The sync unit (`PREFIX-praxis-sync.service` + `.timer`, script `praxis-sync.template.sh`, installed to `<root>/doctor/praxis-sync.sh`)** is the push half and runs
OUTSIDE the doctor's sandbox (no `InaccessiblePaths` for `~/.ssh`), every 30 minutes. Each run: fetch origin; rebase `doctor/ports` onto origin/main; re-run the Praxis replay
test; if it passes and there are commits, push `doctor/ports` to origin/main as a FAST-FORWARD (never `--force`) and `git pull --ff-only` the live Praxis checkout
(`PRAXIS_SERVER`), skipping that pull with the reason logged when local edits would conflict with the incoming files. A rebase conflict, a failing test or a rejected push pushes
nothing and writes `shared/doctor-trigger.json` (kind `praxis-sync`) so the next doctor run fixes it first. A dirty doctor worktree (a port in progress) is skipped.
Everything is logged to `<root>/doctor/praxis-sync.log`. Other checkouts of Praxis (the coordinator's machine) are pulled by the coordinator, not by the doctor or the sync.
One-time setup per host: `git -C <praxis checkout> worktree add -b doctor/ports ~/praxis-doctor origin/main && git -C ~/praxis-doctor branch --set-upstream-to=origin/main`.
`install-units.sh` renders and enables the sync timer with the doctor (`NO_PRAXIS_SYNC=1` opts out; the script skips cleanly until the worktree exists).
Replay: `sc_praxis_sync` (throwaway origin: push, no-op, failing test, rebase conflict, dirty worktree, live-checkout clash).


## Install it (default; part of the unattended-run steps of all three skills)

```bash
# audit runner: install-units.sh installs the doctor and enables <prefix>-doctor.timer (NO_DOCTOR=1 is the only opt-out)
bash durable-runner-template/install-units.sh ROOT PREFIX REPAIR_CMD LANE_CMD BOOT_CMD MODEL_ENV_FILE
# any other unattended run (af-build runtime, af-clean over a big repo, a campaign): the same kit, standalone
python3 durable-runner-template/doctor_kit.py install --root ROOT --prefix PREFIX --enable --env-file MODEL_ENV_FILE
# optionally set ROOT/doctor.json (project name), delete ROOT/doctor/doctor-prompt.md and re-run install to re-render
```

Verify: `systemctl --user list-timers '*-doctor.timer'`, start the unit once by hand (`systemctl --user start PREFIX-doctor.service`)
and read the appended `doctor/doctor.log` line.
