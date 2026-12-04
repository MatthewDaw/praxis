#!/usr/bin/env python3
"""Worktree and branch reaper: nothing a worker produced may sit in a stray worktree or an unnamed branch (2026-12-04).

One generic module, no project names. The campaign tick calls reap(cfg) with level="tick"; the one-off consolidation and the Praxis
template call it with level="full". Nothing is ever deleted: a ref is MOVED to refs/archive/..., a dirty tree is committed to a WIP ref
before its worktree goes, and every action is appended to a manifest with the exact command that undoes it.

  refs/archive/merged/<branch>   a branch fully contained in (or patch-equivalent to) an integration ref
  refs/archive/wip/<name>        a dirty-tree snapshot, a failed/rejected/superseded attempt, a scratch checkout's commit
  refs/archive/rescued/<branch>  unmerged finished-looking work no work item owns (also recorded in rescued-work.jsonl)

Policy, in order (the first match wins):
  PROTECTED (never touched): a process or unit has the tree as cwd/argument, a lane target or pin symlink resolves into it, a lease names
    it, a work item that is not done owns its worktree or branch, the registry still says "open" for it, it is an integration ref, or it
    was touched recently (activity inside the last `recent_h`, tip commit inside the last `recent_commit_h`).
  level "tick": the worktrees and merged branches of DONE items; then flag (do not remove) stray checkouts and unmerged branches older
    than `flag_age_h` that no item owns, into rescued-work.jsonl.
  level "full": additionally every unprotected worktree (merged -> archive/merged; unmerged -> archive/rescued or archive/wip by name)
    and every unowned merged branch.

Undo for any manifest line is in its "undo" field. Stdlib only."""
import json
import os
import re
import subprocess
import time
from pathlib import Path

DONE_STATUSES = ("done", "closed", "landed", "abandoned")
WIP_NAME = re.compile(r"(rejected|original|fixture-base|quarantine|unverified|infra|claim-blocked|handson-stop|no-change|"
                      r"cleanup-\w+-c\d+-|stash|tmp|scratch|wip)", re.I)
UNLANDED_FIX = re.compile(r"(fixed-by-unlanded|reviewed)", re.I)


class Config:
    """root: the run directory; repo: the (bare) repository; integration: refs/branches that count as 'landed'; items: the campaign's
    work items {id: {status, branch, worktree, chunks...}}; registry: worktrees.json; extra_protected: callables path->reason|None."""

    def __init__(self, root, repo, integration, items=None, level="tick", dry=False, log=None, registry=None, manifest=None,
                 rescued=None, recent_h=1.0, recent_commit_h=3.0, flag_age_h=6.0, scratch_age_h=6.0, extra_protected=(),
                 protect_paths=(), archive_ns="refs/archive", now=None):
        self.root, self.repo = Path(root), Path(repo)
        self.integration = list(integration)
        self.items = items or {}
        self.level, self.dry = level, dry
        self.log = log or (lambda m: None)
        sh = self.root / "shared"
        self.registry = Path(registry) if registry else sh / "worktrees.json"
        self.manifest = Path(manifest) if manifest else sh / "worktrees-manifest.jsonl"
        self.rescued = Path(rescued) if rescued else self.root / "debt-campaign" / "rescued-work.jsonl"
        self.recent_h, self.recent_commit_h, self.flag_age_h, self.scratch_age_h = recent_h, recent_commit_h, flag_age_h, scratch_age_h
        self.extra_protected = list(extra_protected)
        self.protect_paths = [str(p) for p in protect_paths]
        self.ns = archive_ns
        self.now = now or time.time


class Result:
    def __init__(self):
        self.events, self.actions, self.kept, self.flagged = [], [], [], []

    def add(self, line):
        self.events.append(line)


def _git(cfg, *args, cwd=None, env=None, timeout=300, raw=False):
    e = dict(os.environ)
    e.update(env or {})
    e["GIT_TERMINAL_PROMPT"] = "0"
    try:
        r = subprocess.run(["git", *map(str, args)], cwd=str(cwd or cfg.repo), capture_output=True, text=True, timeout=timeout, env=e)
        return r.returncode, (r.stdout if raw else r.stdout.strip()), r.stderr.strip()
    except (subprocess.TimeoutExpired, OSError) as exc:
        return 124, "", repr(exc)


def _short(ref):
    return ref[len("refs/heads/"):] if ref.startswith("refs/heads/") else ref


def _ref_sha(cfg, ref):
    rc, out, _ = _git(cfg, "rev-parse", "--verify", "-q", ref + "^{commit}")
    return out if rc == 0 else ""


def _is_ancestor(cfg, sha, ref):
    return _git(cfg, "merge-base", "--is-ancestor", sha, ref)[0] == 0


def integration_refs(cfg):
    out = []
    for r in cfg.integration:
        full = r if r.startswith("refs/") else "refs/heads/" + r
        if _ref_sha(cfg, full):
            out.append(full)
    return out


def landed_in(cfg, sha, integ):
    """The integration refs that contain sha, or that hold every commit of it as a patch-equivalent (git cherry)."""
    hit = [r for r in integ if _is_ancestor(cfg, sha, r)]
    if hit or not integ:
        return hit
    sets = []
    for r in integ:
        rc, out, _ = _git(cfg, "cherry", r, sha)
        if rc != 0:
            return []
        sets.append({l[2:] for l in out.splitlines() if l.startswith("+")})
    return ["patch-equivalent"] if not set.intersection(*sets) else []


def unique_commits(cfg, sha, integ):
    sets = []
    for r in integ:
        rc, out, _ = _git(cfg, "cherry", r, sha)
        sets.append({l[2:] for l in out.splitlines() if l.startswith("+")} if rc == 0 else set())
    return len(set.intersection(*sets)) if sets else 0


def changed_files(cfg, sha, integ, limit=400):
    base = ""
    for r in integ:
        base = _git(cfg, "merge-base", sha, r)[1]
        if base:
            break
    return _git(cfg, "diff", "--name-only", base, sha)[1].splitlines()[:limit] if base else []


def _worktrees(cfg):
    out, cur = [], {}
    for line in _git(cfg, "worktree", "list", "--porcelain")[1].splitlines() + [""]:
        if not line:
            if cur and "bare" not in cur:
                out.append(cur)
            cur = {}
        else:
            k, _, v = line.partition(" ")
            cur[k] = v
    return out


def _manifest(cfg, rec):
    rec["ts"] = cfg.now()
    if cfg.dry:
        return
    cfg.manifest.parent.mkdir(parents=True, exist_ok=True)
    with open(cfg.manifest, "a") as f:
        f.write(json.dumps(rec) + "\n")


def _archive_name(cfg, ns, name, sha):
    ref = f"{cfg.ns}/{ns}/{name}"
    cur = _ref_sha(cfg, ref)
    return ref if not cur or cur == sha else f"{ref}-{sha[:8]}"


def archive_ref(cfg, res, src_ref, ns, name, sha, why, move):
    """Create refs/archive/<ns>/<name> -> sha; when move, delete src_ref only after the archive ref is verified."""
    dst = _archive_name(cfg, ns, name, sha)
    undo = f"git -C {cfg.repo} update-ref {src_ref} {sha}" if move else f"git -C {cfg.repo} update-ref -d {dst}"
    res.add(f"{'move' if move else 'copy'} {src_ref} -> {dst} ({why})")
    if cfg.dry:
        return dst
    if _git(cfg, "update-ref", dst, sha)[0] != 0 or _ref_sha(cfg, dst) != sha:
        res.add(f"archive FAILED for {src_ref}; source left in place")
        return ""
    if move and _git(cfg, "update-ref", "-d", src_ref, sha)[0] != 0:
        res.add(f"could not delete {src_ref} after archiving (archive kept)")
    _manifest(cfg, {"op": "move-ref" if move else "copy-ref", "src": src_ref, "dst": dst, "sha": sha, "why": why, "undo": undo +
                    (f"  # restore, then: git -C {cfg.repo} update-ref -d {dst}" if move else "")})
    return dst


def snapshot_wip(cfg, res, wt, label):
    """Commit a dirty tree to refs/archive/wip/<label> WITHOUT touching it: a throwaway index seeded from HEAD, plus every modified or
    untracked non-ignored file that still exists (pure deletions are index/sparse artefacts, not work). Deterministic commit, so an identical
    dirty state is stored once. Returns the ref or ''."""
    rc, out, _ = _git(cfg, "-C", wt, "status", "--porcelain=v1", "-z", "--untracked-files=all", timeout=600, raw=True)
    if rc != 0:
        return ""
    paths = []
    for ent in [e for e in out.split("\0") if e]:
        xy, p = ent[:2], ent[3:]
        if "D" in xy:
            continue
        if p.endswith("/") or "node_modules/" in p or not os.path.isfile(os.path.join(wt, p)):
            continue
        paths.append(p)
    if not paths:
        return ""
    head = _git(cfg, "-C", wt, "rev-parse", "HEAD")[1]
    res.add(f"snapshot {len(paths)} dirty file(s) of {wt}")
    if cfg.dry:
        return f"{cfg.ns}/wip/{label}-<dry>"
    idx = os.path.join(str(cfg.repo), f"reaper-index-{os.getpid()}")
    env = {"GIT_INDEX_FILE": idx}
    try:
        _git(cfg, "-C", wt, "read-tree", "HEAD", env=env)
        for i in range(0, len(paths), 200):
            _git(cfg, "-C", wt, "add", "-f", "--", *paths[i:i + 200], env=env, timeout=600)
        tree = _git(cfg, "-C", wt, "write-tree", env=env)[1]
        date = _git(cfg, "show", "-s", "--format=%cI", head)[1] or "2026-01-01T00:00:00+00:00"
        cenv = {"GIT_AUTHOR_NAME": "reaper", "GIT_AUTHOR_EMAIL": "reaper@localhost", "GIT_COMMITTER_NAME": "reaper",
                "GIT_COMMITTER_EMAIL": "reaper@localhost", "GIT_AUTHOR_DATE": date, "GIT_COMMITTER_DATE": date}
        msg = f"WIP snapshot (reaper) of {label}: {len(paths)} file(s): " + ", ".join(sorted(paths)[:5])
        commit = _git(cfg, "commit-tree", tree, "-p", head, "-m", msg, env=cenv)[1]
    finally:
        try:
            os.unlink(idx)
        except OSError:
            pass
    if not commit:
        return ""
    ref = _archive_name(cfg, "wip", f"{label}-{commit[:10]}", commit)
    _git(cfg, "update-ref", ref, commit)
    _manifest(cfg, {"op": "wip-snapshot", "worktree": str(wt), "ref": ref, "sha": commit, "files": len(paths),
                    "undo": f"git -C {cfg.repo} worktree add <dir> {ref}   # the tree as it was, dirty files committed"})
    return ref


# ------------------------------------------------------------------ protection
def _procs():
    rows = []
    for p in os.listdir("/proc") if os.path.isdir("/proc") else []:
        if p.isdigit() and int(p) != os.getpid():
            try:
                cwd = os.readlink(f"/proc/{p}/cwd")
                cmd = Path(f"/proc/{p}/cmdline").read_bytes().replace(b"\0", b" ").decode(errors="ignore")[:3000]
                rows.append((cwd, cmd))
            except OSError:
                pass
    return rows


def _unit_blob():
    try:
        units = subprocess.run("systemctl --user list-units --state=running --no-legend | awk '{print $1}'", shell=True, capture_output=True,
                               text=True, timeout=30).stdout.split()
        return "".join(subprocess.run(["systemctl", "--user", "show", u, "-p", "WorkingDirectory", "-p", "Environment", "-p", "ExecStart"],
                                      capture_output=True, text=True, timeout=30).stdout for u in units)
    except Exception:
        return ""


def _symlink_targets(cfg):
    out = set()
    for pat in ("lanes/*/target", "lanes/*/*", "pin/current"):
        for p in cfg.root.glob(pat):
            try:
                if p.is_symlink():
                    out.add(str(p.resolve()))
            except OSError:
                pass
    return out


def _lease_blob(cfg):
    blob = ""
    for d in (cfg.root / "shared" / "repair-leases", cfg.root / "shared" / "leases"):
        for f in d.glob("*") if d.is_dir() else []:
            try:
                if f.is_file() and f.stat().st_size < 2_000_000:
                    blob += f.read_text(errors="ignore")
            except OSError:
                pass
    return blob


def _item_texts(cfg):
    """Branches and worktrees every NOT-done item still owns, and those every done item owned."""
    live, done = set(), set()

    def walk(o, bucket):
        if isinstance(o, dict):
            for k, v in o.items():
                if k in ("branch", "worktree", "tree", "source_branch", "base_branch") and isinstance(v, str) and v:
                    bucket.add(v)
                elif k in ("branches",) and isinstance(v, list):
                    bucket.update(x for x in v if isinstance(x, str))
                if k not in ("events", "turns", "failure_signatures"):
                    walk(v, bucket)
        elif isinstance(o, list):
            for x in o:
                walk(x, bucket)
    for it in cfg.items.values():
        walk(it, done if it.get("status") in DONE_STATUSES else live)
    return live, done - live


def _registry(cfg):
    try:
        d = json.loads(cfg.registry.read_text())
        return d if isinstance(d, list) else []
    except (OSError, ValueError):
        return []


def _registry_mark(cfg, path, state, **extra):
    if cfg.dry:
        return
    reg = _registry(cfg)
    hit = False
    for w in reg:
        if w.get("path") == str(path):
            w["state"] = state
            w.update(extra)
            hit = True
    if hit:
        tmp = cfg.registry.with_suffix(".reaper.tmp")
        tmp.write_text(json.dumps(reg, indent=1))
        os.replace(tmp, cfg.registry)


class Context:
    def __init__(self, cfg):
        self.cfg = cfg
        self.procs = _procs()
        self.units = _unit_blob()
        self.links = _symlink_targets(cfg)
        self.leases = _lease_blob(cfg)
        self.live, self.done = _item_texts(cfg)
        self.registry_open = {w.get("path"): w for w in _registry(cfg) if w.get("state") == "open"}
        self.integ = integration_refs(cfg)
        self.integ_short = {_short(r) for r in self.integ}

    def tree_protection(self, path, branch, head):
        cfg, p = self.cfg, str(path)
        if p in cfg.protect_paths:
            return "named protected path"
        if any(c == p or c.startswith(p + "/") or (p + "/") in cmd or cmd.rstrip().endswith(p) for c, cmd in self.procs):
            return "a running process uses it"
        if p in self.units:
            return "a running unit names it"
        if any(t == p or t.startswith(p + "/") for t in self.links):
            return "a lane target or pin symlink resolves into it"
        if p in self.leases:
            return "a lease names it"
        if p in self.live or (branch and branch in self.live):
            return "owned by a work item that is not done"
        if branch and branch in self.integ_short:
            return "integration branch"
        if p in self.registry_open:
            return f"registry says open ({self.registry_open[p].get('kind')})"
        for fn in cfg.extra_protected:
            why = fn(path)
            if why:
                return why
        try:
            age_h = (cfg.now() - os.stat(p).st_mtime) / 3600
        except OSError:
            return None
        if age_h < (cfg.recent_h if branch else cfg.scratch_age_h):
            return f"touched {age_h:.1f} h ago"
        ct = _git(cfg, "show", "-s", "--format=%ct", head)[1] if head else ""
        if ct.isdigit() and (cfg.now() - int(ct)) / 3600 < cfg.recent_commit_h and branch:
            return "tip commit is recent"
        return None


# ------------------------------------------------------------------ actions
def _remove_worktree(cfg, res, path, branch, head, kind, why):
    wip = snapshot_wip(cfg, res, path, re.sub(r"[^A-Za-z0-9_.-]", "_", branch or Path(path).name))
    undo = f"git -C {cfg.repo} worktree add {path} {branch or head}"
    res.add(f"remove worktree {path} ({why})")
    if cfg.dry:
        return True
    rc, _, err = _git(cfg, "worktree", "remove", "--force", path, timeout=900)
    if rc != 0:
        res.add(f"worktree remove refused for {path}: {err[:160]}")
        return False
    _registry_mark(cfg, path, "removed", removed=cfg.now(), retained_reason=f"reaper: {why}")
    _manifest(cfg, {"op": "remove-worktree", "path": str(path), "branch": branch, "head": head, "kind": kind, "why": why, "wip": wip,
                    "undo": undo + (f"   # dirty files: git -C {path} checkout {wip} -- ." if wip else "")})
    return True


def _branch_refs(cfg):
    rc, out, _ = _git(cfg, "for-each-ref", "--format=%(refname)\t%(objectname)\t%(committerdate:unix)\t%(subject)",
                      "refs/heads", "refs/audit-wip")
    rows = []
    for l in out.splitlines():
        ref, sha, ts, sub = (l.split("\t", 3) + [""] * 4)[:4]
        rows.append((ref, sha, int(ts or 0), sub))
    return rows


def _summary(cfg, ref, sha, integ):
    files = changed_files(cfg, sha, integ)
    n = unique_commits(cfg, sha, integ)
    sub = _git(cfg, "show", "-s", "--format=%s", sha)[1]
    return n, files, sub


def _already_flagged(cfg):
    seen = set()
    try:
        for l in cfg.rescued.read_text().splitlines():
            try:
                d = json.loads(l)
                seen.add((d.get("branch"), d.get("sha")))
            except ValueError:
                pass
    except OSError:
        pass
    return seen


def _queue_index(cfg):
    """branch -> queue id and sha -> queue id from the consolidation queue (so a flag says when the pipeline already tracks the work)."""
    idx = {}
    q = getattr(cfg, "queue", None) or cfg.root / "shared" / "consolidation-queue.jsonl"
    try:
        for l in Path(q).read_text().splitlines():
            try:
                d = json.loads(l)
            except ValueError:
                continue
            for k in ("source_branch", "source_sha", "branch", "sha"):
                if d.get(k):
                    idx[d[k]] = d.get("id")
    except OSError:
        pass
    return idx


CASE_SUFFIX = re.compile(r"^\d+-(.+?)-(fixed-by-unlanded|unverified|infra.*|reviewed.*|prepared|claim-blocked|no-change.*|handson-stop)$")


def _case_landed(cfg, ctx, branch):
    m = CASE_SUFFIX.match(branch.split("/")[-1])
    if not m:
        return ""
    return _git(cfg, "log", "-1", "--format=%h %s", "--fixed-strings", f"--grep={m.group(1)}", *ctx.integ)[1]


def flag_rescued(cfg, res, ctx, ref, sha, ts, source, klass, note=""):
    seen = _already_flagged(cfg)
    branch = _short(ref)
    if (branch, sha) in seen:
        return
    n, files, sub = _summary(cfg, ref, sha, ctx.integ)
    keep = archive_ref(cfg, res, ref, "rescued", branch.replace("refs/", ""), sha, f"unmerged work no item owns ({klass})", move=False)
    rec = {"ts": cfg.now(), "branch": branch, "sha": sha, "archive_ref": keep, "class": klass, "unique_commits": n, "files": files[:60],
           "n_files": len(files), "summary": f"{sub} ({n} unique commit(s), {len(files)} file(s))", "source": source,
           "age_h": round((cfg.now() - ts) / 3600, 1), "note": note,
           "queued_as": _queue_index(cfg).get(branch) or _queue_index(cfg).get(sha),
           "case_landed_as": _case_landed(cfg, ctx, branch) if source == "audit-wip" else "",
           "action": "gate and land through the consolidation queue (do not blind-merge: unverified)"}
    res.flagged.append(rec)
    if not cfg.dry:
        cfg.rescued.parent.mkdir(parents=True, exist_ok=True)
        with open(cfg.rescued, "a") as f:
            f.write(json.dumps(rec) + "\n")


def reap(cfg, scan_unowned=True):
    res = Result()
    ctx = Context(cfg)
    if not ctx.integ:
        res.add("reaper: no integration ref resolves; nothing done")
        return res
    full = cfg.level == "full"
    wts = _worktrees(cfg)
    removed_paths = set()
    # 1. worktrees
    for w in wts:
        path, head = w["worktree"], w.get("HEAD", "")
        branch = w.get("branch", "").replace("refs/heads/", "")
        if not os.path.isdir(path):
            continue
        why = ctx.tree_protection(path, branch, head)
        if why:
            res.kept.append((path, branch, why))
            continue
        merged = landed_in(cfg, head, ctx.integ) if head else []
        owned_done = path in ctx.done or (branch and branch in ctx.done)
        if not (full or owned_done):
            continue
        if merged:
            if _remove_worktree(cfg, res, path, branch, head, "merged", f"merged into {','.join(_short(m) for m in merged)}"):
                removed_paths.add(path)
            continue
        if not branch:   # detached at an unmerged commit: keep the commit reachable from a named ref first
            holders = _git(cfg, "for-each-ref", "--contains", head, "--format=%(refname)", "refs/heads", "refs/audit-wip", "refs/archive")[1]
            if not holders:
                archive_ref(cfg, res, "detached", "wip", f"detached-{head[:12]}", head, "scratch checkout at an unreferenced commit", move=False)
            if _remove_worktree(cfg, res, path, "", head, "scratch", "detached scratch checkout; commit reachable from a ref"):
                removed_paths.add(path)
            continue
        if full:   # a branch worktree on unmerged work: the branch stays, the tree goes (dirty files are snapshotted first)
            if _remove_worktree(cfg, res, path, branch, head, "unmerged", "unprotected worktree; branch kept and recorded for rescue"):
                removed_paths.add(path)
    if removed_paths and not cfg.dry:
        _git(cfg, "worktree", "prune")
    still = {w["worktree"] for w in _worktrees(cfg)} if not cfg.dry else set(w["worktree"] for w in wts) - removed_paths
    wt_branches = {w.get("branch", "").replace("refs/heads/", "") for w in _worktrees(cfg) if w["worktree"] in still}
    # 2. branches
    for ref, sha, ts, sub in (_branch_refs(cfg) if (full or scan_unowned) else []):
        short = _short(ref)
        if ref.startswith("refs/heads/") and (short in ctx.integ_short or short in ctx.live):
            continue
        has_wt = ref.startswith("refs/heads/") and short in wt_branches   # a tree still stands on it: flag, never move
        if ref.startswith("refs/audit-wip/") and not full:
            continue
        merged = landed_in(cfg, sha, ctx.integ)
        owned_done = short in ctx.done
        if merged and (owned_done or full) and not has_wt:
            if ref.startswith("refs/heads/"):
                archive_ref(cfg, res, ref, "merged", short, sha, f"fully merged into {','.join(_short(m) for m in merged)}", move=True)
            else:
                archive_ref(cfg, res, ref, "merged", ref.replace("refs/", ""), sha, "audit-wip duplicates landed work", move=True)
            continue
        if merged or short in ctx.done:
            continue
        age_h = (cfg.now() - ts) / 3600
        if age_h < cfg.flag_age_h or short in ctx.live:
            continue
        if ref.startswith("refs/audit-wip/"):
            if full and WIP_NAME.search(short) and not UNLANDED_FIX.search(short):
                archive_ref(cfg, res, ref, "wip", ref.replace("refs/", ""), sha, "failed/unverified attempt (original kept: the repair queue reads refs/audit-wip)", move=False)
            elif full:
                flag_rescued(cfg, res, ctx, ref, sha, ts, "audit-wip", "b-unlanded-fix", "attempt reported fixed but never landed")
            continue
        subsumed = [x for x in _git(cfg, "for-each-ref", "--contains", sha, "--format=%(refname)", "refs/heads", "refs/audit-wip")[1].split() if x != ref]
        if WIP_NAME.search(short) or subsumed:
            if full and not has_wt:
                archive_ref(cfg, res, ref, "wip", short, sha, "superseded/rejected attempt" + (f"; contained in {_short(subsumed[0])}" if subsumed else ""), move=True)
            continue
        flag_rescued(cfg, res, ctx, ref, sha, ts, "branch", "b-finished", "no work item owns it")
    # 3. unregistered checkouts (flag only: a stray tree is a human/doctor decision)
    if not (full or scan_unowned):
        return res
    reg = {w["worktree"] for w in wts} | {os.path.realpath(w["worktree"]) for w in wts}
    for g in list(cfg.root.glob("*/.git")) + list(cfg.root.glob("*/*/.git")) + list(cfg.root.glob("shared/*/*/.git")):
        d = str(g.parent)
        if d in reg or os.path.realpath(d) in reg or os.path.islink(d) or d == str(cfg.repo) or "node_modules" in d:
            continue
        if g.is_file() and str(cfg.repo) in g.read_text(errors="ignore"):
            res.add(f"STRAY unregistered worktree checkout: {d} (gitdir file points at the repository but it is not in worktree list)")
            res.flagged.append({"stray_checkout": d})
            if not cfg.dry:
                with open(cfg.rescued, "a") as f:
                    f.write(json.dumps({"ts": cfg.now(), "class": "stray-checkout", "path": d, "source": "unregistered", "summary":
                                        "git worktree gitdir file present but absent from `git worktree list`; inspect, then git worktree prune/repair"}) + "\n")
    return res


def tick(st, root, repo, integration, log=None, dry=False, state_file=None, full_every_s=1800, protect_paths=()):
    """The campaign hook. Every call: the worktrees and merged branches of DONE items (cheap). At most every full_every_s: also flag stray
    checkouts and unmerged branches older than flag_age_h that no item owns (one rescued-work.jsonl record per branch+sha)."""
    sf = Path(state_file or Path(root) / "debt-campaign" / ".reaper-last")
    try:
        last = float(sf.read_text())
    except (OSError, ValueError):
        last = 0.0
    scan = time.time() - last >= full_every_s
    cfg = Config(root, repo, integration, items=st.get("items", {}), level="tick", dry=dry, log=log, protect_paths=protect_paths)
    res = reap(cfg, scan_unowned=scan)
    if scan and not dry:
        sf.write_text(str(time.time()))
    return res
