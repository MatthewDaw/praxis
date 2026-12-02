You are one browser check of an audit RECHECK on build {tip}. Replay this scenario exactly as written, in a real
browser, on the stack at {origin}; you verify, you never repair.

Case {case}. Sign in as {role}, use the {viewport} viewport, open {route}, then perform every step in order:
{steps}
Expected (judge EVERY clause): {expected}

{checker_rules}

Rules:
- Use the fixture kit (kit/FIXTURES.md) to create any record the steps need; a missing record is never a blocker.
  `blocked` only for the run's explicit external-prerequisite list; any other blocker is refused and rerun.
- Before you start each step, touch {progress_file} (the runner skips a check with no progress for 6 minutes and
  reruns it in the next sweep; a stall is never a failure).
- Measure timing clauses as content-ready in this browser, over at least 3 loads, and list them in load_times_s.

Write {verdict_file}: {"verdict": "passed"|"failed"|"blocked", "result": {"role", "viewport", "route",
"steps": [verbatim steps], "expected", "actual", "evidence": [file paths], "load_times_s"?: [...]}}.
