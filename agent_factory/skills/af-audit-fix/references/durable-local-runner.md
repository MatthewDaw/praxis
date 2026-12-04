# Durable local audit runner (the fast, unattended way)

Two hosts are covered. **Linux/WSL with systemd (the default for long runs, below the macOS section)** carries the
full pipeline: lanes, repair writers, gate, recheck stacks, final pass, watchdog and overseer. The **macOS launchd**
section describes the original single-supervisor runner; its template files (`audit-supervisor.py`,
`repair-queue.py`, `audit-stack.sh`, `recover-stack.sh`, `record-results.sh`, `*.plist`) are a worked project
example with that project's constants, not a generic kit.

Use this for any long local audit (many cases, hours or days). It is the pattern that ran the MVPVU
post-adoption audit (pinned build 993b78598d2c, run `post-adoption-993b78598d2c`) through hundreds of
turns unattended. A working copy of every file is in `references/durable-runner-template/`; copy it into
the audit's own directory (`~/.praxis/audits/<run>/durable/`) and change only the constants at the top.

## Why it is fast

| Choice | Effect |
|---|---|
| launchd runs a small Python supervisor every 45 seconds (`StartInterval`), not an interactive agent session | No agent sits idle polling, nothing is lost when a chat or terminal closes, and the machine sleeping or rebooting only pauses it |
| Each wake does ONE bounded model turn: `codex exec --ignore-user-config --ephemeral --json -s danger-full-access -c approval_policy=never -C <worktree> -` with the prompt on stdin, killed after 600 seconds | `--ignore-user-config` skips the operator's MCP servers, plugins and long instructions, so a turn starts in seconds; `--ephemeral` keeps no session history to reload; a hung turn cannot stall the run |
| Up to 4 Praxis cases per turn, taken from the Praxis queue's next pending or retry batch, skipping cases that are cooling down or blocked | Fewer startups per case and one browser script covers several cases on the same page |
| The turn runs inside `sandbox-exec` with a generated seatbelt profile that only allows the disposable audit app, DNS and TLS for Praxis and the model | Safe to run with full access and no approvals, so no turn ever waits for a human |
| The app under test is a separate, pinned, disposable stack (its own ports and database, started by `audit-stack.sh`, healed by `recover-stack.sh`) | Audit turns never fight the developer's localhost, migrations or landings |
| The supervisor itself (not the model) submits results to Praxis (`ledger check`, record-batch) and writes a checkpoint after every step | A crashed or timed-out turn is resumed, not redone; Praxis is the single source of truth |
| Confirmed failures are written to `fix-handoff/<case>.json` and a SEPARATE launchd repair queue (every 60 s, 450 s turns, 3 attempts per case) prepares fix lanes | Auditing and repairing run in parallel and never block each other |
| The coordinator only reviews `repair-candidates/<case>.json`, runs the scoped checks and lands with the project's standard landing script, then the next audit turn rechecks the case | No full test sweeps during the audit; the human-facing coordinator stays cheap |
| Failures back off with a capped delay (15 s doubling to 15 min) and a lease file prevents overlapping turns | Outages and restarts recover by themselves |

## Files (in `durable-runner-template/`)

| File | Role |
|---|---|
| `audit-supervisor.py` | One wake: check the pause file and lease, verify the Praxis run is auditing the pinned build, choose the next batch, run one bounded Codex turn, submit records, queue confirmed failures, update `checkpoint.json`. `--smoke` runs a one-command health turn |
| `repair-queue.py` | One wake: first reap finished repair worktrees (`reap_lanes()`: remove landed lanes with their branch; for given-up lanes save work on the branch and remove the worktree) and stop if 3 are still open; then take the next `fix-handoff` case, run a bounded Codex repair turn in that case's own worktree, write `repair-candidates/<case>.json` with files, targeted checks and the focused recheck |
| `audit.plist`, `repair.plist` | LaunchAgents (`StartInterval` 45 and 60) pointing at the two scripts |
| `audit-stack.sh` | Starts, stops and reports the disposable app stack (its own ports and database); tracks only its own pids and never touches the developer's ports |
| `recover-stack.sh`, `record-results.sh` | Restart missing audit listeners on the same database; record turn results |

Per-project constants at the top of `audit-supervisor.py`: `BUILD` (pinned SHA), `RUN`, `WORKTREE`, `BROWSER`
(Playwright install), `ORIGIN` (audit app URL), `SKILL` (this skill's SKILL.md), `CODEX` (absolute codex
binary path), batch size (4), turn timeout (600). Secrets come from an env file sourced at run time
(for MVPVU `~/.praxis/sports-analysis.env`); never copy secrets into the template.

## Start, check, pause, stop

| Action | Command |
|---|---|
| Start the app stack | `~/backups/mvpvu-stack-ops/audit-stack.sh start` (MVPVU: web :5190, API :18090, DB `mvpvu_audit`) |
| Smoke the model path | `python3 <durable>/audit-supervisor.py --smoke` (must print a turn directory) |
| Load the LaunchAgents | `launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/<label>.plist` for both, then `launchctl kickstart -k gui/$(id -u)/<label>` |
| Check progress | `cat <durable>/checkpoint.json` (state, last_turn, case_ids, retry, error); newest `turns/<ns>/events.jsonl`; `launchctl print gui/$(id -u)/<label>` (runs, last exit code); Praxis `ledger status` |
| Pause without unloading | `touch <durable>/paused` (remove the file to resume) |
| Stop | `launchctl bootout gui/$(id -u)/<label>` for both, then `audit-stack.sh stop` |

## Rules

Do not run the audit as an interactive agent session that loops and polls: that is the slow path. Do not
add parallel audit turns on one machine (the lease keeps one at a time; parallelism comes from the separate
repair queue). Keep the model turn prompt short and case-specific; the skill is read inside the turn. Never
let audit or repair turns land code: only the coordinator lands, with the project's scoped checks. The pinned
build is changed only by starting a new run.


# Linux/WSL: systemd units, watchdog and overseer

Everything long-running is a systemd user unit or a timer. Never tmux, nohup, setsid, a held ssh session, or a
subagent's child process: each of those died with its session at least once (an interactive coordinator ending its
turn killed a workflow after 10 minutes; Tailscale drops killed held ssh jobs; a subagent's children died with it).

## Generic files (in `durable-runner-template/`)

| File | Role |
|---|---|
| `pipeline_core.py` | The decision rules: attempts and the convergence rule, cannot-reproduce, no-change routing, verify-first, gate mechanical rules, hands-on leases, writer count by memory, triage, final pass in rounds, completion guard, status lines, final summary. automatic hands-on turns (`handson_tick`, row 116), the verification guard (`unclean_cases`, `reopen_unclean`, rows 120-121), the deliberate pause (`paused`, row 123), lane reservations (`lane_reservation`, `reserved_systemctl`, `lane-reserved` CLI, row 124), `refresh_repair_fixtures` (row 122). `status`, `blockers`, `unclean`, `complete-check`, `release-hands-on`, `handson-plan` CLI |
| `watchdog_wires.py` | One watchdog pass (timer, every 30 s): guard heartbeat, timer-down, disk (Linux AND the Windows host drive), hands-on-stale, crash-loop, tip-health, no-progress; starts the overseer under rate limits |
| `watchdog-guard.sh` | Independent second layer: restarts the watchdog when its heartbeat is stale; restores an unparsable watchdog from backup |
| `memguard.py` | Memory guard: below the floor, kill the largest child of a repair turn or gate check (never a unit's main process) |
| `tsc-slot.cjs` | `NODE_OPTIONS=--require` preload: host-wide typecheck slots (gate first), waits for steady free memory |
| `overseer.sh`, `overseer-prompt.md` | The overseer: one bounded headless turn with the runbook (stall patterns 1-12, hard rules, mandatory report with a verdict; a missing verdict is itself an ALERT) |
| `replay-test.py` | Scenario tests of every decision path; must pass before ANY pipeline change is installed (`--bindir <staging>`) |
| `host-preflight.sh` | Phase 0 host readiness (systemd, linger, keepalive, disk lines, tmpfs, memory, model smoke turn, Praxis, replay-test) |
| `systemd/PREFIX-*.{service,timer}`, `install-units.sh` | Unit templates (repair wake 60 s, watchdog 30 s, guard 60 s, overseer hourly, `lane@` stacks with memory caps, boot recovery) rendered with the run's root and prefix |
| `prompts/worker-rules.md`, `prompts/review-rules.md`, `owner-rules.example.md`, `pipeline.example.json` | Writer and reviewer prompts with the owner-rules slot; the config every script reads |
| `landing_gate.py`, `gate.example.json`, `prompts/review-fix.md`, `systemd/PREFIX-gate@.service` | The landing gate (see below) |
| `recheck_runner.py`, `recheck.example.json`, `prompts/checker-turn.md`, `prompts/checker-rules.md`, `systemd/PREFIX-recheck.{service,timer}` | Normal rechecks and the final pass in rounds (see below) |
| `lane-stack.sh`, `stack-hooks.example.sh` | One lane's disposable stack: ports per lane, start/health/stop, the project's hooks; refuses start/stop/fixtures on a reserved lane (exit 3, row 124) |
| `fixture_kit.py`, `fixtures.example.json` | Phase 0 probe and provisioner contract; writes the readiness record Praxis checks |
| `deploy-kit.sh` | The install discipline: replay-test on the staging copy, verified backup, atomic move, ops-notes undo line |
| `campaign_core.py` | Unattended campaign driver rules (rows 125-127): one-pass prompt rendering, failure signatures and regression detection, the escalation rule (same signature twice on the default model -> the strong model; two strong failures park), the lessons ledger, derived phases, the hand-off rule; and its throughput rules (rows 128-130: `max_concurrent`, `may_start`, `pick_lane`, `disk_hold`); see [debt-campaign.md](debt-campaign.md) |
| `media_dedupe.py` | Hardlink byte-identical lane media objects (row 129) for an object store that writes temp + rename only; cached hashes, atomic relink, ledger; `--roots GLOB --state-dir DIR [--dry-run]` |
| `fake_project.py`, `replay_kit_scenarios.py` | A fake project (git repo, stub test runner, reviewer, review-fix turn, checker, stack hooks) and the scenarios that drive every reusable piece through it; replay-test runs them |

Render every prompt with `pipeline_core.render_prompt(name, fields)` (declared placeholders only, `PROMPT_FIELDS`); never `str.format`, because the prompts carry literal JSON braces. A writer driver that raises before its model turn calls `Pipeline.on_writer_crash(case, exc, model_started=False)` and prints the traceback.

Everything above is project-neutral: a new site writes config files and two small adapters (the stack hooks and
the browser checker command), never a new gate or recheck runner.

## Configure a new site

1. Copy the template to `<root>/bin` with `deploy-kit.sh <template> <root>` (it runs replay-test first).
2. `<root>/pipeline.json` (from `pipeline.example.json`): run name, unit prefix, attempt caps, writer memory budget,
   window sizes, `gate.source_re`/`forbidden_re`/`test_re`, `speed_targets`, `timers` (add `recheck`).
3. `<root>/gate.json` (from `gate.example.json`): `repo`, `work_branch`, `landing_branch`; one entry per package
   with `path` and the commands `test`/`related` (they must write a JSON report to `{report}`: the jest/vitest shape
   or the native `{"tests": [{file, name, status, line, message}]}`), `typecheck`, `boot`; `env` (turn bail off
   here); `check_prefix` (a memory-capped scope per check); `reviewer.cmd` (prompt on stdin, `{model}` filled in;
   `output: claude-json` or plain text), `review_fix.cmd`; `owner_rules`; `slots` and `extra_slot_min_mem_mb`;
   `migrations` (empty `path_re` = migrations never land).
4. `<root>/stack-hooks.sh` (from `stack-hooks.example.sh`): `stack_app_start` and `stack_health` at least.
   `stack_health` must prove the build (`buildId == $TIP`), not just an open port.
5. `<root>/recheck.json` (from `recheck.example.json`): `lanes`, `extra_lanes`, `stack_cmd`
   (`["bin/lane-stack.sh"]`), `checker_cmd` (runs the browser checks of one window: reads `AUDIT_CHECKS_FILE`, a
   list of `{case, role, viewport, route, steps, expected, prompt}`, touches `AUDIT_PROGRESS_DIR/<case>` while it
   works and writes `AUDIT_VERDICTS_DIR/<case>.json` `{"verdict", "result"}`), `units_file`,
   `original_verdicts_file`, `scenarios_file`, `batch`. The checker gets each case's steps and expected text from
   `scenarios_file` as it reads at the window, never from a copy (the failing handoff result only fills a missing
   field), so correct a scenario there and only there (incident row 119).
6. `<root>/fixtures.json` (from `fixtures.example.json`), then `bin/fixture_kit.py --root <root> readiness --lane N
   --origin <url> --out readiness.json` and `af_audit_fix record-readiness --input readiness.json`.
7. Writers commit one commit per candidate on the work branch with the trailer `Audit-Case: <case>` and report
   `commit` and `changed_files` in result.json; `pipeline_core.on_writer_result` writes the candidate the gate reads.
8. `bin/install-units.sh ...` renders and enables the units, INCLUDING the doctor (`doctor.json` from `doctor.example.json`, its
   prompt, `<prefix>-doctor.timer`; `NO_DOCTOR=1` is the only opt-out; doctor-required.md). Also copy `debt.example.json` to
   `<root>/debt.json` (debt guards; `debt_guard.py init` in Phase 0), set `gate.json` `safety_net.cmd`, and `pipeline.json`
   `clean` (consolidation credit, hotspot thresholds, cleanup lane) if the defaults do not fit (clean-repair.md); the repair wake starts `<prefix>-gate@1` and
   `<prefix>-gate@2` (`systemctl --user start --no-block`); the recheck timer runs `recheck_runner.py tick`.

## The landing gate (`landing_gate.py`)

The only writer of the landing branch (every landing commit carries `Gate: landing_gate`; `landing_gate.py
foreign-landings --since <pin>` lists anything else). Per candidate, cheap and decisive first: static rules and the
verify-first evidence check; the regression proof (product reverted to the tip, a changed test fails; with the
change, all pass); typecheck, boot and `related` tests per touched package with a per-test-id baseline on the tip and
one flake rerun; the reviewer once, with one review-fix turn in place on a fixable rejection; then land under
`shared/landing.lock`. A test-only commit with a `no_change_proof` lands its tests and closes the case (inside the
loop: a browser recheck). Infrastructure (rc 124/137/143, no report, no memory) is parked with backoff and never
charged; a model usage limit defers without a charge. Slots: `land --slot N`; slot 2+ takes only disjoint,
non-shared packages and no migrations, starts only above `extra_slot_min_mem_mb`, leaves new work to an idle slot 1
for `slot_yield_s`, and replays its tested change onto a tip another slot moved (or hands it back, uncharged).
SIGTERM stops a slot between cases. Every decision is a line in `shared/decisions.jsonl` (files, changed lines,
regression proof, typecheck, package tests, pre-existing red tests, reviewer verdict, slot, seconds).

## The recheck runner (`recheck_runner.py`)

`tick` is one bounded pass. Before the final pass, landed cases are held until `batch.min` wait (or the oldest has
waited `batch.wait_s`), then checked as one batch with one neighbor per touched unit. `start-final` freezes the
final pass in rounds; each `tick` then sweeps the open cases on a frozen tip over every lane (`extra_lanes` only
here), with stall skips, passes carried, configurable streaming repair preparation on a frozen tip (or held batches), and a regression
lease for any failing neighbor. `triage` sends queued, never-landed cases to the next sweep first. A stack that is
unhealthy before or after a window turns that window's failures into stalls; memory aborts need 60 s of continuous
low readings.

## WSL host rules

- `/etc/wsl.conf`: `[boot] systemd=true`; `loginctl enable-linger $USER`.
- WSL idle-suspends without an attached session and takes every unit (and anything else hosted there, such as the
  Praxis server) with it. A Windows scheduled task must keep the distro running: trigger at boot AND repeat every 5
  minutes, run whether or not the user is logged on, `MultipleInstances IgnoreNew`, never stop on idle end or on
  battery, action `wsl -d <distro> -u <user> -- sleep infinity`. A task with stop-on-idle once killed the server.
- Pause Windows Update restarts for the run window (or set active hours to cover it); record the undo.
- `df` inside WSL is the virtual disk, not C:; when C: fills, the distro dies. The disk wire watches both, with
  stop lines well below the free space at run start (a line set above it once paused all repair for 6 hours). The
  VHDX is sparse: deleting files frees C: only after `sudo fstrim -av`.
- `/tmp` is often tmpfs (RAM): leftovers there are memory nothing reclaims. Keep run scratch on disk.
- Kill by PID or unit, never `pkill -f` a pattern (it matched other agents' work more than once).

## Memory (24 GB, no swap, measured)

- Every unit has `MemoryMax` (lane stack 2.9 GB, repair turn ~4.5 GB with `OOMPolicy=continue`, gate check 4 GB,
  watchdog 300 MB). A typecheck of a large web package needs ~2.7 GB; the gate typecheck peaked at 2.8 GB.
- Writers start only while MemAvailable stays above the floor after reserving each running writer's share
  (floor 3500 MB, 1500 MB per writer, at most 2 starts per wake); 6 writers was the stable maximum (7 dropped
  MemAvailable to 3.1 GB within 7 minutes and was reverted).
- `memguard.py` at 3000 MB, polling every second near the line; a single low sample never aborts a batch (60 s
  sustained).
- Typechecks run through `tsc-slot.cjs`: 2 writer slots plus the gate's own; the gate goes first.
- Concurrency of test runners is capped (vitest workers 2); heavy commands go through one queue.

## Watchdog and overseer

The watchdog is model-free and runs every 30 s; the guard watches the watchdog; the watchdog restarts the guard.
Wires that need judgment start the overseer (`overseer-prompt.md`): at most one start per 30 min (the hourly timer
included), never while one runs, at most 4 agent starts per hour, at most 3 per stall episode (then ALERT for the
owner), none during a usage-limit backoff or below the memory floor. The overseer fixes pipeline breakage itself
(it never waits for the owner on a broken tip or a crash loop), installs code only through replay-test, staging,
backup and an ops-notes undo line, and writes a report with a verdict every run.

Legitimate waits never count as stalls: a usage-limit backoff (`shared/model-limit.json`), timed retries, held
final-pass failures while sweep windows run, hands-on cases with a fresh heartbeat, a valid stack or sweep hold.

## Model access for units

Units read the model credential from an env file (mode 600) via `EnvironmentFile=` and mark it
`InaccessiblePaths` for the agent's children. Use a long-lived token made for the host, not a login shared with
another machine (a login on one machine rotated the other's refresh token and stalled a build for hours). Pre-accept
first-run dialogs (folder trust, surveys) in the config directory the units use; the preflight smoke turn proves it.

## Start, check, pause, stop

| Action | Command |
|---|---|
| Install | `deploy-kit.sh <template> <root>`, write the configs (above), run `bin/install-units.sh <root> <prefix> ...` |
| Gate now | `systemctl --user start <prefix>-gate@1` (or `python3 bin/landing_gate.py --root <root> land --slot 1 --once CASE`) |
| Recheck now | `systemctl --user start <prefix>-recheck.service`; final pass: `python3 bin/recheck_runner.py --root <root> start-final` |
| Change a pipeline script | edit a staging copy, then `bin/deploy-kit.sh <staging> <root> "<why>"` (never edit `bin/` live) |
| Preflight | `bin/host-preflight.sh` (all PASS) |
| Status | `python3 bin/pipeline_core.py --root <root> status`; `tail shared/watchdog.log shared/overseer.log` |
| Pause writers | `touch shared/repair-paused` |
| Hand a lane to other work | during a deliberate pause write `shared/lane-reservations.json` `{"lanes": {"<n>": {"owner", "purpose", "since"}}}`; the balancer-side paths (recheck runner, watchdog systemctl and timer-down, `lane-stack.sh`, repair-stack fixture refresh) then never start, stop, restart, rebuild or re-provision lane N or its `lane@N`/`sup@N`/`recheck@N` units; `health`, `status`, `origin`, `is-active`, `show` still work. Release: delete the lane's entry (`jq 'del(.lanes["N"])'`); the next call handles it normally (row 124) |
| Overseer now | `systemctl --user start <prefix>-overseer.service` |
| Stop | `systemctl --user disable --now <prefix>-{repair,recheck,watchdog,guard,overseer}.timer`, then `bin/lane-stack.sh stop N` per lane |
