#!/usr/bin/env python3
"""Fail-fast gate order and gate timings for every chunk and area turn (row 138; template copy of the debt campaign helper, wired as `campaign.py gate`).

Order, cheapest first, stopping at the first failure:  typecheck -> unit -> debt (check:debt, lint, dead-code, overlap) -> browser.
Why: a browser comparison costs 20 to 60 minutes; typecheck, related units and check:debt cost 1 to 8 and are the likeliest to fail.
Eight cleanup reverts in 12 h had run (or queued) the browser gate before a cheap gate had settled the candidate.

A turn runs every gate through this helper (the turn dir comes from $DEBT_TURN_DIR, set by campaign.py start_turn):
  campaign.py gate begin NAME --tier T [--tree DIR]     refuses (exit 3) when a failure is recorded for this exact tree content or a lower tier
                                                        has no pass yet; one same-name/tier correction is allowed on unchanged content
  campaign.py gate end NAME --rc N                      records the finish: seconds, rc
  campaign.py gate run NAME --tier T [--tree DIR] -- CMD...   begin + run CMD (output passes through) + end; exit code = CMD's
  campaign.py gate skip --tier T --reason WHY [--tree DIR]    a tier that does not apply (no api files touched, ...): counts as passed, with the reason on record
  campaign.py gate status [--tree DIR]                  the rows recorded for the current tree
`--force WHY` on begin/run overrides a refusal and records the override (efficiency reports it). Rows go to <turn dir>/gate-timings.jsonl;
`campaign.py efficiency` reads them (time to first failure vs total gate time, order violations).
npm commands (`npm run|run-script|test|t|exec|ci and clean-install aliases`) run at the npm PROJECT directory: when the tree root has no package.json the helper resolves the single
manifest below it (GATE_NPM_SUBDIRS=comma,list pins the candidates; default: the one immediate child directory holding a package.json) and prints which it chose;
none or several is a setup error (exit 2) BEFORE any compiler starts (efficiency rule GATE_CWD). The tree key still comes from --tree.
The tree key is `git rev-parse HEAD^{tree}` of --tree (default: cwd), so a commit that changes no content does not reset the gates, and a merge does."""
import json, os, subprocess, sys, time, hashlib, fcntl, re
from pathlib import Path

TIERS = {"typecheck": 1, "unit": 2, "debt": 3, "lint": 3, "browser": 4}
REFUSED = 3


def _td():
    td = os.environ.get("DEBT_TURN_DIR")
    if not td:
        raise SystemExit("gate: DEBT_TURN_DIR is not set (the helper runs inside a campaign turn)")
    p = Path(td)
    p.mkdir(parents=True, exist_ok=True)
    return p


def tree_key(tree=None):
    r = subprocess.run(["git", "-C", str(tree or "."), "rev-parse", "HEAD^{tree}"], capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else "no-git"


def rows(td=None):
    p = Path(td or _td()) / "gate-timings.jsonl"
    out = []
    try:
        for line in p.read_text().splitlines():
            try:
                out.append(json.loads(line))
            except ValueError:
                pass
    except OSError:
        pass
    return out


def _append(row, td=None):
    with open(Path(td or _td()) / "gate-timings.jsonl", "a") as f:
        f.write(json.dumps(row, separators=(",", ":")) + "\n")


def latest_by_name(rs, tree):
    cur = {}
    for r in rs:
        if r.get("tree") == tree and not r.get("pending"):
            cur[(r["name"], r["tier"])] = r
    return list(cur.values())


def check_order(tier, tree, td=None, name=None):
    """(allowed, why). Fail-fast: no gate may start once a gate of this tree content has failed (fix it first), and a tier starts only after
    every cheaper tier has a pass (or a recorded skip) for this tree content."""
    if tier not in TIERS:
        return False, f"unknown tier {tier!r} (use {', '.join(TIERS)})"
    history = rows(td)
    cur = latest_by_name(history, tree)
    failed = [r for r in cur if r.get("rc") not in (0, None) and not r.get("skipped")]
    # A setup/runner correction can leave committed source unchanged. Permit
    # only the SAME failed gate once, retaining the first failure as evidence.
    retry = [r for r in failed if r['name'] == name and r['tier'] == tier]
    attempts = [r for r in history if r.get('tree') == tree and r.get('name') == name
                and r.get('tier') == tier and r.get('rc') not in (0, None)
                and not r.get('skipped') and not r.get('override')]
    correcting = len(failed) == 1 and len(retry) == 1 and len(attempts) == 1
    if failed and not correcting:
        f = failed[0]
        return False, (f"FAIL-FAST: {f['name']} ({f['tier']}) failed on this tree content after {f['seconds']:.0f}s; fix it and re-run it before any other gate "
                       f"(stop at the first failure; make at most one quick fix attempt, then revert or report)")
    names = {1: "typecheck", 2: "unit", 3: "debt (check:debt / lint / dead-code / overlap)"}
    for g in range(1, TIERS[tier]):
        if not any(TIERS.get(r["tier"]) == g and (r.get("rc") == 0 or r.get("skipped")) and not r.get("override") for r in cur):
            return False, (f"GATE ORDER: {tier} may not start before {names[g]} has passed on this tree content (typecheck, then related unit tests, then check:debt and "
                           f"lint, then the browser comparison). Run it first, or `gate skip --tier ... --reason ...` when it does not apply.")
    return True, ""


def _sealed_file(value):
    path = Path(value['path']).resolve()
    body = path.read_bytes()
    if not body or hashlib.sha256(body).hexdigest() != value['sha256']:
        raise ValueError('sealed infrastructure evidence changed')
    return path, body


def _consume_infrastructure(path, name, tier, tree, td, command, cwd, *, consume=True):
    """One reviewed setup continuation; no gate verdict or correction-budget reset."""
    path = Path(path).resolve(); grant = json.loads(path.read_text())
    turn = Path(td or _td()).resolve(); source = Path(tree or '.').resolve(); stamp = time.time()
    def require(value, why):
        if not value: raise ValueError(why)
    require(grant.get('schema') == 1 and grant.get('approved') is True and grant.get('approved_by') == 'coordinator', 'coordinator approval required')
    require(grant.get('purpose') == 'setup-only-continuation' and grant.get('one_use') is True and grant.get('infrastructure_only') is True and grant.get('product_correction') is False, 'setup-only one-use contract required')
    identity = grant['id']; require(isinstance(identity,str) and re.fullmatch(r'[A-Za-z0-9_-]{1,80}',identity), 'invalid admission identity')
    require(type(grant['created']) in (int,float) and type(grant['expires']) in (int,float) and grant['created'] <= stamp < grant['expires'] <= grant['created']+3600, 'admission expired or unbounded')
    require((grant['name'],grant['tier']) == (name,tier) and Path(grant['turn_dir']).resolve() == turn and Path(grant['tree']).resolve() == source and grant['tree_key'] == tree_key(source), 'gate/tree/turn differs')
    require(isinstance(command,list) and command and grant['command'] == command and Path(grant['cwd']).resolve() == Path(cwd).resolve(), 'corrected command/cwd differs')
    revision = subprocess.run(['git','-C',str(source),'rev-parse','HEAD'],capture_output=True,text=True,check=True).stdout.strip()
    dirty = subprocess.run(['git','-C',str(source),'status','--porcelain'],capture_output=True,text=True,check=True).stdout
    require(re.fullmatch(r'[a-f0-9]{40}',grant['source_sha']) and revision == grant['source_sha'] and not dirty, 'source dirty or changed')
    runner,_ = _sealed_file(grant['runner'])
    direct = command[0] == str(runner) or len(command)>1 and command[1] == str(runner) and re.fullmatch(r'(?:python[0-9.]*|pypy[0-9.]*|node|bash|sh)',Path(command[0]).name)
    require(direct, 'direct sealed runner not in command')
    history,_ = _sealed_file(grant['retained_history']); require(history == turn/'gate-timings.jsonl', 'foreign gate history')
    require(isinstance(grant.get('evidence'),list) and len(grant['evidence']) >= 3, 'retained setup evidence required')
    for evidence in grant['evidence']: _sealed_file(evidence)
    recorded = rows(turn); current = latest_by_name(recorded,grant['tree_key'])
    attempts = [r for r in recorded if r.get('tree') == grant['tree_key'] and r.get('name') == name and r.get('tier') == tier and r.get('rc') not in (0,None) and not r.get('override') and not r.get('skipped')]
    failed = [r for r in current if r.get('rc') not in (0,None) and not r.get('skipped')]
    require(len(attempts) == 2 and len(failed) == 1 and failed[0].get('name') == name and failed[0].get('tier') == tier, 'exact retained two-failure gate required')
    require(tier in TIERS and all(any(TIERS.get(r.get('tier')) == cheaper and r.get('rc') == 0 and not r.get('skipped') and not r.get('override') for r in current) for cheaper in range(1,TIERS[tier])), 'actual cheaper gate pass required')
    require(not list(turn.glob('gate-pending-*.json')), 'gate already pending')
    event = dict(id=identity,name=name,tier=tier,tree=grant['tree_key'],source_sha=revision,turn_dir=str(turn),command=command,cwd=str(cwd),grant=dict(path=str(path),sha256=hashlib.sha256(path.read_bytes()).hexdigest()),runner=grant['runner'],retained_history=grant['retained_history'],evidence=grant['evidence'],consumed=stamp,gate_pass_inferred=False,product_correction=False)
    if not consume:return event
    marker=turn/('gate-infrastructure-used-'+identity+'.json')
    with marker.open('x') as handle:
        handle.write(json.dumps(event,sort_keys=True)+'\n');handle.flush();os.fsync(handle.fileno())
    with (turn/'gate-infrastructure-admissions.jsonl').open('a') as handle:
        handle.write(json.dumps(event,sort_keys=True)+'\n');handle.flush();os.fsync(handle.fileno())
    return identity


def begin(name, tier, tree=None, force=None, td=None, *, infrastructure_continuation=None, command=None, cwd=None):
    turn = Path(td or _td());turn.mkdir(parents=True,exist_ok=True)
    with (turn/'gate-admission.lock').open('a') as handle:
        try: fcntl.flock(handle,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            print('gate: admission transaction busy',file=sys.stderr);return REFUSED
        return _begin(name,tier,tree,force,td,infrastructure_continuation=infrastructure_continuation,command=command,cwd=cwd)


def _begin(name, tier, tree=None, force=None, td=None, *, infrastructure_continuation=None, command=None, cwd=None):
    key = tree_key(tree)
    ok, why = check_order(tier, key, td, name=name)
    admission = None
    if infrastructure_continuation:
        if force:
            print('gate: infrastructure continuation cannot be forced', file=sys.stderr); return REFUSED
        try:
            admission = _consume_infrastructure(infrastructure_continuation, name, tier, tree, td, command, cwd)
            ok = True
        except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
            print('gate: infrastructure continuation refused: '+str(error), file=sys.stderr); return REFUSED
    if not ok and not force:
        print(why, file=sys.stderr)
        return REFUSED
    if force:   # an override is always on record (campaign.py efficiency counts them)
        _append({"name": f"override-{name}", "tier": tier, "tree": key, "override": str(force)[:200], "refused_because": why[:200], "ts": time.time(), "rc": 0, "seconds": 0.0, "start": time.time(), "skipped": True}, td)
    p = Path(td or _td()) / f"gate-pending-{name}.json"
    pending = {"name": name, "tier": tier, "tree": key, "start": time.time()}
    if admission: pending['infrastructure_continuation'] = admission
    p.write_text(json.dumps(pending))
    return 0


def end(name, rc, td=None):
    p = Path(td or _td()) / f"gate-pending-{name}.json"
    try:
        pend = json.loads(p.read_text())
    except (OSError, ValueError):
        print(f"gate end {name}: no matching begin", file=sys.stderr)
        return 2
    now = time.time()
    row = {"name": name, "tier": pend["tier"], "tree": pend["tree"], "start": pend["start"], "seconds": round(now - pend["start"], 1), "rc": int(rc), "ts": now}
    if pend.get('infrastructure_continuation'):row['infrastructure_continuation']=pend['infrastructure_continuation']
    _append(row, td)
    p.unlink(missing_ok=True)
    return 0


def skip(tier, reason, tree=None, td=None):
    if tier not in TIERS:
        print(f"unknown tier {tier!r}", file=sys.stderr)
        return 2
    now = time.time()
    _append({"name": f"skip-{tier}", "tier": tier, "tree": tree_key(tree), "start": now, "seconds": 0.0, "rc": 0, "skipped": True, "reason": str(reason)[:300], "ts": now}, td)
    return 0


def npm_project_command(cmd):
    """Harmless leading flags keep cwd inference; explicit prefix/global modes do not.

    Stop at npm's subcommand: child options after it retain their exact meaning.
    Unknown options taking separate values conservatively keep the caller cwd.
    """
    if not cmd or Path(cmd[0]).name != "npm":
        return False
    for arg in cmd[1:]:
        if arg == "--" or arg in ("--prefix", "-C", "--global", "-g", "--location") or arg.startswith(("--prefix=", "--location=", "-C")):
            return False
        if not arg.startswith("-"):
            return arg in ("run", "run-script", "test", "t", "exec", "ci", "clean-install", "ic", "install-clean", "isntall-clean")
    return False


def command_cwd(cmd, tree=None):
    """npm must run at a manifest, while --tree still keys the Git evidence. Direct npm run/test/ci commands (including leading flags) are resolved; any other command keeps its cwd."""
    cwd = Path(tree or os.getcwd()).resolve()
    if npm_project_command(cmd) and not (cwd / "package.json").is_file():
        pinned = [x.strip() for x in os.environ.get("GATE_NPM_SUBDIRS", "").split(",") if x.strip()]
        found = [cwd / x for x in pinned if (cwd / x / "package.json").is_file()] if pinned else \
            [d for d in sorted(cwd.iterdir()) if d.is_dir() and not d.name.startswith(".") and d.name != "node_modules" and (d / "package.json").is_file()]
        if len(found) == 1:
            print("gate: npm project cwd resolved to " + str(found[0]), file=sys.stderr)
            return str(found[0])
        raise ValueError("gate: npm project cwd has no package.json: " + str(cwd))
    return str(cwd)


def run(name, tier, cmd, tree=None, force=None, td=None, *, infrastructure_continuation=None):
    try:
        cwd = command_cwd(cmd, tree)
    except ValueError as e:
        print(str(e), file=sys.stderr)
        return 2
    rc = begin(name, tier, tree, force, td, infrastructure_continuation=infrastructure_continuation, command=cmd, cwd=cwd)
    if rc:
        return rc
    rc = 1  # A spawn exception is a failure, never the successful begin status.
    try:
        rc = subprocess.call(cmd, cwd=cwd)
    finally:
        end(name, rc if isinstance(rc, int) else 1, td)
    return rc


def status(tree=None, td=None):
    key = tree_key(tree)
    for r in rows(td):
        mark = "*" if r.get("tree") == key else " "
        print(f"{mark} {r['tier']:10} {r['name']:32} rc={r.get('rc')} {r.get('seconds', 0):>7.1f}s{' SKIP ' + r.get('reason', '') if r.get('skipped') else ''}{' OVERRIDE ' + r['override'] if r.get('override') else ''}")
    return 0


def main(argv):
    import argparse
    argv = list(argv)
    cmd = []
    if "--" in argv:   # everything after the first `--` is the command to run (argparse's REMAINDER would swallow the options that follow the name)
        i = argv.index("--")
        argv, cmd = argv[:i], argv[i + 1:]
    ap = argparse.ArgumentParser(prog="campaign.py gate")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for c in ("begin", "run"):
        p = sub.add_parser(c)
        p.add_argument("name"); p.add_argument("--tier", required=True); p.add_argument("--tree"); p.add_argument("--force")
        if c == "run":p.add_argument("--infrastructure-continuation")
    p = sub.add_parser("end"); p.add_argument("name"); p.add_argument("--rc", type=int, required=True)
    p = sub.add_parser("skip"); p.add_argument("--tier", required=True); p.add_argument("--reason", required=True); p.add_argument("--tree")
    p = sub.add_parser("status"); p.add_argument("--tree")
    a = ap.parse_args(argv)
    if a.cmd == "begin":
        return begin(a.name, a.tier, a.tree, a.force)
    if a.cmd == "run":
        if not cmd:
            print("gate run: no command after --", file=sys.stderr)
            return 2
        return run(a.name, a.tier, cmd, a.tree, a.force, infrastructure_continuation=a.infrastructure_continuation)
    if a.cmd == "end":
        return end(a.name, a.rc)
    if a.cmd == "skip":
        return skip(a.tier, a.reason, a.tree)
    return status(a.tree)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
