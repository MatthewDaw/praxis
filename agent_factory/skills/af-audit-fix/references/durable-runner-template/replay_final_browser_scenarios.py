"""Exact-source disjoint browser shards and final-suite ownership (incident 174)."""
from __future__ import annotations

import argparse
import copy
import json
import os
import subprocess
from pathlib import Path
from unittest.mock import patch


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def refused(call, message):
    try:
        call()
    except (ValueError, TypeError, KeyError):
        return
    raise AssertionError(message)


def listing(files=6, cases=5):
    return {"config": {"workers": 1}, "suites": [
        {"title": f"f{i}.spec.ts", "file": f"f{i}.spec.ts", "specs": [
            {"title": f"case{n}", "file": f"f{i}.spec.ts", "tests": [
                {"projectName": "desktop", "expectedStatus": "skipped" if n == cases-1 else "passed"}]
             } for n in range(cases)]} for i in range(files)]}


def sc_final_browser_disjoint_union(e):
    k = e.mod("final_browser")
    data = listing()
    ids = k.census(data)
    files = [k.SPEC_ROOT + f"f{i}.spec.ts" for i in range(6)]
    assigned, weights = k.shards(ids, files, ["4", "5", "7"])
    flattened = [f for shard in assigned.values() for f in shard]
    check(len(flattened) == len(set(flattened)) == len(files) and set(flattened) == set(files), "file census lost or overlapped")
    check(all(assigned.values()) and len(set(weights.values())) == 1, "balanced independent lanes were not used")
    reports = []
    for shard in assigned.values():
        report = {t: "skipped" if status == "skipped" else "passed" for t, status in ids.items()
                  if k.SPEC_ROOT + t.split("::", 1)[0] in shard}
        reports.append((report, {"complete": True}))
    check(set(k.union(ids, reports)) == set(ids), "complete executed union refused")
    for bad in [reports[:-1], reports + reports[:1], [(reports[0][0], {"complete": False}), *reports[1:]],
                [({**reports[0][0], "(report errors)": "error"}, reports[0][1]), *reports[1:]]]:
        refused(lambda: k.union(ids, bad), "partial, overlapping or invalid shard was accepted")
    first = next(t for t in reports[0][0] if ids[t] == "passed")
    for status in ("skipped", "unknown"):
        bad = copy.deepcopy(reports); bad[0][0][first] = status
        refused(lambda: k.union(ids, bad), "positive missing execution or unknown status was accepted")
    bad = copy.deepcopy(data); bad["errors"] = [{"message": "collection failed"}]
    refused(lambda: k.census(bad), "collection errors accepted")
    refused(lambda: k.census({"suites": []}), "empty list accepted")
    refused(lambda: k.shards(ids, files[:-1], ["4"]), "listed file outside selection accepted")
    refused(lambda: k.shards(ids, files+[k.SPEC_ROOT+"missing.spec.ts"], ["4"]), "uncollected requested file accepted")
    refused(lambda: k.shards(ids, files+files[:1], ["4"]), "duplicate spec-file selection accepted")
    bad = copy.deepcopy(data); bad["suites"][0]["specs"][0]["file"] = "/outside/f.spec.ts"
    refused(lambda: k.census(bad, e.tmp), "absolute reporter outside declared project accepted")


def sc_final_browser_candidate_checkpoint_source(e):
    bc = e.mod("base_cache")
    fp = e.fake()
    (fp.root / "repo.git").symlink_to(fp.repo, target_is_directory=True)
    specs = []
    for i in range(14):
        file = f"e2e/safety-net/specs/f{i}.spec.ts"; specs.append(file)
        p = fp.repo / file; p.parent.mkdir(parents=True, exist_ok=True); p.write_text("// test\n")
    fp.git("add", "."); fp.git("commit", "-qm", "browser specs"); sha = fp.git("rev-parse", "HEAD")
    fp.git("branch", "debt/main")
    bc.A, bc.C, bc.CACHE, bc.PROJ = fp.root, fp.root / "campaign", fp.root / "campaign/cache", ""
    ns = argparse.Namespace(kind="playwright", sha=sha, specs=specs, workspace="", lane="4", tree=str(fp.repo),
                            out=str(fp.root / "candidate.json"), item="final-gate", lookup_only=False, no_cache=False)
    calls = []
    def runner(kind, tree, ws, files, lane):
        calls.append(list(files))
        if len(calls) == 2:
            raise subprocess.TimeoutExpired("browser", 1)
        return {f"{file}::case::desktop": "passed" for file in files}
    with patch.dict(os.environ, {"BASE_CACHE_FINGERPRINT_CMD": "echo fixture-v1"}):
        rc, meta = bc.resolve_candidate(ns, lambda _: None, runner)
        check(rc == 1 and meta["completed_batches"] == 1 and not meta["complete"], "later failure erased or passed partial checkpoint")
        check("(report errors)" in json.loads(Path(ns.out).read_text()), "incomplete checkpoint can pass as a gate")
        calls.clear()
        rc, meta = bc.resolve_candidate(ns, lambda _: None, runner)
        check(rc == 0 and meta["hits"] == 12 and sum(map(len, calls)) == 2, "continuation repeated completed exact-source files")
        (fp.repo / specs[0]).write_text("// drift\n")
        calls.clear()
        rc, meta = bc.resolve_candidate(ns, lambda _: None, runner)
        check(rc == 1 and not calls and not meta["complete"], "dirty source reused prior success")
        fp.git("checkout", "--", specs[0])
        def drift(kind, tree, ws, files, lane):
            (fp.repo / specs[0]).write_text("// mutation during run\n")
            return {f"{file}::case::desktop": "passed" for file in files}
        ns.no_cache = True
        rc, meta = bc.resolve_candidate(ns, lambda _: None, drift)
        check(rc == 1 and not meta["complete"], "source changed during batch but receipt passed")


def sc_final_browser_lane_ownership(e):
    k = e.mod("final_browser")
    fp = e.fake()
    (fp.root / "repo.git").symlink_to(fp.repo, target_is_directory=True)
    td = fp.root / "campaign/turns/final/1"; (td / "jobs").mkdir(parents=True)
    (fp.root / "shared/deliberate-pause.json").write_text("{}")
    parent = k.JOB_PREFIX+"coordinator.service"
    e.core.wj(td / "jobs/parent.json", {"unit": parent, "turn_dir": str(td)})
    lease = {"owner": "final-gate", "tree": str(fp.repo), "sha": fp.pin, "turn_dir": str(td),
             "parent_unit": parent, "lanes": {"4": k.JOB_PREFIX+"shard-lane4.service", "5": k.JOB_PREFIX+"shard-lane5.service"}}
    path = fp.root / "shared/final-browser-leases.json"; e.core.wj(path, lease)
    state = {"items": {"final-gate": {"id": "final-gate", "kind": "final-gate", "branch": "audit-fix-landing",
                                    "turns": [{"outcome": "running", "dir": str(td)}]}}}
    active = lambda u: "active" if u == parent else "inactive"
    result = k.protected(fp.root, state, active)
    check(result["protected"] == {"4", "5"} and not result["errors"], "active coordinator lost pending shard lanes")
    holders = e.mod("campaign_core").final_browser_lane_holders(fp.root, state, active)
    check(set(holders) == {"4", "5"} and e.mod("campaign_core").pick_lane(["4", "5", "7"], holders) == "7", "scheduler can assign an owned shard lane")
    with patch.object(k, "protected", return_value=result), patch.dict(os.environ, {"DEBT_ITEM": "final-gate"}):
        k.authorize_shard(fp.root, state, fp.repo, fp.pin, "4")
        refused(lambda: k.authorize_shard(fp.root, state, fp.repo, "f"*40, "4"), "foreign SHA admitted on owned lane")
        refused(lambda: k.authorize_shard(fp.root, state, fp.root, fp.pin, "4"), "foreign worktree admitted on owned lane")
    resume = dict(e.mod("campaign_core").resume_checks({"final_browser_protected": ["4"]}))
    check(not resume["final browser lanes settled"], "resume ignored live final shard ownership")
    unknown = k.protected(fp.root, state, lambda _: "unknown")
    check(unknown["errors"] and unknown["protected"] == {"4", "5"}, "unknown census released lanes")
    check(not k.protected(fp.root, state, lambda _: "inactive")["protected"], "settled units retained lanes forever")
    (fp.root / "shared/deliberate-pause.json").unlink()
    check(not k.protected(fp.root, state, lambda _: "inactive")["protected"], "settled units blocked resume after pause lifted")
    e.core.wj(fp.root / "shared/deliberate-pause.json", {})
    state["items"]["final-gate"]["branch"] = "a-prior-branch"
    prior_sha = fp.git("commit-tree", fp.git("rev-parse", "HEAD^{tree}"), "-p", fp.pin, "-m", "distinct prior item source")
    fp.git("branch", "a-prior-branch", prior_sha)
    # Owning turn may submit a frozen candidate distinct from the item branch.
    check(k.protected(fp.root, state, active)["errors"], "moved item source was accepted without submitted candidate")
    e.core.wj(td/"result.json", {"candidate_branch": "audit-fix-landing", "candidate_sha": fp.pin})
    check(not k.protected(fp.root, state, active)["errors"], "exact submitted frozen candidate was refused")
    for mutate in (lambda d: d.update(parent_unit="foreign.service"), lambda d: d.update(sha="a"*40),
                   lambda d: d.update(turn_dir=str(fp.root)), lambda d: d.update(lanes={"99": "other"})):
        bad = copy.deepcopy(lease); mutate(bad); e.core.wj(path, bad)
        result = k.protected(fp.root, state, active)
        check(result["errors"] and result["protected"], "invalid ownership permitted reaping")
    path.write_text("{")
    result = k.protected(fp.root, state, active)
    check(result["errors"] and result["protected"] == set(k.ALLOWED), "malformed lease released possibly live lanes")


def sc_final_browser_supervised_orchestration(e):
    k, bc = e.mod("final_browser"), e.mod("base_cache")
    fp = e.fake()
    (fp.root / "repo.git").symlink_to(fp.repo, target_is_directory=True)
    td = fp.root / "campaign/turns/final/1"; (td / "jobs").mkdir(parents=True)
    e.core.wj(fp.root / "shared/deliberate-pause.json", {})
    data = listing(); expected = k.census(data)
    files = [k.SPEC_ROOT + f"f{i}.spec.ts" for i in range(6)]
    for file in files:
        path = fp.repo / file; path.parent.mkdir(parents=True, exist_ok=True); path.write_text("// spec\n")
    fp.git("add", "."); fp.git("commit", "-qm", "frozen specs")
    sha = fp.git("rev-parse", "HEAD"); branch = fp.git("branch", "--show-current")
    parent = k.JOB_PREFIX+"parent.service"
    e.core.wj(td / "jobs/parent.json", {"unit": parent, "turn_dir": str(td)})
    e.core.wj(fp.root / "shared/lane-reservations.json", {"lanes": {n: {"owner": "campaign"} for n in k.ALLOWED}})
    e.core.wj(fp.root / "config/final-browser.json", {"lanes": {n: {field: field+n for field in ("api", "web", "database")} for n in k.ALLOWED}})
    state = {"items": {"final-gate": {"id": "final-gate", "kind": "final-gate", "branch": branch,
                                    "turns": [{"outcome": "running", "dir": str(td)}]}}}
    e.core.wj(fp.root / "campaign/state.json", state)
    (td / "specs.txt").write_text("\n".join(files)); e.core.wj(td / "browser-list.json", data)
    early = e.mod("early_audit")
    real_run, real_protected = subprocess.run, k.protected
    events, mode = [], ["good"]
    def exact(u):
        return "active" if u == parent else "inactive"
    def runner(cmd, **kwargs):
        if cmd[0] == "git":
            return real_run(cmd, **kwargs)
        if cmd[:2] == ["bash", "-c"]:
            kwargs["stdout"].write(json.dumps(data)); events.append(("list",))
        elif Path(cmd[1]).name == "lane.sh":
            events.append(("up", cmd[3], cmd[4]))
        elif Path(cmd[1]).name == "job.sh":
            step = cmd[2]; lane = step.rsplit("lane", 1)[1]; run_dir = Path(cmd[3]).parent
            assigned = json.loads((run_dir / ("lane"+lane+".json")).read_text())
            results = {t: "skipped" if status == "skipped" else "passed" for t, status in expected.items()
                       if k.SPEC_ROOT+t.split("::",1)[0] in assigned}
            if mode[0] == "partial": results.pop(next(iter(results)))
            report = run_dir / ("lane"+lane+"-results.json"); e.core.wj(report, results)
            e.core.wj(str(report)+".meta.json", {"complete": True, "sha": "f"*40 if mode[0] == "sha" else sha,
                                               "fingerprint": "wrong" if mode[0] == "fixture" else "fp"})
            log = td / (step+".log"); log.write_text("EXIT="+("1" if mode[0] == "exit" else "0")+"\n")
            e.core.wj(td / "jobs" / (step+".json"), {"unit": k.JOB_PREFIX+step+".service", "log": str(log), "turn_dir": str(td)})
            events.append(("job", lane))
        else:
            raise AssertionError("unexpected supervisory command")
        return subprocess.CompletedProcess(cmd, 0, "", "")
    with patch.object(early, "authorization", side_effect=lambda *args: mode[0] == "overlap"), patch.object(k, "A", fp.root), patch.object(k, "C", fp.root/"campaign"), patch.object(k, "PROJ", ""), \
            patch.object(k, "available_memory_mb", return_value=15000), patch.object(k, "unit_state", side_effect=exact), \
            patch.object(k, "protected", side_effect=lambda root, st: real_protected(root, st, exact)), \
            patch.object(k, "stack_ready", return_value=True), patch.object(k, "check_cheap"), patch.object(bc, "fingerprint", return_value="fp"), \
            patch.object(k.subprocess, "run", side_effect=runner), \
            patch.dict(os.environ, {"DEBT_TURN_DIR": str(td), "DEBT_ITEM": "final-gate"}):
        for i, value in enumerate(("good", "overlap", "sha", "fixture", "exit", "partial")):
            mode[0] = value; events.clear()
            (fp.root / "shared/final-browser-leases.json").unlink(missing_ok=True)
            args = argparse.Namespace(tree=str(fp.repo), sha=sha, list=str(td/"browser-list.json"), specs_file=str(td/"specs.txt"),
                                      out=str(td/(value+".json")), step="parallel"+str(i), parent_step="parent")
            if value == "overlap":
                e.core.wj(fp.root/"shared/early-audit-overlap.json", {"browser_lanes": list(k.RUN_LANES[:2]), "parent_unit": parent})
            else:
                (fp.root/"shared/early-audit-overlap.json").unlink(missing_ok=True)
            if value in ("good", "overlap"):
                check(k.run(args) == 0, "complete supervised union failed")
                check(set(json.loads(Path(args.out).read_text())) == set(expected), "success omitted selected identities")
                check([x[1] for x in events if x[0] == "job"] == list(k.RUN_LANES[:2] if value == "overlap" else k.RUN_LANES), "early overlap did not lock exactly two browser lanes or normal shards omitted")
                check([x[1] for x in events if x[0] == "up"] == list(k.RUN_LANES[:2] if value == "overlap" else k.RUN_LANES), "each selected lane must be prepared exactly once")
                check(all(x[2] == str(fp.repo) for x in events if x[0] == "up"), "lanes provisioned another source")
            else:
                refused(lambda: k.run(args), "failed, foreign or partial child receipt passed")
        # No browser may start before actual cheap gates, even with a prior receipt.
        (fp.root / "shared/final-browser-leases.json").unlink(missing_ok=True)
        events.clear()
        with patch.object(k, "check_cheap", side_effect=ValueError("cheap tier failed")):
            refused(lambda: k.run(args), "browser started after cheap-tier failure")
        check(not events, "cheap refusal occurred after browser setup")
        args.step = "low-memory"; events.clear()
        with patch.object(k, "available_memory_mb", return_value=6499):
            refused(lambda: k.run(args), "new independent stack admitted below memory floor")
        check(not any(x[0] in ("up", "job") for x in events), "low-memory refusal started a stack")


def sc_final_browser_measured_serial_flag(e):
    ef = e.mod("efficiency")
    td = e.tmp / "turn"; td.mkdir()
    data = listing(files=6, cases=100)
    e.core.wj(td / "browser-list.json", data)
    e.core.append_jsonl(td / "gate-timings.jsonl", {"tier": "browser", "seconds": 900})
    e.core.append_jsonl(td / "gate-timings.jsonl", {"tier": "browser", "seconds": 900, "inherited_from": "prior"})
    state = {"items": {"final-gate": {"turns": [{"dir": str(td)}]}}}
    rows = getattr(ef, "browser_serial", lambda *args: [])(state, 0, 10000)
    check(rows and rows[0]["cases"] == 600 and rows[0]["positive"] == 594 and rows[0]["observed_browser_seconds"] == 900,
          "large one-worker final census was not measured from actual list/receipts")
    d = {"browser_serial": rows, "turns": [], "chunks": [], "ledger": [], "logs": [], "capacity": [], "engine": [],
         "conc": list(e.mod("campaign_core").CONCURRENCY), "state_conc": None, "lanes": {}}
    check(any("FLAG BROWSER_SERIAL" in f and "disjoint-final-lanes" in f for f in ef.analyze(d, 3600, 10000)["flags"]),
          "doctor did not flag measured serial final browser bottleneck")
    for workers in (0, 2):
        data["config"]["workers"] = workers; e.core.wj(td/"browser-list.json", data)
        check(not ef.browser_serial(state, 0, 10000), "unknown or parallel worker count flagged serial")
    data["config"]["workers"] = 1; e.core.wj(td/"browser-list.json", data)
    e.core.wj(td/"parallel/plan.json", {"lanes": {"4": "x", "5": "y"}})
    check(not ef.browser_serial(state, 0, 10000), "already disjoint census flagged serial")


def sc_final_browser_cheap_and_exact_unit_admission(e):
    k, go = e.mod("final_browser"), e.mod("gate_order")
    rows = [{"name": str(i), "tier": tier, "rc": 0, "tree": "key"}
            for i, tier in enumerate(("typecheck", "unit", "debt"))]
    td = e.tmp / "turn"; td.mkdir()
    with patch.object(go, "tree_key", return_value="key"), patch.object(go, "rows", return_value=rows):
        k.check_cheap(e.tmp, td)
    for mutation in ("missing", "skipped", "override", "failed"):
        bad = copy.deepcopy(rows)
        if mutation == "missing": bad.pop()
        else: bad[-1]["rc" if mutation == "failed" else mutation] = 1
        with patch.object(go, "tree_key", return_value="key"), patch.object(go, "rows", return_value=bad):
            refused(lambda: k.check_cheap(e.tmp, td), "unexecuted or red cheap tier admitted browser")
    e.core.wj(td/"gate-pending-static.json", {"tree": "key", "tier": "debt"})
    with patch.object(go, "tree_key", return_value="key"), patch.object(go, "rows", return_value=rows):
        refused(lambda: k.check_cheap(e.tmp, td), "pending current-source cheap gate admitted browser")
    endpoints = {"lanes": {n: {field: field+n for field in ("api", "web", "database")} for n in ("4", "5")}}
    k.independent_endpoints(endpoints, ["4", "5"])
    for field in ("api", "web", "database"):
        bad = copy.deepcopy(endpoints); bad["lanes"]["5"][field] = bad["lanes"]["4"][field]
        refused(lambda: k.independent_endpoints(bad, ["4", "5"]), "shards share a live endpoint/database")
    unit = "audit-job.service"
    def response(identity, load, state):
        return subprocess.CompletedProcess([], 0, f"Id={identity}\nLoadState={load}\nActiveState={state}\n", "")
    for answer, expected in ((response(unit, "loaded", "active"), "active"),
                             (response(unit, "loaded", "inactive"), "inactive"),
                             (response(unit, "not-found", "inactive"), "inactive"),
                             (response("foreign.service", "loaded", "inactive"), "unknown"),
                             (response(unit, "error", "inactive"), "unknown"),
                             (subprocess.CompletedProcess([], 1, "", "bus unavailable"), "unknown")):
        with patch.object(k.subprocess, "run", return_value=answer):
            check(k.unit_state(unit) == expected, "unproven exact unit state released ownership")


SCENARIOS = [sc_final_browser_disjoint_union, sc_final_browser_candidate_checkpoint_source, sc_final_browser_lane_ownership, sc_final_browser_supervised_orchestration, sc_final_browser_measured_serial_flag, sc_final_browser_cheap_and_exact_unit_admission]
