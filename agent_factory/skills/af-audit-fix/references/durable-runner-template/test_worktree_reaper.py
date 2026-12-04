#!/usr/bin/env python3
"""Tests for worktree_reaper (stdlib only; throwaway repositories). `python3 test_worktree_reaper.py` -> PASS n/n or FAIL (exit 1)."""
import json, os, subprocess, sys, tempfile, time, traceback
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import worktree_reaper as W

ENV = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")


def g(*a, cwd):
    r = subprocess.run(["git", *a], cwd=cwd, capture_output=True, text=True, env=ENV)
    assert r.returncode == 0, (a, r.stderr)
    return r.stdout.strip()


def world():
    root = Path(tempfile.mkdtemp(prefix="reaper-test-"))
    bare, seed = root / "repo.git", root / "seed"
    g("init", "-q", "-b", "main", str(seed), cwd=root)
    (seed / "a.txt").write_text("a\n"); g("add", "-A", cwd=seed); g("commit", "-qm", "base", cwd=seed)
    g("clone", "-q", "--bare", str(seed), str(bare), cwd=root)
    (root / "shared").mkdir(); (root / "debt-campaign").mkdir()
    return root, bare


def branch(bare, name, files=None, base="main"):
    tmp = Path(tempfile.mkdtemp(prefix="b-")) / "w"
    g("worktree", "add", "-q", "-b", name, str(tmp), base, cwd=bare)
    for f, c in (files or {}).items():
        (tmp / f).write_text(c)
    if files:
        g("add", "-A", cwd=tmp); g("commit", "-qm", f"work on {name}", cwd=tmp)
    return tmp


def cfg(root, bare, items=None, level="full", dry=False):
    late = lambda: time.time() + 10 * 3600
    return W.Config(root, bare, ["main"], items=items or {}, level=level, dry=dry, now=late, protect_paths=[])


def refs(bare, ns):
    return g("for-each-ref", "--format=%(refname)", ns, cwd=bare).split()


TESTS = []
def test(f): TESTS.append(f); return f


@test
def merged_branch_and_clean_worktree_are_archived():
    root, bare = world(); wt = branch(bare, "debt/old")
    g("update-ref", "refs/heads/main", g("rev-parse", "debt/old", cwd=bare), cwd=bare)
    res = W.reap(cfg(root, bare))
    assert not wt.exists(), res.events
    assert "refs/archive/merged/debt/old" in refs(bare, "refs/archive"), refs(bare, "refs")
    assert "refs/heads/debt/old" not in refs(bare, "refs/heads")
    assert (root / "shared/worktrees-manifest.jsonl").read_text().count("\n") >= 2


@test
def dirty_unmerged_worktree_is_snapshotted_flagged_and_branch_kept():
    root, bare = world(); wt = branch(bare, "work/new", {"b.txt": "b\n"})
    (wt / "a.txt").write_text("changed\n"); (wt / "new.txt").write_text("untracked\n")
    res = W.reap(cfg(root, bare))
    assert not wt.exists(), res.events
    assert "refs/heads/work/new" in refs(bare, "refs/heads"), "unmerged branch must stay"
    wip = [r for r in refs(bare, "refs/archive/wip")]
    assert wip, refs(bare, "refs")
    assert g("show", f"{wip[0]}:new.txt", cwd=bare) == "untracked" and g("show", f"{wip[0]}:a.txt", cwd=bare) == "changed"
    rescued = [json.loads(l) for l in (root / "debt-campaign/rescued-work.jsonl").read_text().splitlines()]
    assert rescued and rescued[0]["branch"] == "work/new" and "b.txt" in rescued[0]["files"], rescued
    assert "refs/archive/rescued/work/new" in refs(bare, "refs/archive")


@test
def protected_trees_and_owned_branches_are_untouched():
    root, bare = world()
    busy = branch(bare, "busy/one", {"x": "1"}); owned = branch(bare, "owned/two", {"y": "2"}); done_merged = branch(bare, "done/three")
    proc = subprocess.Popen(["sleep", "30"], cwd=busy)
    try:
        items = {"w": {"id": "w", "status": "running", "branch": "owned/two", "worktree": str(owned)}}
        W.reap(cfg(root, bare, items))
        assert busy.exists() and owned.exists()
        assert {"refs/heads/busy/one", "refs/heads/owned/two"} <= set(refs(bare, "refs/heads"))
    finally:
        proc.kill()


@test
def tick_level_only_touches_done_items_and_flags_the_rest():
    root, bare = world()
    merged = branch(bare, "area/landed"); g("update-ref", "refs/heads/main", g("rev-parse", "area/landed", cwd=bare), cwd=bare)
    stray_wt = branch(bare, "stray/unowned", {"s": "s"}); g("worktree", "remove", "--force", str(stray_wt), cwd=bare)
    other = branch(bare, "other/keep", {"k": "k"})
    items = {"area": {"id": "area", "status": "done", "branch": "area/landed", "worktree": str(merged)}}
    res = W.reap(cfg(root, bare, items, level="tick"))
    assert not merged.exists() and "refs/archive/merged/area/landed" in refs(bare, "refs/archive"), res.events
    assert other.exists(), "tick level must not remove an unowned worktree"
    rescued = [json.loads(l)["branch"] for l in (root / "debt-campaign/rescued-work.jsonl").read_text().splitlines()]
    assert "stray/unowned" in rescued and "other/keep" in rescued, rescued
    n = len(rescued); W.reap(cfg(root, bare, items, level="tick"))
    assert len((root / "debt-campaign/rescued-work.jsonl").read_text().splitlines()) == n, "flags must not repeat"


@test
def dry_run_changes_nothing_and_young_branches_are_not_flagged():
    root, bare = world(); wt = branch(bare, "dry/one", {"d": "d"})
    before = refs(bare, "refs")
    res = W.reap(cfg(root, bare, dry=True))
    assert wt.exists() and refs(bare, "refs") == before and not (root / "shared/worktrees-manifest.jsonl").exists() and res.events
    c = W.Config(root, bare, ["main"], level="tick")   # real clock: the branch is seconds old
    W.reap(c)
    assert not (root / "debt-campaign/rescued-work.jsonl").exists()


@test
def symlinked_pin_is_not_a_stray_checkout():
    root, bare = world(); wt = branch(bare, "pin/x", {"p": "p"})
    (root / "pinlink").symlink_to(wt)
    res = W.reap(cfg(root, bare, level="tick"))
    assert not any("pinlink" in e for e in res.events), res.events


@test
def detached_scratch_checkout_keeps_its_commit_reachable():
    root, bare = world()
    sha = g("rev-parse", "main", cwd=bare); scratch = Path(tempfile.mkdtemp(prefix="s-")) / "w"
    g("worktree", "add", "-q", "--detach", str(scratch), sha, cwd=bare)
    (scratch / "z.txt").write_text("dirty\n")
    W.reap(cfg(root, bare))
    assert not scratch.exists() and any("z.txt" in g("ls-tree", "--name-only", r, cwd=bare) for r in refs(bare, "refs/archive/wip"))


if __name__ == "__main__":
    bad = 0
    for t in TESTS:
        try:
            t(); print("ok  ", t.__name__)
        except Exception:
            bad += 1; print("FAIL", t.__name__); traceback.print_exc()
    print(f"test_worktree_reaper: {'PASS' if not bad else 'FAIL'} {len(TESTS) - bad}/{len(TESTS)}")
    sys.exit(1 if bad else 0)
