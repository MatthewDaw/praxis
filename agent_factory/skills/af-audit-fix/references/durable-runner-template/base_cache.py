#!/usr/bin/env python3
"""Base-result cache for the debt campaign (rows 137-139, 2026-12-03 speed-up; template: set DEBT_A / DEBT_CAMPAIGN_DIR / BASE_CACHE_FINGERPRINT_CMD, and for a project whose npm
project is below the repo root BASE_CACHE_PROJECT_SUBDIR, plus BASE_CACHE_PW_DIR (default e2e/safety-net) and BASE_CACHE_RUN_ENV (default BASE_CACHE_RUN)). Imported by campaign.py (`campaign.py base-results`, `lane.sh base-results`).

Every cleanup chunk and every area gate used to run the safety-net specs / unit tests on the UNCHANGED base, then on the candidate. The base
does not change between gates, so its results are stored once per (debt/main sha, kind, spec file, spec content, fixture fingerprint) in
$A/debt-campaign/base-cache/ and reused. A gate asks for the specs it needs; the helper returns the cached ones and runs ONLY the missing
ones on the base (served on the turn's lane for Playwright), stores them, and writes one merged {test id: status} file for gate_compare.py.

  campaign.py base-results --kind playwright --sha SHA --specs e2e/safety-net/specs/public/ e2e/.../x.spec.ts --lane N --out base.json
  campaign.py base-results --kind vitest --sha SHA --workspace apps/web --specs src/a.test.ts src/b/ --out base-web.json
  options: --lookup-only (report hits/misses, run nothing)  --no-cache (run everything live; for gate_compare's one base rerun, never cached)
           --tree T (default: lane.sh base-tree SHA)  --item ID (for the log)

Browser misses run in serial batches of 12 files after ONE lane preparation. Each completed batch is cached and checkpointed before
the next starts; timeout/runner failure retains earlier files but marks the combined receipt incomplete. --no-cache stays one live run.
Key parts: kind-specific FINGERPRINT (playwright: the lane fixture kit fingerprint + the base tree's e2e/safety-net support, config and
baselines; vitest: the lockfile + vitest config) so a changed fixture kit or harness never reuses old results; the exact sha, so debt/main
moving is an invalidation by construction (old sha directories are pruned after PRUNE_H hours). Hit/miss counts go to campaign.log and
base-cache/stats.jsonl. OUT.meta.json records provenance ("cache", "mixed" or "live"); gate_compare.py refuses a cache-sourced
--base-rerun, because a differing test's rerun must be live on both trees.
Exit: 0 all results available (OUT written); 3 specs missing and no lane given/available (hits listed); 1 run failed (nothing cached from it)."""
import argparse, hashlib, json, os, re, shlex, signal, subprocess, sys, time, uuid
from pathlib import Path

A = Path(os.environ.get("DEBT_A") or os.environ.get("AUDIT_RUNNER_ROOT") or ".")        # the runner root
C = Path(os.environ.get("DEBT_CAMPAIGN_DIR") or A / "debt-campaign")   # where lane.sh and gate_compare.py live
PROJ = os.environ.get("BASE_CACHE_PROJECT_SUBDIR", "")   # npm project directory below the tree root ("" = the root itself)
PW = os.environ.get("BASE_CACHE_PW_DIR", "e2e/safety-net")   # browser-suite directory inside the npm project
RUN_ENV = os.environ.get("BASE_CACHE_RUN_ENV", "BASE_CACHE_RUN")   # env var the browser config reads to name its results directory
CACHE = C / "base-cache"
PRUNE_H = 12
RUN_TIMEOUT_S = 2700
PLAYWRIGHT_BATCH_FILES = 12  # bounded receipts; a later timeout must not erase earlier completed files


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
    mv = Path(tree) / PROJ
    if kind == "playwright":
        return sha256("|".join([kit_fingerprint(), tree_hash(mv, [PW + "/support", PW + "/playwright.config.ts", PW + "/baselines",
                                                                   "e2e/fixtures"])]))[:16]
    return sha256("|".join([file_hash(mv / "package-lock.json"), tree_hash(mv / workspace, ["vitest.config.ts", "vitest.config.js", "package.json"])]))[:16]


def expand_specs(kind, tree, workspace, specs):
    """Specs may be files or directories (relative to the npm project, or to <project>/<workspace> for vitest); returns sorted files relative to the same base."""
    base = Path(tree) / PROJ / (workspace if kind == "vitest" else "")
    pat = re.compile(r"\.(spec|test|itest)\.[cm]?tsx?$")
    out = []
    for s in specs:
        p = base / s
        if p.is_dir():
            found = [str(x.relative_to(base)) for x in sorted(p.rglob("*")) if x.is_file() and pat.search(x.name) and "node_modules" not in x.parts]
            out += found or [str(Path(s))]  # an empty selector is invalid, never an empty/full-suite success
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
    return d if d.get("spec_sha") == spec_sha and d.get("fp") == fp and d.get("sha") == sha and d.get("results") else None


def verified_completed_entry(sha, kind, fp, workspace, spec, spec_sha, expected_ids):
    """Read one atomic native cache entry, sealing exact complete per-file identities."""
    p = entry_path(sha, kind, fp, workspace, spec)
    try:
        raw = p.read_bytes(); data = json.loads(raw)
    except (OSError, ValueError):
        return None
    identity = dict(sha=sha, kind=kind, fp=fp, workspace=workspace, spec=spec, spec_sha=spec_sha)
    results = data.get("results")
    statuses = {"passed", "expected", "failed", "timedout", "unexpected", "error", "skipped", "pending", "todo", "disabled"}
    if (any(data.get(k) != v for k, v in identity.items()) or not isinstance(results, dict)
            or not expected_ids or set(results) != set(expected_ids)
            or any(not isinstance(v, str) or v not in statuses for v in results.values())
            or type(data.get("ts")) not in (int, float)):
        return None
    return data, dict(path=str(p), sha256=sha256(raw), **identity, ts=data["ts"], identities=sorted(results), entry_json=raw.decode("utf-8"))


def store(sha, kind, fp, workspace, spec, spec_sha, results):
    p = entry_path(sha, kind, fp, workspace, spec)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + "." + uuid.uuid4().hex + ".tmp")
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


def candidate_batches(files, present, size, groups=None):
    """Optional complete disjoint scheduling groups never change selection."""
    if groups is None:
        groups = [files]
    if not isinstance(groups, list) or any(not isinstance(group, list) for group in groups):
        raise ValueError("batch scheduling groups must be lists")
    flat = [f for group in groups for f in group]
    if (not groups
            or len(flat) != len(set(flat)) or set(flat) != set(files)
            or len(present) != len(set(present)) or not set(present) <= set(files)
            or type(size) is not int or size < 1):
        raise ValueError("batch scheduling must preserve every selected file exactly once")
    missing = set(present)
    batches = []
    for group in groups:
        pending = [f for f in group if f in missing]
        batches.extend(pending[i:i + size] for i in range(0, len(pending), size))
    return batches


# ---- the live runners (replaced by stubs in the tests) --------------------------------------------------------------------------
def run_playwright(tree, specs, lane, log, item, prepare=True, *, workers=1, readonly_authority=None, source_sha=None):
    """Serve `tree` on the lane (lane.sh up: production-build web mode, fresh fixtures preflight) and run exactly `specs`; returns {test id: status}."""
    import gate_compare
    env = dict(os.environ, DEBT_ITEM=item or os.environ.get("DEBT_ITEM", ""))
    if not env["DEBT_ITEM"]:
        env.pop("DEBT_ITEM")
    if prepare:
        r = subprocess.run(["bash", str(C / "lane.sh"), "up", str(lane), str(tree)], capture_output=True, text=True, timeout=1800, env=env)
        if r.returncode != 0:
            log(f"base-cache: lane {lane} up for the base failed: {(r.stderr or r.stdout)[-300:]}")
            return None
    admission = subprocess.run(["bash", str(C / "lane.sh"), "env", str(lane)], capture_output=True, text=True, timeout=60, env=env)
    if admission.returncode != 0 or not admission.stdout.strip():
        log(f"base-cache: lane {lane} environment admission failed (rc={admission.returncode}); no browser launched")
        return None
    envtxt = admission.stdout
    parallel_flag = ""
    if workers != 1:
        if workers != 2 or readonly_authority is None or source_sha is None:
            log("base-cache: invalid readonly worker admission; no browser launched")
            return None
        import readonly_parallel
        if not readonly_parallel.authorized(A, tree, source_sha, [str(Path(PROJ)/f) for f in specs], readonly_authority):
            log("base-cache: readonly worker source/selection admission refused; no browser launched")
            return None
        available = int(next(row.split()[1] for row in Path("/proc/meminfo").read_text().splitlines() if row.startswith("MemAvailable:"))) // 1024
        if available < 6500:
            log("base-cache: readonly worker host memory floor refused; no browser launched")
            return None
        parallel_flag = " --workers=2"
        log("base-cache: exact-source readonly workers=2 admitted for " + str(len(specs)) + " files")
    run_id = f"basecache-{int(time.time())}-{uuid.uuid4().hex[:8]}"
    rep = Path(tree) / PROJ / PW / "results" / run_id / "report.json"
    cmd = f'{envtxt}\ncd {shlex.quote(str(Path(tree) / PROJ))} && export {RUN_ENV}={run_id} && exec node_modules/.bin/playwright test --config {PW}/playwright.config.ts ' + shlex.join(specs) + parallel_flag
    rep.parent.mkdir(parents=True, exist_ok=True)
    # Keep progress even if the parent gate is killed. A timeout terminates the
    # whole browser process group before the lane can be reused by a continuation.
    with (rep.parent / "runner.log").open("w") as output:
        proc = subprocess.Popen(["bash", "-c", cmd], stdout=output, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            rc = proc.wait(timeout=RUN_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGTERM)
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait()
            log(f"base-cache: browser batch timed out; earlier completed batches retained; log {rep.parent / 'runner.log'}")
            return None
    log(f"base-cache: playwright base run rc={rc} for {len(specs)} spec file(s); report {rep}")
    if not rep.exists():
        log("base-cache: no report.json from the base run; nothing cached")
        return None
    return gate_compare.load(str(rep))


def write_receipt(out, merged, summary):
    """Incomplete checkpoints are useful evidence, never a passing gate."""
    if not out:
        return
    data = dict(merged)
    if not summary.get("complete"):
        data["(report errors)"] = "error"
    for path, value in ((Path(out), data), (Path(str(out) + ".meta.json"), {**summary, "ts": time.time()})):
        tmp = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
        tmp.write_text(json.dumps(value, indent=1))
        os.replace(tmp, path)


def run_vitest(tree, workspace, specs, log):
    import gate_compare
    out = Path(tree) / PROJ / workspace / f".basecache-{int(time.time())}.json"
    cmd = f"cd {Path(tree) / PROJ / workspace} && node_modules/.bin/vitest run --reporter=json --outputFile={out} " + " ".join(specs)
    if not (Path(tree) / PROJ / workspace / "node_modules/.bin/vitest").exists():
        cmd = cmd.replace("node_modules/.bin/vitest", "../../node_modules/.bin/vitest")
    # Campaign gates need every selected test even when the unchanged base is red.
    # Explicit here as well as job.sh: direct callers must not inherit feedback bail.
    r = subprocess.run(["bash", "-c", cmd], capture_output=True, text=True, timeout=RUN_TIMEOUT_S,
                       env=dict(os.environ, TEST_FULL_CENSUS="1"))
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
    if not getattr(a, "preserve_cache", False):
        prune(main_sha, log)
    tree = a.tree
    if not tree:
        r = subprocess.run(["bash", str(C / "lane.sh"), "base-tree", sha], capture_output=True, text=True, timeout=900)
        if r.returncode != 0 or not r.stdout.strip():
            log(f"base-cache: could not prepare the base tree for {sha[:12]}: {(r.stderr or r.stdout).strip()[-300:]}")
            print(f"base tree unavailable (lane.sh base-tree failed): {(r.stderr or r.stdout).strip()[-300:]}", file=sys.stderr)
            return 1, {}
        tree = r.stdout.strip().splitlines()[-1]
    ws = a.workspace or ""
    files = expand_specs(a.kind, tree, ws, a.specs)
    base_dir = Path(tree) / PROJ / (ws if a.kind == "vitest" else "")
    # Validate the entire selection BEFORE fingerprinting fixtures or running any tests.
    # A misspelled file must not spend minutes running the valid part and report success.
    invalid = [f for f in files if not (base_dir / f).is_file()]
    if not files or invalid:
        summary = {"sha": sha, "kind": a.kind, "specs": len(files), "complete": False,
                   "invalid_files": invalid, "note": "select existing test files or nonempty directories; no tests run"}
        log(f"base-cache: invalid selection: {invalid or 'no selected tests'}; no tests run")
        if a.out and not a.lookup_only:
            # Replace any stale receipt at the requested output with explicit invalid evidence.
            Path(a.out).write_text(json.dumps({"(report errors)": "error"}))
            Path(str(a.out) + ".meta.json").write_text(json.dumps({**summary, "source": "invalid", "ts": time.time()}, indent=1))
        print(json.dumps(summary, indent=1))
        return 1, summary
    fp = fingerprint(a.kind, tree, ws)
    hits, misses, merged = [], [], {}
    refresh = bool(getattr(a, "refresh_cache_per_batch", False)) and not a.no_cache
    expected_file_ids = getattr(a, "expected_file_ids", {})
    provenance = {}
    if refresh and (a.kind != "playwright" or set(expected_file_ids) != set(files)):
        raise ValueError("cache refresh requires exact frozen browser identities for every file")
    spec_sha = {f: file_hash(base_dir / f) for f in files}
    for f in files:
        e = None if (a.no_cache or spec_sha[f] == "absent") else lookup(sha, a.kind, fp, ws, f, spec_sha[f])
        if refresh:
            verified = verified_completed_entry(sha, a.kind, fp, ws, f, spec_sha[f], expected_file_ids[f])
            e = verified[0] if verified else None
            if verified: provenance[f] = verified[1]
        if e is not None:
            hits.append(f); merged.update(e["results"])
        else:
            misses.append(f)
    summary = {"sha": sha, "kind": a.kind, "fingerprint": fp, "specs": len(files), "hits": len(hits), "misses": len(misses), "missing_files": misses,
               "source": "live" if a.no_cache else ("cache" if not misses else ("mixed" if hits else "live"))}
    ran = None
    runner_failed = False
    if misses and not a.lookup_only:
        present = [f for f in misses if spec_sha[f] != "absent"]
        if a.kind == "playwright" and not a.lane:
            log(f"base-cache: {a.item or '-'} sha={sha[:12]} {a.kind}: hit {len(hits)} miss {len(misses)}; no --lane given, missing specs not run")
            summary["note"] = "missing specs need --lane N"
            summary["complete"] = False
            write_receipt(a.out, merged, summary)
            print(json.dumps(summary, indent=1))
            return 3, summary
        if present:
            # One lane preparation, multiple independently complete reports. File
            # order is preserved and flow specs remain serial on the same lane.
            size = PLAYWRIGHT_BATCH_FILES if a.kind == "playwright" and not a.no_cache else len(present)
            batches = candidate_batches(files, present, size, getattr(a, 'batch_groups', None))
            summary.update(complete=False, batches=len(batches), completed_batches=0, ran_missing=0)
            write_receipt(a.out, merged, summary)  # replace stale success BEFORE expensive work
        for batch_index, batch in enumerate(batches if present else []):
            if refresh:
                candidate_identity(tree, sha)
                if fingerprint(a.kind, tree, ws) != fp:
                    raise ValueError("cache refresh fixture fingerprint changed")
                pending = []
                for f in batch:
                    if file_hash(base_dir / f) != spec_sha[f]:
                        raise ValueError("cache refresh spec content changed")
                    verified = verified_completed_entry(sha, a.kind, fp, ws, f, spec_sha[f], expected_file_ids[f])
                    if verified:
                        entry, proof = verified; merged.update(entry["results"])
                        hits.append(f); misses.remove(f); provenance[f] = proof
                    else:
                        pending.append(f)
                batch = pending
                summary.update(hits=len(hits), misses=len(misses), missing_files=list(misses),
                    source="cache" if not misses else ("mixed" if hits else "live"),
                    cache_provenance=provenance)
                if not batch:
                    summary["completed_batches"] += 1
                    write_receipt(a.out, merged, summary)
                    log(f"base-cache: batch {batch_index + 1}/{len(batches)} reused exact completed entries")
                    continue
            try:
                ran = runner(a.kind, tree, ws, batch, a.lane) if runner else (
                    run_playwright(tree, batch, a.lane, log, a.item, prepare=batch_index == 0) if a.kind == "playwright" else run_vitest(tree, ws, batch, log))
            except (subprocess.SubprocessError, OSError) as exc:
                log(f"base-cache: batch {batch_index + 1} failed: {type(exc).__name__}; retaining completed batches")
                ran = None
            if ran is None or "(report errors)" in ran:
                runner_failed = True
                summary["runner_error"] = f"batch {batch_index + 1} failed or contains runner errors"
                break
            by = group_by_file(ran)
            for f in batch:
                got = by.get(f)
                if got is None:
                    got = {}
                    for k, v in by.items():       # reporters spell the file relative to the npm project or the workspace: match by suffix
                        if k.endswith(f) or f.endswith(k):
                            got.update(v)
                if not got or any(status.lower() == "interrupted" for status in got.values()):
                    continue  # an excluded or unreported spec must never become an empty cache hit
                if not a.no_cache:
                    store(sha, a.kind, fp, ws, f, spec_sha[f], got)
                merged.update(got)
            summary["ran_missing"] += len(batch)
            summary["completed_batches"] += 1
            write_receipt(a.out, merged, summary)
            log(f"base-cache: checkpoint batch {batch_index + 1}/{len(batches)} ({len(merged)} test results); remaining files are not gated")
    by_merged = group_by_file(merged)
    unreported = [f for f in files if not any(k == f or k.endswith("/" + f) or f.endswith("/" + k) for k in by_merged)]
    if refresh:
        summary["cache_provenance"] = provenance
        if set(merged) != {identity for ids in expected_file_ids.values() for identity in ids}:
            runner_failed = True
            summary["runner_error"] = "completed census differs from exact frozen identities"
    summary["unreported_files"] = unreported
    summary["complete"] = not runner_failed and not unreported and (ran is not None or not misses)
    log(f"base-cache: {a.item or '-'} sha={sha[:12]} {a.kind} fp={fp[:8]}: hit {len(hits)} miss {len(misses)} of {len(files)} spec file(s)"
        + (f"; reported {summary.get('ran_missing', 0)} missing files on the base" if misses and not a.lookup_only else "") + (" (live, cache bypassed)" if a.no_cache else ""))
    CACHE.mkdir(parents=True, exist_ok=True)
    with open(CACHE / "stats.jsonl", "a") as fh:
        fh.write(json.dumps({"ts": time.time(), "item": a.item, "sha": sha[:12], "kind": a.kind, "hits": len(hits), "misses": len(misses), "specs": len(files),
                             "live": bool(a.no_cache)}) + "\n")
    if a.out and not a.lookup_only:
        write_receipt(a.out, merged, summary)
    print(json.dumps({k: v for k, v in summary.items() if k != "missing_files"} | {"missing_files": misses[:30]}, indent=1))
    return (0 if summary["complete"] else 1), summary


def candidate_identity(tree, sha):
    """A candidate cache receipt names committed runtime inputs, never a moving tree."""
    def git(*args):
        r = subprocess.run(["git", "-C", str(tree), *args], capture_output=True, text=True, timeout=60)
        if r.returncode:
            raise ValueError("candidate tree is unavailable")
        return r.stdout.strip()
    expected = git("rev-parse", "--verify", sha + "^{commit}")
    if git("rev-parse", "HEAD") != expected or git("status", "--porcelain", "--untracked-files=normal"):
        raise ValueError("candidate must be committed, clean and at --sha")
    return expected


def resolve_candidate(a, log, runner=None):
    """The same bounded census on the candidate, with exact-tree admission per batch.

    Keep the existing live run when adopting this helper. Retrying this command
    reuses complete per-file receipts; --no-cache remains the one live replay.
    """
    def refuse(message):
        summary = {"complete": False, "source": "invalid", "note": message}
        write_receipt(a.out, {}, summary)
        log("candidate-results: " + message)
        return 1, summary
    if not a.tree or a.kind != "playwright":
        return refuse("--tree and --kind playwright are required")
    try:
        sha = candidate_identity(a.tree, a.sha)
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        return refuse(str(exc))
    calls = 0
    def guarded(kind, tree, workspace, files, lane):
        nonlocal calls
        candidate_identity(tree, sha)
        result = (runner(kind, tree, workspace, files, lane) if runner else
                  run_playwright(tree, files, lane, log, a.item, prepare=calls == 0))
        calls += 1
        candidate_identity(tree, sha)
        return result
    try:
        rc, summary = resolve(a, log, guarded)
        candidate_identity(a.tree, sha)  # includes the all-cache-hit path
        return rc, summary
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        return refuse(str(exc))


def build_parser(ap):
    ap.add_argument("--kind", choices=["playwright", "vitest"], required=True)
    ap.add_argument("--sha", required=True, help="the base commit (debt/main sha the candidate branched from, or the merged-in debt/main tip)")
    ap.add_argument("--specs", nargs="+", required=True)
    ap.add_argument("--workspace", default="", help="vitest: the workspace (apps/web, apps/api, apps/worker, packages/x) the spec paths are relative to")
    ap.add_argument("--lane"); ap.add_argument("--tree"); ap.add_argument("--out"); ap.add_argument("--item", default=os.environ.get("DEBT_ITEM", ""))
    ap.add_argument("--lookup-only", action="store_true"); ap.add_argument("--no-cache", action="store_true")
    return ap
