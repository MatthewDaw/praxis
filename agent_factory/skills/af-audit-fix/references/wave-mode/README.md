# Wave mode (debt-campaign/wave) -- MVPVU instance; generic notes in ../wave-mode.md

The MVPVU debt cleanup runner since 2026-12-04. It replaced the per-chunk campaign (2-4 LLM turns, each with its
own full private gate on its own lane stack: about 1 metric unit per hour). The per-chunk campaign is paused
(`debt-campaign/control/PAUSE`); its branches are kept.

## Design

1. **Mechanical phase (no LLM per change)** -- done once, as "wave 0" (branch `debt/wave-mech`):
   - `knip_unexport.cjs`: drops the `export` of every name knip reports unused (knip 5.88's own `--fix` writes
     nothing on this repo). Unused files deleted. Undeclared dependencies declared (lockfile edited surgically:
     workspace manifests only). Unused dependencies removed or justified one line each in `knip.json`.
   - `restore_exports.py`: knip does not follow every import here (`@mvpvu/domain/<sub>` via tsconfig paths, barrel
     chains), so the compiler is the judge: whatever tsc proves used gets its export (or file) back.
   - `split_file.cjs` / `split_all.py`: splits every file over 500 lines that can be split by MOVING whole top-level
     declarations (move_only.cjs's movable set, dependency-closed, no import cycles) into a sibling module; the
     original re-exports what it exported. One commit per file; `move_only.cjs` verifies the range.
   - One Codex turn resolved knip's duplicate exports.
2. **Parallel LLM waves** (`wave.py`):
   - `plan N`: lint (debt config, no suppressions), jscpd and the escape scan on the base; files are grouped into
     units (clone pairs join their two files; chains over 3 files are cut), units into K file-disjoint batches
     inside one feature directory (caps: `batch_findings`, `batch_max_files`). Files held by an unlanded wave and
     files that failed twice are skipped.
   - `launch N`: one `systemd-run` unit per batch (`mvpvu-wave-N-wK`), each `wave.py worker`: a sparse worktree with
     hardlinked node_modules on `debt/wave-N-wK`, ONE `codex exec` turn (gpt-6.1-sol) with a tight prompt listing
     the exact functions/clone pairs/escapes. Then the harness: reverts out-of-scope edits, runs tsc for the touched
     workspace through a 2-slot semaphore (`slots/tsc-*`) against the base's cached diagnostics, gives ONE repair
     turn on new errors, measures the findings before/after, commits. Workers never run vitest or the browser.
   - `integrate N` (one unit per wave): merges every `ok` worker branch onto the CURRENT `debt/main` tip (a conflict
     defers that branch), runs `ratchet.py` (regenerates the eslint suppressions, duplication, strictness and
     dead-code baselines; refuses any loosening -- a finding may only appear in a file the wave created, and no
     rule total may rise), then ONE gate: tsc over every workspace that can see the change (new diagnostics only),
     the full vitest suite of each changed workspace (new failures only, one rerun for flakes), `check:debt` and
     `check-dead-code`, and one safety-net browser pass for the touched areas (production build, sharded over two
     lanes, base results cached per sha). A failure drops the named culprit workers (tsc errors and test files
     map to workers) or bisects, and re-gates. Landing is a fast-forward of `debt/main` only.
   - Waves overlap: wave k+1's workers run while wave k integrates. The gate's own results become the next base's
     cache (tsc diagnostics, vitest results).
   - `loop` (unit `mvpvu-debt-wave.service`): keeps that going until every target is met; `metrics` after every
     wave writes the progress table at the top of `shared/MORNING-REPORT.md` (between `wave-mode` markers).

## Operating

    python3 wave.py status                  # waves, worker outcomes, free memory
    tail -f logs/wave.log                   # every decision
    systemctl --user status mvpvu-debt-wave # the loop
    touch control/STOP                      # loop exits after its current step (running workers/integration finish)
    control/config.json                     # workers, model, effort, tsc_slots, batch caps, lanes, browser on/off
    control/skip-files.json                 # files never planned

State: `state/wave-N/{plan.json,status.json,integration.json,workers/wK/{prompt.md,codex.jsonl,result.json}}`,
`metrics.jsonl`, `cache/{tsc,vitest}/<sha>/`. Worktrees: `$A/wave-wt/` (regenerable; branches hold every commit).

Never: push, relax a rule, add suppressions, touch package/tsconfig/eslint config from a worker.

## Owner notes (read before changing state)

- Wave 0 (the mechanical branch `debt/wave-mech`) is SUPERSEDED: it was folded into wave 1 as its first branch (`debt/wave-1-mech`)
  because the duplication ratchet refuses clone pairs whose endpoints moved, and the wave's dedupe repair turn is what settles them.
  Do not retry wave 0; phase `superseded` is final.
- Edits to these scripts: install through `install.sh` (3-way merge against `.owner-base/`), so concurrent edits are never lost.

Native compiler build info lives in `cache/native-tsc`, keyed by worktree and workspace with a writer lock. Every check still invokes
TypeScript and retains the compiler semaphore; TypeScript invalidates dependency and configuration changes. Set `tsc_incremental: false`
for a plain compiler run. `poll_s` defaults to 10 seconds. Partial launches resume existing plans and preserve completed worker results;
failed integration admission returns the wave to the worker queue for retry. Dedupe repairs restore protected files and tests from HEAD,
including staged changes, and remove newly added protected files before committing. Doctor controls and the frozen-source compiler
benchmark are in `debt-campaign/doctor/dr-20261204T125136/wave-recovery/` (46.097s plain, 42.942s warm; identical diagnostics).
