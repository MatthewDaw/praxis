#!/usr/bin/env python3
"""wave/ratchet.py ROOT BASE_SHA -- regenerate the committed debt baselines of an integrated wave tree so the gains are locked in,
and REFUSE anything that loosens them. ROOT is the mvpvu/ directory of the wave tree; BASE_SHA the debt/main commit it was built on.

ESLint bulk suppressions (debt/eslint-suppressions.json) are rewritten to the exact current counts. Refused (exit 1) when:
  - any rule's total rises, or a rule that had no suppressions gains findings (a new violation, never absorbed);
  - a (file, rule) count rises in a file that already existed on the base (findings may only APPEAR in files the wave created, i.e. a
    finding that moved with its declaration -- and then the rule total must still not rise).
The duplication, strictness and dead-code baselines are rewritten by the repo's own --update commands, which refuse to loosen."""
import collections, json, subprocess, sys
from pathlib import Path

root, base = Path(sys.argv[1]).resolve(), sys.argv[2]
SCOPE = ["apps/web/src", "apps/api/src", "apps/worker/src"]


def run(*a, **k):
    return subprocess.run(list(a), cwd=root, capture_output=True, text=True, timeout=k.get("timeout", 2400))


sup_path = root / "debt/eslint-suppressions.json"
old = json.loads(sup_path.read_text())
r = run("node_modules/.bin/eslint", "-c", "eslint.debt.config.js", "--format", "json", *SCOPE)
rep = json.loads(r.stdout)
new = collections.defaultdict(lambda: collections.Counter())
for f in rep:
    rel = str(Path(f["filePath"]).resolve().relative_to(root))
    for m in f["messages"]:
        if m.get("fatal"):
            print(f"REFUSED: parse error in {rel}: {m['message'][:200]}")
            sys.exit(1)
        if m.get("ruleId"):
            new[rel][m["ruleId"]] += 1
base_files = set(subprocess.run(["git", "ls-tree", "-r", "--name-only", base, "--", "mvpvu/"], cwd=root, capture_output=True, text=True).stdout.split())
base_files = {p[len("mvpvu/"):] for p in base_files}
tot_old, tot_new = collections.Counter(), collections.Counter()
for f, rules in old.items():
    for rule, v in rules.items():
        tot_old[rule] += int(v.get("count", 1))
for f, rules in new.items():
    tot_new.update(rules)
problems = []
for rule, n in tot_new.items():
    if n > tot_old.get(rule, 0):
        problems.append(f"rule {rule} total rises {tot_old.get(rule, 0)} -> {n}")
for f, rules in new.items():
    for rule, n in rules.items():
        was = int((old.get(f, {}).get(rule) or {}).get("count", 0))
        if n > was and f in base_files:
            problems.append(f"{f}: {rule} rises {was} -> {n} in a file that existed on the base")
if problems:
    print("REFUSED (eslint suppressions):\n  " + "\n  ".join(problems[:40]))
    sys.exit(1)
out = {f: {rule: {"count": n} for rule, n in sorted(rules.items())} for f, rules in sorted(new.items()) if rules}
sup_path.write_text(json.dumps(out, indent=2) + "\n")
print("eslint suppressions:", {k: f"{tot_old[k]}->{tot_new.get(k, 0)}" for k in sorted(tot_old)})
for cmd in (["node", "scripts/check-ts-strictness.ts", "--update"], ["node", "scripts/check-duplication.ts", "--update"],
            ["node", "scripts/check-dead-code.ts", "--update"]):
    r = run(*cmd)
    print(" ".join(cmd[1:2]), "->", r.returncode, (r.stdout + r.stderr).strip()[-300:] if r.returncode == 0 else (r.stdout + r.stderr).strip())
    if r.returncode:
        print("REFUSED:", " ".join(cmd))
        sys.exit(1)
print("ratchet OK")
