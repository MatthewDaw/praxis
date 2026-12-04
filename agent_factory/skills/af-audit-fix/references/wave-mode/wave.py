#!/usr/bin/env python3
"""wave.py -- WAVE MODE for the MVPVU debt cleanup (2026-12-04). See README.md in this directory.

Many file-disjoint Codex workers at once, ONE integration gate per wave, fast-forward landing on debt/main.

  wave.py plan N [--workers K] [--base REF]   partition the current findings into K file-disjoint batches -> state/wave-N/plan.json
  wave.py launch N                            start one systemd unit per batch (wave.py worker N K)
  wave.py worker N K                          (unit body) one Codex turn in its own sparse hardlinked worktree, then self-check + commit
  wave.py integrate N                         merge finished worker branches onto debt/main tip, ratchet the baselines, gate, land (ff-only)
  wave.py metrics [--note TEXT]               record campaign.py metrics for debt/main, rates, projection; rewrite MORNING-REPORT.md table
  wave.py loop                                the service: keep one wave in workers and one integrating until the targets are met
  wave.py status                              what is running
Control: control/STOP (loop exits after the current step), control/config.json (workers, model, effort, slots...).
"""
import collections, concurrent.futures, fcntl, hashlib, json, os, re, shutil, subprocess, sys, time
from datetime import datetime, timezone
from pathlib import Path

A = Path(os.environ.get("DEBT_A", "/home/mattd/audits/mvpvu-20261128"))
W = A / "debt-campaign" / "wave"
REPO = A / "repo.git"
WT = A / "wave-wt"
CANON = A / "debt-main" / "mvpvu"
STATE = W / "state"
LOGS = W / "logs"
CTRL = W / "control"
CACHE = W / "cache"
SH = A / "shared"
MAIN = "debt/main"
# Use the campaign's established test identity and skip coverage rules.
if str(W.parent) not in sys.path:
    sys.path.insert(0, str(W.parent))
from gate_compare import coverage_errors
NM_DIRS = ["node_modules", "apps/worker/node_modules", "apps/web/node_modules", "apps/api/node_modules", "packages/contracts/node_modules",
           "packages/domain/node_modules", "packages/ml-contracts/node_modules", "infra/node_modules"]
SCOPE = ["apps/web/src", "apps/api/src", "apps/worker/src"]
WORKSPACES = ["packages/contracts", "packages/domain", "packages/ml-contracts", "apps/worker", "apps/api", "apps/web", "infra", "."]
TEST_RE = re.compile(r"\.(test|spec|itest)\.[jt]sx?$|/(__tests__|tests?|testing|fixtures)/")
TARGET = {"clones": 106, "max_lines": 96, "max_lines_per_function": 468, "complexity": 644, "dead_code": 0, "type_escapes": 0}
ESCAPE_RE = re.compile(r"(^|[^A-Za-z_$])any([^A-Za-z_$]|$)|@ts-|as unknown as")
PROTECTED = re.compile(r"(^|/)(package(-lock)?\.json|tsconfig[^/]*\.json|knip\.json|eslint[^/]*\.js|vite[^/]*\.config\.[jt]s|vitest[^/]*\.config\.[jt]s)$|^debt/|^e2e/|\.sql$|/migrations/|/drizzle/")
DEFAULT_CFG = {"workers": 12, "model": "gpt-6.1-sol", "effort": "medium", "worker_timeout_s": 3000, "worker_mem": "2500M", "tsc_slots": 2,
               "batch_findings": 9, "batch_max_files": 4, "min_mem_mb": 4500, "lanes": ["2", "3"], "browser_max_specs": 16, "browser": True,
               "codex_bin": "/home/mattd/.local/bin/codex", "codex_home": "/home/mattd/.codex", "overlap": True, "tsc_incremental": True, "poll_s": 10}


def cfg():
    c = dict(DEFAULT_CFG)
    try:
        c.update(json.loads((CTRL / "config.json").read_text()))
    except (OSError, ValueError):
        pass
    return c


def now():
    return time.time()


def iso(t=None):
    return datetime.fromtimestamp(t or now()).astimezone().isoformat(timespec="seconds")


def log(msg, wave=None):
    LOGS.mkdir(parents=True, exist_ok=True)
    line = f"{iso()} {'w' + str(wave) + ' ' if wave is not None else ''}{msg}"
    with open(LOGS / "wave.log", "a") as f:
        f.write(line + "\n")
    print(line, flush=True)


os.environ.setdefault("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
os.environ.setdefault("DBUS_SESSION_BUS_ADDRESS", f"unix:path={os.environ['XDG_RUNTIME_DIR']}/bus")


def sh(*a, cwd=None, timeout=3600, env=None, check=False):
    r = subprocess.run([str(x) for x in a], cwd=cwd, capture_output=True, text=True, timeout=timeout, env=env)
    if check and r.returncode:
        raise RuntimeError(f"{' '.join(map(str, a))[:200]} -> {r.returncode}: {(r.stderr or r.stdout)[-800:]}")
    return r


def git(*a, cwd=None, **k):
    return sh("git", *a, cwd=cwd, **k) if cwd else sh("git", f"--git-dir={REPO}", *a, **k)


def rev(ref):
    r = git("rev-parse", "--verify", "-q", ref + "^{commit}")
    return r.stdout.strip() or None


def rj(p, d=None):
    try:
        return json.loads(Path(p).read_text())
    except (OSError, ValueError):
        return d


def wj(p, obj):
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, indent=1, default=str))
    os.replace(tmp, p)


def mem_mb():
    for l in open("/proc/meminfo"):
        if l.startswith("MemAvailable"):
            return int(l.split()[1]) // 1024
    return 0


# ---------------------------------------------------------------------------------------------------------------- worktrees
def make_tree(path, branch, base):
    """Sparse (mvpvu/ only) worktree on `branch` (created at `base`), node_modules hardlinked from the canonical npm ci."""
    path = Path(path)
    if path.exists():
        return path
    git("branch", "-f", branch, base, check=True)
    git("worktree", "add", "-q", "--no-checkout", str(path), branch, check=True, timeout=600)
    sh("git", "sparse-checkout", "set", "--cone", "mvpvu", cwd=path, check=True, timeout=600)
    sh("git", "read-tree", "-mu", "HEAD", cwd=path, check=True, timeout=900)
    sh("git", "config", "user.name", "wave-mode", cwd=path)
    sh("git", "config", "user.email", "wave@localhost", cwd=path)
    for d in NM_DIRS:
        src, dst = CANON / d, path / "mvpvu" / d
        if src.is_dir() and dst.parent.is_dir() and not dst.exists():
            sh("cp", "-al", src, dst, check=True, timeout=1200)
    return path


def base_tree(sha):
    """A detached sparse worktree at sha for base measurements (one per sha; the newest few are kept)."""
    path = WT / f"base-{sha[:12]}"
    if not path.exists():
        git("worktree", "add", "-q", "--no-checkout", "--detach", str(path), sha, check=True, timeout=600)
        sh("git", "sparse-checkout", "set", "--cone", "mvpvu", cwd=path, check=True, timeout=600)
        sh("git", "read-tree", "-mu", "HEAD", cwd=path, check=True, timeout=900)
        for d in NM_DIRS:
            src, dst = CANON / d, path / "mvpvu" / d
            if src.is_dir() and dst.parent.is_dir() and not dst.exists():
                sh("cp", "-al", src, dst, check=True, timeout=1200)
    olds = sorted(WT.glob("base-*"), key=lambda p: p.stat().st_mtime)
    for o in olds[:-3]:
        if o != path:
            drop_tree(o)
    os.utime(path)
    return path


def sha_lock(sha):
    (W / "slots").mkdir(exist_ok=True)
    f = open(W / "slots" / f"base-{sha[:12]}.lock", "w")
    fcntl.flock(f, fcntl.LOCK_EX)
    return f


def drop_tree(path):
    """Remove a worktree directory (regenerable: its branch keeps every commit). The branch itself is never deleted."""
    path = Path(path)
    if path.exists():
        git("worktree", "remove", "--force", str(path), timeout=900)
        if path.exists():
            shutil.rmtree(path, ignore_errors=True)
            git("worktree", "prune")


# ---------------------------------------------------------------------------------------------------------------- findings
def lint_json(root, paths):
    r = sh("node_modules/.bin/eslint", "-c", "eslint.debt.config.js", "--format", "json", *paths, cwd=root, timeout=1800)
    try:
        return json.loads(r.stdout)
    except ValueError:
        raise RuntimeError("eslint failed: " + r.stderr[-500:])


FN_RE = re.compile(r"(?:Function|Method|Arrow function|Async function|Async arrow function|Async method|Getter|Setter|Constructor)\s*'?([^']*)'?\s+has")


def findings(root):
    """{file: [ {rule, line, endLine, name, value} ]} for the debt rules this campaign burns down (no suppressions applied)."""
    out = collections.defaultdict(list)
    for f in lint_json(root, SCOPE):
        rel = str(Path(f["filePath"]).resolve().relative_to(Path(root).resolve()))
        for m in f["messages"]:
            r = m.get("ruleId")
            if r in ("complexity", "max-lines-per-function", "max-lines", "debt/type-escapes"):
                nm = FN_RE.search(m.get("message", ""))
                val = re.search(r"\((\d+)\)|complexity of (\d+)", m.get("message", ""))
                out[rel].append({"rule": r, "line": m["line"], "endLine": m.get("endLine"), "name": nm.group(1) if nm else "",
                                 "value": int(next(g for g in val.groups() if g)) if val else None, "msg": m["message"][:160]})
    return dict(out)


def escapes(root):
    """file -> [line numbers] of unjustified type escape hatches (campaign.py _escape_scan semantics) in non-test sources."""
    r = sh("git", "grep", "-n", "-I", "-E", r"(^|[^A-Za-z_$])any([^A-Za-z_$]|$)|@ts-|as unknown as", "--", "apps/*/src/*", "packages/*/src/*", cwd=root)
    out = collections.defaultdict(list)
    for line in r.stdout.splitlines():
        p = line.split(":", 2)
        if len(p) < 3 or not p[0].endswith((".ts", ".tsx")) or TEST_RE.search(p[0]):
            continue
        t = p[2].strip()
        if t.startswith(("//", "*", "/*")) and "@ts-" not in t:
            continue
        if "escape-hatch:" in t:
            continue
        out[p[0]].append(int(p[1]))
    return dict(out)


def clones(root):
    """[(fileA, startA, endA, fileB, startB, endB, lines)] from jscpd with the duplication ratchet's settings (scripts/check-duplication.ts)."""
    scope = rj(Path(root) / "debt/scope.json", {})
    out_dir = Path(sh("mktemp", "-d").stdout.strip())
    try:
        sh("node_modules/.bin/jscpd", "--min-tokens", "60", "--min-lines", "8", "--max-size", "500kb", "--mode", "mild", "--silent",
           "--reporters", "json", "--output", out_dir, "--format", "typescript,tsx",
           "--ignore", ",".join(scope.get("excluded", [])), *scope.get("sources", SCOPE), cwd=root, timeout=1800)
        rep = rj(out_dir / "jscpd-report.json", {})
    finally:
        shutil.rmtree(out_dir, ignore_errors=True)
    res = []
    for d in rep.get("duplicates", []):
        a, b = d["firstFile"], d["secondFile"]
        rel = lambda n: str(Path(n).resolve().relative_to(Path(root).resolve())) if Path(n).is_absolute() else n
        res.append((rel(a["name"]), a["start"], a["end"], rel(b["name"]), b["start"], b["end"], d.get("lines", 0)))
    return res


# ---------------------------------------------------------------------------------------------------------------- plan
def busy_files():
    """Files held by batches that are not resolved yet: a worker running, or a branch not landed/dropped (queue mode)."""
    held = set()
    L = rj(STATE / "queue.json", {}) or {}
    for p in STATE.glob("wave-*/plan.json"):
        n = p.parent.name.split("-")[1]
        if rj(p.parent / "status.json", {}).get("phase") in ("landed", "abandoned", "stranded", "superseded"):
            continue
        for b in rj(p, {}).get("batches", []):
            r = rj(p.parent / "workers" / b["id"] / "result.json", {}) or {}
            if r.get("status") in ("failed-tsc", "worse", "error", "no-change", "cancelled", "quota"):
                continue
            if (L.get(f"{n}/{b['id']}") or {}).get("state") in ("landed", "dropped"):
                continue
            held.update(b["files"])
    return held


def _busy_files_wave_level():
    held = set()
    for p in STATE.glob("wave-*/plan.json"):
        st = rj(p.parent / "status.json", {})
        if st.get("phase") in ("landed", "abandoned", "stranded", "superseded"):
            continue
        for b in rj(p, {}).get("batches", []):
            held.update(b["files"])
    return held


def cmd_plan(n, workers=None, base=None):
    c = cfg()
    workers = workers or c["workers"]
    base_sha = rev(base or MAIN)
    d = STATE / f"wave-{n}"
    if (d / "plan.json").exists():
        log(f"plan exists for wave {n}", n)
        return rj(d / "plan.json")
    lk = sha_lock(base_sha)
    try:
        root = base_tree(base_sha) / "mvpvu"
    finally:
        lk.close()
    t0 = now()
    fnd = findings(root)
    esc = escapes(root)
    cl = clones(root)
    held = busy_files()
    skip = set(rj(CTRL / "skip-files.json", []) or [])
    # failure memory: a file whose batch failed twice is skipped for a while
    fails = rj(STATE / "file-failures.json", {}) or {}
    skip |= {f for f, k in fails.items() if k >= 3}   # twice failed -> one more try on Opus (below), then skipped
    # units: union-find over clone pairs so both files of a clone pair go to ONE worker
    parent = {}

    def find(x):
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for f in set(fnd) | set(esc):
        find(f)
    clone_by_file = collections.defaultdict(list)
    size = collections.Counter()
    for a, sa, ea, b, sb, eb, ln in sorted(cl, key=lambda x: -x[6]):
        if a in held or b in held or a in skip or b in skip:
            continue
        ra, rb = find(a), find(b)
        if ra != rb:
            sa_, sb_ = size[ra] or 1, size[rb] or 1
            if sa_ + sb_ > 3:   # a clone chain spanning many files is cut: its far pairs wait for a later wave
                continue
            parent[ra] = rb
            size[rb] = sa_ + sb_
        clone_by_file[a].append((a, sa, ea, b, sb, eb, ln))
        if b != a:
            clone_by_file[b].append((a, sa, ea, b, sb, eb, ln))
    groups = collections.defaultdict(set)
    for f in list(parent):
        groups[find(f)].add(f)
    units = []
    for files in groups.values():
        if files & held or files & skip:
            continue
        fs = sorted(files)
        work = {"complexity": 0, "max-lines-per-function": 0, "max-lines": 0, "debt/type-escapes": 0, "escapes": 0, "clones": 0}
        for f in fs:
            for x in fnd.get(f, []):
                work[x["rule"]] += 1
            work["escapes"] += len(esc.get(f, []))
        pairs = {tuple(p) for f in fs for p in clone_by_file.get(f, [])}
        work["clones"] = len(pairs)
        both = 0   # functions over BOTH limits (same start line): one extraction moves two metrics
        for f in fs:
            lines_c = {x["line"] for x in fnd.get(f, []) if x["rule"] == "complexity"}
            both += sum(1 for x in fnd.get(f, []) if x["rule"] == "max-lines-per-function" and x["line"] in lines_c)
        work["both"] = both
        weight = work["complexity"] + work["max-lines-per-function"] + 2 * work["max-lines"] + work["escapes"] + 2 * work["clones"]
        if weight == 0:
            continue
        # priority: functions that are BOTH long and complex count twice; escapes and clones are scarce work -> first
        prio = weight + 4 * work["both"] + 3 * work["escapes"] + 3 * work["clones"]
        units.append({"files": fs, "work": work, "weight": weight, "prio": prio, "dir": os.path.dirname(fs[0])})
    # fill K batches: walk units by directory so a batch stays inside one feature, cap findings and files per batch
    units.sort(key=lambda u: (-u["prio"]))
    top = units[: workers * 6]
    top.sort(key=lambda u: u["dir"])
    batches, cur = [], None
    cap, fcap = c["batch_findings"], c["batch_max_files"]
    for u in top:
        if cur and (cur["weight"] + u["weight"] > cap or len(cur["files"]) + len(u["files"]) > fcap or
                    os.path.dirname(cur["files"][0]).split("/")[:4] != u["dir"].split("/")[:4]):
            batches.append(cur)
            cur = None
        if cur is None:
            cur = {"files": [], "weight": 0, "work": collections.Counter()}
        cur["files"] += u["files"]
        cur["weight"] += u["weight"]
        cur["work"].update(u["work"])
    if cur:
        batches.append(cur)
    batches.sort(key=lambda b: -b["weight"])
    batches = batches[:workers]
    for i, b in enumerate(batches):
        b["id"] = f"w{i + 1}"
        b["work"] = dict(b["work"])
        b["findings"] = {f: fnd.get(f, []) for f in b["files"]}
        b["escapes"] = {f: esc.get(f, []) for f in b["files"] if esc.get(f)}
        b["model"] = "opus" if any(fails.get(f, 0) >= 2 for f in b["files"]) else None
        b["clones"] = sorted({tuple(p) for f in b["files"] for p in clone_by_file.get(f, []) if p[0] in b["files"] and p[3] in b["files"]})
    plan = {"wave": n, "base": base_sha, "created": iso(), "plan_s": round(now() - t0), "batches": batches,
            "units_total": len(units), "held_files": len(held)}
    wj(d / "plan.json", plan)
    wj(d / "status.json", {"phase": "planned", "t_planned": now()})
    log(f"planned {len(batches)} batches on {base_sha[:10]} ({len(units)} candidate units, {len(held)} files held) in {plan['plan_s']}s", n)
    return plan


# ---------------------------------------------------------------------------------------------------------------- workers
PROMPT = """You are refactoring part of the MVPVU TypeScript monorepo (worktree: {root}). This is BEHAVIOR-PRESERVING cleanup: the app must work
exactly as before. Working code comes first: if a change could alter behavior, do not make it.

Edit ONLY these files (and new sibling modules you create next to them): {files}
Do not touch tests, package.json, lockfiles, tsconfig, eslint/knip config, debt/*.json baselines, e2e/, migrations. Do not commit; the harness commits.

Your targets in those files:
{targets}

How:
- Long or complex functions/components: extract well-named helper functions, hooks or subcomponents (in the same file, or in a new sibling module
  when the file is over 500 lines) until each function is <= 120 lines (blank and comment lines do not count) and complexity <= 15.
  Keep exported names, signatures, props and rendered output identical. Move JSX blocks into subcomponents with explicit props; move pure
  computations into helpers. Do not change hook call order semantics (hooks stay unconditional, at the top level of a component or hook).
- Files over 500 lines: move whole groups of declarations into new sibling modules and import them back; keep every existing export reachable
  from the original module (re-export it) so no importer changes.
- Clone pairs: merge the duplicated code into ONE shared helper (in the more general of the two files or a new sibling module) used by both.
- Type escapes (`any`, `as unknown as`, `@ts-` comments): replace with real types (generics, narrowing, proper interfaces, `unknown` + type guards).
  Never add an `escape-hatch:` comment and never use eslint-disable comments (they are ignored anyway).
- Never relax a rule, never add suppressions, never game the counters (no splitting statements across lines, no comment tricks).
- American spelling. No new UI text.

Check your work before you finish (all from {root}):
  node_modules/.bin/eslint -c eslint.debt.config.js <every file you changed or created>
must show none of your targets (complexity, max-lines-per-function, max-lines, debt/type-escapes) and no new findings. Then run the typecheck of the
workspace you touched ONCE at the end (the slot wrapper waits for a free compiler slot; do not run tsc any other way):
  {tsc}
and fix every error your change introduced. Do not run vitest, the browser, or a whole-repo typecheck.
Before finishing, also run `node scripts/check-duplication.ts --update` (then `git checkout -- debt` to leave the baseline alone): if it refuses a
clone pair, you moved duplicated code into a new or changed file -- merge it into one shared helper instead.
Finish with a two-line summary: what you extracted/merged, and anything you deliberately left (with the reason)."""


DEDUPE_PROMPT = """You are finishing a behavior-preserving refactor of the MVPVU TypeScript monorepo (cwd {root}).
The repo's duplication ratchet (scripts/check-duplication.ts, jscpd: 60+ tokens and 8+ lines) refuses these clone pairs, because code that was
already duplicated moved into new or changed files:
{pairs}
For each pair, run `node_modules/.bin/jscpd --min-tokens 60 --min-lines 8 --mode mild --format typescript,tsx --reporters console <fileA> <fileB>` to see
the duplicated ranges, then MERGE the duplicate into one shared helper/hook/component (in the more general file or a new sibling module) used by both,
keeping behavior identical. Do not rename exports others import, do not touch tests, package.json, eslint/knip config or debt/*.json, and never
weaken a check. Then run `node scripts/check-duplication.ts --update` and repeat until it no longer refuses any pair (then `git checkout -- debt` to
leave the baselines to the harness), and typecheck the workspaces you touched with `python3 {wave} tsc-slot <workspace>` (apps/web, apps/api ...).
Do not commit. Finish with a one-line summary."""


def target_text(b):
    lines = []
    for f in b["files"]:
        for x in b["findings"].get(f, []):
            if x["rule"] == "max-lines":
                lines.append(f"- {f}: file is {x['msg'].split('(')[-1].split(')')[0]} lines (max 500)")
            elif x["rule"] == "debt/type-escapes":
                lines.append(f"- {f}:{x['line']}: type escape ({x['msg'][:80]})")
            else:
                what = "complexity" if x["rule"] == "complexity" else "lines"
                lines.append(f"- {f}:{x['line']} {x['name'] or 'function'}: {what} {x['value']} (max {15 if what == 'complexity' else 120})")
        for ln in b.get("escapes", {}).get(f, []):
            lines.append(f"- {f}:{ln}: type escape hatch (`any` / `as unknown as` / `@ts-`)")
    for a, sa, ea, bb, sb, eb, ln in b.get("clones", []):
        lines.append(f"- clone pair ({ln} lines): {a}:{sa}-{ea} duplicates {bb}:{sb}-{eb}")
    return "\n".join(lines)


def wsname(ws):
    return "root" if ws in (".", "") else ws.replace("/", "-")


def workspace_of(f):
    for w in WORKSPACES[:-1]:
        if f.startswith(w + "/"):
            return w
    return "."


def run_tsc(root, ws, timeout=1500):
    """Always run native tsc; it invalidates its own dependency/config cache.

    Build info lives outside source, keyed by worktree/workspace. Callers keep
    the ordinary compiler slots; each build-info file also has one writer.
    """
    root = Path(root).resolve()
    env = dict(os.environ, NODE_OPTIONS="--max-old-space-size=4608")
    cwd = root / ws if ws != "." else root
    argv = scoped([root / "node_modules/.bin/tsc", "--noEmit", "--pretty", "false"], "5G")
    if not cfg()["tsc_incremental"]:
        return sh(*argv, cwd=cwd, timeout=timeout, env=env)
    identity = hashlib.sha256((str(root) + "\0" + ws).encode()).hexdigest()
    cache = CACHE / "native-tsc"
    cache.mkdir(parents=True, exist_ok=True)
    with (cache / (identity + ".lock")).open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        return sh(*argv, "--incremental", "--tsBuildInfoFile", cache / (identity + ".tsbuildinfo"),
                  cwd=cwd, timeout=timeout, env=env)


def tsc_errors(root, ws, timeout=1500):
    """Set of normalized tsc diagnostics for one workspace (file(line): code message); None when tsc could not run."""
    r = run_tsc(root, ws, timeout)
    if r.returncode not in (0, 1, 2) or ("error TS" not in r.stdout and r.returncode != 0):
        return None
    errs = set()
    for l in r.stdout.splitlines():
        m = re.match(r"(.+?)\(\d+,\d+\): error (TS\d+): (.*)", l)
        if m:
            errs.add(f"{m.group(1)}: {m.group(2)} {m.group(3)[:200]}")
    return errs


HEAVY_MB = {"tsc": 3500, "tsc-gate": 3500, "vitest": 2500, "dup": 1500}


def wait_mem(need_mb, label=""):
    """Block until MemAvailable >= floor (mem_floor_mb, 4 GB) + need_mb: the real-memory budget that admits workers, gates and compilers."""
    floor = cfg().get("mem_floor_mb", 4096)
    t0 = now()
    while mem_mb() < floor + need_mb:
        time.sleep(5)
        if now() - t0 > 3600:
            break


def scoped(argv, mem):
    """Run a heavy command in its own transient scope in the wave slice (escapes the 1.5G worker cgroup; capped at `mem`)."""
    return ["systemd-run", "--user", "--scope", "--quiet", "--slice=mvpvu-wave.slice", "-p", f"MemoryMax={mem}", "-p", "MemorySwapMax=0", *map(str, argv)]


def slot_lock(kind, n):
    """Block until one of n slot files can be locked; returns the open file (keep it referenced to hold the slot)."""
    d = W / "slots"
    d.mkdir(exist_ok=True)
    while True:
        for i in range(n):
            f = open(d / f"{kind}-{i}", "w")
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                f.close()
                continue
            if kind in HEAVY_MB and mem_mb() < cfg().get("mem_floor_mb", 4096) + HEAVY_MB[kind]:
                f.close()   # holding a slot is not enough: the memory budget must admit it too
                continue
            return f
        time.sleep(5)


def base_tsc(sha, ws):
    """Cached tsc diagnostics of the base commit for one workspace (computed once per sha in the scan tree)."""
    p = CACHE / "tsc" / sha / wsname(ws)
    if p.exists():
        return set(json.loads(p.read_text()))
    lk = sha_lock(sha)
    try:
        if p.exists():
            return set(json.loads(p.read_text()))
        scan = base_tree(sha)
        slot = slot_lock("tsc", cfg()["tsc_slots"])
        try:
            e = tsc_errors(scan / "mvpvu", ws)
        finally:
            slot.close()
        if e is None:
            raise RuntimeError(f"base compiler did not run: {sha[:12]} {ws}")
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(sorted(e)))
        return e
    finally:
        lk.close()


def engine_for(role="campaign-cleanup"):
    """The engine for wave turns, flipped in ONE place: shared/engine.json roles (wave-worker, else campaign-cleanup). Default claude."""
    roles = (rj(SH / "engine.json", {}) or {}).get("roles", {})
    e = roles.get("wave-worker") or roles.get(role) or "claude"
    return e if e in ("claude", "codex") else "claude"


def run_codex(root, prompt, outdir, tag, timeout, model=None):
    """One headless turn on the configured engine (name kept for callers). Claude: the run-turn.sh launch (Sonnet by default)."""
    if engine_for() == "claude":
        return run_claude(root, prompt, outdir, tag, timeout, model or cfg().get("claude_model", "sonnet"))
    return _run_codex(root, prompt, outdir, tag, timeout)


def run_claude(root, prompt, outdir, tag, timeout, model):
    env = dict(os.environ, HOME="/home/mattd", PATH="/home/mattd/.local/bin:/usr/local/bin:/usr/bin:/bin", CLAUDE_CONFIG_DIR=str(A / "claude-auth"),
               DISABLE_AUTOUPDATER="1", DISABLE_TELEMETRY="1")
    try:   # the token file holds KEY=VALUE lines (never printed)
        for l in (A / "claude-token.env").read_text().splitlines():
            if "=" in l and not l.lstrip().startswith("#"):
                k, v = l.split("=", 1)
                env[k.strip()] = v.strip().strip('"')
    except OSError:
        pass
    argv = ["/home/mattd/.local/bin/claude", "-p", "--model", model, "--output-format", "stream-json", "--verbose",
            "--dangerously-skip-permissions", "--no-session-persistence", "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}',
            "--disable-slash-commands", "--tools", "Bash,Read,Write,Edit,Glob,Grep"]
    t0 = now()
    with open(outdir / f"{tag}.jsonl", "w") as out, open(outdir / f"{tag}.stderr", "w") as err:
        try:
            rc = subprocess.run(argv, input=prompt, stdout=out, stderr=err, text=True, timeout=timeout, env=env, cwd=str(root)).returncode
        except subprocess.TimeoutExpired:
            rc = 124
    res = {}
    for l in (outdir / f"{tag}.jsonl").read_text(errors="ignore").splitlines():
        try:
            e = json.loads(l)
        except ValueError:
            continue
        if e.get("type") == "result":
            res = e
    text = str(res.get("result", ""))
    quota = bool(re.search(r"usage limit|rate limit|quota|429|credit balance", (outdir / f"{tag}.stderr").read_text(errors="ignore") + text, re.I)) and rc != 0
    return {"rc": rc, "s": round(now() - t0), "text": text[-1500:], "usage": res.get("usage", {}), "quota": quota, "engine": "claude",
            "model": model, "cost": res.get("total_cost_usd")}


def _run_codex(root, prompt, outdir, tag, timeout):
    c = cfg()
    argv = [c["codex_bin"], "exec", "--ignore-user-config", "-m", c["model"], "-c", f'model_reasoning_effort="{c["effort"]}"',
            "-c", 'approval_policy="never"', "-s", "workspace-write", "--add-dir", "/home/mattd/.cache", "--add-dir", "/home/mattd/.npm",
            "--add-dir", str(W / "slots"), "--add-dir", str(CACHE),
            "--skip-git-repo-check", "--ephemeral", "--json", "-C", str(root), "-"]
    env = dict(os.environ, CODEX_HOME=c["codex_home"], HOME="/home/mattd", PATH="/home/mattd/.local/bin:/usr/local/bin:/usr/bin:/bin")
    t0 = now()
    with open(outdir / f"{tag}.jsonl", "w") as out, open(outdir / f"{tag}.stderr", "w") as err:
        try:
            p = subprocess.run(argv, input=prompt, stdout=out, stderr=err, text=True, timeout=timeout, env=env)
            rc = p.returncode
        except subprocess.TimeoutExpired:
            rc = 124
    text = ""
    usage = {}
    for l in (outdir / f"{tag}.jsonl").read_text(errors="ignore").splitlines():
        try:
            e = json.loads(l)
        except ValueError:
            continue
        it = e.get("item") or {}
        if it.get("type") == "agent_message":
            text = it.get("text", text)
        if e.get("type") == "turn.completed":
            usage = e.get("usage", {})
        if e.get("type") in ("error", "turn.failed"):
            text = text or json.dumps(e)[:500]
    quota = bool(re.search(r"usage limit|rate limit|quota|429", (outdir / f"{tag}.stderr").read_text(errors="ignore") + text, re.I))
    return {"rc": rc, "s": round(now() - t0), "text": text[-1500:], "usage": usage, "quota": quota}


def changed_files(root, base):
    r = sh("git", "status", "--porcelain", "-uall", cwd=root)
    files = []
    for l in r.stdout.splitlines():
        p = l[3:].strip().strip('"')
        if " -> " in p:
            p = p.split(" -> ")[1]
        if p.startswith("mvpvu/"):
            p = p[len("mvpvu/"):]
        files.append(p)
    return files


def finding_counts(root, files):
    files = [f for f in files if (Path(root) / f).exists() and f.endswith((".ts", ".tsx")) and any(f.startswith(s + "/") for s in SCOPE)]
    c = collections.Counter()
    if files:
        for f in lint_json(root, files):
            for m in f["messages"]:
                if m.get("ruleId"):
                    c[m["ruleId"]] += 1
    esc = escapes(root)
    c["escapes"] = sum(len(esc.get(f, [])) for f in files)
    return c


def restore_repair_guards(root, base):
    """A dedupe repair may not change tests, configuration or debt baselines."""
    forbidden = [f for f in changed_files(root, base) if PROTECTED.search(f) or TEST_RE.search(f)]
    tracked = set(sh("git", "ls-tree", "-r", "--name-only", "HEAD", "--", ".", cwd=root, check=True).stdout.splitlines())
    for f in forbidden:
        if f in tracked:
            sh("git", "restore", "--source=HEAD", "--staged", "--worktree", "--", f, cwd=root, check=True)
        else:
            sh("git", "rm", "--cached", "-q", "--ignore-unmatch", "--", f, cwd=root, check=True)
            (Path(root) / f).unlink(missing_ok=True)
    return forbidden


def cmd_worker(n, wid):
    c = cfg()
    d = STATE / f"wave-{n}"
    plan = rj(d / "plan.json")
    b = next(x for x in plan["batches"] if x["id"] == wid)
    wd = d / "workers" / wid
    wd.mkdir(parents=True, exist_ok=True)
    res = {"id": wid, "files": b["files"], "started": iso(), "status": "running"}
    wj(wd / "result.json", res)
    branch = f"debt/wave-{n}-{wid}"
    tree = WT / f"w{n}-{wid}"
    if tree.exists():   # a turn that was killed (memguard, host restart) left partial edits: start clean from the plan base
        drop_tree(tree)
    try:
        make_tree(tree, branch, plan["base"])
        root = tree / "mvpvu"
        before = finding_counts(root, b["files"])
        wss = sorted({workspace_of(f) for f in b["files"]})
        tsc_cmd = " && ".join(f"python3 {W / 'wave.py'} tsc-slot {ws}" for ws in wss)
        prompt = PROMPT.format(root=root, files=", ".join(b["files"]), targets=target_text(b), tsc=tsc_cmd)
        (wd / "prompt.md").write_text(prompt)
        r1 = run_codex(root, prompt, wd, "codex", c["worker_timeout_s"], model=b.get("model"))
        res["codex"] = r1
        if r1["quota"]:
            res["status"] = "quota"
            raise SystemExit(0)
        # scope guard: changes outside the batch (other than NEW sibling modules in the batch's directories) are reverted
        dirs = {os.path.dirname(f) for f in b["files"]}
        allowed, reverted = [], []
        tracked = set(sh("git", "ls-files", cwd=root).stdout.split())
        for f in changed_files(root, plan["base"]):
            new = f not in tracked
            ok = (f in b["files"]) or (new and os.path.dirname(f) in dirs and f.endswith((".ts", ".tsx")) and not TEST_RE.search(f))
            if PROTECTED.search(f) and f not in b["files"]:
                ok = False
            if ok:
                allowed.append(f)
            else:
                reverted.append(f)
                if new:
                    (root / f).unlink(missing_ok=True)
                else:
                    sh("git", "checkout", "-q", "--", f, cwd=root)
        res["reverted_out_of_scope"] = reverted
        if not allowed:
            res["status"] = "no-change"
            raise SystemExit(0)
        # typecheck the touched workspaces (slot-limited); one repair turn when the change introduced errors
        new_errs = []
        for ws in wss:
            slot = slot_lock("tsc", c["tsc_slots"])
            try:
                e = tsc_errors(root, ws)
            finally:
                slot.close()
            if e is None:
                new_errs.append(f"{ws}: tsc did not run")
                continue
            new_errs += sorted(e - base_tsc(plan["base"], ws))
        if new_errs:
            res["repair"] = True
            fix = ("Your refactor introduced these TypeScript errors. Fix them without changing behavior, editing only the same files:\n" +
                   "\n".join(new_errs[:60]) + f"\n\nThen run: {tsc_cmd}")
            r2 = run_codex(root, fix, wd, "repair", 1200, model=b.get("model"))
            res["repair_codex"] = r2
            new_errs = []
            for ws in wss:
                slot = slot_lock("tsc", c["tsc_slots"])
                try:
                    e = tsc_errors(root, ws)
                finally:
                    slot.close()
                new_errs += sorted((e if e is not None else {"tsc did not run"}) - base_tsc(plan["base"], ws))
            for f in changed_files(root, plan["base"]):
                if f not in allowed and f not in b["files"]:
                    if (root / f).exists() and f not in tracked:
                        allowed.append(f) if os.path.dirname(f) in dirs and not TEST_RE.search(f) else (root / f).unlink()
                    else:
                        sh("git", "checkout", "-q", "--", f, cwd=root)
        res["tsc_new_errors"] = new_errs[:40]
        # duplication: the exact ratchet the integration runs, on this worker's tree; a refused pair gets ONE dedupe turn here, so the
        # integration needs no dedupe round (2026-12-04: wave 1 spent 14 min deduping 15 pairs after merging)
        if not new_errs:
            pairs = dup_refused(root)
            res["dup_refused"] = pairs
            if pairs:
                dp = DEDUPE_PROMPT.format(root=root, pairs="\n".join(f"- {p_}" for p_ in pairs), wave=W / "wave.py")
                res["dedupe_turn"] = run_codex(root, dp, wd, "dedupe", 1500, model=b.get("model"))
                restore_repair_guards(root, plan["base"])
                for f in changed_files(root, plan["base"]):
                    if f not in allowed and (root / f).exists() and os.path.dirname(f) in dirs and not TEST_RE.search(f):
                        allowed.append(f)
                pairs = dup_refused(root)
                res["dup_refused_after"] = pairs
                for ws in wss:   # the dedupe edit must still typecheck
                    slot = slot_lock("tsc", c["tsc_slots"])
                    try:
                        e = tsc_errors(root, ws)
                    finally:
                        slot.close()
                    new_errs += sorted((e if e is not None else {"tsc did not run"}) - base_tsc(plan["base"], ws))
                res["tsc_new_errors"] = new_errs[:40]
        after = finding_counts(root, sorted(set(allowed) | set(b["files"])))
        res["before"], res["after"] = dict(before), dict(after)
        gain = sum(before[k] - after[k] for k in ("complexity", "max-lines-per-function", "max-lines", "debt/type-escapes", "escapes"))
        worse = [k for k in after if after[k] > before[k] and k in ("complexity", "max-lines-per-function", "max-lines", "debt/type-escapes", "escapes",
                                                                     "debt/american-spelling", "debt/query-transport", "@typescript-eslint/no-restricted-imports")]
        res["gain"] = gain
        sh("git", "add", "-A", "--", *[f for f in set(allowed) if (root / f).exists() or f in tracked], cwd=root)
        msg = f"wave {n} {wid}: refactor {', '.join(os.path.basename(f) for f in b['files'])}\n\n{(r1.get('text') or '').strip()[:1500]}\n\nWave-Worker: {wid}"
        cm = sh("git", "commit", "-qm", msg, cwd=root)
        res["commit"] = sh("git", "rev-parse", "HEAD", cwd=root).stdout.strip() if cm.returncode == 0 else None
        # source-scanning guard tests (allow-lists, registries, censuses) are what moves break and `vitest related` never selects:
        # run them for the touched workspaces against the base, with one repair turn (wave 1 lost 13 such tests at integration)
        if not new_errs and res.get("commit") is None:
            sfail = structure_failures(root, wss, plan["base"])
            res["structure_failures"] = sfail[:20]
            if sfail:
                fx = ("Your refactor broke these source-scanning guard tests (they read the source tree: allow-lists, registries, architecture "
                      "checks). Fix them without changing behavior: prefer fixing the source; when code MOVED to a new module, name the new module "
                      "in the allow-list; never widen a rule. Then re-run them with `npx vitest run <file>` from the workspace.\n" + "\n".join(sfail[:40]))
                res["structure_turn"] = run_codex(root, fx, wd, "structure", 1500, model=b.get("model"))
                restore_repair_guards_keep_tests(root, plan["base"])
                for f in changed_files(root, plan["base"]):
                    if f not in allowed and (root / f).exists():
                        allowed.append(f)
                sfail = structure_failures(root, wss, plan["base"])
                res["structure_failures_after"] = sfail[:20]
                if sfail:
                    new_errs.append("structure tests: " + "; ".join(sfail[:5]))
        if new_errs:
            res["status"] = "failed-tsc"
        elif res.get("dup_refused_after"):
            res["status"] = "worse"
            res["worse"] = ["duplication: " + ", ".join(res["dup_refused_after"][:5])]
        elif worse:
            res["status"] = "worse"
            res["worse"] = worse
        elif not res["commit"]:
            res["status"] = "no-change"
        else:
            res["status"] = "ok"
    except SystemExit:
        pass
    except Exception as e:   # noqa: BLE001 -- a worker failure is recorded, never fatal to the wave
        res["status"] = "error"
        res["error"] = repr(e)[:1500]
    res["ended"] = iso()
    wj(wd / "result.json", res)
    # the worktree is regenerable from its branch: drop it to keep disk and memory free
    if res["status"] in ("ok", "no-change", "worse", "failed-tsc", "quota", "error"):
        drop_tree(tree)


def structure_failures(root, wss, base_sha):
    """New failures of the source-scanning tests in the touched workspaces, compared with the base's full results."""
    out = []
    for ws in [w for w in wss if w not in (".", "infra")]:
        files = structure_tests(root, ws)
        if not files:
            continue
        base = base_vitest(base_sha, ws)
        rp = Path(root).parent / f".structure-{wsname(ws)}.json"
        slot = slot_lock("vitest", cfg().get("worker_vitest_slots", 2))
        try:
            env = dict(os.environ, TEST_FULL_CENSUS="1", VITEST_MAX_WORKERS="2", NODE_OPTIONS="--max-old-space-size=3072")
            sh(*scoped([Path(root) / "node_modules/.bin/vitest", "run", "--reporter=json", f"--outputFile={rp}", *files], "3G"), cwd=Path(root) / ws, env=env, timeout=1500)
        finally:
            slot.close()
        for tid, s in vitest_status(rp).items():
            if s == "failed" and base.get(tid) != "failed":
                out.append(tid[:220])
        rp.unlink(missing_ok=True)
    return out


def restore_repair_guards_keep_tests(root, base):
    """Like restore_repair_guards, but a structure repair may edit the guard tests' allow-lists (never config or baselines)."""
    for f in changed_files(root, base):
        if PROTECTED.search(f):
            sh("git", "checkout", "-q", "--", f, cwd=root)


def dup_refused(root):
    """Clone pairs scripts/check-duplication.ts --update refuses on this tree ([] when it accepts); the baseline file is restored."""
    slot = slot_lock("dup", cfg().get("dup_slots", 3))
    try:
        r = sh(*scoped(["node", "scripts/check-duplication.ts", "--update"], "2500M"), cwd=root, timeout=900)
    finally:
        slot.close()
        sh("git", "checkout", "-q", "--", "debt/duplication-baseline.json", cwd=root)
    m = re.search(r"refusing new clone pair\(s\): (.*?); exact unchanged endpoints required", r.stdout + r.stderr, re.S)
    return [x.strip() for x in m.group(1).split(",") if "<>" in x] if m else []


def cmd_tsc_slot(ws):
    """What a worker runs to typecheck its workspace: waits for a compiler slot, prints only the diagnostics."""
    root = Path.cwd()
    while not (root / "node_modules/.bin/tsc").exists() and root != root.parent:
        root = root.parent
    slot = slot_lock("tsc", cfg()["tsc_slots"])
    try:
        r = run_tsc(root, ws)
    finally:
        slot.close()
    print(r.stdout[-20000:] or "tsc: no errors")
    return r.returncode


def active_worker_count():
    """Count worker services across waves, including interrupted partial launches."""
    units = set()
    for p in STATE.glob("wave-*/plan.json"):
        n = p.parent.name.split("-")[1]
        units.update(f"mvpvu-wave-{n}-{b['id']}" for b in rj(p, {}).get("batches", []))
    return sum(unit_active(u) for u in units)


def cmd_launch(n):
    c = cfg()
    d = STATE / f"wave-{n}"
    plan = rj(d / "plan.json")
    capacity = max(0, min(c["workers"], c.get("workers_hard_max", 8)) - active_worker_count())
    # Reserve headroom for integration/compilers while new processes start.
    capacity = min(capacity, max(0, (mem_mb() - c.get("mem_floor_mb", 4096)) // c.get("worker_admission_mb", 1024)))
    queued, started = [], 0
    for b in plan["batches"]:
        unit = f"mvpvu-wave-{n}-{b['id']}"
        previous = rj(d / "workers" / b["id"] / "result.json", {})
        if unit_active(unit) or previous.get("status") not in (None, "running"):
            continue
        if capacity <= 0 or mem_mb() < c["min_mem_mb"]:
            queued.append(b["id"])
            continue
        sh("systemd-run", "--user", "--slice=mvpvu-wave.slice", f"--unit={unit}", "-p", f"MemoryMax={c['worker_mem']}", "-p", "MemorySwapMax=0", "--collect",
           "--setenv=DEBT_A=" + str(A), "/usr/bin/python3", W / "wave.py", "worker", str(n), b["id"], check=True)
        capacity -= 1
        started += 1
    st = rj(d / "status.json", {})
    st.update(phase="workers", units=[f"mvpvu-wave-{n}-{b['id']}" for b in plan["batches"]], queued=queued)
    st.setdefault("t_launched", now())
    wj(d / "status.json", st)
    if started:
        log(f"launched {started} workers ({len(queued)} queued; global limit {c['workers']})", n)


def unit_active(u):
    return sh("systemctl", "--user", "is-active", u + ".service").stdout.strip() in ("active", "activating", "deactivating")


# ---------------------------------------------------------------------------------------------------------------- integration
def run_ratchet(root, base_root):
    """Regenerate the debt baselines on the integrated tree, refusing anything that loosens them (see ratchet.py)."""
    r = sh("python3", W / "ratchet.py", root, base_root, timeout=3600)   # base_root: the base sha
    return r.returncode == 0, (r.stdout + r.stderr)[-30000:]


def vitest_ws(root, ws, out):
    # The gate is the critical path and the forks are small (~200 MB each); `gate_vitest_workers` sets their count per suite.
    env = dict(os.environ, TEST_FULL_CENSUS="1", VITEST_MAX_WORKERS=str(cfg().get("gate_vitest_workers", 4)), NODE_OPTIONS="--max-old-space-size=4096")
    sh(Path(root) / "node_modules/.bin/vitest", "run", "--reporter=json", f"--outputFile={out}", cwd=Path(root) / ws, env=env, timeout=3600)
    return out


def vitest_status(p):
    d = rj(p, {}) or {}
    out = {}
    for f in d.get("testResults", []):
        name = f.get("name", "").split("/mvpvu/")[-1]
        ars = f.get("assertionResults") or []
        if not ars and f.get("status") == "failed":
            out[f"{name}::(file failed to collect)"] = "failed"
        for a in ars:
            out[f"{name}::{a.get('fullName') or a.get('title')}"] = a.get("status", "failed")
    return out


def base_vitest(sha, ws):
    p = CACHE / "vitest" / sha / (ws.replace("/", "-") + ".json")
    if p.exists():
        return vitest_status(p)
    lk = sha_lock(sha)
    try:
        if not p.exists():
            scan = base_tree(sha)
            p.parent.mkdir(parents=True, exist_ok=True)
            vitest_ws(scan / "mvpvu", ws, p)
        return vitest_status(p)
    finally:
        lk.close()


def worker_of_file(files_by_worker, f):
    for w, fs in files_by_worker.items():
        if f in fs:
            return w
    for w, fs in files_by_worker.items():   # a new sibling module the worker created
        if any(os.path.dirname(x) == os.path.dirname(f) for x in fs):
            return w
    return None


def browser_specs(root, touched, cap):
    """Safety-net spec files for the touched areas: route specs whose name shares a feature word with a touched path, capped."""
    specs_root = Path(root) / "e2e/safety-net/specs"
    allspecs = sorted(str(p.relative_to(root)) for p in specs_root.rglob("*.spec.ts"))
    words = collections.Counter()
    for f in touched:
        for part in re.split(r"[/\-_.]|(?<=[a-z])(?=[A-Z])", f):
            p = part.lower()
            if len(p) >= 5 and p not in ("src", "features", "screens", "routes", "index", "component", "components", "apps", "basketball", "league"):
                words[p] += 1
    scored = []
    for s in allspecs:
        name = s.lower()
        sc = sum(v for w, v in words.items() if w in name or (w.rstrip("s") and w.rstrip("s") in name))
        if sc:
            scored.append((-sc, s))
    picked = [s for _, s in sorted(scored)[:cap]]
    if not picked:   # always some net: the root/admin smoke specs
        picked = [s for s in allspecs if s.endswith(("admin/root.spec.ts", "admin/settings.spec.ts"))][:cap]
    return picked


def browser_gate(n, d, root, base_sha, touched, c):
    """One safety-net pass for the touched areas, sharded across the lanes: base results (cached per base sha) vs the wave tree."""
    specs = browser_specs(root, touched, c["browser_max_specs"])
    if not specs:
        return {"specs": [], "s": 0, "regressions": [], "incomplete": ["no browser specs resolved"]}
    candidate_sha = sh("git", "rev-parse", "HEAD", cwd=root, check=True).stdout.strip()
    # Reports from a different integration candidate must never satisfy this gate.
    d = d / ("browser-" + candidate_sha)
    d.mkdir(parents=True, exist_ok=True)
    lanes = c["lanes"][:2] or ["2"]
    shards = [specs[i::len(lanes)] for i in range(len(lanes))]
    t0 = now()
    procs = []
    for lane, sp in zip(lanes, shards):
        if not sp:
            continue
        cmd = (f"python3 {A}/debt-campaign/campaign.py base-results --kind playwright --sha {base_sha} --specs {' '.join(sp)} --lane {lane} "
               f"--out {d}/browser-base-{lane}.json && "
               f"python3 {A}/debt-campaign/campaign.py candidate-results --kind playwright --sha {candidate_sha} --tree {root.parent} --specs {' '.join(sp)} "
               f"--lane {lane} --out {d}/browser-cand-{lane}.json --no-cache")
        procs.append((lane, sp, subprocess.Popen(["bash", "-c", cmd], stdout=open(d / f"browser-{lane}.log", "w"), stderr=subprocess.STDOUT)))
    regressions, incomplete = [], []
    for lane, sp, p in procs:
        try:
            p.wait(timeout=5400)
        except subprocess.TimeoutExpired:
            p.kill()
        b, cnd = d / f"browser-base-{lane}.json", d / f"browser-cand-{lane}.json"
        if p.returncode != 0 or not (b.exists() and cnd.exists()):
            incomplete.append(lane)
            continue
        r = sh("python3", A / "debt-campaign/gate_compare.py", "diff", "--base", b, "--cand", cnd, "--json", d / f"browser-diff-{lane}.json")
        if r.returncode == 1:
            regressions += (rj(d / f"browser-diff-{lane}.json", {}) or {}).get("regressions", []) or [f"lane {lane}: {r.stdout[-300:]}"]
        elif r.returncode == 2:
            regressions += [f"lane {lane} differing tests need a rerun: {r.stdout[-300:]}"]
        elif r.returncode != 0:
            incomplete.append(f"lane {lane}: comparison exited {r.returncode}")
    return {"specs": specs, "s": round(now() - t0), "regressions": regressions[:30], "incomplete": incomplete}


def gate(n, d, root, base_sha, workers, c):
    """tsc (all workspaces, new errors only), vitest (changed workspaces, new failures only), check:debt + dead-code. Returns (ok, report)."""
    rep = {"t0": iso()}
    files_by_worker = {w: set(r["files_changed"]) for w, r in workers.items()}
    touched = sorted(set().union(*files_by_worker.values())) if files_by_worker else []
    wss = sorted({workspace_of(f) for f in touched} | {"."})
    # TypeScript: every workspace that can see the changed code (the packages are consumed by the apps)
    t = now()
    bad = collections.defaultdict(list)
    tsc_ws = [w for w in WORKSPACES if w in wss or w.startswith("apps/") or w == "."]
    if any(w.startswith("packages/") for w in wss):
        tsc_ws = WORKSPACES
    # The gate is the critical path: it has its own compiler slots (`gate_tsc_slots`) instead of queueing behind workers, and its
    # workspaces compile concurrently. Same per-workspace diagnostics, same comparison.
    def _gate_tsc(ws):
        slot = slot_lock("tsc-gate", c.get("gate_tsc_slots", 2))
        try:
            return tsc_errors(root, ws)
        finally:
            slot.close()
    with concurrent.futures.ThreadPoolExecutor(max(1, c.get("gate_tsc_slots", 2))) as ex:
        tsc_res = dict(zip(tsc_ws, ex.map(_gate_tsc, tsc_ws)))
    for ws in tsc_ws:
        e = tsc_res[ws]
        if e is not None:
            (d / f"tsc-{wsname(ws)}.json").write_text(json.dumps(sorted(e)))
        new = sorted((e if e is not None else {f"{ws}: tsc did not run"}) - base_tsc(base_sha, ws))
        for err in new:
            f = err.split(":")[0]
            f = f if not f.startswith("../") else os.path.normpath(os.path.join(ws, f))
            f = f if ws == "." or f.startswith(ws) else f"{ws}/{f}"
            bad[worker_of_file(files_by_worker, f) or "?"].append(err)
    rep["tsc"] = {"s": round(now() - t), "workspaces": tsc_ws, "new_errors": {k: v[:200] for k, v in bad.items()}, "n_new_errors": sum(map(len, bad.values()))}
    if bad:
        return False, rep, set(bad)
    # unit tests: the full suite of each changed workspace, compared test by test with the base
    t = now()
    vfail = collections.defaultdict(list)
    vws = [w for w in wss if w not in (".", "infra") and (Path(root) / w / "package.json").exists()]
    vouts = {ws: d / f"vitest-{ws.replace('/', '-')}.json" for ws in vws}
    for ws in vws:   # warm the base caches first (they take the sha lock), then run the candidate suites concurrently
        base_vitest(base_sha, ws)
    with concurrent.futures.ThreadPoolExecutor(max(1, min(len(vws), c.get("gate_vitest_parallel", 2)))) as ex:
        list(ex.map(lambda ws: vitest_ws(root, ws, vouts[ws]), vws))
    for ws in vws:
        out = vouts[ws]
        cand, base = vitest_status(out), base_vitest(base_sha, ws)
        coverage = coverage_errors(base, cand)
        if coverage:
            vfail["?"].extend(f"{ws}: {error}" for error in coverage)
            continue
        newf = [tid for tid, stt in cand.items() if stt == "failed" and base.get(tid) != "failed"]
        if newf:   # one rerun of the differing test files on the candidate: a pass there is a flake, not a regression
            files = sorted({tid.split("::")[0] for tid in newf})
            rel = [f[len(ws) + 1:] if f.startswith(ws + "/") else f for f in files]
            rr = d / f"vitest-rerun-{ws.replace('/', '-')}.json"
            env = dict(os.environ, TEST_FULL_CENSUS="1", VITEST_MAX_WORKERS="2")
            sh(Path(root) / "node_modules/.bin/vitest", "run", "--reporter=json", f"--outputFile={rr}", *rel, cwd=Path(root) / ws, env=env, timeout=1800)
            again = vitest_status(rr)
            cand = {tid: (again.get(tid, stt) if tid in newf else stt) for tid, stt in cand.items()}
        for tid, stt in cand.items():
            if stt == "failed" and base.get(tid) != "failed":
                tf = tid.split("::")[0]
                tf_rel = tf[len(ws) + 1:] if tf.startswith(ws + "/") else tf
                stem = re.sub(r"\.(test|spec)\.[jt]sx?$", "", tf)
                w = next((w for w, fs in files_by_worker.items() if any(x.startswith(stem) or os.path.dirname(x) == os.path.dirname(tf) for x in fs)), "?")
                vfail[w].append(tid[:200])
    rep["vitest"] = {"s": round(now() - t), "new_failures": {k: v[:200] for k, v in vfail.items()}, "n_new_failures": sum(map(len, vfail.values()))}
    if vfail:
        return False, rep, set(vfail)
    # the ratchets: lint:debt with the regenerated suppressions, duplication, strictness, dead code
    t = now()
    r1 = sh("npm", "run", "-s", "check:debt", cwd=root, timeout=2400)
    r2 = sh("node", "scripts/check-dead-code.ts", cwd=root, timeout=1200)
    rep["debt"] = {"s": round(now() - t), "check_debt_rc": r1.returncode, "dead_rc": r2.returncode, "out": (r1.stdout + r1.stderr)[-1500:] + (r2.stdout + r2.stderr)[-600:]}
    if r1.returncode or r2.returncode:
        return False, rep, {"?"}
    if c["browser"]:
        bg = browser_gate(n, d, root, base_sha, touched, c)
        rep["browser"] = bg
        if bg["regressions"] or bg["incomplete"]:
            return False, rep, {"?"}
    return True, rep, set()


def build_wave_branch(n, d, base_sha, ok_workers, tree):
    """Fresh wave branch at base_sha; merge each worker branch in order; a conflicting one is deferred. Returns {wid: info}."""
    sh("git", "checkout", "-q", "-f", "--detach", base_sha, cwd=tree, check=True, timeout=900)
    sh("git", "clean", "-qfd", cwd=tree, timeout=900)
    merged = {}
    for wid, r in ok_workers:
        br = r.get("branch") or f"debt/wave-{n}-{wid}"
        m = sh("git", "merge", "--no-ff", "-q", "-m", f"wave {n}: merge {wid}", br, cwd=tree, timeout=600)
        if m.returncode:
            sh("git", "merge", "--abort", cwd=tree)
            r["integration"] = "deferred: merge conflict"
            continue
        ch = sh("git", "diff", "--name-only", "HEAD^1", "HEAD", cwd=tree).stdout.split()
        r["files_changed"] = [x[len("mvpvu/"):] for x in ch if x.startswith("mvpvu/")]
        merged[wid] = r
    return merged


def carry_caches(base_sha, head, d, rep):
    """The landed head IS the tree the gate measured: its tsc diagnostics and vitest results seed the next wave's base cache. Workspaces
    the gate did not run did not change (or only consume unchanged packages) and carry the old base's results over."""
    for kind in ("tsc", "vitest"):
        src, dst = CACHE / kind / base_sha, CACHE / kind / head
        dst.mkdir(parents=True, exist_ok=True)
        if src.is_dir():
            for f in src.iterdir():
                if not (dst / f.name).exists():
                    shutil.copy2(f, dst / f.name)
    for f in d.glob("vitest-*.json"):
        if not f.name.startswith("vitest-rerun"):
            shutil.copy2(f, CACHE / "vitest" / head / f.name[len("vitest-"):])
    # tsc: the gate only proves "no NEW errors"; record base errors minus nothing (the head may also have fixed some -- recompute lazily)
    for f in d.glob("tsc-*.json"):
        shutil.copy2(f, CACHE / "tsc" / head / f.name[len("tsc-"):-len(".json")])


def cmd_integrate(n):
    c = cfg()
    d = STATE / f"wave-{n}"
    st = rj(d / "status.json", {})
    plan = rj(d / "plan.json")
    t0 = now()
    st.update(phase="integrating", t_integrate=t0)
    wj(d / "status.json", st)
    results = {}
    for b in plan["batches"]:
        results[b["id"]] = rj(d / "workers" / b["id"] / "result.json", {"status": "missing"})
    # Coalesce: the gate is the critical path and costs about the same for 12 branches or 30, so later pending waves whose workers
    # have all ended and that branched from the same base (file-disjoint by plan) ride along in this gate. Their status becomes
    # `absorbed` (files stay held); the loop returns them to `workers` if this unit dies.
    absorbed = {}
    if c.get("coalesce_waves", True):
        cap = c.get("coalesce_max_branches", 32)
        nok = sum(1 for r in results.values() if r.get("status") == "ok" and r.get("commit"))
        for j, sj in sorted(waves().items()):
            if j <= n or sj.get("phase") != "workers" or sj.get("queued") or any(unit_active(u) for u in sj.get("units", [])):
                continue
            pj = rj(STATE / f"wave-{j}" / "plan.json", {}) or {}
            if not pj.get("base") or pj.get("base") != plan.get("base"):
                continue
            rjs = {b["id"]: rj(STATE / f"wave-{j}" / "workers" / b["id"] / "result.json", {"status": "missing"}) for b in pj.get("batches", [])}
            jok = sum(1 for r in rjs.values() if r.get("status") == "ok" and r.get("commit"))
            if nok + jok > cap:
                break
            sj.update(phase="absorbed", absorbed_into=n, t_absorbed=now())
            wj(STATE / f"wave-{j}" / "status.json", sj)
            for wid, r in rjs.items():
                r["branch"] = f"debt/wave-{j}-{wid}"
                results[f"{j}.{wid}"] = r
            absorbed[j] = sorted(rjs)
            nok += jok
        if absorbed:
            st["absorbed"] = sorted(absorbed)
            wj(d / "status.json", st)
            log(f"coalesced pending wave(s) {sorted(absorbed)} into this gate", n)
    ok = [(w, r) for w, r in results.items() if r.get("status") == "ok" and r.get("commit")]
    log(f"integrating {len(ok)}/{len(results)} worker branches: " + ", ".join(f"{w}={r.get('status')}" for w, r in results.items()), n)
    fails = rj(STATE / "file-failures.json", {}) or {}
    for w, r in results.items():
        if r.get("status") in ("failed-tsc", "worse", "error"):
            for f in r.get("files", []):
                fails[f] = fails.get(f, 0) + 1
    wj(STATE / "file-failures.json", fails)
    if not ok:
        st.update(phase="landed", landed=False, note="no usable worker branch", t_done=now())
        wj(d / "status.json", st)
        finish_absorbed(n, absorbed, results, False, [])
        return
    tree = make_tree(WT / "integ", "debt/wave-integ", rev(MAIN))
    root = tree / "mvpvu"
    attempts, dropped = [], []
    candidates = ok
    landed = False
    for attempt in range(4):
        base_sha = rev(MAIN)
        merged = build_wave_branch(n, d, base_sha, candidates, tree)
        if not merged:
            break
        sh("git", "checkout", "-q", "-B", f"debt/wave-{n}", cwd=tree)
        rk_ok, rk_out = run_ratchet(root, base_sha)
        for rnd in range(2):   # the duplication ratchet refuses clone pairs whose endpoints changed: merge them (one repair turn), retry
            m = re.search(r"refusing new clone pair\(s\): (.*?); exact unchanged endpoints required", rk_out, re.S)
            if rk_ok or not m:
                break
            pairs = [x.strip() for x in m.group(1).split(",") if "<>" in x]
            sh("git", "checkout", "-q", "--", "debt", cwd=root)
            rd = d / f"dedupe-{attempt}-{rnd}"
            rd.mkdir(parents=True, exist_ok=True)
            prompt = DEDUPE_PROMPT.format(root=root, pairs="\n".join(f"- {p_}" for p_ in pairs), wave=W / "wave.py")
            (rd / "prompt.md").write_text(prompt)
            rr = run_codex(root, prompt, rd, "codex", 2400)
            log(f"dedupe round {rnd}: {len(pairs)} refused pairs -> codex rc={rr['rc']} in {rr['s']}s", n)
            restore_repair_guards(root, base_sha)
            sh("git", "add", "-A", ".", cwd=root)
            sh("git", "commit", "-qm", f"wave {n}: merge the clone pairs the extraction moved into new files (dedupe round {rnd})", cwd=root)
            rk_ok, rk_out = run_ratchet(root, base_sha)
        a = {"attempt": attempt, "base": base_sha, "workers": sorted(merged), "ratchet_ok": rk_ok, "ratchet": rk_out[-1500:], "t": iso()}
        if not rk_ok:
            a["result"] = "ratchet refused"
            attempts.append(a)
            log(f"ratchet refused: {rk_out[-400:]}", n)
            break
        sh("git", "add", "-A", "debt", cwd=root)
        sh("git", "commit", "-qm", f"wave {n}: lock the debt baselines in (ratchet regenerated, totals only fall)", cwd=root)
        tg = now()
        good, rep, culprits = gate(n, d, root, base_sha, merged, c)
        a.update(gate=rep, gate_s=round(now() - tg), ok=good)
        attempts.append(a)
        wj(d / "integration.json", {"attempts": attempts, "dropped": dropped})
        if good:
            head = sh("git", "rev-parse", "HEAD", cwd=tree).stdout.strip()
            # land: fast-forward only. debt/main may have moved (nothing else should land while wave mode runs): then rebuild on it.
            cur = rev(MAIN)
            if git("merge-base", "--is-ancestor", cur, head).returncode != 0:
                log(f"{MAIN} moved to {cur[:10]} during the gate; rebuilding on it", n)
                continue
            u = git("update-ref", f"refs/heads/{MAIN}", head, cur)
            if u.returncode:
                log(f"land failed: {u.stderr[-300:]}", n)
                continue
            landed = True
            carry_caches(base_sha, head, d, rep)
            with open(SH / "landed.jsonl", "a") as f:
                f.write(json.dumps({"ts": iso(), "kind": "wave", "wave": n, "from": cur, "to": head, "workers": sorted(merged)}) + "\n")
            log(f"LANDED {head[:10]} on {MAIN} ({len(merged)} workers: {', '.join(sorted(merged))}; gate {a['gate_s']}s)", n)
            break
        # drop the culprits (or, when they cannot be named, bisect: keep the first half)
        names = [w for w in culprits if w in merged]
        if not names:
            keep = sorted(merged)[: max(1, len(merged) // 2)] if len(merged) > 1 else []
            names = [w for w in merged if w not in keep]
        dropped += names
        for w in names:
            results[w]["integration"] = f"dropped attempt {attempt}: {json.dumps(rep)[-300:]}"
            for f in results[w].get("files", []):
                fails[f] = fails.get(f, 0) + 1
        wj(STATE / "file-failures.json", fails)
        log(f"gate failed (attempt {attempt}); dropping {names}", n)
        candidates = [(w, r) for w, r in candidates if w not in names]
        if not candidates:
            break
    st.update(phase="landed", landed=landed, t_done=now(), integrate_s=round(now() - t0), dropped=dropped, attempts=len(attempts))
    wj(d / "status.json", st)
    wj(d / "integration.json", {"attempts": attempts, "dropped": dropped, "results": results})
    finish_absorbed(n, absorbed, results, landed, dropped)
    cmd_metrics(note=f"after wave {n}{' + ' + ','.join(map(str, sorted(absorbed))) if absorbed else ''} ({'landed' if landed else 'nothing landed'})")


def finish_absorbed(n, absorbed, results, landed, dropped):
    """Close the waves that rode along in wave n's gate: same verdict, their own results and drops recorded in their own state."""
    for j, wids in absorbed.items():
        dj = STATE / f"wave-{j}"
        sj = rj(dj / "status.json", {})
        mine = {w: results[f"{j}.{w}"] for w in wids}
        sj.update(phase="landed", landed=landed, t_done=now(), note=f"absorbed into wave {n}'s gate",
                  dropped=[w.split(".", 1)[1] for w in dropped if w.startswith(f"{j}.")])
        wj(dj / "status.json", sj)
        wj(dj / "integration.json", {"absorbed_into": n, "results": mine})



# ---------------------------------------------------------------------------------------------------------------- merge queue
# 2026-12-04 (coordinator): no wave barrier. Finished worker branches are integrated continuously in small batches (q_batch, default 5)
# while other workers keep running; each batch gets the cheap gate (incremental tsc, vitest on related tests, debt checks, browser only
# when the risk tier is not static/move-only), is bisected on failure, and lands fast-forward. The final campaign gate runs everything.
QDIR = STATE / "queue"
LEDGER = STATE / "queue.json"
FINAL_BAD = ("failed-tsc", "worse", "error", "no-change", "cancelled", "quota")


def ledger():
    return rj(LEDGER, {}) or {}


def ledger_set(ref, **kv):
    lk = open(W / "slots" / "ledger.lock", "w")
    fcntl.flock(lk, fcntl.LOCK_EX)
    try:
        L = ledger()
        L.setdefault(ref, {}).update(kv, t=now())
        wj(LEDGER, L)
    finally:
        lk.close()


def worker_refs():
    """(ref, wave, wid, result, worker_base) for every worker result of every non-superseded wave."""
    out = []
    for p in sorted(STATE.glob("wave-*/plan.json")):
        n = int(p.parent.name.split("-")[1])
        st = rj(p.parent / "status.json", {})
        if st.get("phase") in ("superseded", "integrating") or "attempts" in st:
            continue   # an old-style whole-wave integration owns (or owned) these branches
        plan = rj(p, {})
        for b in plan.get("batches", []):
            r = rj(p.parent / "workers" / b["id"] / "result.json", {})
            out.append((f"{n}/{b['id']}", n, b["id"], r, plan.get("worker_base") or plan.get("base")))
    return out


def ready_refs():
    L = ledger()
    ready = []
    for ref, n, wid, r, wbase in worker_refs():
        if r.get("status") != "ok" or not r.get("commit"):
            continue
        e = L.get(ref, {})
        if e.get("state") in ("landed", "dropped", "inflight") or (e.get("state") == "deferred" and e.get("defers", 0) >= 2):
            continue
        if wbase and git("merge-base", "--is-ancestor", wbase, MAIN).returncode != 0:
            continue   # its base has not landed yet (e.g. an older wave still integrating)
        tip = rev(f"debt/wave-{n}-{wid}")
        if tip and git("merge-base", "--is-ancestor", tip, MAIN).returncode == 0:
            # already on main through another integration (e.g. wave 1 landed whole as 1/fix): never spend a gate on a no-op merge
            ledger_set(ref, state="landed", why="branch already on " + MAIN)
            continue
        ready.append((ref, n, wid, r))
    return ready


def q_active():
    return [p.stem for p in QDIR.glob("q-*.json") if rj(p, {}).get("state") == "running" and unit_active(f"mvpvu-wave-{p.stem}")]


def structure_tests(root, ws):
    """Test files that read the SOURCE TREE (allow-lists, architecture and coverage censuses). `vitest related` never selects them,
    because they do not import what they check, and moved code is exactly what they catch (wave 1: 7 such failures)."""
    r = sh("git", "grep", "-l", "-E", r"readdirSync|readFileSync|globSync|fast-glob|\bglob\(|import\.meta\.glob|execFileSync\(.git", "--",
           "*.test.ts", "*.test.tsx", cwd=Path(root) / ws)
    return sorted(x for x in r.stdout.split() if x)


def related_vitest(root, ws, files, out):
    rel = [f[len(ws) + 1:] for f in files if f.startswith(ws + "/")]
    # the merge-queue gate is the critical path: use the configured gate worker count (gate_vitest_workers), not a fixed 4
    vw = str(max(1, int(cfg().get("gate_vitest_workers", 4))))
    env = dict(os.environ, TEST_FULL_CENSUS="1", VITEST_MAX_WORKERS=vw, NODE_OPTIONS="--max-old-space-size=4096")
    sh(Path(root) / "node_modules/.bin/vitest", "related", "--run", "--reporter=json", f"--outputFile={out}", *rel,
       cwd=Path(root) / ws, env=env, timeout=2400)
    res = vitest_status(out)
    extra = [x for x in structure_tests(root, ws) if not any(tid.startswith(f"{ws}/{x}::") for tid in res)]
    if extra:
        out2 = Path(str(out).replace(".json", "-structure.json"))
        sh(Path(root) / "node_modules/.bin/vitest", "run", "--reporter=json", f"--outputFile={out2}", *extra,
           cwd=Path(root) / ws, env=env, timeout=2400)
        res.update(vitest_status(out2))
    return res


def write_status_report(p, statuses):
    by = collections.defaultdict(list)
    for tid, s in statuses.items():
        f, _, name = tid.partition("::")
        by[f].append({"fullName": name, "status": s})
    wj(p, {"testResults": [{"name": f, "assertionResults": a} for f, a in sorted(by.items())]})


def gate_fast(qd, root, base_sha, members, c):
    rep = {"t0": iso()}
    files_by = {ref: set(r["files_changed"]) for ref, r in members.items()}
    touched = sorted(set().union(*files_by.values())) if files_by else []
    wss = sorted({workspace_of(f) for f in touched})
    t = now()
    tsc_ws = WORKSPACES if any(w.startswith("packages/") for w in wss) else [w for w in WORKSPACES if w in wss or w.startswith("apps/")]
    def _t(ws):
        slot = slot_lock("tsc-gate", c.get("gate_tsc_slots", 2))
        try:
            return tsc_errors(root, ws)
        finally:
            slot.close()
    with concurrent.futures.ThreadPoolExecutor(max(1, c.get("gate_tsc_slots", 2))) as ex:
        res = dict(zip(tsc_ws, ex.map(_t, tsc_ws)))
    bad = collections.defaultdict(list)
    for ws in tsc_ws:
        e = res[ws]
        if e is not None:
            (qd / f"tsc-{wsname(ws)}.json").write_text(json.dumps(sorted(e)))
        for err in sorted((e if e is not None else {f"{ws}: tsc did not run"}) - base_tsc(base_sha, ws)):
            f = err.split(":")[0]
            f = f if ws == "." or f.startswith(ws) else f"{ws}/{f}"
            bad[worker_of_file(files_by, f) or "?"].append(err)
    rep["tsc"] = {"s": round(now() - t), "workspaces": tsc_ws, "new_errors": {k: v[:200] for k, v in bad.items()}, "n_new_errors": sum(map(len, bad.values()))}
    if bad:
        return False, rep, set(bad)
    t = now()
    vfail = collections.defaultdict(list)
    for ws in [w for w in wss if w not in (".", "infra") and (Path(root) / w / "package.json").exists()]:
        base = base_vitest(base_sha, ws)
        cand = related_vitest(root, ws, touched, qd / f"vitest-rel-{wsname(ws)}.json")
        ran = {tid.split("::")[0] for tid in cand}
        cov = coverage_errors({k: v for k, v in base.items() if k.split("::")[0] in ran}, cand) if cand else []
        if cov and cand:
            vfail["?"].extend(f"{ws}: {x}" for x in cov[:5])
        newf = [tid for tid, s in cand.items() if s == "failed" and base.get(tid) != "failed"]
        if newf:
            rr = qd / f"vitest-rerun-{wsname(ws)}.json"
            fl = sorted({tid.split("::")[0] for tid in newf})
            env = dict(os.environ, TEST_FULL_CENSUS="1", VITEST_MAX_WORKERS="2")
            sh(Path(root) / "node_modules/.bin/vitest", "run", "--reporter=json", f"--outputFile={rr}",
               *[f[len(ws) + 1:] if f.startswith(ws + "/") else f for f in fl], cwd=Path(root) / ws, env=env, timeout=1800)
            again = vitest_status(rr)
            for tid in newf:
                if again.get(tid, "failed") == "failed":
                    tf = tid.split("::")[0]
                    stem = re.sub(r"\.(test|spec)\.[jt]sx?$", "", tf)
                    w = next((w for w, fs in files_by.items() if any(x.startswith(stem) or os.path.dirname(x) == os.path.dirname(tf) for x in fs)), "?")
                    vfail[w].append(tid[:200])
        merged = dict(base)
        merged.update(cand)
        write_status_report(qd / f"vitest-{wsname(ws)}.json", merged)   # next base cache: base results with these tests re-measured
    rep["vitest"] = {"s": round(now() - t), "mode": "related", "new_failures": {k: v[:200] for k, v in vfail.items()}, "n_new_failures": sum(map(len, vfail.values()))}
    if vfail:
        return False, rep, set(vfail)
    t = now()
    r1 = sh("npm", "run", "-s", "check:debt", cwd=root, timeout=2400)
    r2 = sh("node", "scripts/check-dead-code.ts", cwd=root, timeout=1200)
    rep["debt"] = {"s": round(now() - t), "check_debt_rc": r1.returncode, "dead_rc": r2.returncode, "out": (r1.stdout + r1.stderr)[-1200:]}
    if r1.returncode or r2.returncode:
        return False, rep, {"?"}
    head = sh("git", "rev-parse", "HEAD", cwd=root).stdout.strip()
    rt = sh("node", A / "debt-campaign/risk_tier.cjs", Path(root).parent, base_sha, head, timeout=600)
    try:
        tier = json.loads(rt.stdout).get("tier")
    except ValueError:
        tier = "browser"
    web = [f for f in touched if f.startswith("apps/web/")]
    rep["risk_tier"] = tier
    if c["browser"] and web and tier not in ("static-only", "move-only"):
        bg = browser_gate(0, qd, root, base_sha, touched, c)
        rep["browser"] = bg
        if bg["regressions"] or bg["incomplete"]:
            return False, rep, {"?"}
    else:
        rep["browser"] = {"skipped": f"tier {tier}, web files {len(web)}"}
    return True, rep, set()


def cmd_qintegrate(qid):
    c = cfg()
    qf = QDIR / f"{qid}.json"
    q = rj(qf)
    qd = QDIR / qid
    qd.mkdir(parents=True, exist_ok=True)
    t0 = now()
    tree = make_tree(WT / "integ", "debt/wave-integ", rev(MAIN))
    root = tree / "mvpvu"
    cands = list(q["members"])
    attempts, landed = [], False
    for attempt in range(4):
        base_sha = rev(MAIN)
        # detach first: a reset while a member branch is checked out would MOVE that branch (2026-12-04: it reset debt/wave-1-fix)
        sh("git", "checkout", "-q", "-f", "--detach", base_sha, cwd=tree, check=True, timeout=900)
        sh("git", "clean", "-qfd", cwd=tree, timeout=900)
        members = {}
        for ref in cands:
            n, wid = ref.split("/")
            m = sh("git", "merge", "--no-ff", "-q", "-m", f"queue {qid}: merge wave {n} {wid}", f"debt/wave-{n}-{wid}", cwd=tree, timeout=600)
            if m.returncode:
                sh("git", "merge", "--abort", cwd=tree)
                e = ledger().get(ref, {})
                ledger_set(ref, state="deferred", defers=e.get("defers", 0) + 1, q=qid, why="merge conflict")
                continue
            ch = sh("git", "diff", "--name-only", "HEAD^1", "HEAD", cwd=tree).stdout.split()
            members[ref] = {"files_changed": [x[len("mvpvu/"):] for x in ch if x.startswith("mvpvu/")]}
        cands = list(members)
        if not members:
            break
        sh("git", "checkout", "-q", "-B", f"debt/queue-{qid}", cwd=tree)
        tr = now()
        rk_ok, rk_out = run_ratchet(root, base_sha)
        m = re.search(r"refusing new clone pair\\(s\\): (.*?); exact unchanged endpoints required", rk_out, re.S)
        if not rk_ok and m:   # should be rare now that workers check duplication themselves: one dedupe turn, then retry
            pairs = [x.strip() for x in m.group(1).split(",") if "<>" in x]
            sh("git", "checkout", "-q", "--", "debt", cwd=root)
            rd = qd / f"dedupe-{attempt}"
            rd.mkdir(parents=True, exist_ok=True)
            run_codex(root, DEDUPE_PROMPT.format(root=root, pairs="\\n".join(f"- {x}" for x in pairs), wave=W / "wave.py"), rd, "dedupe", 2400)
            restore_repair_guards(root, base_sha)
            sh("git", "add", "-A", ".", cwd=root)
            sh("git", "commit", "-qm", f"queue {qid}: merge clone pairs moved into new files", cwd=root)
            rk_ok, rk_out = run_ratchet(root, base_sha)
        a = {"attempt": attempt, "base": base_sha, "members": cands, "ratchet_s": round(now() - tr), "ratchet_ok": rk_ok, "t": iso()}
        if not rk_ok:
            a["ratchet"] = rk_out[-1500:]
            attempts.append(a)
            if len(cands) == 1:
                ledger_set(cands[0], state="dropped", q=qid, why="ratchet refused: " + rk_out[-300:])
                break
            half = cands[: len(cands) // 2]   # bisect: keep the first half and retry
            for ref in cands[len(cands) // 2:]:
                ledger_set(ref, state="deferred", defers=ledger().get(ref, {}).get("defers", 0) + 1, q=qid, why="ratchet bisect")
            cands = half
            continue
        sh("git", "add", "-A", "debt", cwd=root)
        sh("git", "commit", "-qm", f"queue {qid}: lock the debt baselines in (totals only fall)", cwd=root)
        tg = now()
        good, rep, culprits = gate_fast(qd, root, base_sha, members, c)
        a.update(gate=rep, gate_s=round(now() - tg), ok=good)
        attempts.append(a)
        wj(qd / "integration.json", {"attempts": attempts})
        if good:
            head = sh("git", "rev-parse", "HEAD", cwd=tree).stdout.strip()
            cur = rev(MAIN)
            if git("merge-base", "--is-ancestor", cur, head).returncode != 0:
                log(f"queue {qid}: {MAIN} moved during the gate; rebuilding", None)
                continue
            if git("update-ref", f"refs/heads/{MAIN}", head, cur).returncode:
                continue
            landed = True
            carry_caches(base_sha, head, qd, rep)
            for ref in cands:
                ledger_set(ref, state="landed", q=qid, head=head)
            with open(SH / "landed.jsonl", "a") as f:
                f.write(json.dumps({"ts": iso(), "kind": "wave-queue", "q": qid, "from": cur, "to": head, "members": cands}) + "\\n")
            log(f"queue {qid}: LANDED {head[:10]} ({len(cands)} branches; ratchet {a['ratchet_s']}s, gate {a['gate_s']}s, total {round(now() - t0)}s)")
            break
        names = [w for w in culprits if w in members]
        if not names:
            names = cands[len(cands) // 2:] if len(cands) > 1 else cands
        fails = rj(STATE / "file-failures.json", {}) or {}
        for ref in names:
            ledger_set(ref, state="dropped", q=qid, why=json.dumps(rep)[-400:])
            n, wid = ref.split("/")
            for f in (rj(STATE / f"wave-{n}" / "workers" / wid / "result.json", {}) or {}).get("files", []):
                fails[f] = fails.get(f, 0) + 1
        wj(STATE / "file-failures.json", fails)
        log(f"queue {qid}: gate failed (attempt {attempt}); dropping {names}")
        cands = [x for x in cands if x not in names]
        if not cands:
            break
    q.update(state="done", landed=landed, total_s=round(now() - t0), attempts=len(attempts))
    wj(qf, q)
    for ref in q["members"]:
        if ledger().get(ref, {}).get("state") == "inflight":
            ledger_set(ref, state="deferred", defers=ledger().get(ref, {}).get("defers", 0) + 1, q=qid, why="not landed in this batch")
    cmd_metrics(note=f"after queue {qid} ({'landed' if landed else 'nothing landed'})")


def queue_tick(c):
    """Start one queue integration when none runs (or up to q_parallel) and enough branches are ready."""
    QDIR.mkdir(parents=True, exist_ok=True)
    for p in QDIR.glob("q-*.json"):   # a dead unit: release its members
        d = rj(p, {})
        if d.get("state") == "running" and not unit_active(f"mvpvu-wave-{p.stem}") and now() - d.get("t", now()) > 300:
            d.update(state="died")
            wj(p, d)
            for ref in d.get("members", []):
                if ledger().get(ref, {}).get("state") == "inflight":
                    ledger_set(ref, state="deferred", defers=ledger().get(ref, {}).get("defers", 0), q=p.stem, why="unit died")
    if len(q_active()) >= c.get("q_parallel", 1) or any(s.get("phase") == "integrating" for s in waves().values()):
        return
    ready = ready_refs()
    if not ready:
        return
    oldest = min(datetime.fromisoformat(r.get("ended")).timestamp() if r.get("ended") else now() for _, _, _, r in ready)
    if len(ready) < c.get("q_min", 3) and now() - oldest < c.get("q_wait_s", 600) and active_worker_count() > 0:
        return
    take = ready[: c.get("q_batch", 5)]
    qid = f"q-{int(now())}"
    wj(QDIR / f"{qid}.json", {"members": [x[0] for x in take], "state": "running", "t": now(), "started": iso()})
    for ref, *_ in take:
        ledger_set(ref, state="inflight", q=qid)
    r = sh("systemd-run", "--user", "--slice=mvpvu-wave.slice", f"--unit=mvpvu-wave-{qid}", "-p", "MemoryMax=9G", "--collect", "--setenv=DEBT_A=" + str(A),
           "/usr/bin/python3", W / "wave.py", "qintegrate", qid)
    log(f"queue {qid}: integrating {[x[0] for x in take]}" + ("" if r.returncode == 0 else f" (launch failed: {r.stderr[-200:]})"))



# ---------------------------------------------------------------------------------------------------------------- per-branch landing
# 2026-12-04 (coordinator, after 80 minutes without a landing): every finished worker branch is replayed ALONE onto the current debt/main
# tip and gated alone (tsc of the touched workspaces, vitest related + source-scanning tests, debt eslint on its files), several gates in
# parallel, each landing at once under a short land lock (ratchet regenerated, fast-forward). A failure gets ONE repair turn, then the
# branch is dropped (ref archived) and its files return to the planner. The browser safety net runs on the debt/main tip every
# `sweep_every` landings (see cmd_sweep). Comparisons use a FIXED reference commit whose full tsc/vitest results are cached
# (control/config.json reference_base): nothing lands with a new failure, so the reference stays a valid "known red" list.
LANDQ = STATE / "landq.json"


def ref_base():
    return cfg().get("reference_base") or rev(MAIN)


def own_commits(n, wid):
    plan = rj(STATE / f"wave-{n}" / "plan.json", {}) or {}
    wbase = plan.get("worker_base") or plan.get("base")
    br = f"debt/wave-{n}-{wid}" if wid != "fix" else "debt/wave-1-fix"
    r = git("rev-list", "--reverse", "--no-merges", f"{wbase}..{br}")
    return [x for x in r.stdout.split() if x], br


def land_candidates():
    L = ledger()
    skip = set(cfg().get("land_skip_refs", []))
    out = []
    for ref, n, wid, r, wbase in worker_refs_all():
        if ref in skip or r.get("status") != "ok" or not r.get("commit"):
            continue
        if (L.get(ref) or {}).get("state") in ("landed", "dropped", "inflight", "archived"):
            continue
        out.append((ref, n, wid))
    return out


def worker_refs_all():
    out = []
    for p in sorted(STATE.glob("wave-*/plan.json"), key=lambda x: int(x.parent.name.split("-")[1])):
        n = int(p.parent.name.split("-")[1])
        if rj(p.parent / "status.json", {}).get("phase") == "superseded":
            continue
        plan = rj(p, {})
        for b in plan.get("batches", []):
            r = rj(p.parent / "workers" / b["id"] / "result.json", {})
            out.append((f"{n}/{b['id']}", n, b["id"], r, plan.get("worker_base") or plan.get("base")))
    return out


def cherry(tree, commits):
    for cm in commits:
        r = sh("git", "cherry-pick", "--allow-empty", "--keep-redundant-commits", cm, cwd=tree, timeout=600)
        if r.returncode:
            sh("git", "cherry-pick", "--abort", cwd=tree)
            return False, (r.stdout + r.stderr)[-400:]
    return True, ""


def single_gate(root, base_sha, files):
    """(ok, report) for one branch: tsc (touched workspaces, apps too when a package changed), related + structure vitest, debt eslint."""
    c = cfg()
    rep = {}
    wss = sorted({workspace_of(f) for f in files})
    tsc_ws = WORKSPACES if any(w.startswith("packages/") for w in wss) else [w for w in wss if w != "."] or ["apps/web"]
    t = now()
    errs = []
    for ws in tsc_ws:
        slot = slot_lock("tsc-gate", c.get("gate_tsc_slots", 3))
        try:
            e = tsc_errors(root, ws)
        finally:
            slot.close()
        errs += sorted((e if e is not None else {f"{ws}: tsc did not run"}) - base_tsc(ref_base(), ws))
    rep["tsc"] = {"s": round(now() - t), "ws": tsc_ws, "new": errs[:20]}
    if errs:
        return False, rep
    t = now()
    fails = []
    for ws in [w for w in wss if w not in (".", "infra") and (Path(root) / w / "package.json").exists()]:
        base = base_vitest(ref_base(), ws)
        slot = slot_lock("vitest", c.get("gate_vitest_slots", 2))
        try:
            cand = related_vitest(root, ws, files, Path(root).parent / f".rel-{wsname(ws)}.json")
        finally:
            slot.close()
        newf = [tid for tid, s in cand.items() if s == "failed" and base.get(tid) != "failed"]
        if newf:   # one rerun of the differing test files: a pass there is a flake (wave land 1/w2 was dropped on a flaky ffmpeg test)
            rr = Path(root).parent / f".rerun-{wsname(ws)}.json"
            env = dict(os.environ, TEST_FULL_CENSUS="1", VITEST_MAX_WORKERS="2", NODE_OPTIONS="--max-old-space-size=3072")
            fl = sorted({tid.split("::")[0] for tid in newf})
            sh(*scoped([Path(root) / "node_modules/.bin/vitest", "run", "--reporter=json", f"--outputFile={rr}",
                        *[f[len(ws) + 1:] if f.startswith(ws + "/") else f for f in fl]], "3G"), cwd=Path(root) / ws, env=env, timeout=1500)
            again = vitest_status(rr)
            newf = [tid for tid in newf if again.get(tid, "failed") == "failed"]
        fails += [tid[:220] for tid in newf]
    rep["vitest"] = {"s": round(now() - t), "new": fails[:20]}
    if fails:
        return False, rep
    t = now()
    src = [f for f in files if (Path(root) / f).exists() and f.endswith((".ts", ".tsx")) and any(f.startswith(s + "/") for s in SCOPE)]
    viol = []
    if src:
        for f in lint_json(root, src):
            for m in f["messages"]:
                if m.get("ruleId") and m["ruleId"] not in ("complexity", "max-lines-per-function", "max-lines", "debt/type-escapes",
                                                            "debt/query-transport", "debt/american-spelling"):
                    viol.append(f"{f['filePath'].split('/mvpvu/')[-1]}:{m['line']} {m['ruleId']}")
                if m.get("fatal"):
                    viol.append(f"{f['filePath'].split('/mvpvu/')[-1]}: parse error")
    rep["eslint"] = {"s": round(now() - t), "new": viol[:20]}
    return (not viol), rep


def land_step(phase, ok, repairs_left):
    """The landing decision, kept pure so it is tested (test_wave_land.py). phase: "conflict" | "gate" | "ratchet" | "update-ref".
    Returns "deferred" | "repair" | "drop" | "land" | "retry". A passing gate is never a drop: only a gate/ratchet failure with its own
    repair spent drops a branch; a conflict defers it; a lost update-ref race (debt/main moved) retries on the new tip."""
    if phase == "conflict":
        return "deferred"
    if phase == "update-ref":
        return "land" if ok else "retry"
    if ok:
        return "land" if phase == "ratchet" else "ratchet"
    return "repair" if repairs_left.get(phase, 0) > 0 else "drop"


REPAIR_PROMPT = ("This refactor (behavior-preserving) fails its {what}. Fix exactly these failures without changing behavior; prefer fixing the "
                 "source; for source-scanning allow-list tests name the module code MOVED to; for a refused clone pair or a clone-total rise merge "
                 "the duplicate into one helper; for new dead-code findings remove the export/declaration you made unused; never weaken a rule, never "
                 "edit debt/*.json, package.json or lint config. Re-run the failing checks (npx vitest run <file> in the workspace; "
                 "`python3 {wave} tsc-slot <workspace>`; `node scripts/check-duplication.ts --update` / `node scripts/check-dead-code.ts --report`, then "
                 "`git checkout -- debt`). Do not commit.\n\n{detail}")


def cmd_land(ref):
    """Replay one worker branch (plus any earlier repair commit) onto debt/main, gate it alone, land under the land lock.
    One repair for a gate failure and one for a ratchet refusal; a race on debt/main retries on the new tip (never a drop)."""
    n, wid = ref.split("/")
    d = STATE / "land" / ref.replace("/", "-")
    d.mkdir(parents=True, exist_ok=True)
    slot = os.environ.get("WAVE_LAND_SLOT", "0")
    tree = WT / f"land-{slot}"
    t0 = now()
    old = rj(d / "record.json", {}) or {}
    rec = {"ref": ref, "started": iso(), "attempts": [], "previous": {k: old.get(k) for k in ("status", "reason")} if old else None}
    commits, br = own_commits(int(n), wid)
    rr_ref = rev(f"refs/wave-repairs/{ref.replace('/', '-')}")
    repairs = [rr_ref] if rr_ref else []   # a repair commit from an earlier run is replayed too (its work is not thrown away)
    if not tree.exists():
        make_tree(tree, f"debt/wave-land-{slot}", rev(MAIN))
    root = tree / "mvpvu"
    left = {"gate": 1, "ratchet": 1}
    status, reason = "dropped", ""
    for it in range(8):
        base_sha = rev(MAIN)
        sh("git", "checkout", "-q", "-f", "--detach", base_sha, cwd=tree, check=True, timeout=900)
        sh("git", "clean", "-qfd", cwd=tree, timeout=900)
        ok, why = cherry(tree, commits + repairs)
        if land_step("conflict", ok, left) == "deferred" and not ok:
            rec["attempts"].append({"it": it, "conflict": why})
            status, reason = "deferred", "conflict with debt/main"
            break
        files = [x[len("mvpvu/"):] for x in sh("git", "diff", "--name-only", base_sha, "HEAD", cwd=tree).stdout.split() if x.startswith("mvpvu/")]
        tg = now()
        good, rep = single_gate(root, base_sha, files)
        a = {"it": it, "base": base_sha, "gate_s": round(now() - tg), "gate": rep, "ok": good}
        rec["attempts"].append(a)
        step = land_step("gate", good, left)
        detail, what = json.dumps(rep, indent=1)[:6000], "gate"
        if step == "ratchet":
            lk = open(W / "slots" / "land.lock", "w")
            fcntl.flock(lk, fcntl.LOCK_EX)
            try:
                tl = now()
                cur = rev(MAIN)
                if cur != base_sha:   # moved while we gated: replay on the tip (a conflict defers, never drops)
                    sh("git", "checkout", "-q", "-f", "--detach", cur, cwd=tree, check=True, timeout=900)
                    sh("git", "clean", "-qfd", cwd=tree, timeout=900)
                    okc, whyc = cherry(tree, commits + repairs)
                    if not okc:
                        a["land"] = "conflict on the new tip: " + whyc
                        status, reason = "deferred", "conflict on the new tip"
                        break
                rk_ok, rk_out = run_ratchet(root, cur)
                a["ratchet_ok"] = rk_ok
                step = land_step("ratchet", rk_ok, left)
                if step == "land":
                    sh("git", "add", "-A", "debt", cwd=root)
                    sh("git", "commit", "-qm", f"wave land {ref}: lock the debt baselines in (totals only fall)", cwd=root)
                    head = sh("git", "rev-parse", "HEAD", cwd=tree).stdout.strip()
                    if land_step("update-ref", git("update-ref", f"refs/heads/{MAIN}", head, cur).returncode == 0, left) == "land":
                        status, reason = "landed", ""
                        a["land_s"] = round(now() - tl)
                        a["head"] = head
                        with open(SH / "landed.jsonl", "a") as f:
                            f.write(json.dumps({"ts": iso(), "kind": "wave-branch", "ref": ref, "from": cur, "to": head}) + "\n")
                        log(f"land {ref}: LANDED {head[:10]} (gate {a['gate_s']}s, land {a['land_s']}s, total {round(now() - t0)}s)")
                        break
                    a["land"] = "debt/main moved during update-ref: retry"
                    continue
                a["ratchet"] = rk_out[-1500:]
                sh("git", "checkout", "-q", "--", "debt", cwd=root)
                detail, what = rk_out[-3000:], "debt ratchet (the baselines may only fall)"
            finally:
                lk.close()
        if status in ("landed", "deferred"):
            break
        if step == "drop":
            status, reason = "dropped", ("gate failed after its repair" if what == "gate" else "ratchet refused after its repair")
            break
        if step == "repair":   # the repair runs on the tree that failed (outside the land lock)
            kind = "gate" if what == "gate" else "ratchet"
            left[kind] -= 1
            rr = run_codex(root, REPAIR_PROMPT.format(what=what, wave=W / "wave.py", detail=detail), d, f"repair-{kind}-{it}", 1500)
            a["repair"] = {k: rr.get(k) for k in ("rc", "s", "cost", "model")}
            restore_repair_guards_keep_tests(root, base_sha)
            sh("git", "add", "-A", ".", cwd=root)
            if sh("git", "commit", "-qm", f"wave land {ref}: repair after the {kind}", cwd=root).returncode == 0:
                rc_ = sh("git", "rev-parse", "HEAD", cwd=tree).stdout.strip()
                repairs.append(rc_)
                git("update-ref", f"refs/wave-repairs/{ref.replace('/', '-')}-{len(repairs)}", rc_)
            else:
                status, reason = "dropped", f"{kind} repair made no change"
                break
    rec.update(status=status, reason=reason, repairs=repairs, total_s=round(now() - t0), ended=iso())
    wj(d / "record.json", rec)
    if status == "dropped":
        git("update-ref", f"refs/wave-archive/{ref.replace('/', '-')}", br)   # archived, never deleted
        log(f"land {ref}: dropped ({reason}); ref archived, files return to the planner")
    elif status == "deferred":
        log(f"land {ref}: deferred ({reason}); retried later")
    ledger_set(ref, state=status, reason=reason, defers=(ledger().get(ref, {}).get("defers", 0) + (status == "deferred")), mode="single")
    if status == "landed":
        cmd_metrics(note=f"after landing {ref}")


def landings():
    out = []
    try:
        for l in open(SH / "landed.jsonl"):
            try:
                e = json.loads(l)
            except ValueError:
                continue
            if e.get("kind", "").startswith("wave"):
                out.append(e)
    except OSError:
        pass
    return out


def cmd_sweep():
    """Browser safety net on the debt/main tip for everything landed since the last sweep (sharded over the lanes). A regression pauses
    landing (control/land-paused) and is reported; the last landings are listed for the bisect."""
    c = cfg()
    st = rj(STATE / "sweep.json", {}) or {}
    since = st.get("last_sha") or c.get("reference_base")
    tip = rev(MAIN)
    tree = WT / "sweep"
    if not tree.exists():
        make_tree(tree, "debt/wave-sweep", tip)
    sh("git", "checkout", "-q", "-f", "--detach", tip, cwd=tree, check=True, timeout=900)
    files = [x[len("mvpvu/"):] for x in git("diff", "--name-only", since, tip).stdout.split() if x.startswith("mvpvu/")]
    d = STATE / "sweeps" / tip[:12]
    d.mkdir(parents=True, exist_ok=True)
    t0 = now()
    bg = browser_gate(0, d, tree / "mvpvu", since, files, dict(c, browser_max_specs=c.get("sweep_max_specs", 24)))
    rec = {"tip": tip, "since": since, "s": round(now() - t0), "result": bg, "ts": iso()}
    wj(d / "sweep.json", rec)
    if bg["regressions"] or bg["incomplete"]:
        (CTRL / "land-paused").write_text(json.dumps(rec, indent=1)[:4000])
        recent = [e for e in landings() if e.get("ts", "") >= (st.get("ts") or "")]
        log(f"SWEEP {tip[:10]}: browser regressions {bg['regressions'][:3]} incomplete {bg['incomplete'][:2]}; landing PAUSED "
            f"(control/land-paused); bisect over the {len(recent)} landings since {since[:10]}")
    else:
        wj(STATE / "sweep.json", {"last_sha": tip, "ts": iso(), "s": rec["s"], "specs": len(bg["specs"])})
        log(f"SWEEP {tip[:10]}: browser safety net clean over {len(bg['specs'])} specs ({rec['s']}s)")


def sweep_tick(c):
    if unit_active("mvpvu-wave-sweep"):
        return
    st = rj(STATE / "sweep.json", {}) or {}
    n = sum(1 for e in landings() if e.get("ts", "") > (st.get("ts") or ""))
    if n >= c.get("sweep_every", 10):
        sh("systemd-run", "--user", "--slice=mvpvu-wave.slice", "--unit=mvpvu-wave-sweep", "-p", "MemoryMax=6G", "--collect", "--setenv=DEBT_A=" + str(A),
           "/usr/bin/python3", W / "wave.py", "sweep")
        log(f"sweep: browser safety net started on the tip after {n} landings")


def land_tick(c):
    """Keep up to land_parallel single-branch gates running."""
    if (CTRL / "land-paused").exists():
        return
    try:
        sweep_tick(c)
    except Exception as e:   # noqa: BLE001
        log(f"sweep tick failed: {e!r}"[:300])
    slots = c.get("land_parallel", 3)
    active = [s for s in range(slots) if unit_active(f"mvpvu-wave-land-{s}")]
    free = [s for s in range(slots) if s not in active]
    if not free or mem_mb() < c.get("mem_floor_mb", 4096) + c.get("gate_admission_mb", 2500):
        return
    L = ledger()
    cands = [x for x in land_candidates() if (L.get(x[0]) or {}).get("defers", 0) < 3]
    for s in free:
        if not cands:
            break
        ref, n, wid = cands.pop(0)
        ledger_set(ref, state="inflight", mode="single")
        r = sh("systemd-run", "--user", "--slice=mvpvu-wave.slice", f"--unit=mvpvu-wave-land-{s}", "-p", "MemoryMax=8G", "--collect", "--setenv=DEBT_A=" + str(A),
               f"--setenv=WAVE_LAND_SLOT={s}", "/usr/bin/python3", W / "wave.py", "land", ref)
        if r.returncode:
            ledger_set(ref, state="deferred", why="launch failed")
        else:
            log(f"land {ref}: gating alone in slot {s}")


# ---------------------------------------------------------------------------------------------------------------- metrics
def metrics_now():
    r = sh("python3", A / "debt-campaign/campaign.py", "metrics", timeout=600)
    try:
        return json.loads(r.stdout[r.stdout.index("{"):])["now"]
    except (ValueError, KeyError):
        return {}


KEYS = [("clones", "clones (jscpd)"), ("max_lines", "files over 500 lines"), ("max_lines_per_function", "functions over 120 lines"),
        ("complexity", "complexity > 15"), ("dead_code", "dead code (knip)"), ("type_escapes", "type escapes")]


def cmd_metrics(note=""):
    m = metrics_now()
    if not m:
        return
    row = {"ts": now(), "iso": iso(), "note": note, **{k: m.get(k) for k, _ in KEYS}, "sha": m.get("sha")}
    with open(W / "metrics.jsonl", "a") as f:
        f.write(json.dumps(row) + "\n")
    write_report()


def write_report():
    rows = [json.loads(l) for l in open(W / "metrics.jsonl")] if (W / "metrics.jsonl").exists() else []
    if not rows:
        return
    first, last = rows[0], rows[-1]
    hrs = max((last["ts"] - first["ts"]) / 3600, 1e-6)
    # LLM-phase rate: from the first row noted "start of LLM waves" when present (the mechanical phase is a one-off step)
    llm0 = next((r for r in rows if "LLM" in (r.get("note") or "")), None)
    lines = [f"## Wave mode progress (updated {iso()})", "",
             f"Wave mode started {first['iso']}; {hrs:.2f} h of wall clock so far. Runner: debt-campaign/wave (unit mvpvu-debt-wave).", "",
             "| metric | start | now | target | removed | per hour (all) | per hour (LLM waves) | hours to target at LLM rate |", "|---|---|---|---|---|---|---|---|"]
    for k, label in KEYS:
        s, c, t = first.get(k), last.get(k), TARGET[k]
        if s is None or c is None:
            lines.append(f"| {label} | {s} | {c} | {t} | - | - | - | - |")
            continue
        rate = (s - c) / hrs
        lrate, eta = "-", "-"
        if llm0 and last["ts"] > llm0["ts"] + 600 and llm0.get(k) is not None:
            lh = (last["ts"] - llm0["ts"]) / 3600
            lr = (llm0[k] - c) / lh
            lrate = f"{lr:.1f}"
            eta = "met" if c <= t else (f"{(c - t) / lr:.1f}" if lr > 0 else "no progress yet")
        elif c <= t:
            eta = "met"
        lines.append(f"| {label} | {s} | {c} | <= {t} | {s - c} | {rate:.1f} | {lrate} | {eta} |")
    waves = sorted(STATE.glob("wave-*/status.json"), key=lambda p: int(p.parent.name.split("-")[1]))
    if waves:
        lines += ["", "| wave | phase | workers ok/total | landed | dropped | worker wall (min) | integration (min) |", "|---|---|---|---|---|---|---|"]
        for p in waves:
            st = rj(p, {})
            wd = p.parent
            res = [rj(x, {}) for x in wd.glob("workers/*/result.json")]
            okn = sum(1 for r in res if r.get("status") == "ok")
            ww = (st.get("t_integrate", now()) - st.get("t_launched", now())) / 60 if st.get("t_launched") else 0
            lines.append(f"| {wd.name.split('-')[1]} | {st.get('phase')} | {okn}/{len(res)} | {st.get('landed', '-')} | {','.join(st.get('dropped', []) or []) or '-'} | "
                         f"{ww:.0f} | {st.get('integrate_s', 0) / 60:.0f} |")
    block = "\n".join(lines) + "\n"
    rp = SH / "MORNING-REPORT.md"
    old = rp.read_text() if rp.exists() else ""
    old = re.sub(r"<!-- wave-mode:begin -->.*?<!-- wave-mode:end -->\n*", "", old, flags=re.S)
    rp.write_text(f"<!-- wave-mode:begin -->\n{block}<!-- wave-mode:end -->\n\n" + old)


# ---------------------------------------------------------------------------------------------------------------- loop
def waves():
    out = {}
    for p in STATE.glob("wave-*/status.json"):
        out[int(p.parent.name.split("-")[1])] = rj(p, {})
    return out


def targets_met():
    rows = [json.loads(l) for l in open(W / "metrics.jsonl")] if (W / "metrics.jsonl").exists() else []
    if not rows:
        return False
    last = rows[-1]
    return all(last.get(k) is not None and last[k] <= TARGET[k] for k, _ in KEYS)


def cmd_loop():
    log("loop start")
    while True:
        if (CTRL / "STOP").exists():
            log("control/STOP present; loop exits")
            return
        if targets_met():
            log("all targets met; loop exits")
            return
        c = cfg()
        ws = waves()
        workers = [k for k, s in ws.items() if s.get("phase") == "workers"]
        integrating = [k for k, s in ws.items() if s.get("phase") == "integrating"]
        for k in list(integrating):   # an integration unit that died without finishing: record it, free the slot (branches stay)
            if not unit_active(f"mvpvu-wave-integrate-{k}") and now() - ws[k].get("t_integrate", ws[k].get("t_handoff", now())) > 300:
                st = ws[k]
                st.update(phase="landed", landed=False, note="integration unit ended without a verdict; see logs/wave.log and journal")
                wj(STATE / f"wave-{k}" / "status.json", st)
                log(f"wave {k}: integration unit gone without a verdict", k)
                integrating.remove(k)
        for k, s in ws.items():   # absorbed into a gate that is no longer running without a verdict: integrate it on its own
            if s.get("phase") == "absorbed" and ws.get(s.get("absorbed_into"), {}).get("phase") != "integrating" and \
                    not unit_active(f"mvpvu-wave-integrate-{s.get('absorbed_into')}") and now() - s.get("t_absorbed", 0) > 300:
                s["phase"] = "workers"
                wj(STATE / f"wave-{k}" / "status.json", s)
                log(f"absorbing wave {s.get('absorbed_into')} ended without closing this wave; back to the integration queue", k)
                workers.append(k)
        workers.sort()
        # Refill previously admitted partial waves before planning more work.
        for k in sorted(workers):
            if ws[k].get("queued") and mem_mb() >= c["min_mem_mb"]:
                try:
                    cmd_launch(k)
                    ws[k] = rj(STATE / f"wave-{k}" / "status.json", ws[k])
                except Exception as e:
                    log(f"queued launch failed; retained for retry: {e!r}"[:600], k)
        # 1. merge queue: integrate finished branches continuously (an old-style wave integration still in flight runs to its end)
        if c.get("land_mode") == "single":
            try:
                land_tick(c)
            except Exception as e:   # noqa: BLE001
                log(f"land tick failed: {e!r}"[:500])
        if c.get("queue", True):
            try:
                if c.get("land_mode") != "single":
                    queue_tick(c)
            except Exception as e:   # noqa: BLE001
                log(f"queue tick failed: {e!r}"[:500])
            for k in sorted(workers):   # a wave whose batches are all resolved is done
                L = ledger()
                res = [(f"{k}/{b['id']}", rj(STATE / f"wave-{k}" / "workers" / b["id"] / "result.json", {}) or {})
                       for b in (rj(STATE / f"wave-{k}" / "plan.json", {}) or {}).get("batches", [])]
                if res and not any(unit_active(f"mvpvu-wave-{k}-{ref.split('/')[1]}") for ref, _ in res) and all(
                        r.get("status") in FINAL_BAD or (L.get(ref) or {}).get("state") in ("landed", "dropped") or
                        ((L.get(ref) or {}).get("state") == "deferred" and (L.get(ref) or {}).get("defers", 0) >= 2) for ref, r in res):
                    st = ws[k]
                    st.update(phase="landed", landed=any((L.get(ref) or {}).get("state") == "landed" for ref, _ in res), t_done=now())
                    wj(STATE / f"wave-{k}" / "status.json", st)
                    workers.remove(k)
        for k in (sorted(workers) if not c.get("queue", True) else []):
            if ws[k].get("queued") or any(unit_active(u) for u in ws[k].get("units", [])) or integrating:
                break
            base = (rj(STATE / f"wave-{k}" / "plan.json", {}) or {}).get("base")
            if base and git("merge-base", "--is-ancestor", base, MAIN).returncode != 0:
                # Do not strand completed workers while the mechanical base is being gated.
                mech = rev("debt/wave-mech")
                if mech and git("merge-base", "--is-ancestor", base, mech).returncode == 0:
                    st = ws[k]
                    if not st.get("waiting_for_mechanical_base"):
                        st["waiting_for_mechanical_base"] = base
                        wj(STATE / f"wave-{k}" / "status.json", st)
                        log(f"waiting for mechanical base {base[:10]} to land; worker branches retained", k)
                    break
                # its workers branched from a commit that has not landed: wait while a lower wave may still land it, else strand it
                if any(j < k and ws[j].get("phase") in ("workers", "integrating", "planned") for j in ws):
                    break
                st = ws[k]
                st.update(phase="stranded", note=f"base {base[:10]} never landed on {MAIN}; branches kept")
                wj(STATE / f"wave-{k}" / "status.json", st)
                log(f"wave {k} stranded: its base did not land", k)
                continue
            if True:
                st = ws[k]
                st["phase"] = "integrating"
                st["t_handoff"] = now()
                wj(STATE / f"wave-{k}" / "status.json", st)
                admitted = sh("systemd-run", "--user", "--slice=mvpvu-wave.slice", f"--unit=mvpvu-wave-integrate-{k}", "-p", "MemoryMax=9G", "--collect",
                   "--setenv=DEBT_A=" + str(A), "/usr/bin/python3", W / "wave.py", "integrate", str(k))
                if admitted.returncode:
                    st["phase"] = "workers"
                    wj(STATE / f"wave-{k}" / "status.json", st)
                    log(f"integration launch failed; will retry: {admitted.stderr[-300:]}", k)
                    break
                log(f"started integration unit for wave {k}", k)
                integrating.append(k)
                workers.remove(k)
                break
        # 2. Refill spare worker slots with a file-disjoint wave when memory allows. At most
        #    `max_pending` waves may wait unintegrated; a new wave branches from the base of the newest pending one (its files are
        #    disjoint from every pending wave's), so it merges cleanly once those land.
        running = active_worker_count()
        pending = sorted(workers + integrating)
        spare = c["workers"] - running
        if spare >= c.get("refill_min_free", min(4, c["workers"])) and len([k for k in pending if k in workers]) < c.get("max_pending", 2) and (c["overlap"] or not integrating) and mem_mb() >= c["min_mem_mb"]:
            n = max(ws) + 1 if ws else 1
            quota_hits = sum(1 for k in ws for r in (STATE / f"wave-{k}").glob("workers/*/result.json") if rj(r, {}).get("status") == "quota")
            if quota_hits and (CTRL / "quota-backoff").exists() and now() - (CTRL / "quota-backoff").stat().st_mtime < 1800:
                pass
            else:
                try:
                    pbase = (rj(STATE / f"wave-{pending[-1]}" / "plan.json", {}) or {}).get("base") if pending else None
                    if pbase and git("merge-base", "--is-ancestor", rev(MAIN), pbase).returncode != 0:
                        pbase = None   # the pending wave's base is behind debt/main (it landed something since): use the tip
                    planned = sorted(k for k, s in ws.items() if s.get("phase") == "planned")
                    if planned:
                        n = planned[0]
                    plan = rj(STATE / f"wave-{n}" / "plan.json") if planned else cmd_plan(n, base=pbase)
                    if plan["batches"]:
                        cmd_launch(n)
                    else:
                        log("nothing to plan (all candidate files held or skipped)", n)
                        wj(STATE / f"wave-{n}" / "status.json", {"phase": "landed", "landed": False, "note": "empty plan"})
                except Exception as e:   # noqa: BLE001
                    log(f"plan/launch failed: {e!r}"[:600], n)
        time.sleep(max(1, c["poll_s"]))


def cmd_memguard():
    """Wave memory guard: below mem_guard_mb (3 GB) MemAvailable, stop the NEWEST wave worker (never a gate, landing, sweep or
    integration) and put its batch back in the queue without charging it; checks every 2 s."""
    log("memguard start")
    while True:
        try:
            if mem_mb() < cfg().get("mem_guard_mb", 3000):
                r = sh("systemctl", "--user", "list-units", "--no-legend", "--plain", "--state=active", "mvpvu-wave-*-w*.service")
                units = [l.split()[0] for l in r.stdout.splitlines() if re.match(r"mvpvu-wave-\d+-w\d+\.service", l.split()[0] if l.split() else "")]
                if units:
                    ts = {u: int(sh("systemctl", "--user", "show", u, "-p", "ActiveEnterTimestampMonotonic", "--value").stdout.strip() or 0) for u in units}
                    u = max(units, key=lambda x: ts[x])
                    sh("systemctl", "--user", "stop", u)
                    m = re.match(r"mvpvu-wave-(\d+)-(w\d+)\.service", u)
                    rp = STATE / f"wave-{m.group(1)}" / "workers" / m.group(2) / "result.json"
                    res = rj(rp, {}) or {}
                    res.update(status="running", note=f"stopped by the wave memguard at {mem_mb()} MB; requeued, not charged")
                    wj(rp, res)
                    st = rj(STATE / f"wave-{m.group(1)}" / "status.json", {}) or {}
                    st.setdefault("queued", [])
                    if m.group(2) not in st["queued"]:
                        st["queued"].append(m.group(2))
                    wj(STATE / f"wave-{m.group(1)}" / "status.json", st)
                    log(f"memguard: MemAvailable below {cfg().get('mem_guard_mb', 3000)} MB; stopped newest worker {u} (requeued)")
                    time.sleep(15)
                    continue
        except Exception as e:   # noqa: BLE001
            print("memguard:", e, file=sys.stderr)
        time.sleep(2)


def cmd_status():
    for k, s in sorted(waves().items()):
        res = [rj(x, {}) for x in (STATE / f"wave-{k}").glob("workers/*/result.json")]
        cnt = collections.Counter(r.get("status") for r in res)
        print(f"wave {k}: {s.get('phase')} landed={s.get('landed', '-')} workers={dict(cnt)}")
    print(f"MemAvailable {mem_mb()} MB")


def main(argv):
    if not argv:
        print(__doc__)
        return 2
    cmd = argv[0]
    if cmd == "plan":
        cmd_plan(int(argv[1]), int(argv[argv.index("--workers") + 1]) if "--workers" in argv else None,
                 argv[argv.index("--base") + 1] if "--base" in argv else None)
    elif cmd == "launch":
        cmd_launch(int(argv[1]))
    elif cmd == "worker":
        cmd_worker(int(argv[1]), argv[2])
    elif cmd == "memguard":
        cmd_memguard()
    elif cmd == "sweep":
        cmd_sweep()
    elif cmd == "land":
        cmd_land(argv[1])
    elif cmd == "qintegrate":
        cmd_qintegrate(argv[1])
    elif cmd == "integrate":
        cmd_integrate(int(argv[1]))
    elif cmd == "metrics":
        cmd_metrics(argv[argv.index("--note") + 1] if "--note" in argv else "")
    elif cmd == "report":
        write_report()
    elif cmd == "loop":
        cmd_loop()
    elif cmd == "status":
        cmd_status()
    elif cmd == "tsc-slot":
        return cmd_tsc_slot(argv[1])
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]) or 0)
