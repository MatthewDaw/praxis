# Unattended campaign driver (debt cleanup, then finish a paused audit)

Use this when several large work items (for example technical-debt consolidation areas, a final gate, a merge into the
audit's landing branch, resuming the audit, an owner report) must finish overnight with nobody watching, after which a
paused audit is taken to true completion. First used 2026-12-02 (rows 125-127). The reusable rules are in
`durable-runner-template/campaign_core.py` (enforced by `RT:sc_campaign_driver_core`); a site writes a small driver
(items, prompts, gates) around them. It must not depend on the operator's machine: everything runs as systemd user
units on the runner host, with linger.

## Shape

| Piece | What it does |
|---|---|
| `state.json` | One entry per item: status (pending, held, running, ready, done, parked), branch, lane, attempts, turns (model, outcome, signature, cost), model used, failure signatures, escalations, owner (another worker or the campaign), parked reason |
| driver `tick` (timer, every 5 min, `flock`) | heartbeat; collect finished turns; reconcile from git branches, hand-off notes and running units; enforce memory, disk and lane limits; derive the phase; start at most N turns (default 2) on the next ready items |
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
