# Doctor (required for every unattended run)

Every unattended run (af-audit-fix, af-build on the remote host, af-clean over a large repo, a debt or cleanup campaign) gets ONE
AI fixer, the doctor, installed and enabled by default. The owner never configures it again: the template, the units and the
rules live in `durable-runner-template/` (`doctor.template.sh`, `doctor-prompt.template.md`, `doctor_kit.py`, `systemd/PREFIX-doctor.*`).

## What it does, every run

It asks three questions and, for every "yes", builds the fix itself, fully, in the same run (it does not just report):

1. **Is it not running?** Crashed or failed units, a stale heartbeat, parked or stuck items, crash-looping turns, nothing landed for an hour.
2. **Is it not running as fast as it normally does?** Landings and chunks per hour, turn and gate durations, revert rate, concurrency
   used versus allowed, idle lanes and slots, compared with the recent past (its previous runs are in its header). Where the run has a
   driver `efficiency` command (every campaign), running it is REQUIRED and every FLAG it prints is acted on in the same run: fixed, or one
   line in `doctor.log` saying why it is not waste (see "Efficiency analysis" below).
3. **Is there a clear source of waste?** Found from first principles, not from a checklist: measure where wall-clock time and cost
   actually go (per-turn and per-gate durations, wait and idle time, tokens per landed change) and challenge each big or frequent step:
   skip, cache, share, batch, parallelize, make cheaper, or do once. The known patterns in the prompt (per-chunk base re-runs that
   should be cached per sha, gates heavier than the risk, tiny chunks, serial ordering, perfection gates, RAM `/tmp` junk, dev
   servers where a built app would do, retry loops, activity-based watchers, full `node_modules` copies, duplicate media) are
   calibration examples ONLY; a run that only re-checks them has not answered the question. A new kind of waste is appended to the
   prompt's example list and to the lessons ledger. The `efficiency` FLAGs are acted on FIRST, in addition to this hunt, never instead of it.

It judges by **outcomes** (landed shas, metric deltas, items changing state), never by activity: turns running, timers firing and
logs growing are not progress. `OK` means work landed since the last run, pace is normal and no waste was found; `FIXED` and
`STUCK` (a problem it could not fix, with what it tried) are the other verdicts, appended to `doctor/doctor.log`.

## Parked work and true completion (row 169)

When parked areas with unresolved follow-up families hold the final gate, fix that blocker first. The doctor may transfer
those families into the audit consolidation queue using `campaign_core.export_parked_followups`; see [debt-campaign.md](debt-campaign.md).
Require a known idle job census, a clean retained source branch and durable idempotent queue export before closing source ownership.
The area remains parked and settled so final gate, merge and resume proceed. Every exported row remains required: the follow-up
worker performs the actual centralization with working code and evidence. The audit completion guard requires done status, a landed
SHA on the current landing branch and readable nonempty evidence. The retained `deferred_followups` census still blocks close if
queue rows disappear or are made optional. Preserve proven active recovery-helper lanes and their host jobs across resume using
`recovery_lane_handoff`; release unused lanes, and refuse unknown ownership. Parking, deferral or a spent budget never proves that work complete.

## Efficiency analysis and the missed-speed-up rule (row 138)

The doctor must not be the only place speed-ups are found. A campaign driver ships `efficiency` (template `efficiency.py`; `campaign.py efficiency
[--window 6h --window 24h] [--json|--flags-only]`): per item and per chunk kind (dead-code, clones, structure, conventions, area, follow-up) it reports
turns, total and average minutes, the outcome mix, minutes per landed change, revert and failure rate with the top causes (parsed from result.json and the
ledger), time to the first failing gate versus total gate time, idle capacity (slots allowed by memory versus used, while work waited), overlap conflicts,
the base-cache hit rate and tokens per landed change by role, and derives FLAG lines, each with a fix category:

| FLAG | fires when | fix category |
| --- | --- | --- |
| NONLANDING | a kind has >= 3 turns and >= 50% of them did not land | selection / gate / scope |
| SLOW_LANDING | minutes per landing > 2x the median kind | scope / gate |
| LONG_TURN | the average turn is over 45 min | turn cap / split |
| UNUSED_CAPACITY | memory allowed more turns than ran while work waited | concurrency |
| GATE_ORDER | an expensive gate ran before a cheap one that then failed or never ran | gate order |
| REPEATED_REVERT | the same revert reason, or cause class, repeats | selection / prompt / infrastructure |
| BASE_CACHE | hit rate < 30% with >= 5 gates | cache |
| OVERLAP | concurrent chunks held overlapping files, or ticks held work back on overlap | disjoint targets |
| NO_LANDING | >= 90 turn-minutes and nothing landed | find the cause |
| GATE_SETUP | a gate wrapper failed before any compiler or test ran (row 139) | infrastructure / command validation |
| GATE_CWD | an npm gate ran above its package.json, before execution (row 139) | command cwd |
| REPLAY_SELECTION | a paired replay omitted required differing test identities (row 139) | selection preflight |
| QUEUED_SCOPE | an overlap wait comes only from future follow-up anchors (row 139) | active scope |
| ORPHAN_GATE | a capped model released an item while its host gates still run (row 139) | retain job ownership |
| DEADLOCK | fresh ready=0/running=0 planner blocked by parked unresolved dependencies (row 169) | durable audit handoff |

The doctor prompt REQUIRES running it (questions 2 and 3) and acting on every FLAG: a fix, or a one-line reason in `doctor.log` ("why this is not
waste"); the entry carries a `flags:` line and `doctor.template.sh` appends `flags: MISSING` when open flags were not answered. THE RULE: if the owner
or the coordinator ever finds an obvious speed-up the doctor missed, that counts as a doctor failure; the doctor fixes it and adds a new FLAG rule for it to
`efficiency.py` (with a test), through the normal safe install, so the same kind of waste is caught automatically next time.

## Make it permanent (row 140)

Fixes the doctor makes inside one run die with that run unless they reach Praxis. So the prompt has a "Make it permanent" step: after EVERY generic fix
(scheduling, concurrency, gates, caching, efficiency flags, watchdog rules, prompts, lessons about running jobs in parallel) the doctor ports the generic
version into its own Praxis worktree (`doctor.json` `praxis_worktree`, default `~/praxis-doctor`, branch `doctor/ports` tracking origin/main):

1. the template code (`campaign_core.py`, `efficiency.py`, `gate_order.py`, `gate_compare.py`, `base_cache.py`, the doctor files themselves ...);
2. the docs (`debt-campaign.md`, `doctor-required.md`, `SKILL.md` when the phase order changes) and a new `incident-ledger.md` row;
3. a replay scenario that FAILS on the old template and passes on the new;
4. it runs `replay-test.py` (must end `PASS`) and commits on `doctor/ports`. It NEVER pushes: the doctor's unit hides `~/.ssh`.

What counts as generic: no project paths, hostnames, names or secrets; every value an env var, config key or argument with a neutral default; useful to a run on a
different codebase. Project-only repairs are not ported; the entry says `praxis: nothing generic`. Every doctor.log entry therefore carries
`praxis: <commit sha | nothing generic>`, and `doctor.template.sh` appends `praxis: MISSING` to a FIXED entry without one (same mechanism as `flags: MISSING`).

**The sync unit (`PREFIX-praxis-sync.service` + `.timer`, script `praxis-sync.template.sh`, installed to `<root>/doctor/praxis-sync.sh`)** is the push half and runs
OUTSIDE the doctor's sandbox (no `InaccessiblePaths` for `~/.ssh`), every 30 minutes. Each run: fetch origin; rebase `doctor/ports` onto origin/main; re-run the Praxis replay
test; if it passes and there are commits, push `doctor/ports` to origin/main as a FAST-FORWARD (never `--force`) and `git pull --ff-only` the live Praxis checkout
(`PRAXIS_SERVER`), skipping that pull with the reason logged when local edits would conflict with the incoming files. A rebase conflict, a failing test or a rejected push pushes
nothing and writes `shared/doctor-trigger.json` (kind `praxis-sync`) so the next doctor run fixes it first. A dirty doctor worktree (a port in progress) is skipped.
Everything is logged to `<root>/doctor/praxis-sync.log`. Other checkouts of Praxis (the coordinator's machine) are pulled by the coordinator, not by the doctor or the sync.
One-time setup per host: `git -C <praxis checkout> worktree add -b doctor/ports ~/praxis-doctor origin/main && git -C ~/praxis-doctor branch --set-upstream-to=origin/main`.
`install-units.sh` renders and enables the sync timer with the doctor (`NO_PRAXIS_SYNC=1` opts out; the script skips cleanly until the worktree exists).
Replay: `sc_doctor_template`, `sc_doctor_flags_missing_praxis_line` (runs the template doctor.sh with a fake model), `sc_praxis_sync` (throwaway origin: push, no-op, failing test, rebase conflict, dirty worktree, live-checkout clash).

## Authority and limits

Full authority to edit pipeline code, prompts and config, land ready work behind its gates, split or re-queue items, restart units,
clean regenerable junk and finish a stuck item itself. Hard limits: never push git (the one exception is committing, never pushing, in the Praxis doctor worktree), never delete data, branches or audit evidence,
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

## Frozen-sweep preparation (row 172)

Do not serialize repair preparation behind the last sweep window when memory permits concurrent work. Enable
`stream_sweep_failures` for the generic runner; publish only healthy-window verdicts, preserve the frozen landing tip and every
owner pause, and reserve projected memory for extra stacks before admitting either stacks or writers. The generic template
already carries passes without an automatic resample marker; affected neighbors still run. See [final-pass-and-close.md](final-pass-and-close.md).

## Registered helper waits (row 173)

An independent helper's `live_jobs` receipt objects must normalize to canonical exact `wait_for_jobs` units before model
continuation admission. Use the generic `campaign_core.normalize_wait_checkpoint` seam: retain active/unknown ownership,
validate registered source/turn identity, keep source drift blocked, preserve the original checkpoint by hash and wake only
on changed observations. Definite job exit ends a model wait, never proves a gate passed or a required family complete.
See [debt-campaign.md](debt-campaign.md).


For the final remaining families, prefer one explicit union batch when repeated cold setup dominates. Preserve positive
current-base characterization before each production migration, all required critical coverage, the family-to-receipt mapping
and the original exhausted history/budgets. Combine setup and exact-source execution only; required work still needs real shared
production code, migrated callers, old copies removed and normal formal gates. See [debt-campaign.md](debt-campaign.md).


When `FLAG BROWSER_SERIAL` reports a large collected final suite on one worker, use disjoint spec-file shards on authorized,
independent exact-source lanes with the final-browser helper. Preserve gate order, memory admission, registered ownership and
full listed identity union; a complete census is only input to the normal regression/positive checks. Protect coordinator-owned
extra lanes from admission, idle reaping and resume until authoritative settlement. Never rerun an already valid full gate.


If ready integration work waits behind a frozen sweep, separate its isolated aggregate preparation from publication. After
final/merge and verified producer readiness, preparation and exact-source gates may launch while sweep windows remain active.
Wait for the locked fix/no-live-window boundary only when the gated aggregate is actually ready to publish; acquire a short
owned hold there, preserve foreign holds, and require the normal landing-tip CAS. The generic pure contracts are in
`integration_core.py`; project-specific obligation/receipt validation remains in the adapter. A service client error permits
ownership rollback only after authoritative inactive owner plus known empty owned-job census.


When frozen-sweep preparation is producing a gate backlog, consider the separate explicit `stream-sweep-gates.json` opt-in.
Admit only a current-round handled failure with matching failed handoff/build/run, final-pass candidate lease and no later
landing, while all live windows prove independently pinned run config, served build and clean detached source. Unknown facts,
owner pause or insufficient gate/headroom/warming reserve keep admission held. Use normal isolated gates, locks/CAS and compiler
floors; advance only the landing branch, retain frozen sweep evidence, and require a real pass on the next sweep. See
[final-pass-and-close.md](final-pass-and-close.md).


A ready inactive helper whose reservation was removed by resume can reacquire only its retained exact lane: use the actual
nonblocking audit lane lock, then verify original owner marker, full source/readiness/required-ID proof, empty selected window,
inactive audit worker/supervisor and (when unreserved) inactive stack. Preserve other owners and original absent-file history.
Busy/unknown ownership is a typed wait75 retried read-only, not a model restart or permanent launch failure; foreign/unready
ownership is refused. `lane_handoff.py` supplies the neutral fact/lock contract and the recheck runner shares that lock.


Formal unit content reuse after an explicitly authorized test-only correction uses `unit_content.py` and `unit_content_runner.py`. Require the exact committed diff to equal the complete explicit existing-test allowlist, identical production/config/lock content, recorded relevant semantic environment and complete full-file discovery. Seal authentic original raw reports, or complete normalized reports backed by every exact-source/content/config per-file cache entry. Preserve genuine original failed/skipped/collection-error files and duplicate occurrence evidence explicitly; missing/unknown file coverage holds. Every changed file must execute fresh inside the registered active formal unit job, on clean exact source, with its explicit required positive count. Never import isolated diagnostic passes or turn reused results into a live paired replay. Exact reviewed one-to-one title aliases may account for title-only restoration; never infer aliases. The composite declares source `content-reused`, retains old SHA/report hashes, failures and nonpositive/file-error history, and records only changed files as newly executed. Old ambient environment that was not recorded must be stated explicitly; an owner may accept the retained registered driver/config and fixed semantic environment as the narrow authority, with all known relevant differences refused. Normal correction/replay budgets and final obligations still apply.


## Page-data lifetime across navigation (row 179)

A readiness tracker must keep ordinary current-document JSON, scripts, styles and document requests pending until actual request completion; response headers, elapsed age and stable headings do not complete them. Explicit event-stream responses may cease blocking once identified. A real full main-document replacement may leave abandoned old requests without a finish/failure event. Use the neutral origin-configurable `durable-runner-template/page_data_readiness.mjs` binding: record incoming main-navigation request order, then reconcile only on Page DOMContentLoaded with that recorded request boundary. Remove only older pending lifetimes, retaining the incoming document and all newer data/code. Failed/aborted navigation, SPA URL changes and subframe lifecycle events cannot authenticate that boundary. Do not clear all pending requests on framenavigated, age-expire data or relax readiness deadlines/landmarks.

Before adopting a repair, retain the original failed raw network/trace evidence, reproduce old FAIL/new PASS with the identical lifecycle contract, and run positive tests for slow JSON, headers, parallel failures, full replacement, new JSON/scripts, abort, SPA, subframe and same-URL reload. The generic replay executes actual Node contracts against frozen old and repaired bindings. Browser event-order diagnosis still needs actual browser proof and normal exact-final-source gate confirmation in the project adapter; isolated contracts never pass a failed deployed receipt, reset a budget or complete a required queue row. Wire the helper into the project's real fixture and include its positive contracts and affected browser flows in the final union.


## Published early source admits isolated integration (row 182)

A producer with complete exact-source production, characterization, obligation-census and gate proofs, clean source, authoritative inactive owner and empty owned-job census may begin isolated aggregate preparation/gates before the full final browser closes. The alternative transition must come from `integration_core.read_published_preparation(root, unit_state)`: it imports the configured `early_audit.validate(source=True)` and obligation validator, requires actual cheap-tier receipts/clean immutable source/landing ancestry, exact registered active normal final parent and owned turn, required source-bound final queue ownership, and the durable normal-CAS publication receipt with every configured publication lock. Hash the marker/receipt in the request. Missing, stale, unknown or model-declared facts hold read-only; no sweep hold is acquired at preparation launch. This is an optional validated early_snapshot argument to preparation_admission; it never replaces producer readiness.

The early source remains explicitly pending full final validation. `publication_plan` now requires an explicit authoritative `final_transition_closed=True`; absent/false/unknown returns waiting-full-final-closure even at fix with no windows. The adapter must prove normal final/merge closure, settle the required full-final obligation with readable exact-source evidence, and check actual passing nonpending/non-skipped/non-override final browser before supplying true. Then retain ordinary owner/aggregate gates, pause handling, locks, known empty-window boundary, short hold and landing CAS. An early integrator checkpoints waiting-boundary and yields to model-free supervision until that closure. Preparation, passing cheap gates or a service exit never completes a required queue item or passes a failed full final receipt.


Early final overlap is an explicit owner-authorized phase-order exception, not completion: verify durable required full-final obligation before normal attached-tree/CAS publication, exact cheap-gated source, two registered independently provisioned browser stacks with live exact-source readiness receipts/health, independent audit lane and normal memory floor. Automatic activation runs only inside the serialized campaign tick; malformed/unknown facts hold. Keep repair-stack writers/gates held until browser ownership retires, retain every original gate failure/budget and require real full-final closure plus final verification. Per-case streamed repair launch uses the identical frozen-source admission predicate as normal landing. Strict JUnit pairing may normalize only verified source roots, preserving complete assertion payloads and census; never treat changed failures as inherited merely because IDs match.


Never rerun an unchanged full tier solely for reviewed proof Markdown: use strict exact-path/hash input reuse under a registered new-source job, preserve old source/report provenance and validate all other tracked inputs; static stays fresh. Browser same-input reuse requires explicit owner authority, whole tracked runtime/spec/config/fixture equality and import-boundary proof plus actual native complete union/child receipts and source-attributed authored positives. Content-reused evidence cannot serve as a live paired rerun or erase actual failures.

When a final gate discovers a required supplementary obligation, preserve it under `supplementary_obligations` with its own identity and evidence. Completion must validate required children independently of the parent and fail closed on globally duplicate identities or malformed queue data. Never mark a pending child done to clear a completion guard; require its own landed code and readable proof. Replay `sc_required_supplements_cannot_hide_behind_done_parent` covers done/optional parents, missing/foreign/empty child proof, nested obligations, malformed flags/lists and duplicate identities.


Declared early audit workers need a bounded 4 GiB cold-setup budget while preserving the normal 6500 MiB host admission floor. `worker_memory.py` reads only the explicitly configured source-bound managed unit; unknown/foreign/inactive process observations authorize no resource action. `WORKER_MEMORY_CAP` identifies measured near-cap cold preparation with host headroom. `DEPENDENCY_COPY` identifies actual full installed dependency copies, preserving original source/window/raw evidence. `cold_prepare.py` creates a detached worktree without checkout, applies the explicit project sparse cone before materializing tracked files, then hardlinks installed dependencies only after exact package-lock and installed receipt validation. Existing `.audit-deps-lock` or `.debt-canon-lock` receipts must match; conflicting/missing receipts, existing partial destinations and cross-filesystem targets refuse without full-copy fallback. Retain old partial setup and zero-verdict failures, preserve frozen sweep ownership, and resume through the normal supervised path; no browser or replay verdict is implied.

Browser test-helper-only corrections can reuse a sealed prior native census only through `browser_content.py`. Require an explicit exact-source dependency review, exited registered native job/log and prior report/metadata hashes; all runtime/config/lock/shared-harness/baseline/fixture-kit inputs remain unchanged. Actual TypeScript AST/module resolution forces changed, transitively importing, unresolved or dynamic specs to execute on the new source. Explicit outside-suite unit exclusions require a separate review and repository-wide runtime import refusal. Force additional current-source files for live-only measurement/positive obligations. Compose the entire identity census with no missing cases or new skips; retain original failures and executed-source provenance as content-reused, never live or a second paired replay. Any unknown or changed input refuses. Keep typecheck/unit/static and actual fix verification mandatory.

A failing full-final run can release only resources whose registered owners have definitely exited and whose complete source-bound native census is retained. Require terminal job receipts, exact disjoint complete identities/metadata, restored inactive stacks/gates, known recovery census and unchanged reservations under normal campaign/ownership locks. Seal the proof and write a prepared continuation hold BEFORE releasing only browser lanes; final remains required/pending with every failure/positive skip preserved. Guard normal final continuation, lane selection and ordinary resume while audit repair owns this handoff. Unknown/incomplete waits. A paused repair wake must not pause the existing accepted-result harvester: use an independently bounded declared source-bound sync worker, without starting dispatch or claiming completion.

Legacy fingerprint compatibility requires exact old/new key reconstruction and sealed reviewed actual source-kit selection, not relabeling. Require unchanged selected source kit/shared inputs, ordered native root/reference/presence components and fresh re-proof; publish only a new explicit content-reused proxy retaining original SHA/verdicts/native seals. Never mutate native receipts/caches/fingerprint functions or count compatibility as new execution.

Checker escalation belongs to actual retained case history and the NEXT turn. Confirm accepted source-bound cases/time first. Explicit normal defaults and strong repeated-case roles must flow consistently through engine resolution, sandbox binds, wrapper and model tier; preserve active claims and failures. A convergence label without failed attempts does not prove a hard repeat. Test configured defaults, actual repeated history, malformed/missing history, legacy policy and selected-role bind/wrapper wiring.

Source-only writer preparation may overlap a frozen final browser gate when explicitly enabled for its validated exact source. Admit only accepted failed cases on that source, reserve warming/model memory and keep stack, browser, candidate and landing gates held. The host archives only claimed edits at retained WIP refs; prepared leases remain active unfinished work. Resume verification once on the same charged attempt with the remaining aggregate model-time budget. Require actual browser proof and all normal gates before publication. `writer_preparation.py`, pipeline helpers and WRITER_PREPARATION_HOLD enforce this; default remains disabled.

An exited OOM browser child is invisible to active-only memory cap samples. Diagnose only sealed declared lease/job/source-partial/host-journal evidence with registered-start and checkpoint lifetime matching. Recovery needs a NEW owned job/output, exact original full file selection, complete native cache reuse, bounded self cap and smaller process-local native batches at the unchanged postwarmup floor; admit before cleanup traps. Never edit a live fingerprint or old native receipt. A complete failed census may retain unexpected positive skips as explicit required unresolved identities and release only proven inactive/restored resources under campaign/lease/work locks. Full-final PASS remains strict and pending obligations survive. Unknown/incomplete/foreign/source drift or tampered evidence holds; source-only writer preparation retains the191 same-attempt/time/WIP rules.


Normal native positive output assertions remain positive when a diagnostic global network event overlaps them. Retain the complete source-bound normal report, raw event windows and failed blanket-guard receipt. Do not require a cold repeat solely for zero global events. Quiet attribution is still mandatory when rescuing a FAILED assertion or interpreting a target latency measurement; review timing identities separately. POST_NATIVE_POSITIVE_VETO diagnoses this avoidable post-execution veto from actual live complete reports/case windows and terminal failed wrapper, without rewriting reports, granting a replay or resetting budgets. Generic controls: replay_native_positive_scenarios.sc_post_native_positive_network_veto.


Retained checker history (incident195): next-turn strong-role admission also honors prior explicit strong-model grants, actual convergence failure signatures and hands-on release. A convergence marker alone, malformed values or nonfinite numeric fields do not escalate. Record the reason fields in assignments; do not interrupt current claims or replace actual accepted-verdict throughput with model activity. Normal supervisor submissions and independent source-bound harvesting already stream before turn end.


Settled shard recovery (incident196): census EVERY registered recovery collector after an original parent exits; unknown or unregistered recovery ownership protects the source and lanes. Hold ordinary final continuation throughout a pending recovery request. A sealed complete source-bound disjoint shard may release its own reservation after its parent/child/models and restored stack are definitely inactive, no own audit window/foreign recovery exists and normal campaign/work/landing/final locks hold. Keep the live peer reservation, original native plan/reports and required pending full-final obligation. Validate the partial release proof when calculating protection, and let later full retirement recognize an already released lane now used by normal repairs. Unexpected positive skips remain unresolved. SETTLED_LANE_HOLD derives only from archived exact-source native/job/terminal/ownership seals and retained reservation evidence; it authorizes no foreign action. Never launch a browser when the lane environment command fails; stage any native runner change until current source-bound jobs exit.

A reviewed joint integration may batch explicitly approved disjoint source areas into one isolated aggregate. Both controller and launcher consume the same exact authoritative machine readiness proof, reread under the normal source/queue/lane locks. Keep historical rejected families and spent budgets as evidence; a second legacy status heuristic cannot override a genuinely complete current proof. Transfer every included source lease and required family atomically to one integrator only after all producer/gate censuses are inactive, every source remains clean/exact, and all audit lane locks are held. A partial, unknown, dirty, drifted or foreign source refuses the whole transfer. Preserve ordinary per-area behavior unless the explicit joint control is enabled. READINESS_DIVERGENCE detects a current verified source-ready packet rejected by a separate readiness predicate through a configured in-workspace controller-state locator. This diagnostic never grants readiness or completion. See incident197 and `durable-runner-template/joint_integration.py`.


A failed final census must not prevent a verified repair from reaching the source that can pass it. Explicit coordinator authority may admit isolated preparation after either a sealed complete native failed census or a sealed superseded partial census with every original identity, observed result, failure, unexpected positive skip and unreported identity retained. The old source stays failed/incomplete and required. Before publication, validate the exact clean aggregate, approved source ancestry, real ordered four-tier gates, actual fix phase with no windows and compare-and-swap base; atomically retain its old row and create one required corrected-source full-final row. Every original identity remains selected; actual failures, unexpected positive skips and unreported expected-positive identities must actually pass. Intentional expected skips remain selected without invented positive obligations. Never weaken native full-union completion.

After source-gated ancestral publication, verified inactive producer and integrator leases may retire independently of the global full final. Validate every selected source proof, all area IDs, exact retirement transaction and job inactivity before releasing only its source lanes. Keep the global obligation pending and its reserved corrected-full lane protected. Transfer that reservation only to an explicitly sealed source/job authority under normal locks, preserving old registries, every unrelated reservation and interruption receipts. The corrected full uses a fresh exact-source list, all files, normal bounded native runner and unchanged memory floor; only actual complete native PASS plus retained-failure positives and normal audit closure releases the strict completion guard. An old done flag, overlapping network activity, source ancestry alone, partial report or proxy summary cannot close the failed obligation. See incident198 and final_repair.py, area_retirement.py, corrected_final.py and final_supersession.py in the durable runner template.

- Shared compiler/unit memory admission: explicitly configure heavy-check-control.json (enabled:true, slots:1, absolute slot_dir, positive need_mb, bounded wait_s). Kernel flock releases across PID namespaces/death; compiler and Vitest checks share the slot, retain higher inherited floors, and refuse before execution after bounded timeout. Existing running checks and all failures/budgets remain intact. HEAVY_CHECK_PRESSURE counts deduplicated actual owned repair-worker Node memory kills, never synthetic activity.

Incident 199: Owned lane environment refusal was ignored and native browsers launched without fixture/run exports. Check return status and nonempty exports before Popen/output creation; preserve admitted exports and refuse absent native reports. Old denied environment FAIL/new admission controls PASS; actual source fingerprints and native metadata unchanged.

Incident 200: Configured spare audit6 and fixture lane7 were refused by hardcoded slot bindings. Admit configured alternatives under four actual canonical audit locks and normal memory/owner/port proofs; resolve fixture DB binding from a unique configured lane while retaining organization/table checks. CONFIGURED_SLOT_BINDING uses retained actual tool error, assignment/source/config seals; unknown/foreign data is ignored.

Incident 202: A full first sweep serialized known-failed source audit ahead of corrected publication. Explicit owner after-current-turn boundary is source/run/round bound and expires; current checker finishes naturally, no new model/window starts. Close only with authoritative inactive model/controller/claim/lock proof, seal an incomplete slice, retain every unchecked identity for the next sweep even past old retry metadata or carried neighbor passes. Only exact current source/run/round verdicts count as observations; fresh browser PASS resolves a deferred obligation. Renew briefly only for exact active source owner with fresh real gate progress, hard deadline, immediate release after verified publication.

Incident 203: A long-running coordinator cached an old helper after safe code installation, while fresh source validation passed. Record loaded dependency fingerprints at fresh startup and check before every admission tick; under the existing nonblocking admission lock reexec only that same coordinator. Busy/unknown input refuses new admission; never restart producer/model/gate units. Actual cached-old-function/new-file and busy admission controls prove the remedy.


Verified repair publication can admit the retained unchecked first-sweep cases before the remaining independent repair queue drains (incident205). Require explicit owner authority with the exact failed source, boundary ID, required identities and sealed incomplete slice. Revalidate the unchanged failed-final transition, all formal gates, required replacement queue and published aggregate ancestry; require FIX with no live windows, the normal pause/hold rules and explicit streaming. Freeze the actual published source and keep every repair, candidate and deferred case. This is scheduling authority only: pending repairs prevent a done transition, native corrected full and strict completion remain mandatory. Project adapters may recognize only registered auxiliary runs with exact case membership for current-round observations; old same-source runs and carried passes never settle deferred checks.

Configured spare audit alternatives may be added only with unique owned web/API/worker/Postgres bindings, inactive original lane/model owners, archived original fixture/state, the normal source and memory admission, and the same four actual canonical locks. Frozen-gate adapters must read structured registered auxiliary run rows and verify exact case membership and round. A configured spare is subject to the same frozen clean detached-source, handoff, live window and memory proofs as every other lane.


A published area may retire while an isolated corrected-full collector retains a successor reservation on the same lane (incident206). Under the existing retirement locks, validate the exact sealed full spec, partition authority, source approval and current registry, require its source to be ancestral to the published aggregate, and reject producer/integrator units as successors. Keep the original source lease until genuine area retirement. The finisher must consume `area_retirement.validate(...)["successor_reservations"]`: remove only the original recovery lease and replace each mapped reservation with that exact successor; remove only unmapped source reservations and preserve every unrelated row. A registered pending/running full collector requires its successor field both before and after the transaction; deleting the collector reservation cannot satisfy completed retirement. Preserve all area gate/publication proofs and the separately required global full-final obligation. Genuine global closure still requires the native complete full proof.


Frozen full census overlap (incident 204): after the exact aggregate has three actual cheap-tier passes, a separate coordinator-approved source descriptor may admit one complete native full census on an isolated immutable worktree before publication. Browser-free source copying may overlap the cheap tiers. Preserve the failed predecessor, every original identity and typed positive obligation, and the required corrected full row. Whole-file disjoint shards require sealed source/spec/plan authorities, normal registered jobs, independent endpoints and databases, bounded 6 GiB jobs, the unchanged 6500 MiB host floor, and exact native reports. A delegated lane retains its original area lease and primary reservation until genuine publication and retirement; its sealed successor then survives retirement. Never add an unregistered job or overlay verdict maps.

An optional coordinator-approved read-only classifier authority may select two workers only for a whole native batch whose files and reviewed helper closure match the exact immutable source. Mixed and authored flow batches retain one worker. The native runner revalidates authorization and host memory immediately before launch. Preserve all native identities, original failures and skips; setup, partial output and a prepublication full result cannot close the required row. Completion still requires actual aggregate publication ancestry, all four formal gates, genuine source retirement, complete disjoint native reports and every required positive passing.


Read-only two-worker batches require explicit source-specific semantic review (incident207). The approval configures the exact fixture, imported helper closure, literal argument keys, fixture call, TypeScript dependency and baseline-update environment. Review independent browser contexts, worker-scoped session caching, authentication/session effects and every helper before sealing file hashes. The conservative AST classifier admits only exact fixture imports, literal viewport/metadata and a single awaited literal fixture call per test; custom actions, hooks, aliases, dynamic routes, type-only imports and mutations remain serial. Before every batch revalidate the clean exact source, sealed approval/classifier/spec/helper hashes, exactly two workers, wholly classified files and disabled baseline writes. This admission changes no native identities, expected skips, assertions, memory floor or publication/completion obligations. The portable pure replay always runs. Set `READONLY_TEST_TYPESCRIPT` to the installed project TypeScript module for the real AST replay; without that configured dependency no AST scenario or AST pass is reported.

A separately approved frozen candidate audit may run alongside publication only after the same exact-source three cheap gates and sealed retained first-sweep scope (incident208). Bind a finite owner authority to the native corrected spec and disjoint configured audit lanes. Freeze independent clean detached targets and register every live window under canonical ownership locks. Publication compatibility requires the audited SHA to equal the actual aggregate, unchanged CAS base, and every window to retain its exact source/run/cases; publication must never repoint these targets or mutate final tip/windows. Keep actual candidate verdicts provisional: no carried pass, deferred-ID removal, repaired closure, failure dispatch or completion before the unchanged complete repair validator proves that exact candidate genuinely published. Failed or changed candidates retain raw evidence and all unfinished obligations. `prepublication_audit.py` supplies admission, compatibility and promotion; project adapters preserve their normal source and memory checks.

Configured recheck source identity takes precedence over an old audit pin (`recheck_source.select_build`); original audit roles retain their staged source. A finite source-owner fence can yield only new landing-gate admission for at most1800seconds (`integration_source_hold.py`): independently validate current configured branch and registered owner; invalid, foreign, expired or source-changed controls cannot hold work indefinitely. Writers and live native jobs continue normally.


After exactly two retained setup failures, a coordinator may authorize one infrastructure-only continuation of the same gate/name/tier, unchanged clean source/tree and turn (incident209). `gate run --infrastructure-continuation GRANT -- COMMAND` binds an expiring one-use approval to the exact corrected runner and direct command/cwd, full failed-history bytes and immutable setup evidence. Under a canonical admission lock require actual cheaper-tier passes, no other failed gate or pending job, then exclusively consume the grant and record a separate admission event. Preserve both failure rows, every spent product/correction budget and all prior evidence. Only the real child execution emits a normal result; never mark it skipped or overridden, and treat spawn exceptions as failures. Reuse, renaming, source/runner/history drift, mixed force or a new product correction refuse admission. This operator-approved setup exception creates no product retry, gate pass, publication or completion authority.


Ref-only publication can overlap a frozen unpublished audit only through `final_repair.safe_publication_boundary(root, aggregate_sha)` (incident210). Preserve the original idle FIX boundary. Every live-window exception must load the configured pipeline validator and return Boolean true for that exact aggregate; missing, foreign, stale, expired, changed or unknown proofs refuse. The audit validator independently binds every detached clean target, registered run/case/lane, held owner lock, original required scope, unchanged publication base and exact corrected native authority. Publication changes only the landing ref/checkout; it must never repoint audit targets or mutate final tip, windows, verdicts or pins. Retain all four actual gates, CAS locks, provisional-result promotion, full census and strict completion.

During frozen sweeps, keep every available check of one unit in the same window when that unit fits the configured hard cap (incident211). A whole unit may exceed the target per-lane share while remaining within the existing maximum; an oversized unit retains its original case order across bounded windows. Pack cases and adjacent checks under the same cap. Preserve the exact selected-ID multiset, disjoint lane ownership, every unfinished obligation, checker assertions and existing per-case/model budgets. Unknown unit identities remain individual checks. This reduces repeated fixture and model setup, and grants no verdict or completion authority (`sweep_units.py`).


An explicit owner cosmetic-scope exception may focus a finite final recheck on functional verification (incident212). `recheck_prompt_focus.apply` takes the unexpanded base prompt plus exact source/run/lane/assigned IDs and returns an unchanged prompt unless an owner control matches the current rounds-mode sweep, approved round, registered main/auxiliary run, lane window, recheck role and configured cases (a nonempty active list further restricts them). Seal the complete prompt and both removable paragraphs; cap the control at7200seconds and expire it at the owner deadline. Omit only the general Improvements paragraph and global per-description annotation instruction. Retain the no-new-description and shorter/equal-edit text constraint, every explicit scenario copy/label assertion, steps, expected behavior, roles, reloads, screenshots, axe/theme checks, repeated failure reproduction, normal submission and strict closure. Apply before placeholder expansion or appended provisioning instructions and save the returned `prompt-focus.json` receipt per turn. Original audit roles, other sources/rounds, unknown controls and prompt drift keep the complete original prompt. This changes no verdict, required ID, writer instruction, budget, case assignment or completion rule.


Original-audit cleanup must consult the current lane role before querying or stopping its stack (incident213). `lane_role.audit_cleanup_allowed` permits an absent legacy role or explicit `audit` role and refuses `recheck`, `repair` and unknown roles. Retained audit-tail membership cannot override a lane transferred to a recheck or repair owner, including a cold recheck that has no model turn yet. Keep canonical reservations and live-turn checks for the original audit lanes; do not change memory floors, current windows, verdicts or submission budgets. The project balancer adapter applies this predicate before any service query or stop.


A final checker sandbox must read the same source it actually audits (incident214). Before each new recheck model launch call `recheck_source_bindings.admission(root, tree, build, recheck=True)` with the resolved served worktree. Require its exact configured40-character HEAD, clean tracked/untracked state, complete Git worktree root and owned source/common/per-worktree administrative directories. Add only its returned `bind_ro` paths as read-only mounts under the protected home, set `AUDIT_WT` and `AUDIT_SOURCE_TREE` from its environment, and append its exact-source read-only prompt note. Omit the legacy general pin mount for rechecks, record `source-admission.json`, and keep source plus Git administration out of writable mounts. The Codex wrapper must exclude the explicit `AUDIT_SOURCE_READ_ONLY_PATHS` from its writable-directory grants, preserving writable turn/evidence directories; otherwise its nested sandbox metadata creation conflicts with the read-only mounts. Ambiguous paths, foreign administration, wrong HEAD and dirty source refuse before model admission. Preserve original-audit launch behavior by passing `recheck=False`; the helper returns no new policy. Source inspection must use the admitted exact tree while all real browser checks, scenario expectations, evidence submission and strict closure remain unchanged. New-launch correction does not restart a live turn or invalidate an already observed browser verdict on the correct source.


A corrected full census must recheck its host memory floor immediately before each native batch (incident215). The project lane environment adapter may emit `corrected_env.py --root ROOT --lane LANE || exit $?` before normal exports only for an explicitly declared corrected-full lane. The emitted command runs in the browser command shell, so a bounded wait does not consume an environment-capture subprocess timeout. Before admission validate the sealed source/spec/plan, exact registered native-unit cgroup and exclusive ownership; wait at most1200seconds for the unchanged configured floor, then revalidate ownership, clean exact source and all three cheap gates. Append a source/unit/lane/floor/available/wait receipt before launching any browser. A timeout or unknown owner fails closed without launching cases; never interrupt an active case, lower the floor, switch to serial below it, weaken assertions or change other lane adapters. Retain every native identity, BAD/SKIP and prior evidence. The portable controls cover the exact floor boundary, bounded waiting, foreign units, source drift, undeclared lanes, ownership revalidation and safely quoted fail-closed shell emission.


An owner may approve one external response-body lifecycle correction only after a real retained native failure proves that unread non-OK JSON bodies keep the unchanged page-data tracker pending (incident216). Preserve the immutable product source, test identities, assertions and tracker. A separately sealed bounded authority binds the exact clean source, corrected spec, declared native units, reviewed preload, source inputs, original diagnostic, fresh native feedback PASS and 401/403/500/body/delay controls. Before each new batch revalidate source, lease/job ownership, stack readiness, cheap gates and the unchanged memory floor. The preload adds a browser-context init script that starts draining only a cloned non-OK JSON response in the background and returns the original Response immediately; its status, original readable body, errors and assertions remain available. Do not ignore a request, suppress a failure, await the drain before returning, or change successful/non-JSON responses. Record authority/preload/source/unit hashes in each new native report. Keep imported completed results identified as original-harness evidence and retain every earlier FAIL/SKIP. Any missing-only retry needs exact original BAD identities independently proven affected by that lifecycle failure; unexplained failures remain failures. This correction creates no publication or completion authority. The project adapter emits the freshly admitted preload exports into the browser shell only for the declared corrected units; all other lanes retain their normal behavior.


An exact owner-authorized final sweep may give a recently active long case its canonical time estimate without changing attempt counts or verdict rules (incident217). `recheck_stall_budget.allowance` requires a finite (maximum7200seconds) control, exact source and round, a registered main or explicit auxiliary run, matching configured window and assignment, and a sealed canonical unit inventory. Local copies of unit estimates have no authority. A turn with events active in the last120seconds may receive the greater of the ordinary per-remaining-case limit and its proportional canonical estimate. The allowance is always capped by the supervisor's existing absolute8–25minute runtime and owner deadline; progress cannot renew that absolute cap. Idle, expired, foreign, malformed or unregistered contexts retain the ordinary stall rule. Install through the normal controller import boundary and preserve live model turns, all unchecked IDs and prior stall evidence.


Do not let a pre-wait memory sample silently serialize an already approved read-only batch (incident218). A separate bounded owner authority may repair only future browser CLI arguments after the normal fresh memory wait. Bind exact corrected source/spec/native units, reviewed read-only manifest and helper closure, preload bytes, unchanged floor and actual6GB native cgroup cap. Revalidate source, registry/lease, readiness, cheap gates, semantic review and baseline-update prohibition before emitting its exports. The preload adds `--workers=2` only when every explicit whole-file selector exactly matches the sealed read-only manifest and the command contains no explicit worker option, grep, list mode, unknown option, mixed/custom file, duplicate or unsafe path. Preserve explicit serial selection, authored flows, browser-free collection and all active cases. Recheck selected file/helper hashes and host floor immediately before argument repair; record authority/preload/source/unit/files/workers/floor metadata in the new native report and verify the reporter actually used two workers. This restores the existing reviewed policy and changes no assertion, native identity, skip, memory floor, verdict or completion rule. The project lane adapter emits `readonly_worker_env.py` exports only for the exact declared corrected units; existing live process imports need no mutation or restart.


A coordinator may obtain a finite cache-writer quiet boundary without interrupting an active native case (incident219). Emit `corrected_batch_hold.py` before the normal fresh memory/environment guard for exact corrected native units. An explicit operator control binds the clean immutable source, sealed spec and full-unit plan, critical integration-family job/unit/log, safe claim ID and expiry at most600seconds after creation. After a prior batch returns and checkpoints its cache, each collector acknowledges the claim seal at its next browser shell boundary, then waits without launching cases. Cache archival requires acknowledgments from every collector plus independent actual cgroup/file ownership and entry-hash double samples; a marker alone is insufficient. Missing job registration, unfinished log, active or unknown critical-unit state keeps the hold. Resume only after the exact normal registered critical job has a terminal EXIT record and inactive unit, or at the finite expiry; run the normal source/ownership/readiness/memory guard again before any next browser. Changed claims, foreign source/units, dirty trees, foreign job/log paths and indefinite holds fail closed. Never signal-stop a browser/model, change running assertions, archive a replaced entry without review, discard unfinished IDs or treat the hold as completion. Retain immutable acknowledgment and release receipts.


Unpublished failure preparation (220): an exact registered frozen-source FAIL may be copied into a sealed quarantine namespace for source-only diagnosis. Explicit finite owner authority, unchanged canonical lease hash, critical lane readiness/reservation-release proof and normal projected memory floors are mandatory. No canonical attempts, candidates, verdicts, leases or gate dispatch are promoted. Preparation retains spent attempts and requires normal verification after genuine publication. The host adapter calls `context(root, case)` then `bind_worker(queue, case, context)` only from a separate `--prepare-unpublished CASE` worker process; normal dispatch never enters this scope. Initial preparation is serialized and limited to one worker. Disabled or expired authority refuses launch.


A separately authorized execution continuation may renew the same critical-job hold (incident221) through a distinct immutable `corrected-native-batch-hold-renewal.json` control. Never mutate an acknowledged original claim. The already queued fresh `corrected_env.py` subprocess checks the renewal after the old hold returns and before memory/browser admission; each renewal retains its own source/unit/spec seal, at-most600second lifetime, acknowledgment and terminal/expiry release. Unknown control paths and denied renewals fail before browser admission. The original due date and verdict obligations remain unchanged; an execution continuation is not completion evidence.
