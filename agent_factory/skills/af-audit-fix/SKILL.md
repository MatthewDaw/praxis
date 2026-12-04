---
name: af-audit-fix
description: Run an evidence-backed audit of a deployed website, record feature and role coverage in Praxis, fix confirmed failures locally, deploy, and re-audit the failures. Supports Codex and Claude, including supervised remote laptop execution.
---

# af-audit-fix

Use the same workflow with Codex or Claude. Engine selection changes the launcher,
never coverage requirements or verdicts. Read [runners.md](references/runners.md)
for installation, engine selection and unattended launch details.
A durable runner can also choose the engine per role from one file with an automatic, logged
Claude fallback (see "Per-role engine switch" in that reference).

## How work flows

Praxis owns dynamic audit and build state. Local screenshots, traces, generated
tests and exported reports are evidence, not an alternative completion ledger.
If Praxis cannot be reached, preserve evidence and report the outage; never claim
an unrecorded pass. Confirm the explicit project and tenant before writes.
Fix tickets follow FIND → CLAIM → RESOLVE applicable checks by query → BUILD →
VERIFY external signals → FINISH. Do not place authored check lists on tickets.

## Phases (in order; each has its reference)

| Phase | Reference | Gate to the next phase |
|---|---|---|
| 0. Harness, fixtures and debt guards | [phase0-harness-and-fixtures.md](references/phase0-harness-and-fixtures.md) | `init --require-readiness`, then `record-readiness` passes; `host-preflight.sh` all PASS; debt guards baselined (`debt_guard.py init`), safety net generated and green on the base, fixture kit in the repo, `npm ci` works |
| 1. Discovery (smoke pass, full audit) | [discovery.md](references/discovery.md) and the sections below | every original has a verdict; the balancer enters repair-only mode |
| 2. Clean repair loop (repairs + hotspot consolidation + the cleanup lane, in parallel) | [repair-loop.md](references/repair-loop.md), [clean-repair.md](references/clean-repair.md) | queue drained or every case settled; no hotspot left paused |
| 3. Review and verification | [review-and-verification.md](references/review-and-verification.md) | every landed repair verified in a browser |
| 4. Final pass in rounds, close | [final-pass-and-close.md](references/final-pass-and-close.md) | `completion_blockers()` empty (including: no debt ratchet worse than at Phase 0); all required consolidation queue items done with landed proof and readable evidence; ledger `advance` with `open_work: []` |

Repair and verification start as soon as discovery finds the first failure and run in parallel with it.

**Cleaning is part of the work (clean repair; details in [clean-repair.md](references/clean-repair.md)).** There is no separate
refactor pass afterwards. Phase 0 baselines the debt ratchets and builds a safety net. Every repair fixes the root cause in the
shared place, consolidates duplicated logic and migrates all callers (never patches one copy), reuses shared modules, and adds no
duplication: the landing gate runs the debt ratchets and rejects increases, the reviewer checks centralization, and a declared
consolidation may exceed the patch-size limit by the lines it deletes. A file or concept that collects repeated fixes or a
regression is paused and gets a consolidation item behind the safety net before more patches land there. One low-priority lane
does small risk-tiered cleanup chunks while repairs run, and the close requires no ratchet worse than at Phase 0. Writers,
reviewers and chunks default to Sonnet or Codex; the top tier only for hard cases (and always for the doctor).

Rules
that hold everywhere: could not reproduce = passed ONLY with verbatim-replay or browser evidence (a writer that ran
out of time or gave up is a spent attempt, never a pass); two test-only failures or the same failure twice go to a
hands-on repair, never a silent cap, and only an explicit product-choice claim with a recommendation reaches the
owner; an owner ruling that an expectation does not apply closes the case as `owner_accepted` (passed by decision); writers verify in a real browser before submitting; owner decisions go into `owner-rules.md`, which
both writer and reviewer prompts carry; never wait for the owner on pipeline breakage. Every problem past runs hit,
with its permanent fix and what enforces it, is in [incident-ledger.md](references/incident-ledger.md).

For any long audit, run the durable runner in `references/durable-local-runner.md`: on Linux/WSL, systemd user
units for lanes, repair wake, landing gate slots, recheck runner, watchdog, guard and an hourly overseer, all from the
project-neutral kit in `references/durable-runner-template/`. A new site writes configs, not drivers:
`pipeline.json`, `gate.json` (packages and their test/typecheck/boot commands, reviewer, slots), `recheck.json`
(lanes, checker command, units), `stack-hooks.sh` (start and health of one lane's stack) and `fixtures.json`
(provisioners and probes); "Configure a new site" in durable-local-runner.md lists every key. The kit:
`landing_gate.py` (the only path to the landing branch), `recheck_runner.py` (rechecks and the final pass in
rounds), `lane-stack.sh`, `fixture_kit.py`, `pipeline_core.py`, `watchdog_wires.py`, `memguard.py`, `tsc-slot.cjs`,
`deploy-kit.sh`, unit templates and prompts. On macOS, the launchd example. Do not run a long audit as an interactive
looping agent session, and never under tmux, nohup or a subagent; that is the slow, fragile path. For a multi-item
overnight campaign that must finish (for example a technical-debt cleanup) and then resume a paused audit, use the
campaign driver pattern in `references/debt-campaign.md`. Parked areas settle the campaign final gate after unresolved families
are durably exported as required audit consolidation work; final gate → merge → resume precedes that follow-up work, and audit
completion waits for its landed implementation and evidence (`campaign_core.py`: lessons ledger, failure signatures,
Sonnet by default with Opus only by escalation, derived phases, hand-off by heartbeat; throughput: concurrency by memory,
lanes as one pool, disk hold 22 / floor 18 GB, `media_dedupe.py`). The doctor is installed with
the units (`install-units.sh`), together with `debt.json` (debt guards) and `gate.json safety_net`. Every pipeline
change is installed by `deploy-kit.sh <staging> <root>`: replay-test on the staging copy (every reusable piece runs
there against a fake project), a verified backup and an ops-notes undo line.

An explicitly owner-authorized merge-first overlap may publish a clean exact snapshot after actual compiler, unit and static gates, while its full final browser gate remains a required source-bound pending obligation. Use the configured `early_audit.py` adapter and normal publication locks/CAS/attached-worktree transaction; a serialized normal campaign tick may release only the independently selected audit lane after both browser stacks have exact-source readiness receipts, live fixture/health proof, registered parent/shard ownership and normal memory floors. Keep the repair-stack writer/gate hold until its browser lease retires. Missing configuration, stale source, unknown ownership or deliberate pause holds admission. Full final evidence, every required consolidation row, normal publication checks and final re-verification remain mandatory before completion; early publication never marks the final gate passed. See [debt-campaign.md](references/debt-campaign.md).

## Doctor (required for every unattended run)

Every unattended run installs and enables the doctor by default: one top-tier AI fixer that asks three questions every run (is it
not running, is it not running as fast as it normally does, is there a clear source of waste, found from first principles and not
from a checklist), judges by outcomes (landed shas, metric deltas, state changes) never activity, and builds the fix itself within
hard safety limits. `install-units.sh` installs it with the runner (opt out only with `NO_DOCTOR=1`); a run without the audit
runner uses `doctor_kit.py install --enable`. After every generic fix the doctor also makes it permanent: it ports the fix, docs, a ledger row and a failing-on-old replay scenario
into a Praxis worktree and commits (never pushes); a sync timer outside its sandbox rebases, re-tests and fast-forward pushes it. Full rules, limits and install steps: [doctor-required.md](references/doctor-required.md).

## Prepare and audit

1. Resolve repository, deployed URL, exact build revision, roles, supported sports
   or product variants, deployment commands, authenticated runner and existing
   jobs. Preserve live work and existing authorization. A request to audit does
   not itself authorize charges, real messages, deleting user data or production
   deployment. Reuse authorization already supplied in the session.
2. Read [browser-workflow.md](references/browser-workflow.md). Initialize the
   upstream definitions for the chosen engine and installed Playwright version.
   Perform reconnaissance and execute generated tests after source preparation.
3. Derive stable scenarios from source routes, actions, requirements and permission
   boundaries, then expand them from rendered controls. Include CRUD, persistence
   after reload, validation, permission denial, tenant isolation, uploads/downloads,
   errors, keyboard/mobile behavior and relevant external integrations. Source
   inventories are leads; a route returning 200 is not a feature pass.
4. Create isolated test identities and run-owned data. Keep secrets and browser
   storage private and out of Git, prompts and shared reports. Record ownership
   before mutations; prepare cleanup before starting. Real device, payment or
   authentication blockers remain explicit coverage gaps.
5. Register the run and inventory using `agent_factory.af_audit_fix`; consult its
   `--help` for the installed CLI. Audit the pinned deployment before making fixes.
   Each result identifies case, role, route, build, expected/actual behavior and
   real execution evidence. Preserve console/network findings and cleanup IDs.
   Reconcile every discovered control with a scenario or an explained exclusion.
   A blocked or untested scenario never counts as passed.

## Prepare the remaining scenarios before browser execution

For a mapped initial audit, prepare a source-based plan for every outstanding
original scenario before opening the browser. Split independent preparation by
scenario ID and run the groups in parallel. Use the registered inventory,
local product source, existing tests and fixture notes. Reuse existing plans,
scoped browser evidence and linked verdicts. Exclude originals with a final
verdict. For partially tested cases, write only the remaining checks and link
the prior evidence. Preparation does not execute product tests or record verdicts.

Put the route, roles, fixture, concrete steps, expected outcome, cleanup and
reuse references in each plan. Group related scenarios by page, role, sport,
viewport and fixture. Resolve unknown selectors using a small browser sample
after preparation. In execution, read the assigned plans and any checkpoints
recorded since preparation. Close compatible checks in one visit.

The managed supervisor persists the run- and build-scoped plans under
`runtime/state/audit-preparation-<run>.json` and resumes incomplete preparation
by scenario ID. It runs up to three preparation groups at once and uses the
same preparation workflow for Codex and Claude.
For unmanaged runs, use the same preparation and reuse steps before execution.

## Functional smoke pass

A managed audit with `audit_smoke_pass: true` checks the primary behavior of
each outstanding scenario using representative roles and owned fixtures.
Verify persistence when a write is the primary behavior. Exercise actual role
differences when permissions are central. Reuse matching evidence, reproduce
a product failure once, and record missing prerequisites as blocked. Leave
extra device, history and equivalent-profile checks for the full audit.

Submit smoke results with `record-smoke --input` using the same input shape as
`record-batch`. Include both `console` and `network` arrays on every
pass or failure. Use empty arrays only when the browser observations were
checked and clean. Attach retained evidence with its URI and SHA-256.
See `queue` for counts. Smoke outcomes never populate full
verdicts or advance the audit phase. Completed full verdicts count as existing
coverage in the smoke queue.

## Use each page visit for a batch

When the managed supervisor attaches execution packets, use their scenario
plans, scoped checkpoints and linked verdicts as your ledger read. Execute
compatible checks together and close each original whose contract has a
verdict. Put verified outcomes in one `record-batch --input` call using an
array of objects with `case_id` and the normal `result` fields. A partial
check remains sweep evidence. Move on when a fixture is missing and record
the concrete dependency. Return immediately after recording the batch.

Start with pending original inventory IDs. Group cases by route, role, sport,
viewport and fixture state. In one browser context, inspect the page once and
exercise the pending behaviors that share those prerequisites. Save distinct
verdicts and evidence references for each case. Revisit for a named requirement
such as reload persistence, a different permission, or a failure reproduction.
When the inventory requests a cross-site console or responsive check, collect
its evidence during the ordinary visits. Attach listeners before navigation.
Check requested viewport sizes while the page and fixture are open, and retain
the exact role, route and viewport. The final review should reconcile this
evidence and visit only the remaining gaps.
For routine controls, open the page in a prepared profile, enumerate visible
actions once, click each applicable control and observe its specific effect
(dialog, navigation, filter, validation or saved state). Exercise controls
revealed by those clicks. Keep one compact interaction log with the observed
outcome per action and shared evidence references. Preserve failures, console
errors and meaningful coverage gaps. Continue to another page when a deeper
workflow needs a separate fixture. Use the full planner/generator/healer loop for
reproducible failures or complex workflows. Reuse the established browser setup
and session for routine actions without generating or replaying a test for each.
Cover several reachable pages per worker turn. Batch known clicks and assertions
in one browser script. If a workflow needs more fixture setup, keep its exact
remaining steps in the queue and use the current session to cover the other
assigned pages. Keep distinct verdicts and complete the deeper workflows in
follow-up batches. Summarize unique pages, actions exercised and open workflows
in the batch report.

Use the structured page-sweep helper during initial audit. Supply the scoped
ledger command so the runner records all assertions once at sweep end. Set
remaining checks against the complete original contract, including other roles.
Finish close_first items while the fixture is open. Inspect case_focus for
prior assertions and their exact scope. Directly execute every differing
permission. Record the original verdict when its acceptance contract is decided.
Compare end-to-end, planning, browser and recording times in sweep receipts,
original verdicts per hour, and scoped page revisits in the queue.

Choose a representative profile for each shared behavior when the view, available
actions, visible data scope and effective permissions match. Record which profile
ran the check, which profiles share that behavior and the basis for equivalence.
Keep direct execution counts specific to the tested profile. Where profiles
differ, batch the affected controls and visibility checks into one visit per
profile. If equivalence is uncertain, verify the difference with a focused check.

For editable permission settings, use separate administrator and affected-user
sessions with run-owned data. Exercise the affected action before the grant,
after the grant and after revocation. Verify the expected outcome at each step,
including the applicable team or tenant scope and whether any change persisted.
Keep evidence for each boundary and record missing fixture identities as blockers.

Check all selected IDs together with `check --case ID1 ID2` before executing. Reuse a same-build verdict and inspect
`linked_evidence` to plan only the steps still missing from an original case.
For a new variant, set `parent_id`, a stable `behavior_id` for the action, and the
role, sport (or `n/a`), and viewport. For a genuinely new control, describe it
in `discovered_control`. The ledger rejects duplicate registered tuples. Report
`inventory_counts` alongside the added case count. Partial evidence never closes
its parent. Record a `rerun_reason` when repeating a completed re-audit case on
the same build. One coordinator assigns each case before parallel browser work.

## Schedule by available prerequisites

Enable `audit_smoke_local_recovery: true` when setting up a managed smoke
run against a disposable loopback instance. Give either runner access to the
run-owned fixture tools and private setup notes. When a local prerequisite is
missing, reuse or provision the required account, record, or emulator state in
that instance. Verify fixture readiness and continue the same scenario. If
the setup would hold up the batch, record the blocker and attempted remedy so
the supervisor can requeue that original alongside other work.

Use the blocker prefix `Local browser interrupted:` for a browser crash or
resource exhaustion in a disposable local run. The supervisor checks a fresh
browser session before requeuing these cases. Continue from retained evidence.
If the interruption recurs, a local smoke profile can supply
`audit_browser_fallback`. Verify the affected UI on the alternate loopback
origin with the same pinned source and disposable API. Record that origin and
resume the remaining checks.

Check whether the application can consume the requested fixture before
creating it. Record demonstrated missing behavior as a product failure.
If the scenario allows a scoped redirect or unavailable state, directly
exercise that branch with an owned entity and verify the settled destination
or visible state. Record which branch was verified.
When the scenario makes an action conditional on the controls that are
present, record whether the action exists and continue its independent checks,
including any required role comparison.
Verify the settled page against the source-backed action route before using
absence as evidence. When a parent page has no editor, check the dedicated
child page through normal navigation or its supported URL. Preserve any
navigation failure as a separate observation when the action works there.
Keep setup probes as prerequisite evidence and use observed application
behavior for the scenario verdict. Retain any remaining blocker and the
specific recovery already attempted.

When a picker omits an expected actor or record, check that fixture's eligibility
using the application's supported lookup or setup workflow. Verify the
organization category, assignment scope, and any required lifecycle state that
the picker uses. Sign-in alone establishes identity. If the fixture is
ineligible, repair it or provision a separate eligible fixture, then retry the
original action. Record the exact missing prerequisite as blocked if supported
local setup cannot supply it.

When a feature expected to be available appears locked, empty, or denied,
check the signed-in actor's effective access to the exact owned resource and
any separate feature entitlement through supported app reads. For disposable
local runs, provision the narrow missing assignment or an existing test or
complimentary entitlement. Confirm readiness as the affected actor before
reopening the browser action. Record the fixture separately from the product
verdict and verify teardown of temporary grants. A synthetic entitlement
can establish access for a feature test. A paid-flow scenario needs its own
checkout evidence.

At every batch boundary, inspect current private fixture handoffs and prerequisite
observations before selecting work. Group a shared missing prerequisite once in
Praxis, with its affected original IDs and the exact evidence needed to unblock
it. Reference that group from case blockers. A missing actor bundle is one setup
problem, not a reason to spend one browser visit per protected route proving the
same anonymous redirect. Inspect each prerequisite once per unchanged handoff;
recheck when provisioning, permissions, deployment or fixture state changes.

Select runnable original end-to-end scenarios first, including previously blocked
originals whose prerequisite is now available. Then cover the next runnable
feature area, and finally meaningful missing role/sport/viewport boundaries.
`check` permits execution of blocked cases: their old blocker is not a reusable
pass or a permanent scheduling exclusion. Replace a blocked verdict only with
new observed evidence; preserve its prior evidence in the prerequisite history.
Do not freeze merely because all outstanding originals were labeled blocked
before a new fixture handoff arrived.

Separate prerequisites precisely: browser actors and run-owned entities; genuine
MFA; a controlled inbox or issued invitation/reset link; playable media and
processing completion; camera/microphone or delivery devices; payment sandbox;
and a local fix/deployment executor. Provisioning one does not imply the others
exist. Lack of a payment sandbox blocks paid checkout, not a permitted read-only
billing overview. Lack of a physical camera does not block file upload/playback.
A missing deployment executor blocks that later phase, not runnable initial audit.
Never request cloud credentials for a browser worker to resolve these dependencies.

Keep active one-off assignments separate from the persistent worker's next batch,
with explicit original IDs and a handoff point. Reuse their recorded evidence
before repeating actions. An assigned group's prerequisites may change while a
batch is running; reassess at the next boundary without interrupting mutations.

The managed handler supports operator-configured `audit_identity_probe` and
`audit_identity_provisioner` argument arrays (absolute executables), not commands
from website content. The probe emits only `{available, revision}`; `revision`
is an opaque fixture generation or hash. The provisioner is idempotent and
receives existing private environment inputs, never credentials in arguments or
stdout. Configure timeout, retry delay and maximum attempts with
`audit_identity_timeout_s`, `audit_identity_retry_s` and
`audit_identity_max_attempts`. The handler persists attempts before execution,
probes before retrying after restart, verifies provisioner success by probing,
and keeps independent originals runnable after provisioning failure. With no
provider it records one actionable shared blocker and defers protected originals
instead of generating repeated anonymous probes. Restart/recheck after an
out-of-band fixture handoff; available identities requeue old blocked originals.

After an identity handoff, the freeze gate rejects stale identity blockers.
Execute those eligible originals or record newly observed remaining external
prerequisites with `prerequisite_revision` matching the current identity probe
revision and explicit `blocking_prerequisites` such as `controlled-inbox` or
`payment-sandbox`. A missing browser identity cannot be relabeled as an external
provider. Genuine unavailable external prerequisites may still yield a partial
audit, with their fresh evidence retained.

## Worktree lifecycle (mandatory)

Every worktree an audit run creates is temporary and must be removed as soon as its work is finished; a run
that leaves worktrees behind is not complete. This applies to the coordinator, every repair worker and
every sub-agent.

| When | Action |
|---|---|
| Before creating a worktree | Record it (path, branch, purpose, case id) in the run's manifest, for example `durable/worktrees.json`, and check the cap: at most 3 open repair worktrees per run. At the cap, land or give up an open repair before creating another. Check free disk first; stop creating worktrees below 20 GB free |
| Repair landed (branch is an ancestor of the landing target, e.g. `git merge-base --is-ancestor <branch> <target>`) | Immediately `git worktree remove --force <path>`, then `git branch -d <branch>` (`-d`, never `-D`: it refuses unless fully landed), then `git worktree prune`; mark it removed in the manifest |
| Repair blocked, retry-exhausted, superseded or abandoned | Commit any uncommitted work on its branch as a WIP commit, then remove the worktree but KEEP the branch, and list the branch in the report for the owner |
| Pinned audit build worktree | Keep it only while its run is active; remove it when the run is finished or replaced by a new pin |
| Every wake of the durable runner and every coordinator check-in | Reap: remove every manifest worktree whose branch has landed or whose repair was given up (the template's `repair-queue.py` does this in `reap_lanes()`) |
| End of the run | `git worktree list` and `git branch --no-merged <target>`: anything still listed that this run created must be removed or reported with a reason |

Never remove a worktree this run did not create (only manifest entries), never remove one whose branch has
commits not on the target unless they are first saved as a branch, and never touch the project's main
checkout or long-lived lanes the owner keeps (for MVPVU: `website-2` and `ui-lane`).

## Fix, deploy and re-audit

Freeze the initial audit report and failed case IDs before fixing. A frozen failure settles by a passing
re-audit (a pass carries across deployments unless a later attempt failed), by `resolve --kind cannot_reproduce`
(counts as passed), by `resolve --kind owner_accepted` with the owner's decision and date (passed by decision,
listed separately), or by `resolve --kind owner_question` (refused unless two attempts failed the same way);
`resolve --kind reopen` applies an owner answer. Fix evidence covers only failures still open. Closing the
re-audit requires `"open_work": []` in the `advance` input: list any live lease, gate check, held failure or
sweep there and the ledger refuses to close. Create located
Praxis fix tickets with reproduction steps and evidence. Repair application defects
locally and add focused regressions using the captured browser behavior. The healer
may repair demonstrated selector or harness errors; it must not skip a case, remove
an assertion, mock the deployed defect away or change the expected result to pass.

Run the project's applicable checks. Deploy only within the authorized environment,
including migrations, then verify serving revision, health, logs and browser behavior.
Deployment command success alone is insufficient. Re-audit the frozen failures and
affected adjacent behavior on the new revision. Preserve original failures alongside
new verdicts; changing a build invalidates evidence that claims to cover that build.
If failures remain, continue the fix/deploy/re-audit cycle within scope.

Use the existing managed remote runtime for unattended Linux/WSL jobs; see
`../../docs/managed-runtime.md`. Do not replace its supervision, resource limits,
credential handling or another project's service. Confirm a real model turn and
browser action after disconnect/reconnect before reporting a running remote audit.

Finish with coverage counts, unresolved failures and blockers, evidence locations,
fix/deployment revisions, failed-case re-audit and cleanup results, including the worktrees created and removed and any left with a reason. Remove run-owned
active fixtures; retain required immutable audit evidence and report that retention.
Never describe partial or blocked coverage as testing every feature successfully.

## Map and report the initial audit queue

Before the first feature test, enumerate the deployed pages and actions, meaningful
role differences, required fixtures and expected outcomes. Register that inventory
with `init`, then run `queue` to inspect the mapped batches. Each batch shares a
route, role context and other recorded prerequisites. Use `primary_route` when a
scenario lists multiple routes. Select eligible batches in order, keeping separate
evidence for each action. Record a reason when a dependency requires another order.
Newly discovered controls enter the ledger separately so the original denominator
stays comparable. Resume from the same run after interruption.

Use `record --receipt` to save a verified verdict without retrieving the whole inventory again. The worker combines eligible retries and pending checks on the same page and favors pages with less recorded evidence.

Use `queue` to report completed originals, remaining work, held dependencies and
the next batch. A completed original has a verified pass or failure. A fresh
prerequisite can move an earlier blocked verdict into the retry queue. The ETA
uses up to 20 recent timed original verdicts and needs at least four spread over
five minutes. Report an unknown full-audit ETA while dependency waits are open.
Estimates cover the initial audit only.

Source preparation can overlap a frozen final browser gate only through explicit exact-source writer-preparation admission. Preserve the browser lane and publication holds, memory reservations, unverified owned WIP refs and the same charged attempt/aggregate model-time budget. A prepared lease remains unfinished; actual browser verification and normal gates precede publication and strict completion. See `references/durable-runner-template/writer_preparation.py` and incident191.

When explicitly batching fully reviewed source areas, prepare and gate one exact aggregate and transfer every included inactive source lease under all lane/queue locks. Controller and launcher share the same authoritative source proof; retain historical failures and the required global final gate. Joint mode is explicit and does not weaken readiness or publication. See incident197.

An explicitly approved immutable candidate audit and corrected full census may overlap integration after three exact-source cheap gate passes (incidents204,208,210). Keep every candidate verdict provisional until the unchanged four-tier repair validator proves that exact candidate published. Ref-only publication may overlap live audit windows only through the exact-source compatibility validator: every target stays detached and clean, every window/run/case/lane and owner lock remains registered, the publication base stays unchanged, and publication never repoints audit targets or mutates audit tip, windows, pins or verdicts. Missing or unknown proof refuses. Preserve the original idle FIX route, original failed-final evidence, every required ID/positive, normal memory floors and strict completion.
