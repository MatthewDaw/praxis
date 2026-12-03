# Clean repair: cleaning is part of auditing and fixing

Why: the 2026-11-28 run audited, then patched failures one case at a time (each patch at most 150 lines, one focused test). It landed
375 patches with 127 regressions (about one per three fixes), 75% of the failures sat in three areas and 21 files were edited five or
more times; the duplication was CONCEPTUAL (the same idea in several shapes, 0.48% clones at 70 tokens), so a clone detector never saw
it. That needed a separate nine-area debt campaign and a four-item cleanup phase afterwards. Clean repair removes the need: every
repair centralizes, repeated trouble in one place triggers consolidation, and a low-priority lane cleans while repairs run.
Code: `clean_repair.py`, `debt_guard.py`, `safety_net_gen.py`, `landing_gate.py`, `pipeline_core.py`, `prompts/`. Replay:
`replay_clean_scenarios.py` (RT:sc_gate_clean_repair, sc_hotspot_trigger, sc_cleanup_lane, sc_phase0_guards_and_safety_net).

## 1. Phase 0 additions (before discovery)

| Piece | What | Gate |
|---|---|---|
| Debt guards | `debt.json` (from `debt.example.json`): one command per metric, lower is better: duplication (clones), complexity, file length, function length, type escapes, dead code, restricted-import violations. `debt_guard.py init` writes the baseline into the repo (`debt/baseline.json`, travels with the code) and freezes a copy in `shared/debt-phase0.json` for the close. A project with its own ratchet script (`npm run check:debt`) sets `check_cmd`: the gate runs it on the candidate and, if it fails, on the base, and rejects only NEW failure lines | `debt_guard.py check` green on the unchanged tree |
| Restricted imports | Each consolidation adds a restricted-import or lint rule that bans the old pattern (glob both extensionless and `.ts` forms, and test rejected AND permitted imports against the real rule: the first rule shipped matched nothing) | the rule has a test |
| Safety net | `safety_net_gen.py` writes a Playwright page-load spec per audit scenario that last PASSED (a guard) and `test.fixme` for failing ones; baselines recorded on the unchanged base. Page-load specs are shallow (path, error state, h1/h2, tabs, script errors, 5xx), so every CORE FLOW a consolidation may change also gets a hand-written flow spec in `specs/<area>/flows/` from the scenario's steps and expected text, run on the base first | specs run green or fixme on the base; `gate.json safety_net.cmd` set |
| Fixture kit in the repo | The fixture kit (`fixture_kit.py` provisioners and probes) is committed in the repo, so every worktree and lane provisions from the served tree's own kit; its fingerprint re-provisions lanes when it changes | readiness passes from the in-repo kit |
| Lockfile sanity | `debt_guard.py lockfile` (`npm ci --dry-run`): a lock the installer refuses is fixed at the failing entry, never by letting a newer npm rewrite the whole lock (an 18k-line diff for a one-entry fault) | `npm ci` works |

## 2. Every repair is a clean repair

`prompts/clean-repair-rules.md` is ONE block pasted into the writer prompt (`worker-rules.md` rule 9), the reviewer prompt
(`review-rules.md`) and the consolidation turn (`render_prompt` fills `{clean_rules}`). The rules:

- Fix the root cause in the shared or central place. Search for where the same logic already exists; if it exists in several
  places, consolidate it as part of the fix and migrate EVERY caller, deleting the old copies. Never patch one copy.
- Reuse the existing shared modules; extend them rather than write a second helper next to one.
- No new duplication or debt. The landing gate runs the debt step (after typecheck, boot and related tests) and rejects any metric
  worse than the landing tip's (`landing_gate.debt_reasons`; the unchanged base measured once per sha and cached in `gate-tmp`).
  Pure test or doc changes skip it. No exemption, suppression or baseline edit may be used to get past it.
- The reviewer checks centralization and duplication explicitly: fix in the central place or one more special case, existing helper
  reused or a second written, conceptual duplication, and whether a declared consolidation is true and complete.
- Patch size: the limit (default 150 lines) is for NEW logic. A repair that declares
  `"consolidation": {"concept", "shared_module", "copies_removed", "callers_migrated"}` may exceed it by the lines it DELETES
  (credit capped at `clean.consolidation.bonus_cap`, 600) and the file limit grows by the migrated callers and removed copies (cap
  25); net new logic (added minus deleted) must still fit the plain limit. The declaration is checked against the diff (every listed
  file in the diff, the shared module present) and the removed copies' own tests may leave with them. A consolidation that needs more
  is split off as a queued case, never skipped (`clean_repair.size_limit`, `consolidation_reasons`, `removed_with_copy`).

## 3. Hotspot trigger

The pipeline counts, per file and per concept, landed fixes, regressions (a case that passed and fails again, or a sweep neighbor
that fails) and fix collisions (two cases fixing one file within 48 h). Defaults (`pipeline.json clean.hotspots`): a file at 3
fixes, 1 regression or 2 collisions; a concept (the feature directory, `concept_re`, or a writer-declared `concept`) at 6 fixes, 2
regressions or 4 collisions. A key that crosses is PAUSED and ONE consolidation item is queued (`shared/consolidation-queue.jsonl`,
`Hotspots` in `clean_repair.py`):

- The gate refuses a patch into a paused key as `hotspot-paused`: the case is requeued with its attempt REFUNDED and re-runs on top of
  the consolidation. Nothing waits for the owner.
- `clean_repair.py plan --root R` hands the driver the next unit of work. A consolidation item comes FIRST and ignores
  `--repair-busy` (`prompts/consolidation-turn.md`: safety net first, name the repeated concept, one shared design, migrate every
  caller, delete the copies, add a restricted-import rule, report what stayed duplicated and why).
- The item lands only behind the safety net (`safety_net.cmd`, compared with the base by NEW failures only) and a true
  `consolidation` declaration; landing it settles the key and restarts its counters.
- `clean_repair.py hotspots` prints the paused keys and the worst files.

## 4. Continuous cleanup lane

One low-priority worker (`cleanup.max_concurrent`, default 1) takes small chunks (`cleanup-chunk.md`) from four areas: dead code
(tool-proven), clones, structure (split oversized files and functions), conventions (one pattern per concern). It starts only while
repairs leave a slot (`--repair-busy` blocks it). `CleanupLane` supplies the rules the debt campaign proved:

- Targets come from `shared/cleanup-ranked.json` (area -> [path, weight], worst first), skipping paths an open repair, a paused hotspot
  or an earlier landed chunk holds; chunks stay small (default 400 lines, 12 files).
- Risk-tiered gates: T0 deletion (typecheck + related, no browser), T1 mechanical (+ debt), T2 behavioral (+ safety net, browser).
  Full browser runs for a pure deletion are waste.
- Base results cached per sha (`BaseCache`); comparison by NEW failures only (`new_failures`), known-red base tests excluded, an
  empty result never clears a gate (`gate_compare.py` is the same rule for Playwright and vitest reports).
- Land as soon as the chunk's tier passes (fast-forward, no land order, compare-and-swap on the integration ref); a NEW failure gets
  one quick fix, then the chunk is reverted and its targets skipped; a systemic revert (red base, broken launcher, unhealthy lane) is
  requeued instead (`campaign_core.revert_outcome`).
- Area hard limit (`area_hard_limit`, default 12 chunks) and close reasons: the last three chunks reverted, or the last two landed
  chunks gained under `small_gain`. A closed area is reported with its reason, never parked.
- Ratchets tighten as it goes: each chunk lowers the baseline for what it removed (`debt_guard.py tighten`).

`af-clean` is the human entry point to the same machinery: its located-finding admission, blind verifier and witness-tiered applier
are the engine a cleanup chunk uses (see "Shared with the audit's cleanup lane" in af-clean/SKILL.md), so there is one
implementation of "what is safe to delete or merge".

## 5. Final pass and close

`completion_blockers()` includes `debt_blockers()`: when Phase 0 baselined the ratchets, the run closes only after
`debt_guard.py close --root R` writes `shared/debt-close.json` with no metric worse than at Phase 0. `FINAL-SUMMARY.md` carries the
debt table (before, after, change per metric) and the hotspots still paused. Report numbers from the files.

## 6. What the campaign taught, folded in

| Rule | Where it lives |
|---|---|
| Ready means land: any order, fast-forward by compare-and-swap, merge the newest integration branch first | `campaign_core.order_ready_first`, debt-campaign.md |
| Gates compare with the base test by test; red or flaky base never blocks; one rerun; shared known-red list | `gate_compare.py`, `campaign_core.differing_tests`, landing gate baseline compare |
| Progress is measured by outcomes (landed shas, metrics, state changes), never by turns running; the doctor and the stall wire both | `campaign_core.progress_fingerprint`, doctor prompt |
| Concurrency by memory, with a projection for young turns; writers by memory | `campaign_core.max_concurrent` / `may_start`, `pipeline.json writers` |
| Lanes are one pool: any free reserved lane to any item that needs e2e | `campaign_core.pick_lane` |
| Lanes serve the PRODUCTION BUILD (built app, started the way production starts it), never a dev server; a boot check means something | phase0 checklist item 7, stack hooks |
| Long jobs run as `systemd-run --user` units with MemoryMax, polled from their log; never an ssh-held job, nohup or tmux (inside a Codex sandbox use `--machine=<user>@.host`) | debt-campaign.md, `job.sh` pattern |
| Hardlink (`cp -al`) every `node_modules` from one canonical install and hardlink identical media; never copy; worktrees sparse | `media_dedupe.py`, debt-campaign.md |
| Disk: hold at 22 GB free, hard floor 18 GB on the host drive (WSL: the Windows drive) | `campaign_core.disk_hold` |
| Engine per role with logged Claude/Codex fallback; Sonnet or Codex medium by default for writers, reviewers, chunks; the top tier (Opus, Codex high effort) only for hard cases (same signature twice, regression, hands-on, convergence) and ALWAYS for the doctor | `engine.py`, `engine.example.json`, `campaign_core.choose_model`, runners.md |
| One AI fixer, the doctor, with three questions every run | doctor-required.md |
