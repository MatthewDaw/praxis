# The repair loop

Failures from discovery and from the final pass go through one loop: repair queue -> writer (verify first) ->
landing gate (mechanical rules + reviewer, review-fix in place) -> browser verification. The decision rules are
code in `durable-runner-template/pipeline_core.py`; this file explains them. Verification and the gate are in
`review-and-verification.md`, the final pass and closing in `final-pass-and-close.md`.

## What went wrong, what we do now

| What went wrong | What we do now |
|---|---|
| Repairs could not keep up: ~13 landed/h against ~20/h discovered, a queue of ~260 ("unacceptably slow") | Writers run in parallel in one shared repair worktree with per-file claims (a hook refuses a file another writer holds), each committing only its own files; writer count follows the memory balancer (6 on a 24 GB host) |
| 11 of 25 repair turns were OOM-killed by a typecheck larger than the turn's memory cap; attempts charged | Turn cap with `OOMPolicy=continue` (the overrunning child dies, the turn survives); host-wide typecheck slots (`tsc-slot.cjs`); attempts lost to OOM, auth or API outages are refunded |
| Writers claimed "already fixed" or "could not reproduce" because their verification stack was broken (API down 9 h, sign-in 500) | The repair verification stack has an API monitor and a gap-restart; the worker prompt tells writers to report a broken stack as infrastructure, not as could-not-reproduce |
| Could-not-reproduce claims were rejected and requeued over and over (181 rejected no-change claims; 141 of 202 "fixed by an unlanded commit" claims named a commit that had already landed) | Owner rule: could not reproduce = passed, but only with evidence (row 120): a no-change claim whose result carries verbatim-replay `recheck_evidence` closes at once (no attempt, not on the owner list); any other claim goes to a browser recheck on the tip (pass closes it, failure requeues it with "THE FAILURE REPRODUCES ON THE TIP"); a writer that ran out of time or gave up (`gave_up`: "not repaired", "budget exhausted", "INCOMPLETE", "blocked" ...) is a spent attempt with one constant note, so two give-ups go hands-on |
| Test-only "fixes" landed or looped | The gate rejects a test-only change unless it carries a `no_change_proof`; the writer prompt says a product change is required |
| Workers fixed the wrong dialog because nobody ran the real check before landing | Verify first, verbatim: a writer replays the handoff's failing result (same role and viewport, every step in order, the whole expected text) in a real browser on its patched build and attaches matching `recheck_evidence`; without it the attempt is not submitted (rule below) |
| Silent attempt caps: 100 cases marked "unfixable" after one attempt; cases "exhausted" with no question for anyone | Convergence rule instead of caps: no attempt cap. Two test-only failures, the same failure signature twice, or a writer asking for a decision without a change send the case to a HANDS-ON repair (`shared/handson-queue.jsonl`; `pipeline_core.escalate_hands_on`), never to the owner. An owner question needs an explicit product-choice claim from the writer, `needs_design: {"question", "options", "recommendation"}` (`pipeline_core.product_choice`). `af_audit_fix resolve --kind owner_question` refuses a question without two matching failures; an owner ruling that the expectation does not apply is `resolve --kind owner_accepted` {decision, date} |
| Owner decisions lived only in chat, so writers and the reviewer kept re-litigating them | `owner-rules.md` (one dated bullet per decision) is pasted into the writer prompt AND the reviewer prompt; an outdated test assertion the owner overruled is named exactly in the case handoff so the gate allows that one line |
| Hands-on repairs (a person or a coordinator agent fixing a hard case) and automatic writers collided on the shared stack | Hands-on leases: no automatic writer, no cap, a heartbeat file; a stack hold keeps writers off the verification stack while the hands-on repair owns it; the watchdog releases a hands-on lease whose heartbeat is 30 min stale back to the pipeline |
| A hands-on case with NO coordinator looped: no heartbeat -> released as a converge case after 30 min -> the writer failed the same way -> hands-on again; one case held a fix phase for 2.5 h (incident-ledger row 116) | Automatic hands-on turn: no coordinator heartbeat 5 min after the case went hands-on -> the repair driver dispatches one dedicated hands-on writer turn (`Pipeline.handson_tick` / `start_auto_handson`, `prompts/handson-turn.md` appended to the worker rules: read the WIP refs and both failure signatures, replay the recheck verbatim with the 75% timing margin over 3+ loads, find the product defect, a focused test with a known runner, the normal gate or the no-change recheck route) that keeps the heartbeat itself; `auto_handson_turn_end` after its result. A stale release after such a turn retries hands-on once, then parks the case (`park_hands_on`: landed, the next sweep's browser recheck decides). At most 2 automatic turns per fix phase, and no turn starts that could end past the 60-min cap, so without a coordinator one case never holds the fix phase longer than that. A fresh coordinator heartbeat means the pipeline never dispatches or parks that case |
| 90 pending reverts of rejected repairs blocked 66 queued cases; the work branch sat 222 commits behind the landing tip | Tree upkeep runs alongside the gate; the work-branch rebase drops landed and dead commits, keeps every conflicting one under `refs/audit-kept/`, requeues only a live candidate (no charge); writers pause for a writer-free rebase window after 40 min of lag; a conflicting revert older than 30 min is dropped (logged) and its case repaired on top |
| Many speed cases each tried a local tweak and failed against the same root cause | Shared-root-cause fixes: when several cases fail the same way (page speed through the app shell, a shared query), one change fixes the shared cause and lists every case it covers; a triage sweep then rechecks them all |
| Old failures were repaired that already passed on the current tip | Triage sweep before repairing old failures: queued cases that never had a repair land are first checked on the current tip; passing ones close, failing ones are repaired with fresh evidence |
| A new feature slice landed code that tsc accepted but the runtime could not load; every stack died | The worker prompt and the gate both run a boot check of the runtime the way the stacks start it (see review-and-verification.md) |
| Workers wanted migrations and were forbidden; real fixes could not land | Migrations are allowed when additive only (new tables, nullable or defaulted columns), declared in result.json, with a migration test, one migration case in flight at a time; the gate rejects destructive SQL and edits of existing migrations |

| 375 one-case patches, 127 regressions, 21 files edited five or more times, duplication that was conceptual | Clean repair (clean-repair.md): root cause in the shared place with every caller migrated, no new duplication (the gate runs the debt ratchets), a consolidation may exceed the size limit by the lines it deletes, and a file or concept with 3 fixes or a regression is paused and consolidated behind the safety net before more patches land (`hotspot-paused` requeues refunded) |

## Verify first, verbatim (owner 2026-12-01)

Before a repair goes to the landing gate, the worker replays the RECHECK'S OWN steps in a real browser on the
patched build: the same role and viewport as the failing result in the fix handoff, every step of that result
copied verbatim and performed in order (model-selection lines excepted), judged against the whole expected text
(every clause: persistence, repeat saves, two-tab last-write-wins, inline validation, timing), not only the item
the worker changed. The evidence goes in `result.json` as `recheck_evidence {role, viewport, steps: [{step,
observed}], expected, passed, evidence: [file paths]}` and the gate refuses a product change whose evidence does
not match the handoff's role, viewport, steps and expected text. Timing clauses pass the replay only at 75% of the
target or less, measured over at least 3 loads, because the recheck runs on loaded stacks. A case whose browser
replay still fails a clause is fixed further or the clause is split off; it is never submitted as passed. This
applies to hands-on repairs too. Details in `review-and-verification.md`.

## No-change results and regressions

- A writer summary that says it ran out of time or gave up is never a no-change result (row 120). Writer drivers
  call `Pipeline.refresh_repair_fixtures()` before every writer or hands-on turn, so the reused repair stack gets a
  new fixture seed in place (`lane-stack.sh fixtures`, row 122).
- Lane reservations (row 124): `shared/lane-reservations.json` hands a lane's stack to other work (a refactor agent) during a
  deliberate pause. A reserved lane is never started, stopped, restarted, rebuilt or re-provisioned by the pipeline; the
  recheck runner gives it no window (its cases wait uncharged), `refresh_repair_fixtures` skips it, and `lane-stack.sh`
  refuses with exit 3. Read-only queries still answer. Releasing = removing the entry.
- A no-change or cannot-reproduce result on a convergence case is routed to a browser recheck on the tip (pass
  closes it as passed; fail requeues it with the fresh evidence and a "the failure reproduces" note), never
  rejected and requeued blind.
- A neighbor check that fails in a sweep always produces a lease, treated as a suspected regression of the landed
  repairs in its unit, even when the check had no lease before. A missing lease is fresh and always queued; it
  never reads as state `new` already in the pipeline.

## Lease states

`new -> running -> candidate -> landed -> (verified) | retry | failing | needs-design | closed-cannot-reproduce`

Flags: `converge` (no cap; convergence rule), `owner_hands_on` (no plain writer; heartbeat; an automatic hands-on
turn when no coordinator heartbeats, `auto_handson_active` while it runs), `final_pass`
(a failure found by the final pass), `triage` / `no_change_routed` (checked on the tip without a change).

## Speed cases

Speed targets are the owner's per-page numbers (`pipeline.json` `speed_targets`), measured as content-ready in a
real browser on the lane stack, before and after. A real product change is required (render path, data fetching,
the shared shell); a timeout or test change is not a fix. Speed work gets at most two rounds per case unless the
owner says otherwise; then it is an owner question with the measured numbers, never a silent "exhausted".
The checker judges a page against its owner target, not a scenario's generic budget (`prompts/checker-rules.md`). A
speed failure already judged against a generic budget is re-judged from its measured loads with
`pipeline_core.py rejudge-speed CASE --loads ...`: every load within the page's target closes it as passed.

## Owner decisions: the mechanism

1. The coordinator asks the owner only real product or policy questions (the owner list), batched.
2. Each answer becomes one dated bullet in `owner-rules.md`; affected handoffs get an `owner_decision` note (and
   `owner_outdated_assertions` when a test line is now wrong); settled cases are resolved in the ledger
   (`resolve --kind reopen --owner_answer ...` to repair under the answer, or closed).
3. The repair driver and the gate read `owner-rules.md` on every turn; no restart needed.
4. Never ask the owner about: could-not-reproduce (it is a pass), pipeline breakage (fix it), anything the rules
   already answer, or results that labels and the stated rules decide.

## Install discipline for pipeline code

Every change to a pipeline script: copy to `shared/staging-<name>/`, edit, compile, run
`replay-test.py --bindir <staging>` (must PASS; add a scenario for a path it does not cover, failing on the old
code first), back up the live file under `shared/deploy-backups/<name>-<ts>/`, `mv -f` into place, and append one
`ops-notes.md` line with the exact undo command. Long-lived processes are restarted only between cases. A change
patched live once broke every recheck for 40 minutes; this rule exists because of it.

## Bringing landed fixes to the owner's localhost

When the owner wants the fixes locally: merge the landing branch into the owner's local branch (never push without
being asked), run the new migrations against the local database, restart the local API and worker (and the web dev
server if its config changed), then open one fixed page to confirm it serves the new code.
