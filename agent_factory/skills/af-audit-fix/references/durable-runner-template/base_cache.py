#!/usr/bin/env python3
"""Base-result cache for the debt campaign (row 137, 2026-12-03 speed-up; template: set DEBT_A / DEBT_CAMPAIGN_DIR / BASE_CACHE_FINGERPRINT_CMD). Imported by campaign.py (`campaign.py base-results`, `lane.sh base-results`).

Every cleanup chunk and every area gate used to run the safety-net specs / unit tests on the UNCHANGED base, then on the candidate. The base
does not change between gates, so its results are stored once per (debt/main sha, kind, spec file, spec content, fixture fingerprint) in
$A/debt-campaign/base-cache/ and reused. A gate asks for the specs it needs; the helper returns the cached ones and runs ONLY the missing
ones on the base (served on the turn's lane for Playwright), stores them, and writes one merged {test id: status} file for gate_compare.py.

  campaign.py base-results --kind playwright --sha SHA --specs e2e/safety-net/specs/public/ e2e/.../x.spec.ts --lane N --out base.json
  campaign.py base-results --kind vitest --sha SHA --workspace apps/web --specs src/a.test.ts src/b/ --out base-web.json
  options: --lookup-only (report hits/misses, run nothing)  --no-cache (run everything live; for gate_compare's one base rerun, never cached)
           --tree T (default: lane.sh base-tree SHA)  --item ID (for the log)

Key parts: kind-specific FINGERPRINT (playwright: the lane fixture kit fingerprint + the base tree's e2e/safety-net support, config and
baselines; vitest: the lockfile + vitest config) so a changed fixture kit or harness never reuses old results; the exact sha, so debt/main
moving is an invalidation by construction (old sha directories are pruned after PRUNE_H hours). Hit/miss counts go to campaign.log and
base-cache/stats.jsonl. OUT.meta.json records provenance ("cache", "mixed" or "live"); gate_compare.py refuses a cache-sourced
--base-rerun, because a differing test's rerun must be live on both trees.
Exit: 0 all results available (OUT written); 3 specs missing and no lane given/available (hits listed); 1 run failed (nothing cached from it)."""
import argparse, hashlib, json, os, re, subprocess, sys, time
from pathlib import Path

A = Path(os.environ.get("DEBT_A") or os.environ.get("AUDIT_RUNNER_ROOT") or ".")        # the runner root
C = Path(os.environ.get("DEBT_CAMPAIGN_DIR") or A / "debt-campaign")   # where lane.sh and gate_compare.py live
CACHE = C / "base-cache"
PRUNE_H = 12
RUN_TIMEOUT_S = 2700


def sha256(b):
    return hashlib.sha256(b if isinstance(b, bytes) else b.encode()).hexdigest()


def file_hash(p):
    try:
        return sha256(Path(p).read_bytes())
    except OSError:
        return "absent"


def tree_hash(root, rels):
    """Hash of every file under the given relative paths (files or directories) of root, by relative name and content."""
    h = hashlib.sha256()
    for rel in rels:
        p = Path(root) / rel
        files = [p] if p.is_file() else sorted(x for x in p.rglob("*") if x.is_file() and "node_modules" not in x.parts and "results" not in x.parts) if p.is_dir() else []
        for f in files:
            h.update(str(f.relative_to(root)).encode()); h.update(file_hash(f).encode())
    return h.hexdigest()


def kit_fingerprint():
    """What the lane fixtures are provisioned FROM. Set BASE_CACHE_FINGERPRINT_CMD to a shell command that prints it (default: the audit
    runner's lib.sh kit_fingerprint); a changed kit must change this value, or the cache would reuse results taken on other fixtures."""
    cmd = os.environ.get("BASE_CACHE_FINGERPRINT_CMD") or f". {A}/bin/lib.sh; kit_fingerprint"
    r = subprocess.run(["bash", "-c", cmd], capture_output=True, text=True, timeout=60)
    return r.stdout.strip() or "nokit"


def fingerprint(kind, tree, workspace=""):
    mv = Path(tree) / "mvpvu"
    if kind == "playwright":
        return sha256("|".join([kit_fingerprint(), tree_hash(mv, ["e2e/safety-net/support", "e2e/safety-net/playwright.config.ts", "e2e/safety-net/baselines",
                                                                   "e2e/fixtures"])]))[:16]
    return sha256("|".join([file_hash(mv / "package-lock.json"), tree_hash(mv / workspace, ["vitest.config.ts", "vitest.config.js", "package.json"])]))[:16]


def expand_specs(kind, tree, workspace, specs):
    """Specs may be files or directories (relative to mvpvu/, or to mvpvu/<workspace> for vitest); returns sorted files relative to the same base."""
    base = Path(tree) / "mvpvu" / (workspace if kind == "vitest" else "")
    pat = re.compile(r"\.(spec|test|itest)\.[cm]?tsx?$")
    out = []
    for s in specs:
        p = base / s
        if p.is_dir():
            out += [str(x.relative_to(base)) for x in sorted(p.rglob("*")) if x.is_file() and pat.search(x.name) and "node_modules" not in x.parts]
        elif p.is_file():
            out.append(str(Path(s)))
        else:
            out.append(str(Path(s)))      # absent in the base tree: reported as missing evidence, never cached
    return sorted(dict.fromkeys(out))


def entry_path(sha, kind, fp, workspace, spec):
    return CACHE / sha[:12] / kind / fp / (sha256(workspace + "/" + spec)[:10] + "-" + Path(spec).name + ".json")


def lookup(sha, kind, fp, workspace, spec, spec_sha):
    p = entry_path(sha, kind, fp, workspace, spec)
    try:
        d = json.loads(p.read_text())
    except (OSError, ValueError):
        return None
    return d if d.get("spec_sha") == spec_sha and d.get("fp") == fp and d.get("sha") == sha else None


def store(sha, kind, fp, workspace, spec, spec_sha, results):
    p = entry_path(sha, kind, fp, workspace, spec)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps({"sha": sha, "kind": kind, "fp": fp, "workspace": workspace, "spec": spec, "spec_sha": spec_sha, "ts": time.time(), "results": results}, indent=1))
    os.replace(tmp, p)


def prune(current_main, log):
    """Invalidate by age: results of an sha other than the current debt/main and older than PRUNE_H hours are removed (regenerable cache only)."""
    if not CACHE.is_dir():
        return
    cur = (CACHE / "current.json")
    try:
        prev = json.loads(cur.read_text())
    except (OSError, ValueError):
        prev = {}
    if current_main and prev.get("debt_main") not in (None, current_main):
        log(f"base-cache: debt/main moved {str(prev.get('debt_main'))[:12]} -> {current_main[:12]}: results for the old sha are no longer used (exact-sha keys)")
    if current_main:
        cur.write_text(json.dumps({"debt_main": current_main, "ts": time.time()}))
    for d in CACHE.iterdir():
        if d.is_dir() and not current_main.startswith(d.name) and time.time() - d.stat().st_mtime > PRUNE_H * 3600:
            subprocess.run(["rm", "-rf", str(d)], timeout=120)


def group_by_file(results):
    out = {}
    for tid, status in results.items():
        out.setdefault(tid.split("::")[0], {})[tid] = status
    return out


# ---- the live runners (replaced by stubs in the tests) --------------------------------------------------------------------------
def run_playwright(tree, specs, lane, log, item):
    """Serve `tree` on the lane (lane.sh up: production-build web mode, fresh fixtures preflight) and run exactly `specs`; returns {test id: status}."""
    import gate_compare
    env = dict(os.environ, DEBT_ITEM=item or os.environ.get("DEBT_ITEM", ""))
    if not env["DEBT_ITEM"]:
        env.pop("DEBT_ITEM")
    r = subprocess.run(["bash", str(C / "lane.sh"), "up", str(lane), str(tree)], capture_output=True, text=True, timeout=1800, env=env)
    if r.returncode != 0:
        log(f"base-cache: lane {lane} up for the base failed: {(r.stderr or r.stdout)[-300:]}")
        return None
    envtxt = subprocess.run(["bash", str(C / "lane.sh"), "env", str(lane)], capture_output=True, text=True, timeout=60, env=env).stdout
    run_id = f"basecache-{int(time.time())}"
    rep = Path(tree) / "mvpvu/e2e/safety-net/results" / run_id / "report.json"
    cmd = f'{envtxt}\ncd {tree}/mvpvu && export MVPVU_SAFETY_RUN={run_id} && node_modules/.bin/playwright test --config e2e/safety-net/playwright.config.ts ' + " ".join(specs)
    r = subprocess.run(["bash", "-c", cmd], capture_output=True, text=True, timeout=RUN_TIMEOUT_S)
    log(f"base-cache: playwright base run rc={r.returncode} for {len(specs)} spec file(s)")
    if not rep.exists():
        log("base-cache: no report.json from the base run; nothing cached")
        return None
    return gate_compare.load(str(rep))


def run_vitest(tree, workspace, specs, log):
    import gate_compare
    out = Path(tree) / "mvpvu" / workspace / f".basecache-{int(time.time())}.json"
    cmd = f"cd {tree}/mvpvu/{workspace} && node_modules/.bin/vitest run --reporter=json --outputFile={out} " + " ".join(specs)
    if not (Path(tree) / "mvpvu" / workspace / "node_modules/.bin/vitest").exists():
        cmd = cmd.replace("node_modules/.bin/vitest", "../../node_modules/.bin/vitest")
    r = subprocess.run(["bash", "-c", cmd], capture_output=True, text=True, timeout=RUN_TIMEOUT_S)
    log(f"base-cache: vitest base run rc={r.returncode} for {len(specs)} file(s)")
    if not out.exists():
        return None
    try:
        return gate_compare.load(str(out))
    finally:
        out.unlink(missing_ok=True)


# ---- main -----------------------------------------------------------------------------------------------------------------------
def resolve(a, log, runner=None):
    """Returns (exit code, summary dict). `runner(kind, tree, workspace, specs, lane)` -> {test id: status} | None overrides the live runners."""
    sys.path.insert(0, str(C))
    sha = subprocess.run(["git", "-C", str(A / "repo.git"), "rev-parse", "--verify", "-q", a.sha + "^{commit}"], capture_output=True, text=True).stdout.strip()
    if not sha:
        print(f"unknown commit {a.sha}", file=sys.stderr)
        return 1, {}
    main_sha = subprocess.run(["git", "-C", str(A / "repo.git"), "rev-parse", "debt/main"], capture_output=True, text=True).stdout.strip()
    prune(main_sha, log)
    tree = a.tree or subprocess.run(["bash", str(C / "lane.sh"), "base-tree", sha], capture_output=True, text=True, timeout=600).stdout.strip().splitlines()[-1]
    ws = a.workspace or ""
    fp = fingerprint(a.kind, tree, ws)
    files = expand_specs(a.kind, tree, ws, a.specs)
    base_dir = Path(tree) / "mvpvu" / (ws if a.kind == "vitest" else "")
    hits, misses, merged = [], [], {}
    spec_sha = {f: file_hash(base_dir / f) for f in files}
    for f in files:
        e = None if (a.no_cache or spec_sha[f] == "absent") else lookup(sha, a.kind, fp, ws, f, spec_sha[f])
        if e is not None:
            hits.append(f); merged.update(e["results"])
        else:
            misses.append(f)
    summary = {"sha": sha, "kind": a.kind, "fingerprint": fp, "specs": len(files), "hits": len(hits), "misses": len(misses), "missing_files": misses,
               "source": "live" if a.no_cache else ("cache" if not misses else ("mixed" if hits else "live"))}
    ran = None
    if misses and not a.lookup_only:
        present = [f for f in misses if spec_sha[f] != "absent"]
        if a.kind == "playwright" and not a.lane:
            log(f"base-cache: {a.item or '-'} sha={sha[:12]} {a.kind}: hit {len(hits)} miss {len(misses)}; no --lane given, missing specs not run")
            summary["note"] = "missing specs need --lane N"
            print(json.dumps(summary, indent=1))
            return 3, summary
        if present:
            ran = runner(a.kind, tree, ws, present, a.lane) if runner else (
                run_playwright(tree, present, a.lane, log, a.item) if a.kind == "playwright" else run_vitest(tree, ws, present, log))
            if ran is None:
                print(json.dumps(summary, indent=1))
                return 1, summary
            by = group_by_file(ran)
            for f in present:
                got = by.get(f)
                if got is None:
                    got = {}
                    for k, v in by.items():       # reporters spell the file relative to mvpvu/ or the workspace: match by suffix
                        if k.endswith(f) or f.endswith(k):
                            got.update(v)
                if not a.no_cache:
                    store(sha, a.kind, fp, ws, f, spec_sha[f], got)
                merged.update(got)
            summary["ran_missing"] = len(present)
    summary["complete"] = not ([f for f in misses if spec_sha[f] == "absent"]) and (ran is not None or not misses)
    log(f"base-cache: {a.item or '-'} sha={sha[:12]} {a.kind} fp={fp[:8]}: hit {len(hits)} miss {len(misses)} of {len(files)} spec file(s)"
        + (f"; ran the {len(misses)} missing on the base" if ran is not None else "") + (" (live, cache bypassed)" if a.no_cache else ""))
    CACHE.mkdir(parents=True, exist_ok=True)
    with open(CACHE / "stats.jsonl", "a") as fh:
        fh.write(json.dumps({"ts": time.time(), "item": a.item, "sha": sha[:12], "kind": a.kind, "hits": len(hits), "misses": len(misses), "specs": len(files),
                             "live": bool(a.no_cache)}) + "\n")
    if a.out and not a.lookup_only:
        Path(a.out).write_text(json.dumps(merged, indent=1))
        Path(str(a.out) + ".meta.json").write_text(json.dumps({**summary, "source": summary["source"], "ts": time.time()}, indent=1))
    print(json.dumps({k: v for k, v in summary.items() if k != "missing_files"} | {"missing_files": misses[:30]}, indent=1))
    return 0, summary


def build_parser(ap):
    ap.add_argument("--kind", choices=["playwright", "vitest"], required=True)
    ap.add_argument("--sha", required=True, help="the base commit (debt/main sha the candidate branched from, or the merged-in debt/main tip)")
    ap.add_argument("--specs", nargs="+", required=True)
    ap.add_argument("--workspace", default="", help="vitest: the workspace (apps/web, apps/api, apps/worker, packages/x) the spec paths are relative to")
    ap.add_argument("--lane"); ap.add_argument("--tree"); ap.add_argument("--out"); ap.add_argument("--item", default=os.environ.get("DEBT_ITEM", ""))
    ap.add_argument("--lookup-only", action="store_true"); ap.add_argument("--no-cache", action="store_true")
    return ap
