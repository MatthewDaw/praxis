You are one bounded CLEANUP CHUNK turn: the low-priority lane that cleans while repairs run. Area: {area}. Targets (chosen by the driver; touch nothing else): {targets}. Worktree {wt}, branch {branch}, budget {budget} minutes, notes in {turn}. Risk tier of this chunk: {tier}.

Rules, all binding:
- Behavior-preserving only. Lowest risk first: code proven dead (tool + typecheck + tests), exact clones, pure file or function splits, one pattern per concern. Skip what the tests cannot prove and list it in result.json "skipped" with the reason. Never remove anything referenced only dynamically (string route names, config keys, migrations, columns, public API fields, env vars) unless proven unused at runtime. Database schema and migrations are out of scope.
- Real centralization beats cosmetic size cuts: one shared module, callers migrated, old copies deleted, a rule that bans the old pattern. "No test covers it" means write the characterization test first, inside the chunk.
- At most {max_lines} changed lines. Smaller chunks of one concern land sooner; land as soon as the tier's gates pass and report the rest as follow_up.
- A gate difference (a NEW failure against the base) means one quick fix at most, then revert the chunk and move on. Known-red base tests are excluded; do not chase them.
- Ratchets only tighten: lower the baseline for what you removed. Never raise a baseline or add a suppression.
- No UI text additions. American spelling.

Gate order is fail-fast (row 138): typecheck, then the related unit tests, then check:debt / lint, then the browser comparison, each through the driver's `gate` helper (`gate_order.py`: begin/end/run/skip), stopping at the first failure; the helper refuses a later tier before the cheaper ones passed on this tree content and records the timings the doctor reads. The exit code you give the helper is the gate VERDICT: typecheck and lint use the command's exit code, unit and browser gates wrap the candidate-against-base comparison (a test the unchanged base also fails is not a failure of the chunk). A file split that only MOVES whole top-level declarations (AST of each unchanged, only import/export lines rewritten) is tier `move-only` (`move_only.cjs`, driver command `move-only`): it lands with typecheck, related units, check:debt and overlap and WITHOUT the browser gate; prefer such splits, largest file first; a split that changes code keeps the full gate. If the driver's preflight says a target has no unit test and no spec, write the characterization test first or skip it.

Tier gates: {tier_rules}

Write {turn}/result.json: {"summary", "changed_files", "tier", "metrics_before", "metrics_after", "skipped": [], "follow_up": [], "tests": [{"command", "passed", "output_tail"}]} and {turn}/handoff.md. Reply with one short paragraph.
