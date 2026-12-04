#!/usr/bin/env python3
"""Fail-fast gate order and gate timings for every chunk and area turn (row 138; template copy of the debt campaign helper, wired as `campaign.py gate`).

Order, cheapest first, stopping at the first failure:  typecheck -> unit -> debt (check:debt, lint, dead-code, overlap) -> browser.
Why: a browser comparison costs 20 to 60 minutes; typecheck, related units and check:debt cost 1 to 8 and are the likeliest to fail.
Eight cleanup reverts in 12 h had run (or queued) the browser gate before a cheap gate had settled the candidate.

A turn runs every gate through this helper (the turn dir comes from $DEBT_TURN_DIR, set by campaign.py start_turn):
  campaign.py gate begin NAME --tier T [--tree DIR]     refuses (exit 3) when a failure is recorded for this exact tree content or a lower tier
                                                        has no pass yet; otherwise records the start and exits 0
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
import json, os, subprocess, sys, time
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


def check_order(tier, tree, td=None):
    """(allowed, why). Fail-fast: no gate may start once a gate of this tree content has failed (fix it first), and a tier starts only after
    every cheaper tier has a pass (or a recorded skip) for this tree content."""
    if tier not in TIERS:
        return False, f"unknown tier {tier!r} (use {', '.join(TIERS)})"
    cur = latest_by_name(rows(td), tree)
    failed = [r for r in cur if r.get("rc") not in (0, None) and not r.get("skipped")]
    if failed:
        f = failed[0]
        return False, (f"FAIL-FAST: {f['name']} ({f['tier']}) failed on this tree content after {f['seconds']:.0f}s; fix it and re-run it before any other gate "
                       f"(stop at the first failure; make at most one quick fix attempt, then revert or report)")
    names = {1: "typecheck", 2: "unit", 3: "debt (check:debt / lint / dead-code / overlap)"}
    for g in range(1, TIERS[tier]):
        if not any(TIERS.get(r["tier"]) == g and (r.get("rc") == 0 or r.get("skipped")) and not r.get("override") for r in cur):
            return False, (f"GATE ORDER: {tier} may not start before {names[g]} has passed on this tree content (typecheck, then related unit tests, then check:debt and "
                           f"lint, then the browser comparison). Run it first, or `gate skip --tier ... --reason ...` when it does not apply.")
    return True, ""


def begin(name, tier, tree=None, force=None, td=None):
    key = tree_key(tree)
    ok, why = check_order(tier, key, td)
    if not ok and not force:
        print(why, file=sys.stderr)
        return REFUSED
    if force:   # an override is always on record (campaign.py efficiency counts them)
        _append({"name": f"override-{name}", "tier": tier, "tree": key, "override": str(force)[:200], "refused_because": why[:200], "ts": time.time(), "rc": 0, "seconds": 0.0, "start": time.time(), "skipped": True}, td)
    p = Path(td or _td()) / f"gate-pending-{name}.json"
    p.write_text(json.dumps({"name": name, "tier": tier, "tree": key, "start": time.time()}))
    return 0


def end(name, rc, td=None):
    p = Path(td or _td()) / f"gate-pending-{name}.json"
    try:
        pend = json.loads(p.read_text())
    except (OSError, ValueError):
        print(f"gate end {name}: no matching begin", file=sys.stderr)
        return 2
    now = time.time()
    _append({"name": name, "tier": pend["tier"], "tree": pend["tree"], "start": pend["start"], "seconds": round(now - pend["start"], 1), "rc": int(rc), "ts": now}, td)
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


def run(name, tier, cmd, tree=None, force=None, td=None):
    try:
        cwd = command_cwd(cmd, tree)
    except ValueError as e:
        print(str(e), file=sys.stderr)
        return 2
    rc = begin(name, tier, tree, force, td)
    if rc:
        return rc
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
        return run(a.name, a.tier, cmd, a.tree, a.force)
    if a.cmd == "end":
        return end(a.name, a.rc)
    if a.cmd == "skip":
        return skip(a.tier, a.reason, a.tree)
    return status(a.tree)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
