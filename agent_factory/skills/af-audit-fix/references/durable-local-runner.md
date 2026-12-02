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
| `pipeline_core.py` | The decision rules: attempts and the convergence rule, cannot-reproduce, no-change routing, verify-first, gate mechanical rules, hands-on leases, writer count by memory, triage, final pass in rounds, completion guard, status lines, final summary. `status`, `blockers`, `complete-check`, `release-hands-on` CLI |
| `watchdog_wires.py` | One watchdog pass (timer, every 30 s): guard heartbeat, timer-down, disk (Linux AND the Windows host drive), hands-on-stale, crash-loop, tip-health, no-progress; starts the overseer under rate limits |
| `watchdog-guard.sh` | Independent second layer: restarts the watchdog when its heartbeat is stale; restores an unparsable watchdog from backup |
| `memguard.py` | Memory guard: below the floor, kill the largest child of a repair turn or gate check (never a unit's main process) |
| `tsc-slot.cjs` | `NODE_OPTIONS=--require` preload: host-wide typecheck slots (gate first), waits for steady free memory |
| `overseer.sh`, `overseer-prompt.md` | The overseer: one bounded headless turn with the runbook (stall patterns 1-12, hard rules, mandatory report with a verdict; a missing verdict is itself an ALERT) |
| `replay-test.py` | Scenario tests of every decision path; must pass before ANY pipeline change is installed (`--bindir <staging>`) |
| `host-preflight.sh` | Phase 0 host readiness (systemd, linger, keepalive, disk lines, tmpfs, memory, model smoke turn, Praxis, replay-test) |
| `systemd/PREFIX-*.{service,timer}`, `install-units.sh` | Unit templates (repair wake 60 s, watchdog 30 s, guard 60 s, overseer hourly, `lane@` stacks with memory caps, boot recovery) rendered with the run's root and prefix |
| `prompts/worker-rules.md`, `prompts/review-rules.md`, `owner-rules.example.md`, `pipeline.example.json` | Writer and reviewer prompts with the owner-rules slot; the config every script reads |

The project-specific drivers (lane stack script, fixture kit, the gate's test runner invocation, the recheck
runner) are written per site against these modules; the MVPVU drivers that produced the rules are recorded in the
incident ledger, not shipped.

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
| Install | copy the template to `<root>/bin`, write `<root>/pipeline.json`, run `bin/install-units.sh <root> <prefix> ...` |
| Preflight | `bin/host-preflight.sh` (all PASS) |
| Status | `python3 bin/pipeline_core.py --root <root> status`; `tail shared/watchdog.log shared/overseer.log` |
| Pause writers | `touch shared/repair-paused` |
| Overseer now | `systemctl --user start <prefix>-overseer.service` |
| Stop | `systemctl --user disable --now <prefix>-{repair,watchdog,guard,overseer}.timer`, then stop `lane@N` |
