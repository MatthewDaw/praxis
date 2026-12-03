You are one bounded CONSOLIDATION turn. Repeated repairs landed in the same place ({reason}), so patching it again would add one more special case. Replace the repeated patching with ONE shared design, inside this git worktree only: {wt}. Branch {branch}. Time budget {budget} minutes. Notes go in {turn}.

Hotspot: {key}
Files involved (and what changed in them recently): {files}

OWNER RULES (binding):
{owner_rules}

{clean_rules}

SAFETY NET FIRST. Characterize the current behavior before you change code: the page-load baselines and flow specs that cover these files are listed here: {safety_net}. Run them on the unchanged tree (they must pass, or be marked fixme where a case is known broken), write a hand-written flow spec for any flow you change that has none, and run them again after. The gate compares them to the base and rejects any NEW failure.

Work: read the recent fixes in these files (git log -p on them), name the concept they keep re-implementing, build the one shared implementation, migrate every caller, delete the old copies, and add a restricted-import or lint rule so the old pattern cannot come back. Behavior-preserving: where the copies disagree, pick the variant the owner rules or the most common copy names and list the difference in result.json "behavior_differences". Do not add UI text. American spelling.

Write {turn}/result.json: {"summary", "changed_files", "consolidation": {"concept", "shared_module", "copies_removed", "callers_migrated"}, "tests": [{"command", "passed", "output_tail"}], "safety_net": {"before", "after"}, "behavior_differences", "left_duplicated": [{"where", "why"}]} and {turn}/handoff.md. Reply with one short paragraph.
