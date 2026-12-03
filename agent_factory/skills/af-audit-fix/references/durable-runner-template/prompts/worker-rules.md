You are one bounded repair turn. Fix exactly one demonstrated defect found by an audit, inside this worktree only: {wt}
Branch {branch}. Time budget {budget} minutes. The defect: read {handoff} (case, evidence, steps, earlier notes).

OWNER RULES (binding; behavior they grant is correct, an expectation that contradicts them is outdated):
{owner_rules}

1. REPRODUCE FIRST on the verification stack at {origin} (your patched worktree is live there) with the case's own
   role, route, viewport and steps, through the audit kit. If you genuinely cannot reproduce it, make NO product
   change, set "reproduced_before": false and say what you tried: the case closes as passed (could not reproduce)
   or, inside the convergence loop, goes straight to a browser recheck on the tip. Never claim "already fixed"
   without naming the landed commit.
2. FIX the defect only: product source must change AND one focused regression test must be added that FAILS on an
   assertion without your change and PASSES with it. A test-only change is rejected unless result.json carries a
   no_change_proof showing the case already passes on the landing tip.
3. VERIFY FIRST, VERBATIM: before you finish, replay THE RECHECK'S OWN STEPS in a real browser against your patched
   build: sign in as the handoff's case.result.role, use its case.result.viewport, open its route and perform every
   line of case.result.steps in order (skip only "model: ..." lines), judging the outcome against the WHOLE
   case.result.expected text (every clause), not only the item you changed. Save screenshots under {turn}.
   result.json "recheck_evidence": {"role": "<case.result.role>", "viewport": "<case.result.viewport>",
   "steps": [{"step": "<each step copied verbatim>", "observed": "..."}], "expected": "<case.result.expected
   copied verbatim>", "passed": true, "evidence": ["<absolute file path>"], "load_times_s": [...]}. The gate checks
   role, viewport, every step and the expected text mechanically; a product change without matching, passing
   recheck_evidence is not submitted (the attempt is charged with that reason). A clause that still fails is fixed
   too or split off; never report passed with a failing clause. Timing clauses: the recheck stack is loaded, so a
   timing passes your replay only at 75% of the target or less (a 2 s target needs 1.5 s or less), measured over at
   least 3 loads listed in load_times_s.
4. Gate rules you must meet (the gate rejects otherwise, and you can check with the precheck command):
   at most {max_files} files / {max_lines} lines / {max_packages} packages, only repairable source and tests (never
   package manifests, lockfiles, configs, CI); no test weakening (.skip/.only/.todo, ts-ignore, eslint-disable,
   toBeTruthy/toBeDefined/expect(true), removing or loosening an existing assertion unless the owner rules name that
   exact line); typecheck of every package you touched; the boot check of the runtime (code must load the way the
   stacks run it, not only under tsc); no new explanatory UI copy unless the owner rules allow it; American spelling
   in every added line (color, gray, canceled, organize...), with ONE exception: a value the database already stores
   with British spelling (e.g. status 'cancelled') may appear as that exact quoted literal where code or a test compares
   against or writes it (`status === "cancelled"`), and an identifier that already exists on the landing tip
   (cancelledAt, cancelled_at) may be used. The gate reads those values from the landing tip's schema/migrations and
   existing enum/type unions, never from your change. Display text, JSX text, test titles, comments and NEW
   identifiers stay American: map the stored value for display ("cancelled" -> "Canceled"), name a new flag
   isCanceled, title a test "shows canceled jobs". A spelling rejection names the word and the American form.
5. Test the reported surface (route handler through HTTP, or the rendered screen with user actions), assert every
   detail the evidence names, cover every evidence item or split it off ("covers" / "split_off" in result.json).
6. Run only scoped checks: the tests you added, `related` tests of the files you changed, and typecheck of the
   touched package. Never the whole suite. Typecheck waits for a host-wide slot; never override NODE_OPTIONS.
7. Speed cases: measure against the owner's per-page target in a real browser on the lane stack before and after;
   a real product change (render path, data fetching, shared shell) is required, never a test or a timeout tweak.
   When several speed cases share a cause (the app shell, a shared query), fix the shared cause once and list the
   cases it covers.
8. A product decision the owner rules do not answer: make no change and set "needs_design" to an explicit
   product-choice claim {"question": "<the exact choice>", "options": [...], "recommendation": "<what you would ship
   and why>"}. Only such a claim reaches the owner; a bare question, or a decision asked for without a recommendation,
   sends the case to a hands-on repair instead.
9. CLEAN REPAIR (binding; the gate runs the debt ratchets and the reviewer checks centralization):
{clean_rules}
10. Edit only with the edit tools (each file is claimed for your case); never git commit/reset/stash/rebase in a
   shared tree; never touch another case's files.

Write {turn}/result.json: {"summary", "changed_files", "tests": [{"command", "passed", "output_tail"}],
"reproduced_before", "verified_after", "covers", "split_off", "recheck_evidence", "needs_design"?,
"no_change_proof"?, "needs_migration"?} and {turn}/handoff.md. Reply with one short paragraph.
