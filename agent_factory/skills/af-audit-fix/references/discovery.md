# Discovery: the initial audit and smoke pass

Discovery turns the inventory into verdicts as fast as the harness allows. It starts only after Phase 0 passed
(`phase0-harness-and-fixtures.md`). SKILL.md has the ledger mechanics (preparation plans, page-visit batches,
`record-batch`, equivalent profiles, identity probe/provisioner); this file is the operational lessons.

## What went wrong, what we do now

| What went wrong | What we do now |
|---|---|
| One serial interactive agent (or one Codex turn at a time) measured ~5 cases/h: about a week for 1,700 checks | Parallel audit lanes (3-4 on a 24 GB host), each a durable systemd timer doing ONE bounded turn per wake on its own disposable stack. Checks merged into units ranked by traffic, desktop before mobile, up to 5 checks per turn |
| An interactive coordinator ended its turn and the background work died with it; jobs under tmux/nohup/setsid or a subagent died on disconnect | Everything long-running is a `systemd-run --user` unit or a timer (see durable-local-runner.md); a subagent never owns a long job |
| An 8.4 h silent stall: every process "running", zero verdicts (APIs had stopped listening under memory pressure) | Watchdog wires check evidence, not process liveness: API health and listener per lane, verdict rate per lane, stall, memory, disk, timer-down, guard heartbeat; remedies restart a lane at most 3 times per hour, then pause it and alert |
| 29% of early turns produced nothing usable (wrong role names, a redaction rejecting a whole verdict, 8 min lost on a dead route) | The runner sets role, sport and viewport from the scenario; secrets are stripped but the verdict kept; a dead route is capped at 3 minutes and its attempt refunded |
| Verdicts rejected by the ledger looped (a route that was not a path) | The supervisor normalizes routes; a `route-rejected` wire catches the next ledger-shape mismatch at the first repeat |
| False stall alarms (a brand-new lane measured from run start; a paused lane counted as idle); 5 of 7 escalation agents found nothing | Idle clocks start at the lane's start or resume, exclude paused time and timed waits; alarms are mode-aware (audit-rate alarms are off once the audit drained and the run is repair-only) |
| A cheap model on every unit needed a stronger rerun every time (3 of 3) | Route by measured yield: a cheap model only for units where its verdicts hold, with a stronger model second look on anything that is not a clean pass |
| The last 7 checks deadlocked (lanes deferred on memory while repair-only waited for zero pending) | Audit tail mode: the last few checks run on one lane while the others stop, and repair-only starts when nothing claimable remains |
| The previous run's state directory was deleted, so its evidence was gone | Keep the run root until the final summary is accepted; evidence and ledger references are never cleaned by a worktree reaper |

## Shape of the discovery run

1. `af_audit_fix init --require-readiness`, then `record-readiness` (Phase 0). Register in bulk.
2. Preparation plans for every outstanding scenario (SKILL.md), grouped by page, role, variant, viewport, fixture.
3. Lanes: one timer per lane, one bounded turn per wake, one browser context per page visit closing every
   compatible check, `record-batch` at the end of each turn. The supervisor, not the model, submits verdicts and
   writes the checkpoint, so a killed turn resumes.
4. Smoke pass first when configured (`audit_smoke_pass`): primary behavior of every scenario, then the full audit.
5. A failure is recorded once with evidence and written to `fix-handoff/<case>.json`; the repair loop
   (`repair-loop.md`) starts on it right away, in parallel with discovery, bounded by the memory balancer.
6. When nothing claimable remains, the balancer enters REPAIR-ONLY mode by itself: audit lanes stop (data kept),
   writers go to the memory-allowed maximum, extra stacks become recheck stacks. `balancer --resume-audit` (or new
   pending audit work) brings the lanes back.

## Throughput numbers worth knowing

From the 2026-11-28 run on a 24 GB WSL host: 1,729 of 1,733 sub-checks had verdicts about 26 hours after the lanes started (3-4 lanes); the last 4 waited on held prerequisites (container socket, a deleted admin fixture, payment flags, a live media server) for another 14 hours until they were provisioned by hand, which is why those are Phase 0 items now; 2 of 1,733
ended blocked once self-provisioning and the readiness work were in place, against 40%+ blocked in earlier runs.
