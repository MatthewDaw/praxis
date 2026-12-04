# Wave mode: many file-disjoint LLM workers, one gate per wave (debt cleanup throughput, 2026-12-04)

Use this instead of the per-chunk cleanup loop in `debt-campaign.md` once the remaining work is "burn a ratchet down" (long functions,
complexity, clones, type escapes, dead code, oversized files). The per-chunk loop ran 2-4 turns at a time, each with a private full gate
(typecheck, units, a browser base-vs-candidate run on its own lane stack): memory capped it at two turns and it moved about one metric
unit per hour. Wave mode moved 12 workers' worth of findings (every target in every batch) in ~20 minutes of worker wall clock.

Template scripts: `wave-mode/` next to this file (`wave.py`, `ratchet.py`, `split_file.cjs`, `split_all.py`, `knip_unexport.cjs`,
`restore_exports.py`, `install.sh`). The project constants are at the top of `wave.py` (run root, repo, scope directories, workspaces,
targets, the metrics command); everything else is generic.

## Shape

1. **Mechanical phase first, no LLM per change.**
   - Dead code: knip's own `--fix` can silently write nothing (knip 5.88 returned empty fix ranges on a full monorepo run). Apply the
     report yourself (`knip_unexport.cjs`: drop the `export` keyword / export-list specifier), delete unused files, declare undeclared
     dependencies and remove unused ones. Edit the lockfile SURGICALLY (only the workspace manifest entries): `npm install
     --package-lock-only` rewrote 21k lines and dropped other platforms' optional packages. Prove sync with `npm ci --dry-run`.
   - knip is NOT the judge of "unused": it missed imports resolved through tsconfig `paths` (`@scope/pkg/<sub>` not in the package
     `exports` map) and some barrel re-export chains. Run the compiler over every workspace and undo exactly what it proves used
     (`restore_exports.py`: restore missing modules, re-add exports, re-export from a split sibling). Then fix the real cause (declare the
     missing subpaths in the package `exports` map) so knip agrees. Justify what is genuinely used outside imports (binaries, native
     platform packages loaded by a CLI) one line each, with a comment, in the knip config.
   - Oversized files: a TypeScript-compiler codemod (`split_file.cjs`) moves whole top-level declarations that a move-only verifier
     accepts (functions, types, interfaces, literal enums, plain classes, `const` with inert initializers), dependency-closed (the new
     module never imports back: no cycles), into a sibling module named after its largest declaration; the original re-exports what it
     exported. One commit per file, verified by the move-only AST checker. Only files whose bulk is NOT one giant statement can be split
     this way (here 44 of 155); the rest need the LLM (and also count as long functions).
2. **LLM waves.**
   - Plan: lint with the debt config and NO suppressions, jscpd with the ratchet's settings, the escape scan. Units = files; a clone pair
     joins its two files (cut chains over 3 files); batches are file-disjoint, inside one feature directory, capped by findings (~20) and
     files (~4). Hold every file of every unlanded wave -- including a wave that is only waiting or was briefly marked failed: a plan made
     while a wave was mis-marked "stranded" re-planned five of its files.
   - Worker = one `codex exec` turn in its own sparse worktree (node_modules hardlinked with `cp -al`, which keeps workspace symlinks
     relative), a prompt listing the exact functions (name, line, current value), clone pairs (ranges) and escapes. Afterwards the harness
     reverts out-of-scope edits, typechecks the touched workspace through a 2-slot semaphore against the base's cached diagnostics (new
     errors only), gives ONE repair turn, measures findings before/after and commits. No vitest, no browser, no whole-repo typecheck.
   - Integration, once per wave: merge worker branches onto the CURRENT trunk tip (a conflict defers that branch), regenerate the
     baselines with a guard that refuses loosening (no rule total may rise; a finding may appear only in a file the wave created), then ONE
     gate: typecheck of every workspace that sees the change, full unit suites of the changed workspaces compared test by test with the
     base (one rerun for flakes), the debt checks, one sharded safety-net browser pass for the touched areas. Failures map to workers
     (diagnostic file -> owner) and are dropped, or the set is bisected. Land fast-forward only.
   - **A per-pair duplication ratchet** ("exact unchanged endpoints required") refuses every clone pair whose files changed, so any
     extraction that moves already-duplicated code into a new file is refused even when total clones fall (here 170 -> 137 and still
     refused). Do not relax it: run a dedupe repair turn at integration that MERGES each refused pair, then retry.
   - Overlap: plan and launch wave k+1 as soon as wave k's workers end; integrations run one at a time. The gate's own tsc diagnostics and
     unit results become the next base's cache.
3. **Operating rules.** One loop service, workers and integration as separate `systemd-run` units with MemoryMax. Metrics after every
   wave into a table at the top of the morning report (start, now, target, removed, per hour, hours to target). Pause the old per-chunk
   items (keep their branches) and say so in the doctor prompt in one line. The doctor edits the same scripts: install owner edits with a
   3-way merge (`install.sh`: base = the last owner-installed copy) or its fixes are silently lost, and record "final" state decisions
   (e.g. a superseded wave) in the README so the doctor does not retry them.

## Measured (MVPVU, first wave)

12 workers, each one Codex turn of 4-14 minutes (worker wall 9-19 min including the typecheck queue); 12/12 removed every listed
finding in their files (about 40 complexity, 50 long-function, 10 oversized-file and 25 escape findings). Mechanical phase: dead code
378 -> 22 (rest = knip false positives and aliases, handled by one batch or justified), 44 files split move-only.

## Revised the same day: land per branch, budget memory, never merge a whole wave

What the first hours taught (MVPVU, 2026-12-04), in the order it cost time:

- **A whole-wave merge gate is a barrier.** One wave of 13 branches plus the codemod failed its gate twice (13 path-scanning guard
  tests, then 9 more) and nothing landed for 80 minutes while every later wave waited on its base. Land **each worker branch alone**:
  cherry-pick its own commits onto the trunk tip, gate it alone (tsc of the touched workspaces, `vitest related` on its files plus the
  source-scanning tests, debt eslint on its files), several gates in parallel, then land under a short land lock (regenerate the
  baselines, fast-forward). One bad branch can no longer hold the others.
- **`vitest related` never selects source-scanning tests** (allow-lists, registries, architecture censuses read the tree; they do not
  import what they check). Those are exactly what moved code breaks. Always add them (`git grep -l readdirSync|readFileSync|glob` over the
  test files), in the worker's self-check and in every gate.
- **A passing gate is not a landing.** The baseline regeneration can still refuse (a clone total rises, a dead-code count rises). Give the
  ratchet its own repair turn, distinct from the gate's; a lost update-ref race replays on the new tip; a conflict defers. Keep this
  decision a pure, tested function (`land_step`) -- the first version dropped four branches whose gates had passed.
- **Pre-existing baseline debt poisons per-branch ratchets.** An undeclared dependency (`zod` imported by 125 API files, unlisted) made
  every new extracted module that imports it a "new" dead-code finding. Land the mechanical fixes (declare dependencies) FIRST, alone.
- **Budget real memory, not a worker count.** 16 headless workers plus gates exhausted a 24 GB WSL VM and the host had to restart it.
  Now: every wave process runs in one systemd slice (`MemoryHigh 14G / MemoryMax 16G`); a worker is admitted only with MemAvailable >=
  4 GB + 1 GB (measured RSS of a headless Claude worker: ~0.2-0.4 GB, children included ~1 GB), gates with 4 GB + 2.5 GB; hard maximum 8
  workers at MemoryMax 1.5G; compilers, vitest and jscpd run in their own capped `systemd-run --scope` (out of the worker's cgroup) and
  wait for memory; a wave memguard stops the NEWEST worker (never a gate) below 3 GB and requeues it uncharged.
- **Engine switch in one place.** Workers read the run's `engine.json` (Claude Sonnet default, Opus only for a batch that failed twice);
  per worker: 4-13 min, 11-17 findings removed, about $1.
- **Never let a reset move a branch.** Integration trees must `checkout --detach` before resetting; a `reset --hard` with a member branch
  checked out silently rewound that branch.
