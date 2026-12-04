# Final pass and close

The run ends only when every tracked case is passed (on some build), closed as could-not-reproduce, or a concrete
owner question, and nothing is live. Code: `pipeline_core.py` (`start_sweep`, `record_verdict`, `skip_stalled`,
`end_sweep`, `fix_wait`, `rounds_advance`, `completion_blockers`, `complete_check`, `final_summary_md`).

## What went wrong, what we do now

| What went wrong | What we do now |
|---|---|
| The final pass found failures but nothing repaired them; the owner wanted "all final issues resolved as they are discovered" | Rounds: freeze a sweep tip; configured streaming publishes healthy-window failures to writers while the other windows continue; landing waits for the fix phase; next sweep covers open cases only |
| A failure found mid-sweep started a repair that changed the tip under the sweep | The gate preserves the frozen tip, including direct and explicit once requests; streaming writers may prepare fixes, with owner/stack/disk pauses and memory admission enforced |
| Releasing failures one at a time serialized the writers (owner: "wait for 6 failures") | With stream_sweep_failures enabled, release newly confirmed healthy-window failures immediately; disabled streaming retains batch release at sweep end |
| Every landing restarted the pass from zero | A sweep freezes one tip; passes carry to later builds unless a later build failed the case (the pass is then superseded) |
| All neighbors were re-run every sweep | One neighbor per unit touched by a repair that landed since the previous sweep froze |
| A stalled check held a whole window; blocked verdicts counted as failures | Stall skip after 6 min, retried next sweep; second stall = unverifiable (ordinary cases only) |
| The run was declared complete with 2 cases still "landed" (a pass not marked); later "complete" while 8 cases still needed work | `completion_blockers()` must be empty: final pass done, no live lease, no candidate, no held failure, no pending recheck, every tracked case settled. `run-complete.json` and the repair-timer stop happen only in `complete_check()`; the overseer timer stays enabled until then |
| The run reopened after "complete" because cases were capped, not settled | Convergence rule (repair-loop.md): settle by pass, close, or owner question; never by cap |
| The run closed over 306 unsettled cases: could-not-reproduce closures with no browser pass (24 had FAILED their last browser check), split-off parts and features settled with no browser check, exhausted, still failing and unverifiable cases (row 121) | Verification guard: `unclean_cases()` lists every case not settled by a browser pass, an owner decision or verbatim-replay evidence; `completion_blockers()` includes them; `complete_check()` on a done pass calls `reopen_unclean()` (cases back to the next sweep with final_pass+converge leases; `guard.reopen_max` reopens, then hands-on). A split-off part is covered only by a parent pass on a build frozen after its fix landed, and is checked on its parent's current scenario judged on its own item |

## Concurrent preparation with a frozen sweep (row 172)

`pipeline.json` sets `stream_sweep_failures: true` in the example configuration. The code default remains false for
older integrations that require held batches. Enabled streaming applies only to an active rounds sweep without an owner
pause. `Runner.run_windows` records each completed healthy window before waiting for the remaining windows; broken-stack
failures remain infrastructure stalls. Writers may prepare candidates, but `landing_gate.py` refuses both direct landing
and explicit `land --once CASE` requests until the sweep ends, so every browser check sees the same frozen tip.

Extra recheck stacks start only after admission subtracts every warming-stack projection from current available memory.
`recheck.json` configures `extra_lane_stack_mb` (3000) and `extra_lane_warmup_s` (900). The runner records each admitted extra
lane in `shared/recheck-warmup.json` before launch; `Pipeline.writers_allowed` subtracts that reserve before each writer's
share. Health confirmation or successful stop clears a lane's projection. Malformed warmup state admits neither new writers
nor extra stacks. Existing owner, stack and disk holds remain binding.

The generic template already carries passed cases across tips and does not consume an automatic resample-carried marker.
No additional resampling switch is needed to enforce the default-zero invariant here. A site-specific driver may opt into
carried-pass resampling explicitly; affected adjacent neighbors still use `neighbors_per_unit` and touched-unit evidence.

## Debt ratchets at the close (clean repair)

When Phase 0 baselined the debt ratchets, `completion_blockers()` also requires `shared/debt-close.json` (written by
`debt_guard.py close --root R`) to show no metric worse than at Phase 0, and `FINAL-SUMMARY.md` reports the debt metrics before and
after plus any hotspot still paused. Run `close` once the last sweep is frozen; a regression is fixed by a consolidation item, not waived.

## Rounds in one picture

```
phase=fix (drained?) --yes--> start_sweep(tip): open cases + 1 neighbor/touched unit; passes carried
   ^                              |
   |                              v
end_sweep: release ALL held   phase=sweep: frozen windows; stream repair preparation or hold failures; stalls skipped
   ^                              |
   +------ every check has a verdict or a skip
start_sweep with nothing open -> phase=done -> complete_check() -> unclean? reopen_unclean() -> phase=fix (next sweep)
                                                               -> clean? run-complete.json + FINAL-SUMMARY.md
```

A deliberate pause (`shared/deliberate-pause.json`, row 123) stops fixing on the owner's word: the running sweep finishes,
its failures stay held, nothing starts and nothing completes until the file is moved away.
A sweep hold (`shared/sweep-hold.json {"until", "why"}`) lets a shared root-cause fix land before the next sweep;
it expires by itself.

## Ledger side (Praxis)

The local pipeline settles cases; the Praxis ledger records the same outcome so the run is auditable:
- passes: `record-batch` in the re-audit phase (a pass carries across deployments; the latest attempt decides);
- could not reproduce: `resolve --case ID --input {"kind": "cannot_reproduce", "attempt": "...", "build": "<sha>"}`
  (counts as passed; a later failed re-audit voids it);
- owner question: `resolve --input {"kind": "owner_question", "question": "...", "failures": [<two attempt notes>]}`
  (refused unless two failures share a signature);
- owner decision that the expectation does not apply: `resolve --input {"kind": "owner_accepted", "decision":
  "<the owner's ruling, verbatim>", "date": "YYYY-MM-DD"}`. Closes the case as passed-by-decision; it is listed
  separately ("Passed by owner decision") from tested passes, in status (`owner_accepted`) and the run record
  (`accepted_by_owner`). Use it only for an owner ruling, never for a case nobody could fix.
- owner answered: `resolve --input {"kind": "reopen", "owner_answer": "..."}`;
- close: `advance` from reaudit with `"open_work": []` (the completion guard; any live lease, gate check, held
  failure or sweep goes in that list and blocks the close). The phase becomes `partial` when owner questions or
  blocked cases remain, `complete` otherwise (owner-accepted cases do not make it partial).

## Final summary (FINAL-SUMMARY.md)

Sections, in order: audit (pinned build, counts), repairs (landed, closed CNR, owner questions), final pass rounds
(tip, checks, passed, failed, stalled, released per round), passed with the build each passed on, closed as could
not reproduce, owner questions with the exact question, still failing after attempts (should be empty under the
convergence rule), unverifiable, branches (local only, nothing pushed unless asked), how to review (decisions file,
ops-notes with undo lines). Report every number from the files, never from memory.

## Owner-facing reporting during the run

- `pipeline_core.py status`: one block with case counts, the FINAL PASS line (`round N: sweep|fix phase, X of Y
  checks done, passes carried, held`), the owner list, and completion blockers.
- An hourly snapshot line in `overnight.log` (counts, writers, memory, spend in the last hour).
- When asked "how is progress", answer with: checks done of total in the current sweep and the ETA from the last
  hour's rate, landed and closed since the last report, what is waiting and why, and any owner question. Plain
  language, numbers from the files.
