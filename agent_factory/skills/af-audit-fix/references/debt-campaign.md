# Unattended campaign driver (debt cleanup, then finish a paused audit)

Use this when several large work items (for example technical-debt consolidation areas, a final gate, a merge into the
audit's landing branch, resuming the audit, an owner report) must finish overnight with nobody watching, after which a
paused audit is taken to true completion. First used 2026-12-02 (rows 125-127). The reusable rules are in
`durable-runner-template/campaign_core.py` (enforced by `RT:sc_campaign_driver_core`); a site writes a small driver
(items, prompts, gates) around them. It must not depend on the operator's machine: everything runs as systemd user
units on the runner host, with linger.

**Superseded as the default way to clean.** A separate debt campaign is now the exception (an inherited repo with years of debt).
For an audit-and-fix run, cleaning is built into the loop: see [clean-repair.md](clean-repair.md) (clean repairs, the hotspot
trigger, the continuous cleanup lane `clean_repair.CleanupLane`, which reuses this campaign's chunk machinery, gate comparison and
throughput rules). The doctor below is the shared one: [doctor-required.md](doctor-required.md).

**Burning debt ratchets down fast: use [wave mode](wave-mode.md)** -- a mechanical phase (dead code, move-only file splits) and then
waves of many file-disjoint Codex workers with ONE integration gate per wave and fast-forward landing, instead of one private full gate per chunk.

## Shape

| Piece | What it does |
|---|---|
| `state.json` | One entry per item: status (pending, held, running, ready, done, parked), branch, lane, attempts, turns (model, outcome, signature, cost), model used, failure signatures, escalations, owner (another worker or the campaign), parked reason |
| driver `tick` (timer, every 5 min, `flock`) | heartbeat; collect finished turns; reconcile from git branches, hand-off notes and running units; enforce memory, disk and lane limits; derive the phase; start up to `max_concurrent(MemAvailable)` turns on the next ready items (see Throughput) |
| turn | a transient `systemd-run --user --unit=<prefix>-turn-<item>-<n> -p MemoryMax=...` running one headless model turn (`--model sonnet` by default) whose prompt ends with a mandatory `result.json` schema: status, shas, gates, failures, new_lessons, product_choices |
| `watch.py` (own timer; independent of the driver) | wires: heartbeat stale > 15 min (restart the driver), turn crash loop (3 in 60 min -> back off 30 min), no progress for 90 min (start the overseer), disk below the hold line (hold + clean regenerable outputs only), memory below the floor (hold; stop the newest turn below the kill line, refunded), lane conflict (two holders). Every wire has `--dry-run` |
| owner report | a status block between markers rewritten by the driver at every phase change; a report turn writes the narrative below it |

Phases are DERIVED from item statuses on every tick (`compute_phase`), never stored as a mutable cursor, so a re-run
of a tick is idempotent and an item that reopens moves the phase back.

## The rules that stop repeated mistakes

1. Lessons ledger (`LessonsLedger`): one line per root cause with its evidence path, seeded from the run's ops notes,
   this incident ledger and the day's issues. Every turn prompt (campaign AND audit writers) carries the entries
   relevant to its files and area (`[general]` always); a turn reports a new root cause in `new_lessons` and the
   driver appends it, deduplicated.
2. Failure signatures (`make_sig`): area | file names | check | message stem with numbers, hashes and paths removed.
   Before an item starts, its prior signatures on the same area or files, with what was tried, go into the prompt.
3. Escalation (`choose_model`, `should_park`): the default model (Sonnet) for every turn; the same signature twice on
   it since the last good turn -> the next turn on the strong model (Opus) with an explicit "do something different"
   note; a signature equal to one already fixed is a REGRESSION -> the strong model with the history; two strong-model
   failures -> park with the exact reason for the owner report. Every escalation is recorded with its reason. Never a
   third model.
4. A "progress" result whose branch did not move is a failure; a turn that never reached the model, or hit a usage
   limit, is infrastructure (refunded, backed off), never a signature (row 118 pattern).
5. Hand-off (`hand_off_held`): another worker (for example agents on the operator's machine) holds an item while its
   heartbeat file is fresh (30 min) and its note does not say STOPPED; the campaign never runs a second worker on a held
   item and, after that, takes it over from the branch plus the note. A heartbeat older than the takeover is not a return.
6. Prompts render by one pass of plain `{{KEY}}` replacement (`render`); values may hold any braces. Never `str.format`
   (row 118). The driver's tests render every prompt kind.
7. Landing order is the approved order; items whose files do not overlap may WORK in parallel, but each lands only
   after its predecessors (status `ready` until then, then a land turn re-merges and re-gates).

## Throughput: go as fast as is safe (rows 128-130)

A campaign that is correct but idle is the commonest failure. Check these before leaving it, and whenever it "holds":

- Concurrency follows memory, not a constant: `max_concurrent(MemAvailable)` (3 at >= 10 GB, 2 at >= 6.5 GB, else 1) and
  `may_start` counts 3.5 GB for each turn admitted this tick and 2 GB for each running turn younger than 15 min (its lane
  stack is still coming up), so the third turn starts only when measured memory is still >= 10 GB with two settled turns.
  Measure a turn + stack on the host (memlog, `systemctl show -p MemoryCurrent`) and set the tiers from that.
- Lanes are ONE pool. Any free reserved lane goes to any item that needs e2e, one item per lane, the item's last lane first
  (`pick_lane`). The turn's result carries `needs_lane`; such an item waits for a lane rather than running a code-only turn.
  The driver stops a lane stack no running turn has held for ~8 min (it holds 1.5-2 GB). Turns use one lane helper
  (`up N TREE`, `env N`, `down N`, `base-tree SHA`) that points the lane at the tree, waits for memory, sets the provider
  mock's worktree, RE-PROVISIONS fixtures when the kit fingerprint changed or the readiness check fails (never a
  `verified` bypass: a consumed fixture means re-provision), and waits for health with the tree's buildId.
- Disk lines from where the host fails: hold at 22 GB free on the host drive, hard floor 18 GB (`disk_hold`). A hold
  runs regenerable-output cleanup AND `media_dedupe.py` (identical lane media hardlinked; 45.75 GB on its first run).
  Worktrees of a monorepo are sparse (cone: the app directory only; ~4.3 GB saved per checkout) and hardlink every
  `node_modules` (root and each workspace) from ONE canonical `npm ci` of the integration branch, refreshed when its
  lockfile changes. A lockfile `npm ci` refuses is fixed at the failing entry; never let a newer npm rewrite the whole
  lock (an 18k-line diff for a one-entry fault).
- Lane database memory: size it for the heaviest page the e2e opens (a 1 GiB Postgres was OOM-killed by pages reading
  whole multi-MB analysis documents; the database restart turned every request into a 500 for seconds). Record the
  query as a product defect; the bigger container only stops it from poisoning unrelated tests.

## General cleanup phase with ratchet targets (row 131)

Named consolidation areas leave the repo-wide ratchets untouched. Add four cleanup items to the same driver, default model with
the same escalation rules, and make the final gate depend on them (phase order: areas -> cleanup -> final gate):

| Item | Work | Measured by |
|---|---|---|
| dead code | unused files, exports, routes, components, dependencies, stale flags, proven by a tool (knip for TS) + typecheck + tests. The af-clean approach ported into the prompt (headless turns cannot load skills): located findings, tri-state reachability ("cannot tell" never deletes), scars (code a fix commit added) kept, one commit per risk tier, and a separate BLIND verification turn that sees only the diff before anything lands. A first tooling chunk adds the tool, its config and a dead-code baseline ratchet | the tool's finding count |
| clones | collapse the largest clone families into shared code in the nearest common owner; divergent copies are listed, not merged | clone count of the duplication baseline |
| structure | split oversized files and functions worst first (the longest functions and biggest files in hotspot directories first), grab-bag directories by feature; public entry modules keep their exports | size/complexity suppression counts |
| conventions | one pattern each for data fetching, error display, form sections and route handlers (permission decided on the server, after the authorization area lands), no unjustified type escapes; each pattern gets a lint rule with bulk suppressions | unjustified escape hatches (a same-line justification comment counts as justified) |

- Chunks of 1-3 hours, targets chosen by the DRIVER (`next_chunk_targets` over `forbidden_paths`): nothing an unlanded item's
  branch changes or declares, nothing another open chunk holds, nothing out of scope (database schema, migrations). Shared
  ratchet files (baselines, the debt lint config) never block and are regenerated on merge. One branch per chunk; an
  `overlap-check` command the turn runs before landing.
- A chunk lands (fast-forward, no land order) only after typecheck, the related unit tests, the debt check with a TIGHTENED
  baseline and the e2e areas covering the touched routes pass, COMPARED TO THE BASE TEST BY TEST (see "Throughput II"). A NEW failure gets one quick fix, then the chunk
  is reverted and its targets are skipped; a revert whose cause is systemic (red base, broken launcher or lane) is requeued instead. Each chunk reports before/after numbers into a ledger and the owner report.
- Pass 1 runs beside the other items on what they leave free; pass 2 follows pass 1 at once (`cleanup_pass`; `forbidden_paths` still keeps it off unlanded items' files). At most two
  cleanup turns at once inside the memory cap, with one guaranteed slot (`order_with_share`) so cleanup does not starve.
- Targets are ASPIRATIONS (`ratchet_targets`: clones -50%, oversized files -40%, long functions -40%, complexity -30%, escapes 0).
  An idle item CLOSES with its reason (`cleanup_close_reason`: target, 2 passes, two final-pass chunks with small gain or
  reverted, no candidate, time window), never parks -- the final gate depends on it, and the report states every missed target and why.
- The owner's rules go verbatim into every cleanup prompt: safety beats size; lowest risk first (proven dead code, exact clones,
  pure splits); skip what the tests cannot prove and list it; never remove anything referenced only dynamically (string route
  names, config keys, migrations, columns, public API fields, env vars) unless proven unused at runtime; behavior-preserving only.

## Model policy for the audit pipeline it resumes

Writers default to Sonnet; the strong model only for hands-on turns and convergence cases that already failed (a
convergence stop handed back, or a converge lease with a recorded failure signature); the overseer on Sonnet. Install
it like any pipeline change (`deploy-kit.sh`): staging, replay-test (`sc_model_policy_sonnet_default`), backup, atomic
move, ops-notes UNDO line.

## Verify before leaving it

- `driver tick --dry-run` prints the plan (what would start, on which model and lane, and why the rest waits) and writes nothing.
- One real default-model turn on a tiny safe item (the initial owner report) completes and is collected into state.
- Both timers enabled, `loginctl show-user <user> -p Linger` = yes.
- `watch.py --dry-run` against a planted sandbox fires every wire and writes nothing; a healthy sandbox fires none.
- The pipeline replay-test passes on the staging copy and after install.

Operate: `driver status`; `driver pause <reason>` / `driver resume` (running turns finish); `driver run-item <id> --mode <m>`.

## The doctor: one simple AI fixer (2026-12-02; UPDATED 2026-12-03; SUPERSEDED 2026-12-04: three questions plus permission, see doctor-required.md; the details below are history)

> Authoritative now: [doctor-required.md](doctor-required.md). Since 2026-12-03 the doctor ALWAYS runs at the top tier (no Sonnet default, no escalation ladder), wakes 20 minutes after its previous run ends, may run 90 minutes with 6 GB, asks three questions every run (not running, not as fast as normal, a source of waste found from first principles), and judges by outcomes. The bullets below are the 2026-12-02 history; where they differ, doctor-required.md wins.

A long unattended run gets exactly ONE AI fixer, and its prompt stays short. The hourly "overseer" with a long prompt and
a catalogue of known stalls was replaced by a doctor with a ~15 line prompt (`durable-runner-template/doctor-prompt.template.md`):
keep the run moving to completion; check status, logs, failed units, memory, disk; if anything is crashed, stuck or repeating
the same work or failure, find the ROOT CAUSE and fix it in code or config (staging, tests, backup, atomic install, ops-notes
UNDO line, lessons line); a hard "never" list (push git, delete data, print secrets, other projects, the audit pause before the
resume step); append a 3-6 line entry (`verdict=OK|FIXED|STUCK`, found, changed, undo) to `doctor.log`.

- Runner (`doctor.template.sh`): launched exactly like the overseer/turn runner (same binary, auth dir, skip-permissions,
  empty strict MCP config), unit with `MemoryMax` and `RuntimeMaxSec` ~25 min, a user timer every 30 min
  (`OnBootSec` + `OnUnitInactiveSec`).
- Single fixer: `flock` on `shared/doctor.lock`; a second start logs SKIPPED and exits. Every mechanical wire that used to kick
  the overseer (`watch.py`, the audit `watchdog.py`) now writes `shared/doctor-trigger.json` and starts the doctor unit instead
  (never while it runs, rate limited). The wires themselves stay: they are model-free and keep working when the AI is down.
  Disable the old overseer TIMER with an UNDO line and keep its files; the resume step must enable the doctor timer, not the overseer's.
- Escalation: Sonnet by default. The runner reads `doctor.log` and uses Opus only when the previous entry is `STUCK`, or the
  two latest non-OK entries describe the same problem (normalised `found:` lines, similarity >= 0.8). A run that ends without
  writing its entry is recorded as STUCK by the runner, so a crashing doctor escalates too.
- The header the runner prepends (run id, time, model and why, the wire trigger, the last 16 log lines) is the only
  context besides the prompt; the doctor re-reads live state itself.
- Verify: start the unit once by hand, show the appended `doctor.log` entry and the timer's next run; test the escalation on
  fake logs (FIXED+FIXED same problem -> opus, STUCK -> opus, OK -> sonnet).

## The hand-off chain to the paused audit (row 132, 2026-12-02)

final gate -> merge into the audit's landing branch -> resume -> audit completion -> owner report must run with nobody watching
and never deadlock. Each link is code, not a prompt:

- Parked work never holds the chain. A parked AREA (or cleanup item) is settled for the land order of later areas, cleanup
  pass 2, the phase and the final gate (`campaign_core.dep_settled`); the final-gate prompt lists the parked areas and gates
  what landed. A parked HAND-OFF item (final gate, merge, push key, resume, report) escalates at once (ALERT + doctor trigger)
  and is re-armed on the strong model after 30 min / 1 h / 2 h / 4 h with a fresh turn budget and the parked reason in its
  prompt (`campaign_core.rearm_due`).
- A parked area with `fu_chunks` must not deadlock the final gate (row 169). Under the campaign-state lock, the driver first calls
  `campaign_core.export_parked_followups(item, <audit-root>/shared/consolidation-queue.jsonl, live_jobs=..., source_dirty=...,
  census_known=True, source_branch=..., source_sha=...)`. The census must cover model turns AND host jobs, the retained source
  checkout must be clean, and the full family list must be known. Unknown census, live jobs, dirty source or malformed queue
  refuses the transfer. Export every pending, blocked, abandoned and inactive-worker `active` family; preserve its full original
  row (receipts and budgets), source branch/tip, area turn receipts and budgets. IDs default to `debt-audit-<area>-fuNN` and
  keys to `concept:<area>-fuNN`; `id_prefix` is configurable. Each row is `status: queued`, `required: true`, `source: campaign-deferred`.
  The queue is validated and atomically replaced under `shared/hotspots.lock`, with file and directory fsync, BEFORE any source
  family becomes `deferred-to-audit` with `prior_state`. Then persist campaign state. Retries after a crash reuse the same IDs
  and preserve claimed/done queue rows. The source item also records `deferred_followups` (the required IDs), so an absent or
  emptied queue cannot erase the promise. The area remains `parked` and settled; the final gate starts immediately on landed work.
- After merge/resume, a consolidation worker must perform the queued centralization: shared implementation, migrated callers,
  safety-net checks and normal landing gates. Deferral transfers ownership; it does not complete centralization. Retain a nonempty
  evidence file and call `Hotspots.settle(id, landed_sha, evidence=<path or list>)`. `Pipeline.completion_blockers()` refuses every
  required row unless `status: done`, `landed_sha` is an ancestor of the CURRENT landing branch and every evidence path is a
  readable nonempty file. It also refuses a malformed queue. Evidence paths resolve from the audit root. Repository/branch use
  `gate.json` (`repo`, `landing_branch`, defaults `repo.git`, `audit-fix-landing`), overridable in `pipeline.json` under
  `clean.consolidation`. Campaign census defaults to `<root>/debt-campaign/state.json` (`items.*.deferred_followups`), configurable
  as `clean.consolidation.campaign_state`; an unreadable/malformed present census, missing required ID or attempted optional
  downgrade blocks close. Queue rows default to required; explicitly optional rows use `required: false`. A branch name, parked
  status, empty receipt or budget-exhaustion note cannot satisfy this guard.
- A supervised recovery helper may continue across resume. Record `shared/recovery-leases.json` as lane →
  `{unit, item, required_ids, job_prefix}`. Before orphan cleanup, idle-lane reap or reservation release, obtain an authoritative
  live-unit census and call `campaign_core.recovery_lane_handoff(reservations, leases, live_units, census_known=True)`.
  Preserve `retained` lanes and `owned_units`; only release `release` lanes and handle `orphan_units` as orphans. A live helper
  owns its exact unit plus exact/prefixed gate jobs. An inactive helper releases only when no owned gates remain; unknown census,
  malformed leases or a live gate without its helper refuses cleanup/resume. `resume_checks` accepts remaining reservations only
  through `recovery_leases`, `recovery_live_units`, `recovery_census_known` facts that prove every retained lane is recovery-owned
  and no orphan jobs remain. Stale/unowned retained campaign reservations still fail the resume gate.
- Reuse gates only for the exact code they checked. If the landing tip is an ancestor of the final-gated campaign SHA,
  fast-forward to that exact SHA and reuse its full final-gate receipt. A diverged landing branch produces a new merged result;
  run the full suite once on that result before landing. An earlier component receipt or a different SHA cannot waive it.
- The resume is done by the DRIVER, deterministically: no campaign turn or debt job running (left-over jobs stopped after a
  grace period), the landing branch contains the merged work, the landing checkout moved to the merged tip (a checkout left
  stale by `update-ref` is moved with `git read-tree -m -u <pre> HEAD`, `campaign_core.checkout_move`; the merge prompt says
  `git -C <landing> merge --ff-only <merge sha>`, never update-ref of a checked-out branch), the repair work branch
  fast-forwarded when it has no commits of its own, EVERY audit tree's node_modules matched to the merged lockfile (from a
  tree installed from the same lockfile, stamp `node_modules/.audit-deps-lock`, else `npm ci`; `campaign_core.deps_source` --
  the pipeline's original copies from the pin are wrong after a dependency change), each reserved lane put down with the lane
  helper, `shared/reverify-held.json` written, the reservations and the pause MOVED to backups, the repair timer and the
  doctor timer enabled, one ops-notes line with the exact UNDO.
- The resume is DONE only when `campaign_core.resume_checks` all hold: pause gone, lanes released, repair timer enabled and
  active, the watcher on, no held failure still on the old tip, the final pass sweeping the new tip, a recheck worker running.
  Not within 30 min -> doctor escalation. While the audit runs, a sweep with no recheck worker, queued repairs with no writer,
  or candidates with no gate for 20 min escalates to the doctor.
- Held failures are re-verified before any writer: with `shared/reverify-held.json`, `Pipeline.reverify_stale_held` takes
  every held failure recorded on an older tip out of the hold as "landed, awaiting the sweep" (attempts kept); the next sweep
  checks it on the merged tip. A pass closes it `fixed-by-merge`; a failure is held on the new tip and released to writers at
  that sweep's end. Without the marker an older held tip (a repair landed mid-sweep) is released as before. Optionally
  a site-specific driver's explicit `resample_carried` opt-in may re-check carried passes; the generic template carries them
  without automatic resampling while retaining the ordinary affected-neighbor checks.
- A case that passed before and fails now is a REGRESSION: hands-on on the strong model with its history (never just re-fixed).
- Fixtures follow the code: the kit fingerprint covers the in-repo fixture kit at the landing tip, so the merge re-provisions
  every stack once; stacks provision from the served tree's in-repo kit when it has one. Every lane's Postgres gets the larger
  memory limit (the OOM kills were not specific to the debt lanes).
- Audit completion waits for the strict completion guard (empty blockers, run-complete on a tip that holds the merged work),
  then the final owner report. The narrative report refresh never takes the only slot ahead of a hand-off item.
- Verify with a REHEARSAL, never on the live run: a scratch root (copy of the state, a scratch bare repo with the live objects
  as alternates, sparse worktrees), every systemctl / systemd-run / lane helper call recorded instead of run; step through
  "all items done" -> final gate -> merge (simulated commit) -> resume (dry run first, then for real in the scratch root) ->
  the pipeline's sweep of the held failures on a sandbox copy of the shared state -> completion -> report.

## Throughput II: ready means land, compare to the base, progress means a landing (row 133, 2026-12-03)

An overnight campaign ran busy for 8 hours and landed nothing: finished areas waited behind a land order for two slow ones,
every cleanup chunk reverted because the BASE was red, two areas reported "progress" for 5-6 turns each, and the doctor counted
"turns running" as progress. The rules, all in code (`campaign_core.py`, `gate_compare.py`):

- **Ready means land.** There is no land order. A READY item gets its land turn first (`order_ready_first`, one slot above the memory
  cap): merge the newest integration branch into it, re-run the gates the merge can affect on the merged result, compare to the
  base, fast-forward with a compare-and-swap `update-ref` (a concurrent landing fails safely: merge again).
- **Land the finished slice** (`after_landing`, `land_ultimatum`). Every area prompt says: land what is finished as soon as ITS gates
  pass; report the rest in `follow_up`; the driver continues the item from the landed tip (bounded, the leftover is then reported,
  never held). After two turns in a row without a landing the next prompt is an ultimatum: keep the commits whose gates can pass,
  move the rest to a side branch, land. Two areas with commits conflict only on files both really changed, not on a broad declared prefix.
- **Compare to the base, test by test** (`gate_compare.py`, `differing_tests`, `rerun_verdict`). A candidate passes a gate when it
  introduces no NEW failure relative to the unchanged base. A differing test is re-run ONCE on both trees: fails on the candidate and
  passes on the base = real; passes on the candidate = flaky; fails on both = base-red, appended to the shared known-red list that
  every gate reads. A red or flaky base is never a reason to revert or to hold a landing; static guards compare the same way.
- **Systemic reverts are requeued** (`revert_outcome`): a chunk reverted because of a red base, a launcher that cannot reach the
  user bus (export `DBUS_SESSION_BUS_ADDRESS=unix:path=$XDG_RUNTIME_DIR/bus`), a lane that never became healthy or a stale guard is not
  skipped and does not use the item's budget (at most 2 requeues per target); a convention track only opens chunks on directories that
  still hold violations.
- **Progress is a landing** (`progress_fingerprint`, `stuck_for`): the stall wire hashes the landed shas, the ratchet metrics and which items
  reached or left done/parked/ready. Turns running, turn counts, transcripts and hand-off edits are activity, not progress; 2 hours
  without a change is STUCK even while turns run, and the trigger text says to look for ready-but-unlanded items, red-base gates,
  overlap waits and oversized scope. (Doctor templates should define progress the same way.)
- Owner guidance on centralization is applied so it cannot stall landing: write the missing tests first but only inside the slice, land the
  tests and the centralization that is finished, list the rest.

## Throughput III: cache the base, tier the gates, serve a build, hard-limit big areas (row 137, 2026-12-03)

The first campaign spent most of a gate re-running the SAME base: every cleanup chunk and every area gate ran the safety-net specs on the
unchanged base, served its own Vite dev server per lane (~2 GB RSS each), and two big areas took 6-7 turns without landing. Four changes,
all generic (templates in `durable-runner-template/`):

- **Base results are cached** (`base_cache.py`, driver command `base-results`). Results are stored per (integration-branch sha, spec file,
  spec content, lane fixture fingerprint). A gate asks for the specs it needs; cached ones are returned and ONLY the missing ones run on the
  base (served on the turn's lane by the helper), then the candidate runs. The key contains the sha and the fixture kit fingerprint, so the
  integration branch moving or a changed kit is an invalidation by construction (old shas are pruned after 12 h). Hit/miss counts go to the
  campaign log and `base-cache/stats.jsonl`. `gate_compare.py` still re-runs a differing test ONCE live on both trees: a `--base-rerun`
  whose `.meta.json` says it came from the cache is refused.
- **Gates are risk-tiered** (`risk_tier.cjs`, driver command `risk-tier`, recorded per chunk in the cleanup ledger). A chunk whose every
  branch commit only deletes whole code/test/doc files, de-exports or deletes top-level declarations and imports (no evaluated initializer,
  no bare import, no `export default`), edits tests/specs/docs and tightens ratchets, with every surviving statement byte-identical, is
  tier `static-only`: unused-code finder + typecheck + related unit tests + ratchets + a blind verifier, no browser gate. Dead-code chunks
  batch every proven-unused export of a feature directory (about 400 deleted lines) instead of a handful. Everything else, and every
  clone/structure/convention chunk, keeps the browser gate (they may group 2-3 small candidates). The final gate runs everything. The
  driver recomputes the tier at landing and flags a claimed-static chunk the check calls browser.
- **Lanes serve a production build** (`web-mode.sh`). Build once per served tree sha into a shared cache, serve with `vite preview` on the
  same port with the same proxy rules; per-lane fallback flag file (`web-dev`), automatic fallback to the dev server when the build fails.
  Measured: web process ~2.0 GB -> ~0.1 GB RSS, build ~30 s once per sha. Code behind `import.meta.env.DEV` is absent from a build; verify
  the safety-net page-load specs on a build before making it the default (the default is a control file, not an edit).
- **Hard limit for big areas** (`hard_limit`, `hard_limit_outcome`, `followup_chunks`, `chunk_after_turn`). An area turn that has already
  used 3 turns without landing gets a "land what passes now, queue the rest" prompt (rest on a side branch, follow-ups listed as small
  families). If that turn still does not land, the DRIVER splits the unlanded diff into follow-up chunks (<= 12 files / 500 lines, docs and
  specs first), each on a fresh branch from the integration branch, scheduled one at a time like cleanup chunks (own lane, only its files
  held, so cleanup and other areas run beside it), gated small, landed or ABANDONED after 2 turns (reported, never held), recorded in the ledger.

## Throughput IV: the doctor must find speed-ups on its own, and six obvious ones (row 138, 2026-12-03)

After twelve hours the coordinator, not the doctor, spotted that roughly half of all turn time ended reverted or not landed (cleanup-structure 274 min and 0
landings, clones/conventions 308 min and 4 landings, one area at ~103 min per turn, another at 306 min for one landing). Owner: "make sure the watch dog picks
up on ideas like that so that next time I ask there won't be any obvious ways to speed it up." Two parts, all generic (templates in `durable-runner-template/`):

- **`efficiency` (driver command, `efficiency.py`)** reports minutes, outcome mix, minutes per landing, revert/failure causes, gate order and time to first failure,
  idle capacity, overlap conflicts, base-cache hit rate and tokens per landing per item and per chunk kind, and prints FLAG lines with a fix category
  (rules: NONLANDING, SLOW_LANDING, LONG_TURN, UNUSED_CAPACITY, GATE_ORDER, REPEATED_REVERT, BASE_CACHE, OVERLAP, NO_LANDING; see doctor-required.md). The doctor is now
  minimal (2026-12-04, doctor-required.md): its prompt no longer requires running it and nothing is injected, so the report is for the run's own tooling and the owner.
  The driver samples capacity every tick (`capacity.jsonl`: memory, running, ready, waiting) so idle slots are measured, not guessed.
- **Six speed-ups**, each enforced by code, not only by prompt:
  1. *Move-only structure splits* (`move_only.cjs`, command `move-only`, tier `move-only`): a split that moves whole top-level declarations unchanged into new modules and
     only rewrites import/export lines is verified mechanically (AST identical per moved declaration; every other statement stays in its file, unchanged and in order;
     no import rewired to a different implementation; every name a surviving file exported is still exported, re-exported from the new module; inert initializers only, which includes reads of the file's own imports) and lands with typecheck, related units and
     check:debt, no browser gate. Function-length splits that change code keep the full gate. The structure prompt prefers move-only splits, largest files first; the ledger records the tier.
  2. *Fail-fast gate order* (`gate_order.py`, command `gate`): typecheck, related units, check:debt/lint, then the browser comparison, every chunk and area gate through the
     helper, which refuses a later tier before the cheaper ones passed on this tree content, stops everything after a failure, and records timings per gate
     (ledger and `efficiency` read them). Reverts are classified by cause (base-red, infrastructure, wrong target, lint limit, candidate regression) and each systemic cause is
     fixed at its source, then the targets are re-queued where safe.
  3. *Candidate preflight*: before a cleanup chunk takes a slot the driver checks its targets with a few `git grep`s (unit tests importing it, directly or one hop away; safety-net specs
     naming it; known-red base tests among them) and orders covered candidates first; untested ones are chosen only when nothing else is left and carry a "needs characterization
     first" block in the prompt.
  4. *Turn time cap*: area and follow-up turns have a 45 min soft cap (the prompt says land what passes or hand back smaller follow-ups) and a 70 min hard cap: the driver stops the unit,
     refunds the attempt, snapshots uncommitted work and splits the unlanded scope into follow-up chunks (a follow-up chunk turn counts toward the chunk's budget instead).
  5. *Concurrency*: 4 turns at MemAvailable >= 12 GB, 3 at >= 10, 2 at >= 6.5, else 1, with the per-stack estimate recalibrated for production-build lanes (~1.0 GB stack,
     2500 MB per started turn, 1500 MB per young turn).
  6. *Disjoint targets*: no two concurrent chunks of any kind may hold overlapping files (cleanup vs cleanup and cleanup vs follow-up included); an idle holder blocks only if it took
     its files earlier, so two idle holders never wait on each other.

## Throughput V: what running jobs in parallel taught, ported back by the doctor (row 139, 2026-12-03)

Five generic fixes a run's doctor made in one afternoon, now in the template (each with a FLAG rule in `efficiency.py` so the next run is told about it):

- **Capped model with live host gates (ORPHAN_GATE)**: a model turn that hits its cap while supervised host jobs still run must not release the item's lane and files.
  `campaign_core.capped_gate_recovery` / `gate_wait_state` turn the requeue into a gate wait that keeps the ORIGINAL job receipts (an unknown-verdict checkpoint: no gate is inferred
  passed, failure history is kept, the continuation verifies each receipt's source against the current candidate and latest main).
- **Follow-up ownership and queued scope (QUEUED_SCOPE)**: a split area owns only its ACTIVE follow-up chunk plus the files its branch really edits (`overlap_scope`); queued families are
  future work. Two whole areas that both have commits collide only on files both really changed (`areas_overlap`).
- **npm project directory (GATE_CWD)**: a Git worktree root can sit above `package.json`. `gate_order.py run` resolves the single nested manifest (`GATE_NPM_SUBDIRS` pins it) or fails with
  exit 2 BEFORE a compiler starts; the Git tree key stays on `--tree`. Together with the `--` CLI fix, setup failures are flagged from gate logs (GATE_SETUP).
- **Silent partial replay (REPLAY_SELECTION)**: `replay_selection.py` generates selectors from reporter identities (tags, trailing spaces preserved), validates the whole `--list` census before
  any browser starts, keeps completed paired evidence and runs only identities missing on each tree. `gate_compare.py` now rejects missing or skipped coverage, canonicalizes statuses and
  never lets the known-red ledger excuse a current regression. `base_cache.py` validates the whole selection first and runs misses in checkpointed batches (`TEST_FULL_CENSUS=1`).
- **Retry classification**: `campaign_core.revert_outcome` retries only infrastructure or base failures. A candidate regression is never retried, passing-gate detail ('executed base') is not
  failure evidence, and 'no new regressions' is not a finding.


## Parked-family deadlock detection (row 169)

`efficiency.campaign_deadlock(state, stamp, freshness=900)` reports `FLAG DEADLOCK` when a fresh planner has ready=0 and
running=0 while a pending item's dependencies include parked areas with unresolved families. It ignores stale state, deliberate
holds, live turns, gate waits and externally held work. The fix category is `durable-audit-handoff`: perform the durable transfer
above, run final gate/merge/resume and keep required implementation/evidence outstanding at audit close.

Gate npm project inference also covers `npm ci` and its clean-install aliases, including leading boolean flags. The inferred
package directory changes only npm's working directory; the original `--tree` still identifies the gated Git content. Explicit
npm prefix/global modes keep their requested semantics, and a missing manifest refuses the command before a receipt is charged.

Audit preparation may run during the resumed frozen sweep (`pipeline.json` `stream_sweep_failures: true`), with landing gates
held until its fix phase. Extra recheck starts and writer admission both account for warming-stack projections; see
[final-pass-and-close.md](final-pass-and-close.md). Owner pauses, recovery lane reservations and job ownership remain binding.

## Independent helper checkpoint ingestion (row 173)

A helper may checkpoint exact unit strings in `wait_for_jobs` or `live_job_units`, or registered receipt objects in
`live_jobs`. Before continuation admission, use `campaign_core.normalize_wait(checkpoint, registered_receipts,
exact_unit_state, job_prefix=..., candidate_sha=..., source_dirty=False, previous_state=...)`. The driver supplies receipt
rows only after validating their retained paths and owning turn, and supplies an authoritative exact unit census with
`active`, `inactive` or `unknown` values. Prefix matching uses a component boundary so another item's jobs cannot be adopted.
Registered expected candidate SHAs and copied turn/source identities must match; missing observations remain unknown.

The canonical `checkpoint.wait_for_jobs` retains active and unknown units. Only definite inactive exits clear a wait; unknown
registration/source, dirty source and source drift retain ownership and forbid continuation. Source drift never relabels the
retained candidate. `may_continue` permits only the ordinary driver's model continuation, never integration or landing. The
normalizer never infers a gate pass, completes required queue rows, resets correction/replay budgets or starts a helper.
A stale `ready` marker cannot bypass jobs still present in the gate wait.

For file ingestion, `normalize_wait_checkpoint(path, ...)` retains the original exact bytes under
`normalizer-evidence/checkpoint-<sha256>.json`, fsyncs that evidence before atomic checkpoint replacement, and changes only
`wait_for_jobs`. The caller holds its normal driver serialization; concurrent checkpoint changes refuse install. The returned
`state` is a stable observation snapshot; save it and feed it back as `previous_state`. Wake the normal serialized driver only
when `wake_driver` is true. A separate heartbeat may advance without a state-change wake; no project-specific daemon is needed.


## Final-area union batches

When several remaining families share a cold compiler, provisioned fixture stack or browser suite, prepare one isolated
aggregate and run the union of their required gates once on its frozen source. Record the exact participating family IDs,
base and candidate SHAs, required spec files and authored assertion identities before starting. Each family must have positive
characterization of its own new assertions on the current base before its production change; a paired red result or an inherited
known-red receipt cannot provide that proof. Make the actual shared production implementation, migrate the callers and remove
the old copies, with scoped anti-copy guards where applicable. Tests and notes alone do not complete consolidation.

Union execution must cover every family's critical role, visibility, transport and boundary cases, with a manifest mapping each
family to its required identities and final receipts. Shared setup does not permit dropping a required file or treating another
family's pass as evidence. Retain original failed attempts, exhausted correction budgets, source receipts and reasons separately
from newly authorized preparation and aggregate proof. A renewed batch never resets history. Resolve file overlaps explicitly
in the aggregate, run affected existing and new guard contracts before freezing, and keep focused preparation separate from
formal ordered gates. Reuse completed exact-source receipts; do not start a second full suite while the first remains valid.


## Disjoint full-browser census (row 174)

A large final browser suite configured with one worker should use independent provisioned lanes when memory and explicit lane
authorization permit. `final_browser.py run --tree TREE --sha FULL_SHA --list browser-list.json --specs-file specs.txt --out
candidate-browser.json --step final-browser --parent-step coordinator` runs inside the registered final-gate coordinator job,
after real passing typecheck, unit and static tier receipts on the same source. The audit remains deliberately paused. Supply
`DEBT_A` (or `AUDIT_RUNNER_ROOT`), optional `DEBT_CAMPAIGN_DIR`, `BASE_CACHE_PROJECT_SUBDIR`, `BASE_CACHE_PW_DIR`,
`FINAL_BROWSER_SPEC_ROOT`, `FINAL_BROWSER_LANE_CONFIG`, `FINAL_BROWSER_LANES` (default `4,5,7`), `FINAL_BROWSER_JOB_PREFIX` (default
`debt-job-final-gate-`) and optional `AUDIT_HOST_MANAGER` for the systemd host fallback. The surrounding driver provides its
usual `lane.sh up/env/down` and `job.sh` adapters; neither an application path nor a host account is embedded in the helper. Copy `final-browser.example.json` to
`config/final-browser.json` (or set `FINAL_BROWSER_LANE_CONFIG`) with each lane's non-secret API, web and database identity;
shared or missing identities refuse shard admission. These identities must describe the actual provisioned adapter endpoints.

Collect the saved JSON list and file selection with the actual Playwright config. The coordinator re-collects that exact selection
on the clean committed source before provision, balances whole spec files by listed case count, admits at most the memory-safe
lane count, provisions each independent fixture stack once, and submits normal supervised jobs. It records immutable plans,
original lease bytes and per-file checkpoints. `base_cache.resolve_candidate` checks the committed SHA before and after every
batch and cache-only return; retries retain completed exact-source files. Absolute reporter files normalize only against the
explicit project root; project-relative and configured spec-root-relative files match exact paths, never guessed suffixes.

Merge `campaign_core.final_browser_lane_holders(root, state, exact_unit_state)` into the driver map used by both admission and
idle reaping. Pass `final_browser.protected(...)` values as `final_browser_protected` / `final_browser_errors` into `resume_checks`; resume refuses while either remains. Permit an extra reserved lane
in the lane adapter only when `final_browser.py authorize --lane N` succeeds for `DEBT_ITEM=final-gate`. A registered active
coordinator owns children pending launch; unknown or malformed ownership keeps lanes protected, and only an authoritative
all-inactive census releases them. Lease admission uses its own lock and atomic registry replacement; no model is launched.

A final receipt requires each child job's exact unit and `EXIT=0`, complete metadata for the frozen SHA and current fixture
fingerprint, disjoint test identities and the entire listed union. Missing, extra, skipped-positive, unknown-status and runner-error
results refuse the receipt. Complete coverage retains test failures as failures: run the normal base/candidate comparison and
required positive-assertion checks before declaring a gate passed. `efficiency.browser_serial` measures the actual collected case
and file counts, configured worker count and recorded non-inherited browser seconds; `FLAG BROWSER_SERIAL` recommends
`disjoint-final-lanes` for a large one-worker final census without a parallel plan. It does not invent time savings.


## Aggregate preparation and publication are separate (row 175)

Do not wait for the audit's fix phase to launch isolated aggregate preparation and its gates. Once final gate and merge are done
and an exact producer is ready, `integration_core.preparation_admission(items, producers, census_known=True)` admits that work
even while the audit has live frozen-sweep windows or another owner has a publication hold. It neither installs a hold nor changes
source, queue, pins, windows or verdicts. Its producer facts come from authoritative validation of the clean frozen SHA, inactive
producer/empty jobs, original required-family/obligation catalog, actual production migration and positive characterization.
`verified_source_sha`, `verified_obligations`, `production_ready` and `positive_characterization` are validator outputs, never
self-declared readiness from the model. Every configured original obligation needs executed source-bound proof; do not shrink
a catalog to the implemented subset. Domain-specific receipt validators stay in the project adapter.

The isolated aggregate runs normal gates on its exact committed source. `verify_union_coverage` checks the required-family
manifest against the complete selected unit/browser union. Preserve original exhausted failures and budgets; this overlap grants
no correction or gate waiver. A missing publication hold during preparation is normal and must not trigger model churn.

Only once the gated aggregate is actually ready to publish, acquire the locks shared with the real recheck and landing drivers
(the template's `shared/recheck.lock` serializes the runner, and the normal landing transaction owns `shared/landing.lock`;
include queue/hotspot locks when transferring ownership). Reread the current final state, authoritative live-window census,
registered exact owner and landing tip under those locks. `integration_core.publication_plan` refuses an owner pause, unknown
owner/source proof or changed landing-tip CAS; it waits for phase `fix` and a known map without live windows, and preserves a
valid foreign hold. Only that boundary returns a five-minute owned hold plan. Persist its receipt and exact original hold bytes
by hash before replacing the hold, then use the existing serialized landing transaction and expected-tip CAS. The pure helper
never performs publication; callers must revalidate/abort on a changed source, tip, window or ownership fact. Release only the
matching owned token after publication or definite owner exit, restoring still-valid original foreign bytes where applicable.
Renew only for the same authoritative active owner while actual gated publication remains ready; never renew from unknown
census or during long preparation. No new supervisor daemon is needed in the generic kit.

A failed or timed-out service client does not prove the host failed to start. `startup_rollback_safe(owner_state, own_jobs)`
permits reversal of transferred reservations only for an exact inactive owner and a known empty owned-job census. Active or
unknown state retains ownership for the ordinary serialized controller to observe.


## Ready-helper lane handoff after resume (row 177)

Resume may remove an inactive producer's campaign reservation after its exact source and required-family proofs are ready.
That missing entry is not a permanent launch failure. `lane_handoff.ready_transfer(root, lane, old_lease, reservations,
observe, new_unit=...)` takes the **same real** `shared/recheck-LANE.lock` used by audit windows, nonblocking, before source
preparation or any lease/queue mutation. `observe()` runs only after that lock is owned. Supply canonical lane IDs and fresh
facts from the registered source/readiness validator: clean verified SHA, all exact required IDs, ready inactive producer and
empty owned gates, and the original retained owner marker. A crashed/unready producer, mismatched marker or foreign reservation
is refused. Existing campaign-style ownership is accepted only with that exact retained marker.

A missing reservation may be reacquired only with known empty selected audit window, authoritative inactive selected worker
and supervisor, and an inactive selected stack. Other lanes may continue their frozen windows and retain reservations. Busy
locks, active jobs or unknown census raise `LaneHandoffWaiting` (`exit_code=75`), a typed read-only wait: ordinary controller
retry, no model launch, no budget charge and no permanent `launch-refused` marker. The generic recheck runner also acquires this
lock before setup, so a window cannot start between the idle check and ownership transfer. If it loses that race, unstarted
cases become stalls for a later sweep, never inferred verdicts.

The helper returns a pure transfer plan preserving original lease fields/budgets, original reservation absence and all other
owners. While the lane lock remains held, take the normal campaign/hotspot/queue locks, reread/CAS the exact old ownership and
required rows, archive original queue/registry bytes, then commit the new exact owner/job-prefix lease, reservation and queue
helper together before launching. Restore exact original bytes and file absence on a definite inactive/empty failed startup;
active or unknown host startup retains ownership. Source worktree creation/preparation belongs after safe lane admission, not
before. The generic kit adds this fact/lock seam without a project-specific launcher or daemon.


Formal unit content reuse after an explicitly authorized test-only correction uses `unit_content.py` and `unit_content_runner.py`. Require the exact committed diff to equal the complete explicit existing-test allowlist, identical production/config/lock content, recorded relevant semantic environment and complete full-file discovery. Seal authentic original raw reports, or complete normalized reports backed by every exact-source/content/config per-file cache entry. Preserve genuine original failed/skipped/collection-error files and duplicate occurrence evidence explicitly; missing/unknown file coverage holds. Every changed file must execute fresh inside the registered active formal unit job, on clean exact source, with its explicit required positive count. Never import isolated diagnostic passes or turn reused results into a live paired replay. Exact reviewed one-to-one title aliases may account for title-only restoration; never infer aliases. The composite declares source `content-reused`, retains old SHA/report hashes, failures and nonpositive/file-error history, and records only changed files as newly executed. Old ambient environment that was not recorded must be stated explicitly; an owner may accept the retained registered driver/config and fixed semantic environment as the narrow authority, with all known relevant differences refused. Normal correction/replay budgets and final obligations still apply.


## Page-data lifetime across navigation (row 179)

A readiness tracker must keep ordinary current-document JSON, scripts, styles and document requests pending until actual request completion; response headers, elapsed age and stable headings do not complete them. Explicit event-stream responses may cease blocking once identified. A real full main-document replacement may leave abandoned old requests without a finish/failure event. Use the neutral origin-configurable `durable-runner-template/page_data_readiness.mjs` binding: record incoming main-navigation request order, then reconcile only on Page DOMContentLoaded with that recorded request boundary. Remove only older pending lifetimes, retaining the incoming document and all newer data/code. Failed/aborted navigation, SPA URL changes and subframe lifecycle events cannot authenticate that boundary. Do not clear all pending requests on framenavigated, age-expire data or relax readiness deadlines/landmarks.

Before adopting a repair, retain the original failed raw network/trace evidence, reproduce old FAIL/new PASS with the identical lifecycle contract, and run positive tests for slow JSON, headers, parallel failures, full replacement, new JSON/scripts, abort, SPA, subframe and same-URL reload. The generic replay executes actual Node contracts against frozen old and repaired bindings. Browser event-order diagnosis still needs actual browser proof and normal exact-final-source gate confirmation in the project adapter; isolated contracts never pass a failed deployed receipt, reset a budget or complete a required queue row. Wire the helper into the project's real fixture and include its positive contracts and affected browser flows in the final union.


## Published early source admits isolated integration (row 182)

A producer with complete exact-source production, characterization, obligation-census and gate proofs, clean source, authoritative inactive owner and empty owned-job census may begin isolated aggregate preparation/gates before the full final browser closes. The alternative transition must come from `integration_core.read_published_preparation(root, unit_state)`: it imports the configured `early_audit.validate(source=True)` and obligation validator, requires actual cheap-tier receipts/clean immutable source/landing ancestry, exact registered active normal final parent and owned turn, required source-bound final queue ownership, and the durable normal-CAS publication receipt with every configured publication lock. Hash the marker/receipt in the request. Missing, stale, unknown or model-declared facts hold read-only; no sweep hold is acquired at preparation launch. This is an optional validated early_snapshot argument to preparation_admission; it never replaces producer readiness.

The early source remains explicitly pending full final validation. `publication_plan` now requires an explicit authoritative `final_transition_closed=True`; absent/false/unknown returns waiting-full-final-closure even at fix with no windows. The adapter must prove normal final/merge closure, settle the required full-final obligation with readable exact-source evidence, and check actual passing nonpending/non-skipped/non-override final browser before supplying true. Then retain ordinary owner/aggregate gates, pause handling, locks, known empty-window boundary, short hold and landing CAS. An early integrator checkpoints waiting-boundary and yields to model-free supervision until that closure. Preparation, passing cheap gates or a service exit never completes a required queue item or passes a failed full final receipt.


### Explicit cheap-gated publication with a pending full final gate

`early_audit.py` is opt-in: `config/early-audit.json` binds repository, attached landing tree/ref, debt ref, campaign directory, job prefix, two browser lanes, independent audit lane, repair lane, all actual publication/recheck locks, idle-unit census and an explicit site adapter. The adapter supplies existing recovery census, audit preparation, repair-only policy, publication-idle proof, normal audit worker argv, and `browser_stack_ready(lane, tree, sha)`: this must prove fully allocated fixture readiness and live exact-build health, not an active warmup unit. Missing configuration or proof holds.

After all three actual cheap tiers, `prepare` creates the required source-bound full-final queue obligation before normal locked CAS and attached-worktree fast-forward publication, then arms a marker with a retained publication receipt. The browser parent locks exactly two configured lanes on this frozen candidate; every lane prepares once, retains per-file checkpoints, and emits a source/owner-bound readiness receipt only after full health. `campaign_core.drive_early_overlap(..., serialized=True)` belongs inside the existing serialized tick: only both live registered ready shards, exact source/receipt/queue, idle selected audit lane and normal memory floor can activate its normal worker. Stable typed waits are recorded only on change; no model or separate activation poller is needed. Keep source-bound full-final pending and hold writers/gates while their repair stack belongs to browser. Normal final closure and lease retirement release the hold; every required row, complete exact browser identity union and next-sweep verification remain mandatory.

Streaming gate dispatch must call `gate_launcher.launch_due` or `landing_gate.py kick --slot N --unit UNIT`, which filters the same per-case pinned frozen-sweep admission used by the normal claim/landing transaction. An unconditional global sweep hold must not bypass this predicate; unknown census, owner pause, early repair-stack hold and memory floors still prevent starts.

Strict paired JUnit comparison uses `junit_pair.compare`: verify explicit clean source roots/full SHAs and equal project-relative location, normalize only those exact roots at component boundaries, retain the entire failure text/attributes and all identities. Changed assertion/message/type/line/code, foreign roots, skipped/missing/duplicate or unknown runner counts hold. Original raw failure reports remain retained.


### Reviewed unchanged-input evidence reuse

`docs_cheap_reuse.py` runs only inside a registered normal supervised job and source-bound compiler gate. An explicit reviewed packet binds old/new full SHAs, exact Markdown paths and hashes; every other tracked production/test/config/lock/inventory byte must match. It revalidates prior successful tier rows and sealed original/corrected unit manifests plus exact composed full-report hash, then writes explicit input-reused compiler/unit rows preserving original source/artifacts/environment limits. Fresh actual static on the new exact source remains required. It never claims a new full execution or resets spent corrections.

For an owner-authorized initial-final/candidate browser comparison where only reviewed unit tests and proof Markdown differ, `browser_input_reuse.prove` requires all other tracked runtime/browser/spec/support/config/lock/fixture objects identical and excludes any literal runtime import of those unit tests. Missing/uncertain inputs hold. `reuse` requires the actual complete current-source browser union, exact native plan, every registered child EXIT0 and source/fingerprint, disjoint full identity union, no positive skips and an exhaustive separately reviewed source-attributed authored-positive ID list. Its baseline metadata says content-reused with the real executed SHA and original artifacts; it is never a second live execution or paired replay. Full actual failures remain retained; critical breakages, authored positives, strict final obligations and normal re-verification remain mandatory.

Required supplements stay open independently of their parent. A `supplementary_obligations` list may contain required children with unique nonblank `id`, explicit boolean `required`, and `status`. Each required child needs its own `done` status, `landed_sha` on the current configured landing branch, and readable nonempty `evidence`; a done or optional parent cannot supply these proofs. IDs must be unique across the queue and nested supplements. Duplicate IDs, malformed children/flags/lists, and missing child proof block completion. Existing rows without this field keep their existing proof requirements. See incident185 and `RT:sc_required_supplements_cannot_hide_behind_done_parent`.


Declared early audit workers need a bounded 4 GiB cold-setup budget while preserving the normal 6500 MiB host admission floor. `worker_memory.py` reads only the explicitly configured source-bound managed unit; unknown/foreign/inactive process observations authorize no resource action. `WORKER_MEMORY_CAP` identifies measured near-cap cold preparation with host headroom. `DEPENDENCY_COPY` identifies actual full installed dependency copies, preserving original source/window/raw evidence. `cold_prepare.py` creates a detached worktree without checkout, applies the explicit project sparse cone before materializing tracked files, then hardlinks installed dependencies only after exact package-lock and installed receipt validation. Existing `.audit-deps-lock` or `.debt-canon-lock` receipts must match; conflicting/missing receipts, existing partial destinations and cross-filesystem targets refuse without full-copy fallback. Retain old partial setup and zero-verdict failures, preserve frozen sweep ownership, and resume through the normal supervised path; no browser or replay verdict is implied.

Browser test-helper-only corrections can reuse a sealed prior native census only through `browser_content.py`. Require an explicit exact-source dependency review, exited registered native job/log and prior report/metadata hashes; all runtime/config/lock/shared-harness/baseline/fixture-kit inputs remain unchanged. Actual TypeScript AST/module resolution forces changed, transitively importing, unresolved or dynamic specs to execute on the new source. Explicit outside-suite unit exclusions require a separate review and repository-wide runtime import refusal. Force additional current-source files for live-only measurement/positive obligations. Compose the entire identity census with no missing cases or new skips; retain original failures and executed-source provenance as content-reused, never live or a second paired replay. Any unknown or changed input refuses. Keep typecheck/unit/static and actual fix verification mandatory.

Failed final-browser resources and product completion are independent. The optional early-audit adapter may set `retire_failed_browser_resources: true` only with explicit `model_prefix`, `browser_stack_units` and `normal_gate_units` census. `early_resources.retire` runs under the existing campaign lock, requires the complete exact native identity census and every registered job/model/stack inactive, retains sealed failures and pending required final gate, and atomically removes only configured browser reservations. Unknown/incomplete ownership refuses. Call `campaign_core.final_continuation_allowed(root)` before final ready-item admission, lane selection AND ordinary resume in that same serialization; prepared/retired ownership forbids campaign reclaim until explicit reconciled rearm. Success follows normal gate closure. Do not clear final obligations or rewrite reports to free resources.

When repair wake is intentionally held during early overlap, configure an independent declared `result_stream_unit` and exact existing `result_sync_argv`. `early_stream.py` calls only the source/run-bound existing final-sync harvester under its normal final lock every60seconds; it never starts dispatch, writers or gates and stops once overlap is no longer active. Preserve accepted Praxis failures immediately rather than waiting for the whole browser window.

A legacy global-reference key may change while the actual executed source selects its own unchanged fixture kit. `browser_fingerprint.py` accepts explicit sealed root inputs, presence markers, ordered reference blobs, prior source-kit selection review and selector script; it reconstructs exact old/new native keys and proves source-kit/shared inputs unchanged. Its new report/metadata proxy is explicitly `content-reused`, preserves original execution SHA/failures and sealed native provenance, and rechecks every component immediately before publication. Never modify native cache keys, receipts or `base_cache.fingerprint` while jobs are owned; unknown components refuse and a proxy never counts as fresh browser execution.

For new checker turns, `checker_policy.select(root, ids, cfg, unit, states)` supports explicit `checker_policy.default_model` (for example `sonnet`), `hard_repeat_role` and `hard_repeat_model`. Actual retained repair attempts>=2, convergence stops, automatic hands-on turns or an owner hands-on flag select the declared hard role; a converge marker alone does not. Do not interrupt an existing checker. Resolve engine, sandbox binds and wrapper with that SAME role (`checker_policy.launch_binding`), pass its model tier and preserve the full selection in the assignment. The existing per-role engine config owns actual model/effort; default behavior remains unchanged when not configured. Evaluate throughput from accepted source-bound verdicts and elapsed browser time, never model activity.

Source-only writer preparation may overlap a frozen final browser gate when explicitly enabled for its validated exact source. Admit only accepted failed cases on that source, reserve warming/model memory and keep stack, browser, candidate and landing gates held. The host archives only claimed edits at retained WIP refs; prepared leases remain active unfinished work. Resume verification once on the same charged attempt with the remaining aggregate model-time budget. Require actual browser proof and all normal gates before publication. `writer_preparation.py`, pipeline helpers and WRITER_PREPARATION_HOLD enforce this; default remains disabled.

A disappeared frozen collector with a sealed registered-start/host-journal OOM result is a failed native job, never a pass. Preserve its original plan, partial report, metadata and even an empty log. The normal NEW registered recovery job records independent ownership in `final-browser-leases.json.recovery_jobs`; use `final_recovery.py` with explicit source/plan/report seals, the ENTIRE original lane selection, selected self cgroup, authorized6GiB cap, four-file process-local native batches and unchanged postwarmup6500MiB floor. Existing exact complete per-file cache entries are reusable; the incomplete batch must run again. Warmup remains in the normal lane adapter and admission precedes arming cleanup traps. Native fingerprints/cache keys and other live jobs stay unchanged.

After ALL registered producers are definitely inactive, `final_reconciliation.publish` under existing campaign+lease locks may seal a separate complete/disjoint failing native census using selected complete source-bound recovered reports and original exact OOM journal/start evidence. Every original report remains untouched; every native failure or unexpected positive skipped identity appears in `unresolved_obligations` with required:true/status:unresolved. This census may support inactive resource retirement, while required full-final remains pending and `fresh_gate_pass` is false. It cannot grant a final PASS or remove a known-broken product finding. `early_resources` revalidates all seals/identities/source/owners before releasing only restored browser lanes; normal final continuation and resume stay held.

`shared/worker-oom-events.jsonl` may index only sealed archived declared final lease, registered job, source-bound partial metadata and exact host journal artifacts beneath the campaign root. `BROWSER_WORKER_OOM` checks source, unit, registered start/terminal OOM time, native checkpoint lifetime and observed peak, deduplicates events and fails open for unknown/foreign/tampered evidence; it performs no resource action.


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


Browser evidence composition accepts ordinary tracked source modes100644 and100755 only when the mode remains unchanged across sources. Mode changes and symlinks refuse; executable bits never waive unchanged runtime, complete identity census, dependency closure or failed-result provenance.

## Worktree reaper: no stray worktrees, no lost branches

A multi-lane campaign leaves worktrees and branches behind (base trees, staging trees, rejected attempts, prepared fixes), and the finished work in
them is easy to lose. `durable-runner-template/worktree_reaper.py` is the generic guard and the campaign tick calls `worktree_reaper.tick(...)` on every
pass. It never deletes: a branch contained in an integration ref moves to `refs/archive/merged/<name>`, a rejected or superseded attempt to
`refs/archive/wip/<name>`, a dirty tree is committed to a WIP ref (deterministic, so identical dirt is stored once) before its worktree is removed, and
unmerged work no item owns is copied to `refs/archive/rescued/<name>` and appended to `rescued-work.jsonl` (branch, sha, files, summary, whether the
consolidation queue already tracks it) so it is gated and landed instead of merged blind. Every action is a line in `shared/worktrees-manifest.jsonl`
with its UNDO (`git worktree add <dir> refs/archive/...`). Protected, never touched: a process, unit, lane target, pin symlink or lease uses the tree, a
work item that is not done owns it, the registry still says open, it is an integration ref, or it changed recently. The tick pass handles done items and
flags (every 30 min) stray checkouts and unmerged branches older than 6 h that no item owns; `level="full"` also consolidates every unprotected tree.
Proof: `test_worktree_reaper.py` (`RT:sc_worktree_reaper_archives_never_deletes`).
