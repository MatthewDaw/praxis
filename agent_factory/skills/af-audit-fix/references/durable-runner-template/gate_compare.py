#!/usr/bin/env python3
"""Candidate-vs-base gate comparison, test by test (debt campaign, 2026-12-03).

A chunk or area passes a test gate when it introduces NO NEW failure relative to the unchanged base. A red base is never a reason to
revert or to hold a landing: a test that actually fails on this unchanged base is excluded.
The known-red ledger is diagnostic history, never permission to ignore a current regression.

  gate_compare.py diff   --base B --cand C [--base-rerun R] [--cand-rerun R] [--known K] [--record-known --sha SHA] [--json OUT]
  gate_compare.py rerun-list --base B --cand C [--known K]      print the differing test ids (one per line) to re-run on BOTH trees
  gate_compare.py known                                          print the shared known-red list

B/C/R are Playwright --reporter=json files, vitest --reporter=json files, or a plain JSON {"<test id>": "passed|failed|skipped"}.
Rule: a test DIFFERS when it fails on the candidate and does not fail on the base (and is not known-red). A differing test is re-run ONCE
on both trees (--base-rerun / --cand-rerun hold only those tests): it is a REAL regression only if it fails again on the candidate AND
passes on the base; if it passes on the candidate it was flaky; if it fails on both it is base-red (recorded with --record-known).
BASE RESULTS MAY COME FROM THE BASE-RESULT CACHE (campaign.py base-results; --base): a cached full run of the base is the evidence for "this test is not new red".
The ONE rerun of a differing test is never cached: --base-rerun must come from a LIVE run on the base (a `base-results --no-cache` output or a direct
Playwright/vitest report); a file whose .meta.json says source != live is refused, and the candidate rerun is live by construction.
Exit 0: no real regression (pass). Exit 2: differing tests still need their one rerun. Exit 1: real regression(s)."""
import argparse, json, os, sys, time
from pathlib import Path

A = Path(os.environ.get("DEBT_A") or os.environ.get("AUDIT_RUNNER_ROOT") or ".")   # the run directory
STRIP = os.environ.get("GATE_STRIP_PREFIX", "")   # a path segment (e.g. "/app/") whose prefix is dropped from reporter file names so ids match across trees
KNOWN = A / "shared/debt/known-red-base.json"
BAD = {"failed", "timedout", "interrupted", "unexpected", "error"}
PASS = {"passed", "expected"}
SKIP = {"skipped", "pending", "todo", "disabled"}


def load(p):
    if not p:
        return {}
    d = json.loads(Path(p).read_text())
    out = {}
    if isinstance(d, dict) and "suites" in d:                       # Playwright json reporter
        def walk(suites, trail):
            for s in suites:
                t = trail + ([s["title"]] if s.get("title") else [])
                for sp in s.get("specs", []):
                    for tst in sp.get("tests", []):
                        res = tst.get("results") or []
                        last = res[-1]["status"] if res else tst.get("status", "skipped")
                        if tst.get("status") == "skipped":
                            last = "skipped"
                        name = (sp.get('file') or s.get('file', '')).split(STRIP)[-1] if STRIP else (sp.get('file') or s.get('file', ''))
                        out[f"{name}::{' > '.join(t + [sp['title']])}::{tst.get('projectName', '')}"] = last
                walk(s.get("suites", []), t)
        walk(d["suites"], [])
    elif isinstance(d, dict) and "testResults" in d:                # vitest / jest json reporter
        for f in d["testResults"]:
            name = f.get("name", "").split(STRIP)[-1] if STRIP else f.get("name", "")
            ars = f.get("assertionResults") or []
            if not ars and f.get("status") == "failed":
                out[f"{name}::(file failed to collect)"] = "failed"
            for a in ars:
                out[f"{name}::{a.get('fullName') or a.get('title')}"] = a.get("status", "failed")
    elif isinstance(d, dict):
        out = {str(k): (v if isinstance(v, str) else v.get("status", "failed")) for k, v in d.items()}
    if isinstance(d, dict) and d.get("errors") and "suites" in d:
        out["(report errors)"] = "error"
    # Playwright emits timedOut; compare canonical status spellings without altering test identities or evidence.
    return {tid: status.lower() if isinstance(status, str) else status for tid, status in out.items()}


def known():
    try:
        return json.loads(KNOWN.read_text()).get("tests", [])
    except (OSError, ValueError):
        return []


def is_known(tid, kn):
    return any(k.get("match") and k["match"] in tid for k in kn)


def failing(res):
    return {k for k, v in res.items() if v in BAD}


def differing(base, cand, kn):
    bf = failing(base)
    return sorted(t for t in failing(cand) if t not in bf)


def coverage_errors(base, cand):
    errors = []
    if not base or not cand:
        errors.append("base and candidate must both contain executed test results")
    for t, status in base.items():
        if t not in cand:
            errors.append(f"missing candidate test: {t}")
        elif status not in SKIP and cand[t] in SKIP:
            errors.append(f"candidate skipped a previously executed test: {t}")
    for label, results in (("base", base), ("candidate", cand)):
        if "(report errors)" in results:
            errors.append(f"{label} report contains runner errors")
        for t, status in results.items():
            if status not in BAD | PASS | SKIP:
                errors.append(f"unknown {label} status {status!r}: {t}")
    return errors


def record(ids, sha, why):
    d = {"tests": known()}
    if KNOWN.exists():
        try:
            d = json.loads(KNOWN.read_text())
        except ValueError:
            pass
    have = {k.get("match") for k in d.get("tests", [])}
    for i in ids:
        if i not in have:
            d["tests"].append({"match": i, "why": why, "base_sha": sha, "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z")})
    tmp = KNOWN.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=1))
    os.replace(tmp, KNOWN)


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("cmd", choices=["diff", "rerun-list", "known"])
    ap.add_argument("--base"); ap.add_argument("--cand"); ap.add_argument("--base-rerun"); ap.add_argument("--cand-rerun")
    ap.add_argument("--known"); ap.add_argument("--record-known", action="store_true"); ap.add_argument("--sha", default="")
    ap.add_argument("--json")
    a = ap.parse_args()
    global KNOWN
    if a.known:
        KNOWN = Path(a.known)
    if a.cmd == "known":
        print(json.dumps(known(), indent=1)); return 0
    base, cand, kn = load(a.base), load(a.cand), known()
    coverage = coverage_errors(base, cand)
    diff = differing(base, cand, kn)
    if a.cmd == "rerun-list":
        print("\n".join(diff)); return 0
    if a.base_rerun:
        meta = Path(str(a.base_rerun) + ".meta.json")
        try:
            src = json.loads(meta.read_text()).get("source") if meta.exists() else "live"
        except ValueError:
            src = "unreadable"
        if src != "live":
            print(f"GATE FAIL: --base-rerun {a.base_rerun} was produced from the base-result cache (source {src}); the one rerun of a differing test must be live on the base"); return 1
    bre, cre = load(a.base_rerun), load(a.cand_rerun)
    real, flaky, basered, pending, replay_errors = [], [], [], [], []
    for t in diff:
        if t not in cre or t not in bre:
            pending.append(t)
            if a.base_rerun or a.cand_rerun:
                replay_errors.append(t)
        elif cre.get(t) in BAD:
            if bre.get(t) in BAD:
                basered.append(t)
            elif bre.get(t) in PASS:
                real.append(t)
            else:
                pending.append(t)
        elif cre.get(t) in PASS and bre.get(t) in BAD | PASS:
            flaky.append(t)
        else:
            pending.append(t)
    if a.record_known and basered:
        record(basered, a.sha, "failed on the unchanged base AND the candidate on the rerun (base-red)")
    rep = {"base_failing": len(failing(base)), "cand_failing": len(failing(cand)), "known_red_excluded": 0, "coverage_errors": coverage,
           "differing": diff, "real_regressions": real, "flaky_cleared": flaky, "base_red_recorded": basered if a.record_known else [], "base_red": basered,
           "needs_rerun": pending, "rerun_coverage_errors": replay_errors,
           "fixed_by_candidate": sorted(t for t in failing(base) if cand.get(t) in PASS)}
    if a.json:
        Path(a.json).write_text(json.dumps(rep, indent=1))
    print(json.dumps({k: (v if not isinstance(v, list) else v[:25]) for k, v in rep.items()}, indent=1))
    if coverage:
        print(f"GATE FAIL: {len(coverage)} coverage error(s); preserve every baseline test and execute both reports"); return 1
    if real:
        print(f"GATE FAIL: {len(real)} real regression(s) (fail on the candidate rerun, pass on the base rerun)"); return 1
    if pending:
        print(f"GATE PENDING: {len(pending)} differing test(s); run `gate_compare.py rerun-list` and re-run exactly those once on BOTH trees, then pass --base-rerun/--cand-rerun"); return 2
    print("GATE PASS: no new failures relative to the base" + (f" ({len(flaky)} flaky cleared, {len(basered)} base-red)" if flaky or basered else "")); return 0


if __name__ == "__main__":
    sys.exit(main())
