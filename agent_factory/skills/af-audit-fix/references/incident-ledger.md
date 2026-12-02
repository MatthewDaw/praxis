# Incident ledger

One row per distinct problem that slowed, blocked or killed an audit run, from the first site audits (Oct 2026)
through the 2026-12-01 final pass. Every row names where the fix lives NOW and what enforces it. A fix that lived only in
one run's `bin/`, in an operator's hands or in a memory note does not count; those were ported here.

Sources: S1 = Oct 28-Nov 10 release and e2e audits; S2 = Nov 16-20 factory builds and parity audit; S3 = Nov 21
overnight audit (772 scenarios); S4 = Nov 24 permissions workflow; S5 = Nov 25 durable Codex audit (`993b78598d2c`);
S6 = the 2026-11-28 run (`mvpvu-audit-1128`: ops-notes, repair-review, overseer and watchdog logs, decisions).
S7 = 2026-12-01, the same run's final-pass sweep.

Where: `P0` phase0-harness-and-fixtures.md, `DIS` discovery.md, `RL` repair-loop.md, `RV` review-and-verification.md,
`FP` final-pass-and-close.md, `DLR` durable-local-runner.md, `SK` SKILL.md, `T/<file>` durable-runner-template file,
`PX` Praxis `agent_factory/af_audit_fix.py`.
Enforced by: `RT:<scenario>` replay-test scenario (run in CI by `tests/test_af_audit_fix_runner_template.py`; the
reusable-kit scenarios live in `replay_kit_scenarios.py` against `fake_project.py`), `KT:<test>` a test in
`tests/test_af_audit_fix_runner_kit.py`, `CI:<test>` a test in `tests/test_af_audit_fix_runner_template.py`,
`PX:<test>` a test in `tests/test_af_audit_fix.py`, `PF` a `host-preflight.sh` check, `RG` the Praxis readiness
gate, `RB` overseer runbook pattern, `DOC` written rule only (a judgment the agent applies; no mechanical check is
possible or one would be wrong).

## Harness, fixtures and prerequisites

| # | Symptom | When | Root cause | Permanent fix | Where | Enforced by |
|---|---|---|---|---|---|---|
| 1 | 40%+ of scenarios blocked in earlier runs; 51 blocked (29 with no reason) | S3, S5 | No owned fixtures or identities; the model gave up on missing data | Phase 0 is mandatory; discovery verdicts refused until readiness recorded | P0, PX `record_readiness` | RG, PX:test_readiness_gate_blocks_discovery_until_phase0 |
| 2 | Model would not create a test user or record ("does not exist" -> blocked) | S3, S6 | Prompt allowed blocked for missing data | Self-provisioning rule; blocked only for an explicit external list; refused blocks requeue with "provision and retry"; second block = one prerequisite group | P0, DIS | DOC + supervisor rule (P0 "Run-time fixture discipline") |
| 3 | Agent seeded an unrequested foreign org and users into the shared stack | S1 | Isolation fixtures created on the developer's stack without saying so | Fixtures only in run-owned tenants on disposable lane stacks; cleanup ledger per verdict | P0, SK | PX cleanup field required on every verdict |
| 4 | Paid feature seeded free: no identity ever saw the paywall/checkout | S6 | Seed removed an entitlement globally | Bundles hold both entitled and unentitled identities | P0 checklist 1 | RG (bundle notes + smoke per role) |
| 5 | Fixture account deleted / password changed by a check or agent | S3, S6 | Shared credentials mutated | Identity probe each batch, idempotent provisioner, never change shared logins, throwaway records for destructive checks | P0, SK (identity probe) | RG revision + probe |
| 6 | Credentials or a review account not usable by the agent (no password; authorization unclear) | S1, S4 | Credentials not provisioned or not explicitly authorized | Phase 0 identities for every role, probed; authorization stated in the run setup | P0 | RG |
| 7 | Every game a shared fixture id with no record ("isn't available") | S2, S3 | Seed used fake ids | Bundles verified through the UI, not by id | P0 | RG probe |
| 8 | Permission matrix stuck at ~2,900 findings, ~1,160 were 404s from missing world data | S4 | Persona/test-world gaps | Bundle per feature area incl. competitions, brackets, downloads, analytics entitlement | P0 checklist 2 | RG |
| 9 | Sample media missing; ~60-80 media checks held | S6 | Assets not in the repo | Media bundle per variant, seeded and played | P0 checklist 4 | RG |
| 10 | Mock checkout URL mismatched origin; new required form question broke fixture registration | S6 | Bundle never verified through the app | Probe opens the page that must show the fixture | P0 | RG |
| 11 | Stripe/payment, container socket, live media, writable source, maps key discovered mid-run; 7 checks held, hand-unblocked over ~14 h | S6 | Not in any checklist | Checklist items 3, 6, 7; per-lane provisioning | P0 | RG (`missing` bundles must list affected cases) |
| 12 | Owner's real sandbox key refused by a mock-only preload | S6 | Two payment modes, one guard | Phase 0 decides mock vs sandbox per lane up front | P0 checklist 3 | DOC |
| 13 | Ledger registration crawled at ~13 cases/min | S6 | POST /insights rate limit, one call per case | `init` writes cases in bulk via `/insights/batch` | PX `init` | PX:test_init_registers_cases_in_bulk_and_resumes |
| 14 | Agent's dev server rejected by the API as a foreign origin | S4 | Allowlist covered one port | Lane stacks configure the API origin for their own web port | P0 checklist 6 | RG smoke per role |
| 15 | Missing tooling in fresh worktrees (deps, native builds, browser version) | S1, S2 | Worktrees without install | Tooling per worktree in Phase 0; preflight smoke turn | P0 checklist 7 | PF (model smoke + replay-test) |
| 16 | Time-window and rate limits treated as blockers (scoring window, sign-ups per address) | S6 | Product limits unknown to workers | Written as workarounds in FIXTURES.md | P0 checklist 5 | DOC |
| 17 | Blocked rate spiking unnoticed | S6 | No rate check | Auto-pause at >5% blocked of the last 40 verdicts | P0 | DOC (supervisor rule) |

## Discovery and lanes

| # | Symptom | When | Root cause | Permanent fix | Where | Enforced by |
|---|---|---|---|---|---|---|
| 18 | Interactive Codex/agent audit ~5 cases/h, a week for the inventory | S5, S6 | Interactive loop, full config load, one stack | Durable lanes, one bounded turn per wake, unit batching | DLR, DIS | DOC |
| 19 | Audit stopped on its own (agent ended its turn) at 713/721 | S3 | Interactive agent | Timers, never an interactive session | DLR | PF (timers enabled) |
| 20 | Durable launchd audit kept running unnoticed on an old pinned build, spending tokens | S5 | No run registry; template drift | Pin changes only by a new run; stop table; final summary lists units to disable | DLR | DOC |
| 21 | 29% of early turns unusable (role names, whole-verdict redaction, dead routes) | S6 | Runner trusted the model for tuple fields | Runner sets role/sport/viewport, strips secrets keeping the verdict, caps dead routes at 3 min with refund | DIS | PX (tuple fields validated against the scenario) |
| 22 | Ledger rejected verdicts (route not a path); 4 lanes looped | S6 | Shape mismatch | Supervisor normalizes; route-rejected wire | DIS | PX:test_wrong_origin_and_expanded_role_sport_viewport_rejected |
| 23 | Cheap model on every unit needed a rerun 3/3 | S6 | Model routing by cost, not yield | Route by measured yield; stronger second look on non-pass | DIS | DOC |
| 24 | Last 7 checks deadlocked against repair-only | S6 | Two waits on each other | Audit tail mode; repair-only when nothing claimable | DIS | DOC (balancer rule) |
| 25 | Wrong-branch audit produced a wrong gap list | S2 | Audit read a stale checkout | Pinned build identity on every verdict; drift refused | SK | PX:test_build_drift_and_evidence_hash_required |
| 26 | Owner had to ask "how is progress" ~60 times; status said healthy while nothing landed for 70 min | S1-S6 | Pull-only, liveness from unit state | Evidence-based status lines, hourly snapshot, overseer reports, progress answer recipe | FP, T/pipeline_core.py status | RT:sc_completion_guard (status/summary paths) + DOC |
| 27 | Alarms firing on purpose-stopped lanes (0.0/h audit rate in repair-only) | S6 | Mode-unaware alarm | Alarms are mode-aware | DIS | DOC |
| 28 | New lane measured "no verdict for 640 min" from run start; 5 of 7 escalations false | S6 | Idle clock origin | Clock starts at lane start/resume; timed waits hold it | DIS, T/watchdog_wires.py | RT:sc_no_progress |

## Process durability, memory, disk

| # | Symptom | When | Root cause | Permanent fix | Where | Enforced by |
|---|---|---|---|---|---|---|
| 29 | Jobs died with their session (tmux, nohup, setsid, held ssh over Tailscale, subagent children) | S2, S4, S6 | Not supervised by systemd | systemd user units/timers only; linger | DLR, T/systemd | PF (systemd init, linger, timers) |
| 30 | WSL idle-suspended; everything (Praxis too) stopped | S6 and earlier | No keepalive | Windows keepalive task (boot + every 5 min, never stop on idle/battery) | DLR | PF (keepalive task check) |
| 31 | Keepalive task with stop-on-idle killed the server | S6 | Task setting | Same rule, checked | DLR | PF |
| 32 | 8.4-hour silent stall, all processes "running", 0 verdicts | S6 | APIs stopped listening; liveness by process | Evidence wires (API health, listener, verdict rate), no-progress, guard heartbeat | T/watchdog_wires.py, DLR | RT:sc_no_progress |
| 33 | Watchdog itself could die or be broken by an agent edit | S6 | Single layer | Guard <-> watchdog heartbeats; unparsable watchdog restored from backup | T/watchdog-guard.sh | PF (timers) + script |
| 34 | Supervision timers went down | S6 | Timers stopped | timer-down wire | T/watchdog_wires.py, T/watchdog_wires.py `one_pass` timer-down | RT:sc_watchdog_one_pass_wires |
| 35 | Host MemAvailable 465 MB; 46 kernel OOM kills; lanes and turns died | S6 | 24 GB no swap, unbounded concurrency | MemoryMax per unit, writer count by memory, memguard, sustained-sample rule | DLR, T/pipeline_core.py, T/memguard.py | RT:sc_writers_by_memory |
| 36 | 11 of 25 repair turns OOM-killed by tsc; attempts charged | S6 | Cap below tsc peak, OOMPolicy=stop | Turn cap above the peak, OOMPolicy=continue, refunds for infra | RL, DLR | DOC (unit template values) |
| 37 | Concurrent typechecks drove memory to the floor; memguard killed the gate's tsc 14-30x/day | S6, S2 (1% CPU starvation under a 1 GB cap) | No serialization | `tsc-slot.cjs` host slots, gate priority, steady-memory wait | T/tsc-slot.cjs | RT:sc_tsc_slot |
| 38 | Raising writers 6 -> 7 dropped memory under the floor in 7 min | S6 | Headroom | Max stays where measured; overseer may not raise it | DLR, T/overseer-prompt.md | RT:sc_writers_by_memory (max) |
| 39 | Mac overloaded (load 118-470, swap full) by ~10 agents each running 7 test workers | S1, S4 | Unbounded test concurrency | Test runner workers capped, one heavy-command queue | DLR | DOC |
| 40 | 5.9 GB of leftovers in tmpfs /tmp ate RAM | S6 | /tmp is RAM | Scratch on disk; preflight checks tmpfs usage | DLR | PF (/tmp tmpfs check) |
| 41 | A 7-hour stuck ffmpeg held memory | S6 | No child time limit | Stuck-child kill by wall time inside pipeline units | DLR | DOC (driver rule) |
| 42 | All repair paused 6 h by a disk line above the real free space | S6 | Line set at 60 GB with 59.6 free; pause treated as expected | Disk wire watches Linux and host drive with lines below free; a pause starts the overseer | T/watchdog_wires.py | RT:sc_disk_wire, PF (disk lines) |
| 43 | Windows C: full -> WSL died (6 h outage); Mac disk full repeatedly; Postgres read-only | S1, S2 | `df` in WSL is not C:; worktree sprawl | Host drive watched; worktree lifecycle (cap 3, reap) | DLR, SK worktree lifecycle | RT:sc_disk_wire, PF |
| 44 | Audit created many worktrees and never deleted them | S5 | No lifecycle | Worktree manifest, cap 3, reap every wake | SK | DOC (repair-queue `reap_lanes`) |
| 45 | Docker VM went read-only and leaked ~94 harness stacks | S1, S3 | Disk pressure; no sweep | Container sweep after container-using turns; disk wire | P0 checklist 3, DLR | DOC |
| 46 | Model login expired; laptop runs stalled for hours; one machine's login rotated the other's token | S2, S4, S6 | Shared refresh token | Long-lived host token in an env file; preflight smoke turn | DLR | PF (model smoke) |
| 47 | First-run dialogs (folder trust, surveys) parked headless workers | S2 | CLI updates add prompts | Pre-accept in the units' config dir; smoke turn proves it | DLR | PF (model smoke) |
| 48 | Usage limits stopped everything; children lost | S2, S3, S6 | No backoff | Shared usage-limit backoff file; not a stall; no attempt charged | DLR, T/watchdog_wires.py | RT:sc_no_progress, RT:sc_overseer_limits |
| 49 | Transient network errors killed several agents at once | S1, S3, S4 | No retry | Bounded turns re-run on the next wake; refunds for infra | DLR | DOC |
| 50 | Pattern kills (`pkill -f`) hit other agents' work; a helper stop killed the API | S1, S3, S4 | Process-group kills | Kill by PID or unit only; memguard never kills a unit's main process | DLR, T/memguard.py, T/overseer-prompt.md, T/memguard.py `pick_victim`, T/lane-stack.sh (stop by PID from state/pids) | RT:sc_memguard_never_kills_a_main_process, RT:sc_lane_stack_hooks; agents' no-pkill rule stays DOC |
| 51 | Windows Update could restart the host overnight | S6 | Update window | Pause updates for the run, with undo | DLR | DOC |
| 52 | Leaked secret in an agent's tool output | S6 | Env printed | Never print env or credential files; redaction on every ledger write; credentials via EnvironmentFile + InaccessiblePaths | DLR, T/overseer-prompt.md, PX | PX:test_discovered_cases_freeze_and_credential_rejection |
| 53 | Heavy journal noise from unrelated failing units | S6 | Shared host | Crash-loop reads only the run's unit prefix | T/watchdog_wires.py, T/watchdog_wires.py `journal_runs` (prefix filter) | RT:sc_watchdog_one_pass_wires |

## Repair loop

| # | Symptom | When | Root cause | Permanent fix | Where | Enforced by |
|---|---|---|---|---|---|---|
| 54 | Repairs ~13/h vs ~20/h discovered; queue ~260 | S6 | 2 writers, gate rejecting 2 in 3 | Parallel writers with file claims; memory-based count; repair-only mode | RL | RT:sc_writers_by_memory |
| 55 | Could-not-reproduce rejected and requeued over and over (181 rejected no-change claims) | S6 | Claims argued at the gate | CNR = passed, closed at once | RL, T/pipeline_core.py | RT:sc_cannot_reproduce_closes, PX:test_cannot_reproduce_counts_as_passed_and_needs_no_fix |
| 56 | In the convergence loop, no-change bounced blind ~14/h | S6 | Reject-and-requeue | Route to a browser recheck on the tip; failure requeues with "reproduces" | RL | RT:sc_no_change_in_loop_goes_to_recheck |
| 57 | 141 of 202 "fixed by unlanded commit" claims named a landed commit; 30-min waits each | S6 | No check of the claim | No-change claims go to recheck on the tip (ancestor check), never a wait | RL | RT:sc_no_change_in_loop_goes_to_recheck |
| 58 | False CNR because the verification stack was broken (API down 9 h) | S6 | `--watch` restart hang | API monitor + gap restart; broken stack reported as infra | RL, T/recheck_runner.py `run_window` (health before and after every window; failures on a broken stack become stalls) | RT:sc_recheck_broken_stack_is_infra |
| 59 | Test-only "fixes" | S6 | Workers avoided product changes | Gate rejects test-only without a no_change_proof | RV, T/pipeline_core.py | RT:sc_gate_mechanical |
| 60 | Wrong fix landed (wrong dialog) | S6 | Nobody ran the real check before landing | Verify first with recheck_evidence | RL, T/pipeline_core.py, T/prompts/worker-rules.md | RT:sc_verify_first |
| 61 | 100 cases "unfixable" after one attempt; silent exhaustion; repeated reruns | S6 | Attempt caps | Convergence rule: no attempt cap; two test-only failures, the same failure twice or a decision asked for without a change go to a HANDS-ON repair; only an explicit product-choice claim (question + recommendation) becomes an owner question | RL, PX `resolve`, T/pipeline_core.py `converge_gate`, `escalate_hands_on`, `product_choice` | RT:sc_convergence_stop, RT:sc_attempt_caps, PX:test_owner_question_only_through_the_convergence_rule |
| 62 | Owner decisions re-litigated by writers and the reviewer | S6 | Decisions only in chat | owner-rules.md injected into both prompts; owner_outdated_assertions | RL, T/owner-rules.example.md, T/prompts, T/landing_gate.py `review_prompt` and `review_fix` ({owner_rules}), T/prompts/worker-rules.md | RT:sc_gate_review_fix_in_place, KT:test_review_prompt_carries_owner_rules_evidence_and_gate_facts |
| 63 | Hands-on repairs and writers collided on the shared stack; hands-on work depended on one session | S6 | No ownership model | Hands-on leases with heartbeat, stack hold, stale release to the pipeline | RL, T/pipeline_core.py | RT:sc_hands_on_stale_release |
| 64 | 90 pending reverts blocked 66 cases; work branch 222 behind | S6 | Upkeep starved; plain rebase aborted | Upkeep alongside the gate; self-healing rebase; rebase drain; 30-min revert drop | RL, RB 6/8 | DOC |
| 65 | Shared-root-cause failures each tried alone (speed cases) | S6 | Per-case repair | Shared-cause fix listing covered cases, then triage sweep | RL, T/prompts/worker-rules.md | RT:sc_triage |
| 66 | Old failures repaired that already passed on the tip | S6 | No recheck before repair | Triage sweep first | RL, T/pipeline_core.py, T/recheck_runner.py `triage` | RT:sc_triage, RT:sc_recheck_memory_sustained_and_triage |
| 67 | Workers forbidden migrations; real fixes could not land | S6 | Over-strict rule | Additive migrations allowed, declared, tested, one at a time | RL, T/landing_gate.py `migration_reasons`, `sql_destructive` (gate.json migrations) | RT:sc_gate_static_rules, KT:test_sql_destructive_allows_additive_and_refuses_the_rest |
| 68 | Speed cases looped without a real change | S6 | Vague target | Owner per-page targets, browser measurement, real product change, two rounds then an owner question | RL, T/prompts/worker-rules.md | DOC |
| 69 | Shared working tree: one commit swept in another agent's half work | S3, S4 | Several agents in one checkout | Per-file claims; each writer commits only its own files | RL, T/landing_gate.py `static_reasons` (commit files must be the writer's declared changed_files) | RT:sc_gate_static_rules; edit-tool claims stay DOC |
| 70 | Operator merged by hand; remote loop did not land | S2 | Loop design (af-build) | Only the gate lands; no hand merges | SK, RL, T/landing_gate.py (`Gate: landing_gate` trailer on every landing commit; `foreign-landings --since`) | RT:sc_gate_conflict_and_foreign_landings |
| 71 | Landed fixes not on the owner's localhost when asked | S6 | No recipe | Merge, migrate, restart API/worker, verify a page | RL | DOC |

## Review and verification

| # | Symptom | When | Root cause | Permanent fix | Where | Enforced by |
|---|---|---|---|---|---|---|
| 72 | Gate ran 0 tests (repo-root vitest) | S6 | Wrong working directory | Run tests in the owning package | RV, T/landing_gate.py `run_check` (cwd = the owning package of gate.json packages) | RT:sc_gate_lands_with_baseline_and_owning_package |
| 73 | Good repairs rejected: bail on older red tests, ANSI/console parsing, `[null]` messages | S6 | Console parsing; bail | JSON reporter, no bail, per-test baseline compare | RV, T/landing_gate.py `run_tests`/`parse_report` (JSON report only, no bail, per-test-id baseline on the tip) | RT:sc_gate_lands_with_baseline_and_owning_package, KT:test_vitest_report_with_null_failure_messages_and_suite_errors |
| 74 | Full suites per candidate (8.5 min) and per merge (7 suites) | S4, S6 | No tiers | Scoped tiers: changed + related tests, typecheck, boot | RV, T/prompts/worker-rules.md, T/landing_gate.py `_dynamic` (changed tests, `related` per touched package, typecheck, boot; never a full suite) | RT:sc_gate_lands_with_baseline_and_owning_package |
| 75 | Infra results charged as attempts (rc 137, no report, uncollected spec) | S6 | Infra not distinguished | Infra re-gated uncharged; runner chosen per test file | RV, T/landing_gate.py `park` (infra_rc, no report, no memory; backoff; charged only after max_infra_parks) | RT:sc_gate_infra_parked_not_charged |
| 76 | Reviewer rejected policy-allowed fixes; vague reasons; multiple rounds | S6 | No owner rules; no fix-in-place | Reviewer prompt with owner rules, named fixable reasons, one review-fix in place | RV, T/prompts/review-rules.md, T/landing_gate.py `review`, `review_fix`, T/prompts/review-rules.md, T/prompts/review-fix.md | RT:sc_gate_review_fix_in_place |
| 77 | Serial gate 98% busy, backlog 3 -> 26 | S6 | One slot | Second memory-gated slot for disjoint packages; slot 2 yields to idle slot 1 | RV, T/landing_gate.py `claim` (gate-slots/<n>.json, disjoint packages, slot 1 priority) and `publish` (landing.lock, clean replay onto a moved tip) | RT:sc_gate_two_slots, KT:test_slot_conflicts_keep_shared_and_unknown_packages_apart |
| 78 | Gate stopped mid-case by a time limit; orphaned edits | S6 | Limit ignored children | Never stop the gate while a child check runs; restart only between cases | RV, RB 5, T/landing_gate.py `run_slot` (SIGTERM ends the loop between cases), T/systemd/PREFIX-gate@.service (KillMode=mixed) | RT:sc_gate_stop_between_cases, RT:sc_install_units_and_deploy_kit |
| 79 | Landed code tsc accepts but the runtime cannot load; 3 h idle waiting for the owner | S4, S6 | Checks did not run the runtime's loader | Boot check in gate and worker rules; tip-health wire; overseer fixes it itself | RV, T/watchdog_wires.py, RB 9, T/landing_gate.py `_dynamic` (per-package `boot` command) | RT:sc_gate_typecheck_and_boot + wire (tip_health_cmd) |
| 80 | Recheck turns stalled and held whole batches | S6 | No per-check stall limit | Stall skip after 6 min; rerun next sweep; second stall unverifiable | RV, T/pipeline_core.py | RT:sc_rounds_cycle |
| 81 | A recheck batch aborted on one low memory poll | S6 | Single sample | 60 s sustained rule | RV, DLR, T/recheck_runner.py `MemWatch` (mem_sustain_s of continuous low readings) | RT:sc_recheck_memory_sustained_and_triage |
| 82 | Split-off child cases sent to recheck alone ("not an inventory scenario") | S6 | Child ids not scenarios | Child verified through its parent; completion guard settles it | RV, T/pipeline_core.py | RT:sc_completion_guard |
| 83 | Recheck stack reuse broke on worktree-relative mock paths | S6 | Absolute paths | Stack-relative config | RV | DOC |
| 84 | Every recheck crashed 40 min after a pipeline edit missed a caller | S6 | Live patching | Crash-loop wire; replay-test before install; staging only | RL, T/watchdog_wires.py, T/replay-test.py | RT:sc_crash_loop, CI runs replay-test |
| 85 | Lane restarts were no-ops for 12 min (`setdefault` evaluated after its argument) | S6 | Bug in a remedy path | Replay-test covers remedy/state paths; crash-loop wire | T/replay-test.py | RT:sc_crash_loop |
| 86 | Probe crashes looked like progress; a gate missing a shard reported green | S4 | Crash not a finding | A check that produced no trustworthy report is infra, never a pass | RV, T/landing_gate.py `run_tests` (rc with no failing test and no report = Infra) | RT:sc_gate_infra_parked_not_charged |
| 87 | Flaky baselines read as failures | S1, S4 | Unknown baseline | Per-test-id baseline compare on the tip, one flake rerun | RV, T/landing_gate.py `_dynamic` (one flake rerun, then the same files on the tip) | RT:sc_gate_regression_proof_and_flake, RT:sc_gate_lands_with_baseline_and_owning_package |
| 88 | Verifier churn from vague citations (171 of 182 cells rejected) | S4 | Vague evidence | Writers cite file:line for every field/route they rely on; reviewer names the missing one | T/prompts, T/prompts/review-rules.md (file:line rule), T/prompts/worker-rules.md | KT:test_review_prompt_carries_owner_rules_evidence_and_gate_facts, RT:sc_gate_review_fix_in_place |

## Final pass and close

| # | Symptom | When | Root cause | Permanent fix | Where | Enforced by |
|---|---|---|---|---|---|---|
| 89 | Final-pass failures recorded but never repaired | S6 | Harvest did not queue | Held failures released into repair after each sweep | FP, T/pipeline_core.py, T/recheck_runner.py `rounds_tick` | RT:sc_rounds_cycle, RT:sc_recheck_rounds_runner |
| 90 | Each landing restarted the pass | S6 | No frozen tip | Sweep on a frozen tip; passes carried; later failure supersedes | FP, T/recheck_runner.py `rounds_tick` | RT:sc_rounds_cycle, RT:sc_later_failure_supersedes_pass, PX:test_pass_carries_across_deployments_and_untouched_neighbors_carry, RT:sc_recheck_rounds_runner |
| 91 | All neighbors re-run every sweep | S6 | No touched-unit rule | One neighbor per touched unit | FP, T/recheck_runner.py `rounds_tick` (touched units from units_file) | RT:sc_rounds_cycle, RT:sc_recheck_rounds_runner |
| 92 | Cases stuck "rechecking"/"landed" after a pass; run never completed | S6 | Recording-path bugs | Pass marks the case repaired/closed in the same step; completion guard lists leftovers | FP | RT:sc_no_change_in_loop_goes_to_recheck, RT:sc_completion_guard |
| 93 | Run declared complete while work remained; later reopened | S6 | Completion by phase, not by case | `completion_blockers()` + Praxis `open_work` guard | FP, PX `advance` | RT:sc_completion_guard, PX:test_completion_guard_refuses_open_work |
| 94 | Overseer disabled at "done" while hands-on work continued | S6 | Shutdown step too early | Overseer timer stays enabled until run-complete.json | FP, T/overseer-prompt.md, T/watchdog_wires.py (`timers` includes overseer; idle only after run-complete.json) | RT:sc_watchdog_one_pass_wires |
| 95 | Converge cases made unverifiable by stalls | S6 | Stall rule applied to all | Converge/hands-on never unverifiable | FP | RT:sc_converge_stall_never_unverifiable |
| 96 | No-progress wire tripped on legitimate waits (hands-on, held, timed) | S6 | Clock rules | Legitimate waits hold the clock | T/watchdog_wires.py | RT:sc_no_progress |
| 97 | Overseer reports had an empty verdict field (32 of 32) | S6 | Report shape not checked | overseer.sh verifies `verdict=<WORD>` and ALERTs when missing | T/overseer.sh, T/overseer.sh | RT:sc_overseer_report_is_verified |
| 98 | Overseer diagnosed a broken tip and asked the owner | S6 | Runbook said ask | Never wait for the owner on pipeline breakage | T/overseer-prompt.md RB 9/10 | DOC |
| 99 | Hourly manual babysitting ("every hour I tell you to check on it") | S6 | No supervisor agent | Hourly overseer + watchdog-triggered starts with rate limits | T/overseer.sh, T/watchdog_wires.py | RT:sc_overseer_limits |
| 100 | Kit drift between Mac mirror and laptop; lost exec bits; `._*` files | S6 | Hand-synced copies | Template in git; install via `install-units.sh`; SYNC list in overseer reports | DLR, T/deploy-kit.sh, T/install-units.sh | RT:sc_install_units_and_deploy_kit, CI:test_scripts_keep_their_exec_bit_and_no_macos_metadata |
| 101 | Undo paths in ops-notes pointing to missing backups | S6 | Backup step skipped | Install discipline: backup, then mv, then the ops-notes line names that backup | RL, T/deploy-kit.sh (backup verified before install; ops-notes line names it with the undo) | RT:sc_install_units_and_deploy_kit |

## Outside this skill (factory builds; recorded so nothing is "known" without a row)

| # | Symptom | When | Why not here | What the operator does |
|---|---|---|---|---|
| 102 | Minimalism judge never converged, blocked 8 tickets | S2 | af-build judge, not the audit pipeline | Capped and waived in the factory; the audit gate's reviewer gets one round (row 76) |
| 103 | Plan dependency cycles and checks bound to wrong tickets | S2, S4 | af-intake-plan / af-build planning | Fix the plan bindings; not an audit concern |
| 104 | Tickets waiting on an owner-only acceptance | S2 | Build acceptance | Park; the audit uses owner questions (row 61) |
| 105 | Sparse-checkout commit failure reported as a handoff | S2 | Factory loop | Fixed in the loop |
| 106 | Nested node wrapper deadlock under a per-worktree lock | S2 | Factory wrapper | Do not nest wrappers |
| 107 | Dead worker sessions not relaunched | S2 | Factory loop | Loop respawn fix |
| 108 | Owner changes lost in a branch consolidation | S3 | Merge practice, not audit | Land through one gate; never hand-merge (row 70) |
| 109 | All lane APIs went down at once once; trigger never found | S6 | Not reproducible | listener-missing remedy restarts; a repeat starts the overseer via no-progress (row 32) |
| 110 | Escalation agent died mid-run with no report | S6 | Not reproducible | overseer.sh ALERTs on a missing report (row 97) |

## Verify-first and regression leases (S7 = 2026-12-01, `mvpvu-audit-1128` final pass)

| # | Symptom | When | Root cause | Permanent fix | Where | Enforced by |
|---|---|---|---|---|---|---|
| 111 | Four hands-on repairs (H1-S-add-event, H2-J-accept-decline-registration, H2-S-exempt-person-archive, H2-U-messages-compose-M) landed after a browser check of the item they repaired, then failed the final-pass sweep, which replays the whole scenario: a disabled Add button never marked the field touched; fixture registrations never appeared (no browser check at all); the restore path was untested; a timing of 1.1-1.7 s on the idle repair stack measured 2.04-2.28 s on a loaded recheck lane against 2 s | S7 | Verify-first checked the changed item, not the recheck's own steps and expected text; timing had no load margin | Verify first, verbatim: replay the handoff's role, viewport, every step and the whole expected text; `recheck_evidence` must match the handoff; timing passes at 75% of the target or less over 3+ loads | RV, RL, T/pipeline_core.py (`recheck_steps`, `Pipeline.verify_first(result, turn_dir, hand)` called by `on_writer_result` with the case's handoff; `verify_timing` margin/loads, `speed_target`), T/prompts/worker-rules.md, T/repair-queue.py, T/landing_gate.py `static_reasons` re-checks the candidate's recheck_evidence before any test | Ported 2026-12-01: RT:sc_verify_first_verbatim, PX:test_repair_prompts_require_verbatim_replay_with_a_timing_margin, RT:sc_gate_static_rules |
| 112 | A failed neighbor check with no lease was reported "already in the repair pipeline (new/None)" and never repaired | S7 | A missing lease read as state `new` | A missing lease is fresh and always queued; a failing neighbor always produces a lease as a suspected regression of its unit's landed repairs | RL, T/pipeline_core.py (`Pipeline.in_pipeline`: no lease is never in the pipeline; `_requeue_final` gives a fresh case a `regression` + `converge` lease, adds it to tracked-cases.json, logs `regression-lease`; `record_verdict`/`final_failed` carry the failing result into its handoff), T/recheck_runner.py (failing neighbors in normal batches and sweeps) | Ported 2026-12-01: RT:sc_missing_lease_is_queued, RT:sc_recheck_normal_hold_release_and_neighbors, RT:sc_recheck_rounds_runner |
| 113 | H2-U-messages-compose-M failed at 2.04-2.28 s against the scenario's generic 2 s budget although the owner's messages target is 2.5 s; the checker also judged absence on pages still loading and searched only the scenario's page for a control that lives elsewhere | S7 | The checker prompt had no per-page speed targets, no settled-page rule and no rule to look where a control lives | Checker rules: judge speed against the operator's per-page targets (`pipeline.json` `speed_targets`), read only a settled page before recording absence, follow the app's navigation to where a control lives before calling it absent; a speed failure whose every measured load is within the page target is re-judged as passed from its existing evidence | RV, T/prompts/checker-rules.md (`checker_rules()`, `Pipeline.checker_rules`, rendered into T/audit-supervisor.py `audit_prompt` from its `SPEED_TARGETS`), T/pipeline_core.py `Pipeline.rejudge_speed_pass` (CLI `rejudge-speed CASE --loads ...`) | RT:sc_rejudge_speed_pass, RT:sc_checker_rules, PX:test_checker_prompt_carries_settled_page_source_location_and_speed_target_rules |
| 114 | The owner ruled that an audit expectation does not apply ("reset links stay single-use; the two-tab step doesn't apply"), but the ledger could only close the case as a pass or an owner question | S7 | No resolution kind for an owner decision | `resolve` kind `owner_accepted` {decision, date}: closes the case as passed-by-decision, listed separately (status `owner_accepted`, run `accepted_by_owner`, its own report section) | PX `resolve`, FP | PX:test_owner_accepted_closes_as_passed_by_decision_and_shows_separately |
| 115 | Convergence stops asked the owner about cases that only needed a person to look (two test-only attempts; a writer asking "which is right?" with no change and no recommendation) | S7 | Every repeat became an owner question | Two test-only failures, the same failure twice, or a decision asked for without a change go to a hands-on repair (handson-queue.jsonl); an owner question needs an explicit product-choice claim with a recommendation | RL, T/pipeline_core.py (`converge_gate`, `escalate_hands_on`, `product_choice`, `on_writer_result`), T/prompts/worker-rules.md | RT:sc_convergence_stop |
| 116 | Hands-on with no coordinator loops: H3-B-job-retry-cancel--s3 went hands-on after the same failure twice, nobody heartbeat, the hands-on-stale wire released it as a plain converge case 30 min later, the writer failed the same way, and it went hands-on again; it cycled 3+ times from 07:39 to 10:00 and alone held the round-5 fix phase. The hands-on queue row still read "Owner question: ... does the audit expectation still hold" although owner questions were withdrawn for convergence stops | 2026-12-02 (S7) | Hands-on assumed a coordinator would always be running; the stale wire had only one exit (plain converge), so the loop had no bound | No coordinator heartbeat 5 min after the case went hands-on -> the pipeline dispatches a dedicated hands-on writer turn (same unit limits and typecheck slots as a repair turn) that keeps the heartbeat, reads the WIP refs and both failure signatures, replays the recheck verbatim and hands back through the normal gate; a stale release after it retries hands-on once, then parks the case for the next sweep's browser recheck; at most 2 automatic turns per fix phase and a 60-min cap; the queue row is a hands-on handoff note | RL, T/pipeline_core.py (`hands_on_auto` config, `coordinator_age`, `handson_clock`, `handson_decision`, `handson_tick`, `start_auto_handson`, `auto_handson_turn_end`, `park_hands_on`, `retry_hands_on`, `handson_prompt`, `release_stale_hands_on` actions, `escalate_hands_on` detail; CLI `handson-plan`), T/prompts/handson-turn.md, T/watchdog_wires.py (hands-on-cap) | RT:sc_hands_on_auto_dispatch, RT:sc_hands_on_auto_stale_retry_then_park, RT:sc_hands_on_fix_phase_cap |
