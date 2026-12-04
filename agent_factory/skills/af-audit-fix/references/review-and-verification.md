# Review and verification

The owner's biggest frustration across every run: "it felt like until now it was really slow, it got stuck a lot,
it had to run fixes multiple times". This covers both halves: the landing gate (mechanical checks + reviewer) and
browser verification (rechecks and the final pass). The faster design below is the default from day one.

## Measured (2026-11-28 run, from decisions.jsonl and gate unit journals)

- 1,174 gate decisions: 376 landed, 195 closed as could-not-reproduce, 161 rejected, 134 rejected no-change
  claims, 126 routed to a recheck without a change, 65 rejected-exhausted, 43 requeued, 22 review-fix passes.
- Rejection reasons: reviewer 424, no-change reviewer 184, no-change claim without proof 102, needs_design refused
  18, merge conflict with the tip 15, regression proof 39, package tests 13, weakening 8, typecheck 7. About 80% of
  the churn was review and no-change arguments, not broken code: exactly what CNR = pass, review-fix in place and
  verify-first remove.
- Gate time per candidate: median 111 s, p90 445 s. Stages (6 h sample): typecheck median 58 s, related tests
  37 s (p90 331 s), focused tests 3 s, reviewer 9 s, review-fix turn 147 s. A full web-package test census took
  8.5+ minutes against 46 s for `vitest related`.
- One gate slot was 98% busy with a backlog growing 3 -> 26 at ~16.7 candidates/h arriving and ~14/h decided. A
  second memory-gated slot for candidates in disjoint packages fixed the backlog; slot 2 must yield to an idle
  slot 1, or slot 1 starves (it made no decision for 35 minutes once).
- Final pass in rounds: round 1 swept 97 checks in 164 min (71 passed, 21 failed, 5 stalled and skipped); round 2
  swept 22 in 37 min. 189 passes were carried across builds instead of re-run.

## What went wrong, what we do now

| What went wrong | What we do now |
|---|---|
| The gate ran zero tests (vitest from the repo root), then rejected good repairs: vitest `bail: 1` stopped at an older red test; console output parsing broke on ANSI color and truncation; `failureMessages [null]` crashed it | Tests run in the package that owns the file, with the JSON reporter only, `TEST_FULL_CENSUS=1` (no bail), and a baseline compare per test id against the tip with the commit reverted; only new failures count |
| Full suites per candidate (8.5 min) and whole-app sweeps per merge | Scoped tiers: the changed tests, `related` tests of the changed files, typecheck of touched packages, a boot check. Full suites run only on a schedule or before a deploy |
| Infrastructure results charged as attempts (rc 124/137/143, OOM, "no test files found", runner exit 1 with no failing test) | Infra is never charged: re-gated with backoff; after 3 identical infra results it is a gate bug for the overseer. A test file the runner cannot collect (a Playwright spec handed to vitest) is a file error the writer fixes, and the gate runs the right runner for each test file |
| The memory guard killed the gate's typecheck while a writer's typecheck ran beside it (14-30 a day) | Host-wide typecheck slots via `tsc-slot.cjs`: the gate has priority (writers yield while a gate typecheck waits) and waits for steady free memory before starting |
| Reviewer rejected fixes the owner's policy allows; vague reasons sent the case back for a whole new attempt; multiple review rounds | The reviewer gets `owner-rules.md` and must name a concrete fixable reason; a fixable rejection gets ONE review-fix turn in place (same branch, only the diff's files and tests), then the mechanical checks re-run with no second review round |
| No-change claims argued at the gate (184 no-change reviewer rejections) | No-change never goes to the reviewer: could-not-reproduce closes as passed; inside the loop it goes to a browser recheck on the tip |
| Verification happened only after landing, so wrong fixes landed and failed their recheck | Verify first: the writer's own browser run of the case's recheck steps on the patched build is required before the candidate exists |
| Hands-on repairs verified only the item they changed, landed, then failed the sweep's whole-scenario replay; a timing passed on an idle stack and failed on a loaded one | Verify first is verbatim: the handoff's role, viewport, every step and the whole expected text, checked by the gate; timing must reach 75% of the target over 3+ loads (below) |
| The gate was stopped mid-case by a time limit and orphaned a review-fix edit | Limits never stop the gate while one of its child checks runs; the long-lived gate is restarted only between cases |
| A landed change that tsc accepted could not load under the runtime (constructor parameter properties under Node strip-only TypeScript); all stacks died, 3 hours idle | Gate step "boot check": every changed runtime file and the boot import graph must load the way the stacks run it; the recheck runner HOLDs on an unloadable tip; the tip-health wire starts the overseer, which fixes it itself (runbook pattern 9) |
| Recheck turns stalled ("no progress for 6 min") and held a whole batch | Stall skip: a check with no progress for 6 min is skipped for this sweep (turn stopped), counted as a stall, retried next sweep; the second stall settles an ordinary case unverifiable (never a converge or hands-on case) |
| A recheck batch aborted on one low memory sample | Memory checks need a sustained reading (60 s), never one poll |
| Every landing restarted the final pass; failures it found were recorded but never repaired | Rounds mode: sweep on a FROZEN tip with every recheck stack; configured streaming publishes healthy-window failures to writers while landing stays held; without streaming failures release at sweep end; the next sweep covers only cases not yet passed; passes carry across builds unless a later build failed the case; neighbor checks only for units a landed repair touched |
| Recheck stacks rebuilt from scratch every batch; split-off child cases sent to recheck on their own | Stacks are reused (provider mock paths are relative to the stack, not the worktree); a split-off child is verified through its parent's scenario |
| A pipeline code change missed one caller and crashed every recheck for 40 minutes; another bug made every lane restart a no-op for 12 minutes | Crash-loop wire (3 identical tracebacks in 10 min -> overseer with the traceback); replay-test before every install; staging copies only |

## Gate order (cheap and decisive first)

Implemented by `durable-runner-template/landing_gate.py` (configured by `gate.json`; see durable-local-runner.md).

1. Static: scope (files, lines, packages, allowed paths; the line limit grows by the deleted lines of a declared consolidation; a paused hotspot requeues the case uncharged), product + test present (test-only only with a
   `no_change_proof`), no weakening patterns, owner-sanctioned assertion edits only, spelling and copy rules.
   A product change without `recheck_evidence` that matches the handoff's failing result (role, viewport, steps,
   expected text) is refused here (`Pipeline.verify_first`, called by the gate's `static_reasons`), before any test
   runs. Files the writer did not declare in `changed_files` are refused (another case's work swept in).
2. Regression proof: product change reverted, at least one changed test fails on an assertion; with the change,
   all changed tests pass.
3. Typecheck of touched packages (slot-limited), `related` tests with baseline compare, boot check, then the DEBT RATCHETS
   (clean repair: any metric worse than the landing tip's rejects; the base is measured once per sha) and, for a hotspot
   consolidation item, the SAFETY NET compared with the base by new failures only.
4. Reviewer (one round; it checks centralization and duplication explicitly: fix in the central place, existing helper reused, no
   conceptual duplication, a declared consolidation true and complete), then review-fix in place on a fixable rejection, then steps 1-3 again.
5. Land under the landing lock; a slot whose base moved publishes by fast-forward or a clean replay onto a moved tip, otherwise
   hands the candidate back to slot 1 with nothing charged.

## Verify first, verbatim (owner 2026-12-01)

Before a repair goes to the landing gate, the worker replays the RECHECK'S OWN steps in a real browser on the
patched build:

- The same role and viewport as the failing result in the fix handoff.
- Every step of that result copied verbatim and performed in order (model-selection lines excepted).
- Judged against the whole expected text, every clause (persistence, repeat saves, two-tab last-write-wins,
  inline validation, timing), not only the item the worker changed.

The evidence goes in `result.json`:

```json
"recheck_evidence": {
  "role": "...", "viewport": "...",
  "steps": [{"step": "<verbatim step>", "observed": "..."}],
  "expected": "<verbatim expected text>",
  "passed": true,
  "evidence": ["<file path>", "..."]
}
```

The gate refuses a product change whose evidence does not match the handoff's role, viewport, steps and expected
text. Timing clauses pass the replay only at 75% of the target or less, measured over at least 3 loads, because the
recheck runs on loaded stacks. A case whose browser replay still fails a clause is fixed further or the clause is
split off; it is never submitted as passed.

Why: in the 2026-12-01 run four hands-on repairs were browser-verified only on the item they repaired, landed, and
then failed the final-pass sweep, which replays the whole scenario (incident ledger rows 111-112).

## Verification rules

Implemented by `durable-runner-template/recheck_runner.py` (configured by `recheck.json`), with each lane's stack
from `lane-stack.sh` and the checker prompt `prompts/checker-turn.md` + `prompts/checker-rules.md`.

- Every recheck is a real browser run of the case's own steps, role and viewport on a disposable stack built
  from the exact tip, recorded in the Praxis ledger with evidence.
- Recheck stacks: at least two; extra stacks (repurposed audit lanes) only in a final-pass sweep and only with
  memory to spare. Windows of 6-20 checks.
- A blocked verdict in verification is a stall, never a failure and never a pass.
