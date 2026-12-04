"""Parked-family handoff regression (incident 169); no real app, model or network."""
from __future__ import annotations

import copy
import json
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def sc_campaign_parked_followups_durable_handoff(e):
    """A parked family stops holding the final gate only after durable export; it still blocks audit close."""
    k = e.mod("campaign_core")
    fp = e.fake()
    p = e.core.Pipeline(fp.root)
    e.core.wj(p.final_file, {"phase": "done"})
    queue = fp.root / "shared" / "consolidation-queue.jsonl"
    row = {"id": "debt-audit-teams-fu01", "key": "concept:teams-fu01", "reason": "parked",
           "cases": ["C"], "files": ["apps/web/src/team.js"], "status": "queued", "required": True}
    e.core.append_jsonl(queue, row)
    check(any("required consolidation" in b for b in p.completion_blockers()),
          "a required unfinished family allowed the audit to report complete")
    check(not p.complete_check(), "run-complete was written with required consolidation queued")
    queue.unlink()
    item = {"id": "teams", "kind": "area", "status": "parked", "reason": "work budget spent",
            "unresolved_followups": True, "cases": ["C"], "turns": [{"receipt": "retained.json", "budget": 2}],
            "turn_budget": 4, "fu_chunks": [
                {"n": n, "state": state, "files": [f"src/family{n}.js"], "work_turns": n,
                 "receipt": {"gates": ["retained.json"]}, "budget": 2}
                for n, state in enumerate(("pending", "blocked", "abandoned", "active", "landed"), 1)]}
    facts = {"live_jobs": [], "source_dirty": False, "census_known": True,
             "source_branch": "retained-work", "source_sha": fp.pin}
    for bad in ({"live_jobs": ["host-gate"]}, {"live_jobs": None}, {"source_dirty": True},
                {"source_dirty": None}, {"census_known": False}, {"source_sha": "unknown"}):
        original = copy.deepcopy(item)
        try:
            k.export_parked_followups(item, queue, **{**facts, **bad})
            raise AssertionError(f"unsafe export accepted: {bad}")
        except ValueError:
            pass
        check(item == original and not queue.exists(), "unsafe export changed source or queue")
    unknown = copy.deepcopy(item)
    unknown["fu_chunks"][0]["state"] = "unknown"
    try:
        k.export_parked_followups(unknown, queue, **facts)
        raise AssertionError("unknown family census accepted")
    except ValueError:
        pass
    for text in ('{"bad":', '[]\n', json.dumps({**row, "required": "true"}) + '\n',
                 json.dumps(row) + '\n' + json.dumps(row) + '\n'):
        queue.write_text(text)
        original = copy.deepcopy(item)
        try:
            k.export_parked_followups(item, queue, **facts)
            raise AssertionError("malformed queue accepted")
        except ValueError:
            pass
        check(item == original and queue.read_text() == text, "malformed queue was overwritten or source closed")
        check(any("malformed" in b for b in p.completion_blockers()), "corrupt queue allowed completion")
    queue.unlink()
    original = copy.deepcopy(item)
    with patch.object(k.os, "replace", side_effect=OSError("simulated durable write failure")):
        try:
            k.export_parked_followups(item, queue, **facts)
            raise AssertionError("failed queue write accepted")
        except OSError:
            pass
    check(item == original and not queue.exists(), "source closed before durable queue write")
    # A failure after replacement but before directory sync must still leave source ownership open.
    real_fsync, sync_calls = k.os.fsync, []
    def fail_directory_sync(fd):
        sync_calls.append(fd)
        if len(sync_calls) == 3:
            raise OSError("simulated directory sync failure")
        return real_fsync(fd)
    with patch.object(k.os, "fsync", side_effect=fail_directory_sync):
        try:
            k.export_parked_followups(item, queue, **facts)
            raise AssertionError("failed directory sync accepted")
        except OSError:
            pass
    check(item == original and queue.exists(), "source closed before directory sync")
    ids = k.export_parked_followups(item, queue, **facts)
    check(len(ids) == 4 and len(set(ids)) == 4, "not every unresolved state exported exactly once")
    rows = k.consolidation_rows(queue)
    check(item["status"] == "parked" and not item["unresolved_followups"] and k.dep_settled(item["status"], item["kind"]),
          "parked area still holds the final gate")
    for idx, result in enumerate(rows):
        check(result["original_family"] == original["fu_chunks"][idx], "family receipts or budget lost")
        check(result["source_branch"] == facts["source_branch"] and result["source_sha"] == fp.pin
              and result["source_turns"] == original["turns"] and result["source_budgets"] == {"turn_budget": 4},
              "retained branch, sha, turns or budget lost")
        check(result["required"] and result["source"] == "campaign-deferred" and result["status"] == "queued", "handoff contract")
        check(item["fu_chunks"][idx]["state"] == "deferred-to-audit" and item["fu_chunks"][idx]["prior_state"] == original["fu_chunks"][idx]["state"],
              "original ownership not closed with prior state retained")
    check(item["deferred_followups"] == sorted(ids), "required handoff census was not retained in campaign state")
    census = fp.root / "debt-campaign" / "state.json"
    e.core.wj(census, {"items": {"teams": item}})
    saved_queue = queue.read_text()
    queue.unlink()
    check(len(p.consolidation_blockers()) == 4, "missing queue dropped deferred required IDs")
    queue.write_text("")
    check(len(p.consolidation_blockers()) == 4, "empty queue dropped deferred required IDs")
    queue.write_text(saved_queue)
    saved_census = census.read_text()
    census.write_text('{"bad":')
    check(any("census" in b for b in p.consolidation_blockers()), "unknown campaign census allowed close")
    census.write_text(saved_census)
    before = queue.read_text()
    check(k.export_parked_followups(item, queue, **facts) == ids and queue.read_text() == before, "repeat export was not idempotent")
    # Crash after durable queue write but before saving campaign state: retry the old source snapshot.
    check(k.export_parked_followups(original, queue, **facts) == ids and queue.read_text() == before, "crash retry duplicated families")
    evidence = fp.root / "shared" / "centralization-receipt.txt"
    evidence.write_text("shared implementation and migrated callers; safety net passed\n")
    for result in rows:
        result.update(status="done", landed_sha=fp.pin, evidence=str(evidence))
    def save():
        queue.write_text("".join(json.dumps(r) + "\n" for r in rows))
    save()
    check(not p.consolidation_blockers() and p.complete_check(), "valid landed proof did not settle required work")
    done = queue.read_text()
    k.export_parked_followups(item, queue, **facts)
    check(queue.read_text() == done, "repeat export reset completed centralization")
    for bad in ({"required": False}, {"status": "parked"}, {"landed_sha": "bad"}, {"evidence": []},
                {"evidence": "shared/missing-receipt"}, {"evidence": [str(evidence), "missing"]}):
        previous = copy.deepcopy(rows[0])
        rows[0].update(bad)
        save()
        check(p.consolidation_blockers(), f"incomplete proof accepted: {bad}")
        rows[0] = previous
    evidence.write_text("")
    save()
    check(p.consolidation_blockers(), "empty receipt accepted")
    evidence.write_text("proof\n")
    fp.git("checkout", "-qb", "unlanded-consolidation")
    (fp.repo / "unlanded.txt").write_text("retained work\n")
    fp.git("add", "unlanded.txt")
    fp.git("commit", "-qm", "unlanded centralization")
    rows[0]["landed_sha"] = fp.git("rev-parse", "HEAD")
    save()
    check(p.consolidation_blockers(), "an unlanded retained commit counted as completion")
    # The actual consolidation consumer claims an exported family and retains evidence at settlement.
    rows[0]["status"] = "queued"
    save()
    hs = e.mod("clean_repair").Hotspots(fp.root / "shared")
    check(hs.claim()["id"] == rows[0]["id"], "exported family cannot be claimed by the consolidation worker")
    check(hs.settle(rows[0]["id"], fp.pin, evidence=str(evidence)), "exported family did not clear its claimed hotspot")
    check(not p.consolidation_blockers(), "consumer failed to retain required landed evidence")


def sc_campaign_recovery_lane_handoff(e):
    """Resume preserves only proven live recovery ownership, with unknown/stale/orphan negative controls."""
    k = e.mod("campaign_core")
    reservations = {"1": {"owner": "campaign"}, "2": {"owner": "campaign"}}
    lease = {"unit": "recovery-teams.service", "item": "teams", "required_ids": ["debt-audit-teams-fu01"], "job_prefix": "teams-gate"}
    leases = {"1": lease}
    live = [lease["unit"], "teams-gate-browser.service", "campaign-orphan.service"]
    result = k.recovery_lane_handoff(reservations, leases, live, census_known=True)
    check(result["retained"] == {"1": reservations["1"]} and result["release"] == {"2": reservations["2"]}, "recovery lane released or unused lane retained")
    check(result["owned_units"] == sorted(live[:2]) and result["orphan_units"] == live[2:], "owned gates treated as orphan or unrelated job claimed")
    facts = {"reserved_lanes": result["retained"], "recovery_leases": leases,
             "recovery_live_units": live[:2], "recovery_census_known": True}
    lane_check = lambda f: dict(k.resume_checks(f))["lane reservations released or verified recovery-owned"]
    check(lane_check(facts), "verified recovery lane blocked audit resume")
    for changed in ({"reserved_lanes": reservations}, {"recovery_census_known": False},
                    {"recovery_live_units": []}, {"recovery_live_units": live}, {"recovery_leases": {}}):
        check(not lane_check({**facts, **changed}), f"unverified residual reservations accepted: {changed}")
    check(k.recovery_lane_handoff(reservations, leases, [], census_known=True)["release"] == reservations, "inactive clean helper held lane")
    for args in ((reservations, leases, ["teams-gate-browser.service"], True),
                 (reservations, leases, live, False), (reservations, leases, None, True),
                 (reservations, {"3": lease}, live, True),
                 (reservations, {"1": {**lease, "job_prefix": ""}}, live, True)):
        try:
            k.recovery_lane_handoff(*args[:3], census_known=args[3])
            raise AssertionError("unsafe recovery lane handoff accepted")
        except ValueError:
            pass


def sc_campaign_deadlock_detector(e):
    """A fresh idle planner points at the parked-family blocker; holds, stale and active plans do not."""
    eff = e.mod("efficiency")
    st = {"last_tick": 1000, "concurrency": {"ready": 0, "running": 0}, "items": {
        "teams": {"status": "parked", "unresolved_followups": True},
        "final-gate": {"status": "pending", "deps": ["teams"]}}}
    expected = [{"item": "final-gate", "blockers": ["teams"], "ts": 1000}]
    check(eff.campaign_deadlock(st, 1010) == expected, "parked-family deadlock was invisible")
    for negative in ({**st, "last_tick": 1}, {**st, "holds": {"reasons": ["disk"]}},
                     {**st, "concurrency": {"ready": 1, "running": 0}}, {**st, "concurrency": {"ready": 0, "running": 1}}):
        check(not eff.campaign_deadlock(negative, 1010), "healthy/held/stale planner reported deadlock")
    for field, value in (("gate_wait", {"unit": "gate"}), ("mac_held", True),
                         ("turns", [{"outcome": "running"}]), ("unresolved_followups", False)):
        negative = copy.deepcopy(st)
        negative["items"]["teams"][field] = value
        check(not eff.campaign_deadlock(negative, 1010), f"{field} reported deadlock")
    data = {"turns": [], "chunks": [], "ledger": [], "logs": [], "capacity": [], "engine": [],
            "conc": [(0, 1)], "state_conc": st["concurrency"], "lanes": {}, "campaign_deadlocks": expected}
    report = eff.analyze(data, 3600, 1010)
    check(any("FLAG DEADLOCK" in f and "durable-audit-handoff" in f for f in report["flags"]), "deadlock not emitted as actionable FLAG")


def sc_gate_npm_ci_project_cwd(e):
    """Incident 170: actual npm ci/aliases run at the nested manifest, keeping original Git receipt identity."""
    gate = e.mod("gate_order")
    fp = e.fake()
    project = fp.repo / "project"
    project.mkdir()
    (project / "package.json").write_text('{}')
    (project / "package-lock.json").write_text('{"lockfileVersion":3}')
    tools = fp.root / "fake-npm"
    tools.mkdir()
    npm = tools / "npm"
    npm.write_text(f"#!{sys.executable}\nimport json,os,pathlib,sys\npathlib.Path(os.environ['NPM_PROBE']).write_text(json.dumps({{'cwd':os.getcwd(),'argv':sys.argv[1:]}}))\n")
    npm.chmod(0o755)
    receipts, observed = fp.root / "ci-receipts", fp.root / "npm-observed.json"
    caller = fp.root / "caller"
    caller.mkdir()
    env = {**os.environ, "PATH": str(tools) + os.pathsep + os.environ["PATH"], "GATE_NPM_SUBDIRS": "project",
           "DEBT_TURN_DIR": str(receipts), "NPM_PROBE": str(observed)}
    commands = [["npm", "ci"], ["npm", "--ignore-scripts", "ci"], ["npm", "ci", "--ignore-scripts"],
                ["npm", "--silent", "ci", "--no-audit"]] + [["npm", alias] for alias in ("clean-install", "ic", "install-clean", "isntall-clean")]
    for n, command in enumerate(commands):
        result = subprocess.run([sys.executable, gate.__file__, "run", f"ci-{n}", "--tier", "typecheck", "--tree", str(fp.repo), "--", *command],
                                cwd=caller, env=env, capture_output=True, text=True)
        check(result.returncode == 0, result.stderr)
        check(json.loads(observed.read_text()) == {"cwd": str(project), "argv": command[1:]}, f"wrong npm ci cwd: {command}")
        check(gate.rows(receipts)[-1]["tree"] == gate.tree_key(fp.repo), "package cwd changed gate receipt tree identity")
    for command in (["npm", "--prefix", str(project), "ci"], ["npm", "--prefix=" + str(project), "ci"], ["npm", "--global", "ci"]):
        check(gate.command_cwd(command, fp.repo) == str(fp.repo), "explicit npm mode cwd changed")
    (fp.repo / "package.json").write_text('{}')
    check(gate.command_cwd(["npm", "ci"], fp.repo) == str(fp.repo), "root manifest ignored")
    (fp.repo / "package.json").unlink()
    (project / "package.json").unlink()
    observed.unlink()
    count = len(gate.rows(receipts))
    result = subprocess.run([sys.executable, gate.__file__, "run", "ci-missing", "--tier", "typecheck", "--tree", str(fp.repo), "--", "npm", "ci"],
                            cwd=caller, env=env, capture_output=True, text=True)
    check(result.returncode == 2 and "no package.json" in result.stderr and not observed.exists(), "missing manifest launched npm")
    check(len(gate.rows(receipts)) == count, "manifest failure consumed gate receipt")


SCENARIOS = [sc_campaign_parked_followups_durable_handoff, sc_campaign_recovery_lane_handoff, sc_campaign_deadlock_detector, sc_gate_npm_ci_project_cwd]
