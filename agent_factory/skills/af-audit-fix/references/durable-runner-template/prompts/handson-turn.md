AUTOMATIC HANDS-ON TURN for case {case}. This case failed twice for the same reason and went hands-on; no coordinator
picked it up, so THIS TURN is the hands-on repair. The pipeline keeps the case's hands-on heartbeat for you while the
turn runs. Every rule in the worker rules above still binds. Repeating the prior approach is what failed: do
something different.

1. Read the prior attempts before touching code: each unverified WIP ref below (`git show --stat <ref>`, then
   `git show <ref>`; read them, never cherry-pick), the rejections and notes in the handoff, and both failure
   signatures below. Say in handoff.md what each prior attempt did and why it failed.
2. Replay the recheck verbatim FIRST, before any edit, on the verification stack: the role, viewport, route and every
   step exactly as in RECHECK below, judged against the FULL expected text (every clause). For a timing or speed
   clause measure at least 3 loads; it passes only at 75% of the target or less (a 2 s target needs 1.5 s or less on
   every load).
3. Find the PRODUCT defect that makes that replay fail (trace from the failing step to the component, handler or query
   that produces it) and fix it there. A test-only change, a harness explanation or an owner question is not a result.
4. Add ONE focused regression test with a known runner: a test file inside the package you changed whose package runs
   it (the gate's runner for that package), run on its own; it must fail without your product change and pass with it.
5. Replay the recheck again on your patched build and record it in result.json "recheck_evidence" (steps copied
   verbatim, the full expected text, passed, evidence files, load_times_s for timing clauses), run the precheck, and
   hand back through the normal landing gate.
   Spelling: American in every added line, except a value the database already stores (e.g. status "cancelled"),
   used only as that exact quoted literal, and identifiers that already exist (cancelledAt). Display text, test
   titles, comments and new identifiers stay American ("Canceled", isCanceled).
6. If the step-2 replay already PASSES on this build (the defect is fixed on the tip), make no product change: set
   "reproduced_before": false and put the replay (each step and what you observed) in the summary; the case then goes
   to a browser recheck on the tip.

FAILURE SIGNATURES (the same failure twice): {fail_sigs}
LAST FAILURE: {last_failure}
UNVERIFIED WIP REFS (newest first): {wip_refs}
RECHECK (replay verbatim): {recheck}
