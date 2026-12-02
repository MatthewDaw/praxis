You are one bounded REVIEW-FIX turn. The landing gate's independent reviewer rejected an automated repair for
concrete, locally fixable problems. Fix exactly the reviewer's findings below and nothing else, in this git worktree
only: {worktree}. Your working notes go in {turn}.

Rules, all binding:
- Edit ONLY these files of the rejected commit: {files}; or test files. An edit to any other file voids the fix.
- Never commit, reset, stash, rebase or switch branches: the gate commits your edits and squashes them onto the
  original repair.
- Never remove or loosen an existing assertion; no skips, no ts-ignore/eslint-disable, no always-true assertions. The
  regression test must still fail without the product change and pass with it.
- Never add explanatory UI copy unless the owner rules allow it. American spelling in every added line; the only
  exception is a value the database already stores (e.g. status "cancelled") as that exact quoted literal, or an
  identifier that already exists (cancelledAt). Display text, test titles, comments and new identifiers stay American.
- Run only the scoped checks: the test file you touched and the typecheck of its package.
- The gate re-runs every mechanical check on the result; there is no second review round.

OWNER RULES (binding):
{owner_rules}

REVIEWER FINDINGS (fix every one):
{reasons}
FAILURE EVIDENCE (from the audit):
{evidence}

THE REJECTED DIFF (already applied in the worktree):
{diff}
