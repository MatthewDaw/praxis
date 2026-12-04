#!/usr/bin/env python3
"""wave/split_all.py ROOT [--max 490] [--only FILE ...] -- run split_file.cjs over every file the debt eslint config flags with max-lines,
one commit per split (so move_only.cjs judges each split on its own). ROOT is a worktree's mvpvu/ directory on a wave branch.
A split whose files then fail to parse or whose new module trips a debt rule the moved code did not already carry is reverted."""
import json, subprocess, sys, os, collections
from pathlib import Path

HERE = Path(__file__).resolve().parent
root = Path(sys.argv[1]).resolve()
MAX = sys.argv[sys.argv.index("--max") + 1] if "--max" in sys.argv else "490"
only = sys.argv[sys.argv.index("--only") + 1:] if "--only" in sys.argv else None


def sh(*a, **k):
    return subprocess.run(a, cwd=root, capture_output=True, text=True, **k)


def lint(paths):
    r = sh("node_modules/.bin/eslint", "-c", "eslint.debt.config.js", "--format", "json", *paths)
    try:
        return json.loads(r.stdout)
    except ValueError:
        return None


def counts(report):
    c = collections.Counter()
    for f in report or []:
        for m in f["messages"]:
            if m.get("ruleId") and m["ruleId"] != "max-lines":
                c[m["ruleId"]] += 1
    return c


scope = ("apps/web/src", "apps/api/src", "apps/worker/src")
report = lint(list(scope))
over = [str(Path(f["filePath"]).relative_to(root)) for f in report if any(m.get("ruleId") == "max-lines" for m in f["messages"])]
if only:
    over = [f for f in over if f in only]
done, skipped = [], collections.Counter()
for rel in over:
    before = counts(lint([rel]))
    r = subprocess.run(["node", str(HERE / "split_file.cjs"), str(root), rel, "--max", MAX], capture_output=True, text=True)
    try:
        j = json.loads(r.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        skipped["codemod crashed"] += 1
        print("CRASH", rel, r.stderr[-400:], flush=True)
        sh("git", "checkout", "-q", "--", ".")
        sh("git", "clean", "-qfd", "--", os.path.dirname(rel))
        continue
    if not j.get("ok"):
        skipped[j.get("reason", "?")[:40]] += 1
        continue
    newf = [n["path"] for n in j["newFiles"]]
    after_rep = lint([rel] + newf)
    after = counts(after_rep)
    still_over = any(m.get("ruleId") == "max-lines" for f in after_rep or [] for m in f["messages"])
    parse_err = any(m.get("fatal") for f in after_rep or [] for m in f["messages"])
    if after_rep is None or parse_err or still_over or any(after[k] > before[k] for k in after):
        skipped["post-lint refused"] += 1
        print("REFUSED", rel, dict(before), dict(after), "over" if still_over else "", flush=True)
        sh("git", "checkout", "-q", "--", rel)
        for n in newf:
            (root / n).unlink(missing_ok=True)
        continue
    sh("git", "add", rel, *newf)
    names = sorted({x for n in j["newFiles"] for x in n["names"]})
    msg = (f"Split {rel}: move {len(names)} whole declarations to {', '.join(os.path.basename(n) for n in newf)}\n\n"
           f"Move-only (wave/split_file.cjs): {j['before']} -> {j['after']} code lines; public surface kept by re-export.\n"
           f"Moved: {', '.join(names)[:900]}")
    c = sh("git", "commit", "-qm", msg)
    if c.returncode:
        print("COMMIT FAILED", rel, c.stderr[-300:], flush=True)
        continue
    done.append({"file": rel, "new": newf, "before": j["before"], "after": j["after"]})
    print("SPLIT", rel, j["before"], "->", j["after"], newf, flush=True)
print(json.dumps({"over": len(over), "split": len(done), "skipped": skipped}, indent=1))
