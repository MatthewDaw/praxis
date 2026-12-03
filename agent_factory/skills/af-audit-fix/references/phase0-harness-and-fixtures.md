# Phase 0: harness and reusable fixtures (mandatory, before discovery)

Discovery does not start until the harness can run every role against owned, reusable data on disposable
stacks. Skipping this was the single most expensive mistake across the audit history: runs where 40% or more of
the scenarios ended blocked, a seed that made a paid feature free so nobody ever saw the paywall, checks stuck
because "the record does not exist", and an operator hand-building fixtures in the middle of the night while lanes
idled. Every hour spent here saves several later.

## What went wrong, what we do now

| What went wrong | What we do now |
|---|---|
| The model marked cases blocked because a user, record or state "did not exist", or refused to create test data | Self-provisioning is the default: a fixture tool creates what a check needs; `blocked` is allowed only for an explicit short list of external prerequisites (native app shell, live payment provider, a browser crash). Any other blocker is refused by the supervisor, the unit is requeued with "provision it and retry", and a second block on the same unit becomes ONE shared prerequisite group |
| 40%+ blocked in earlier runs; 51 blocked (29 with no reason) in one run | Readiness gate: `af_audit_fix init --require-readiness` refuses every discovery verdict until `record-readiness` passes (identities for every role, ready bundles per feature area, stacks, per-role smoke) |
| A seed made a paid feature free, so no identity could see the paywall or checkout | Fixture bundles include BOTH sides of every entitlement: a paid tier and a free tier identity, an entitled and an unentitled team |
| Fixture accounts got deleted or had their password changed by a check or an agent | Identities are probed every batch boundary (`audit_identity_probe`); the idempotent provisioner re-creates through the app; agents never change shared logins; destructive checks use run-owned throwaway records |
| Mock checkout URL did not match the app origin; a new required form question broke fixture registration | The probe verifies each bundle THROUGH THE APP (open the page that must show it), not only by API |
| Sample media missing from the repo blocked ~60-80 media checks | Media bundle: a playable sample per variant (sport, file type), seeded by a script, verified by playing it |
| Docker socket, writable source tree, live media server, payment sandbox all discovered mid-run (7 held checks, hand-unblocked) | The checklist below names each one before the run; each lane gets them at provisioning |
| Inventory registration crawled at ~13 cases/min (Praxis POST /insights rate limit) | `af_audit_fix init` registers cases in bulk (`/insights/batch`, 100 per call) |
| Lanes shared one stack and fought over data and migrations | One disposable stack per lane: own database, ports, mail/SMS/push sinks, fixture identities |

## The checklist a new site's Phase 0 must cover

Write the answers into `kit/FIXTURES.md` (worker-readable; the workers' prompt points at it) and the machine-readable
bundle list into the readiness record.

1. **Identities, one per role and per meaningful variant**: every role the inventory names (anonymous, member,
   each staff/admin level, platform admin), each sport or product variant, a guardian with a linked minor, users
   in each lifecycle state the product has (invited, accepted, unplaced, archived), an MFA-enrolled actor with a
   TOTP secret the kit can compute, and a paid and an unpaid identity for every entitlement. Probe: sign in and
   load the role's home page.
2. **Owned tenant data per feature area** (adapt names to the product): organization/tenant, teams with rosters
   and coaches, competitions/divisions/stages with a start date, schedules and games (including games in the past
   when the product limits editing to a time window), forms with fees and online payment enabled, registrations
   in every state, locations, availability, templates, announcements, messages, comments.
3. **External services, simulated**: mail, SMS and push go to per-lane sinks (`mail.jsonl` and friends) the kit can
   read for links and codes; payments go to a mock or sandbox provider with the connect/onboarding step done and
   an order addressable to a named identity; maps/places, if needed, have a test key or a stub; live media has a
   per-lane media server; a test that needs the container runtime gets an allow-listed socket and its leftovers are
   swept.
4. **Media**: playable samples per variant, transcoded the way the product expects, plus a placeholder source for
   clip/annotation screens.
5. **Known product limits written down as workarounds, never blockers**: rate limits per address (wait or use
   another address), time windows (create the record in the window), required ordering (a competition needs a
   division first).
6. **Disposable stacks**: one per audit lane plus one repair verification stack and one or more recheck stacks,
   each with its own database and ports, started by a unit with a memory cap, never touching the developer's
   localhost. A writable copy of the pinned source for unit tests that need to write.
7. **Tooling per worktree**: dependencies installed (or linked) in every worktree the pipeline creates, the
   browser binary matching the Playwright version, the runtime started exactly the way production starts it (for
   example `node src/index.ts` under strip-only TypeScript), so a boot check means something.
8. **Host readiness**: `durable-runner-template/host-preflight.sh` passes: systemd units with linger, the WSL
   keepalive task, disk lines below free space on both Linux and the Windows drive, `/tmp` tmpfs empty, memory,
   a model smoke turn run exactly the way units run it (catches expired logins and first-run dialogs), Praxis
   reachable, replay-test green.

## Debt guards, safety net, lockfile (clean repair; see clean-repair.md)

Phase 0 also prepares what lets cleaning happen inside the repair loop instead of in a later refactor pass:

- Debt guards: `debt.json` (`debt.example.json`) with ratchets for duplication, complexity, file length, function length, type
  escapes, dead code and restricted imports. `python3 bin/debt_guard.py --root R init` baselines them in the repo and freezes
  `shared/debt-phase0.json`; `check` must be green on the unchanged tree. Set `gate.json` `debt` (on by default once `debt.json`
  has metrics or a `check_cmd`).
- Safety net: `safety_net_gen.py --scenarios results.json --out <repo>/e2e/safety-net --init` writes page-load specs from the audit
  scenarios that passed (failed ones `fixme`); record baselines on the base; hand-write flow specs for the core flows; set
  `gate.json` `safety_net.cmd`.
- The fixture kit lives IN the repo (provisioners and probes), so worktrees and lanes provision from the served tree's own kit.
- Lockfile sanity: `python3 bin/debt_guard.py --root R lockfile` (`npm ci` works); fix the failing entry, never a whole-lock rewrite.
- Lanes serve the production build, started the way production starts it (a boot check then means something), never a dev server.
- The doctor: `install-units.sh` installs it with the units (doctor-required.md).

## The readiness record (Praxis gate)

`durable-runner-template/fixture_kit.py` produces it from `<root>/fixtures.json` (see `fixtures.example.json`):
each identity and bundle declares an idempotent `provisioner` (run twice; both runs must succeed) and a `probe` that
verifies it through the app; a bundle that cannot exist yet declares `missing` with its `affected_case_ids`; `smoke`
lists a key page per role. `fixture_kit.py --root R readiness --lane N --origin URL --out readiness.json` writes the
record below (a bundle whose probe fails is never recorded ready); `fixture_kit.py probe` is the batch-boundary
identity probe (a failing identity is re-provisioned once). `lane-stack.sh` runs it as the `stack_provision` hook, and
runs it again on a healthy lane whenever `$STACK_FIXTURE_FILES` (default `<root>/fixtures.json`; list the provisioner
scripts too) changed since that lane was provisioned, so a new seed reaches a recheck lane that stays up (row 119).

```bash
python -m agent_factory.af_audit_fix --project P --org O --run R init --input inventory.json \
  --target http://127.0.0.1:5291 --build <sha> --require-readiness
python -m agent_factory.af_audit_fix --project P --org O --run R record-readiness --input readiness.json
```

`readiness.json`:

```json
{"identities": {"admin": {"probe": "ok", "revision": "r3"}, "coach": {"probe": "ok", "revision": "r3"}},
 "fixture_bundles": {
   "teams": {"status": "ready", "provisioner": "kit/fixture-tool.mjs team", "probe": "kit/fixture-preflight.mjs teams",
             "revision": "r3", "notes": "kit/FIXTURES.md#teams"},
   "payments": {"status": "missing", "reason": "no sandbox account yet", "affected_case_ids": ["PAY-01", "PAY-02"]}},
 "stacks": ["http://127.0.0.1:5291", "http://127.0.0.1:5292"],
 "smoke": [{"role": "admin", "route": "/teams", "status": "passed"}, {"role": "coach", "route": "/home", "status": "passed"}]}
```

The gate refuses a role without a probed identity, a ready bundle without an idempotent provisioner, probe,
revision and worker-readable notes, and a role whose smoke did not reach a key page. A `missing` bundle must name
its affected cases: they stay explicit coverage gaps, never silent blocks. Re-record readiness whenever a bundle
changes; the revision lets held cases requeue.

## Run-time fixture discipline

- Before a check, the worker names its preconditions, runs the tool's `list` to reuse, creates what is missing,
  and verifies it in the UI. A fixture the UI cannot show is a product finding.
- Every fixture id the tool prints goes into the verdict's steps; destructive checks clean up with the tool's
  `reset`.
- The supervisor's preflight records units it cannot run as ONE prerequisite group per cause (never one blocked
  verdict per case); a fixture revision bump requeues exactly the groups it unblocks.
- Blocked-rate auto-pause: when more than 5% of the last 40 verdicts are blocked, the lanes pause and the cause is
  fixed in Phase 0 terms before they resume.
