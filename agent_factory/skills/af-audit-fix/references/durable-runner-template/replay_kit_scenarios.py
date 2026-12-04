"""Replay scenarios for the reusable kit pieces (landing gate, recheck runner, lane stack, fixture kit, supervision
scripts). Each runs against fake_project.FakeProject: no real app, laptop, network or model. replay-test.py runs them
after its own scenarios; each names the incident-ledger rows it enforces (RT:<name> in ../incident-ledger.md)."""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path


def check(cond, msg):
    if not cond:
        raise AssertionError(msg)


def gate(e, fp, slot=1, **cfg):
    lg = e.mod("landing_gate")
    return lg, lg.Gate(fp.root, {**fp.gate_cfg, **cfg}, fp.pipeline_cfg, slot=slot)


def decisions(e, root, case=None):
    rows = e.core.rows(Path(root) / "shared" / "decisions.jsonl")
    return [r for r in rows if case is None or r["case"] == case]


FIX = {"apps/web/src/team.js": "export const save = 'ok'\n",
       "apps/web/src/team.test.js": 'test("renders", "src/team.js", "export")\n'
                                    'test("old red on the tip", "src/gone.js", "x")\n'
                                    'test("saves the team", "src/team.js", "save = \'ok\'")\n'}


API_FIX = {"apps/api/src/route.js": "export const route = 'v2'\n",
           "apps/api/src/route.test.js": 'test("route exists", "src/route.js", "route")\ntest("v2", "src/route.js", "v2")\n'}


# ---- landing gate ----------------------------------------------------------------------------------------
def sc_gate_lands_with_baseline_and_owning_package(e):
    """Rows 72-74, 87: tests run in the owning package via a JSON report; a test red on the tip is excluded; scoped tiers."""
    fp = e.fake()
    sha = fp.candidate(e.core, "C1", FIX)
    lg, g = gate(e, fp)
    out = g.land_one("C1")
    row = decisions(e, fp.root, "C1")[-1]
    check(out == "landed", f"good repair lands, got {out}: {row.get('reasons')}")
    check(fp.git("rev-parse", "audit-fix-landing") == row["tip"], "landing branch moved to the landed tip")
    check(lg.GATE_TRAILER in fp.git("log", "-1", "--format=%B", "audit-fix-landing"), "landing commit carries the gate trailer")
    check(row["checks"]["preexisting_failures"]["web"] == 1, f"the red-on-tip test is excluded, not charged: {row['checks']}")
    check(row["checks"]["before_fix"]["failed"] and not row["checks"]["after_fix"]["failed"], "fails before, passes after")
    tests = fp.calls("test")
    check(tests and all(c["cwd"].endswith("apps/web") for c in tests), "every test run in the owning package directory")
    check(any("--related" in c["argv"] for c in tests), "related tests, not a whole-suite run")
    check(e.core.Pipeline(fp.root).lease("C1")["state"] == "landed", "lease landed")
    check(e.core.Pipeline(fp.root).recheck()["cases"]["C1"]["state"] == "landed", "awaits its browser recheck")
    check(row["work_commit"] == sha and row["review"]["verdict"] == "approve", "reviewer approved, decision logged")
    check(not (fp.root / "shared" / "candidates" / "C1.json").exists(), "candidate archived")


def sc_gate_regression_proof_and_flake(e):
    """Row 87: one flake rerun; a test that passes without the fix proves nothing."""
    fp = e.fake()
    no_proof = {"apps/web/src/team.js": "export const save = 'ok' // tidy\n",
                "apps/web/src/team.test.js": FIX["apps/web/src/team.test.js"].replace("save = 'ok'", "export const")}
    fp.candidate(e.core, "R1", no_proof)
    _, g = gate(e, fp)
    check(g.land_one("R1") == "rejected", "a test that passes without the change is no regression proof")
    check(any("none of the added/changed tests fails" in r for r in decisions(e, fp.root, "R1")[-1]["reasons"]), "named reason")
    check(e.core.Pipeline(fp.root).lease("R1")["attempts"] == 1, "a real rejection is charged")
    fp.git("update-ref", "refs/heads/audit-fix-work", fp.pin)
    flaky = dict(FIX)
    flaky["apps/web/src/team.test.js"] = FIX["apps/web/src/team.test.js"] + 'test("timing", "src/team.js", "FLAKY")\n'
    fp.candidate(e.core, "F1", flaky)
    out = g.land_one("F1")
    row = decisions(e, fp.root, "F1")[-1]
    check(out == "landed", f"a test that fails once and passes on the rerun is flaky, not a rejection: {row['reasons']}")


def sc_gate_static_rules(e):
    """Rows 59, 67, 69, 111: test-only without proof, undeclared files, removed assertions, destructive migrations,
    verify-first evidence that does not match the handoff."""
    fp = e.fake()
    _, g = gate(e, fp)
    fp.candidate(e.core, "S1", {"apps/web/src/team.test.js": FIX["apps/web/src/team.test.js"]})
    g.land_one("S1")
    check(any("test-only" in r for r in decisions(e, fp.root, "S1")[-1]["reasons"]), "test-only without a no_change_proof")
    fp.git("update-ref", "refs/heads/audit-fix-work", fp.pin)
    fp.candidate(e.core, "S2", {**FIX, "apps/api/src/route.js": "export const route = 'v2'\n"}, declared=list(FIX))
    g.land_one("S2")
    check(any("did not declare" in r for r in decisions(e, fp.root, "S2")[-1]["reasons"]), "undeclared file swept in")
    fp.git("update-ref", "refs/heads/audit-fix-work", fp.pin)
    weak = {"apps/web/src/team.js": FIX["apps/web/src/team.js"],
            "apps/web/src/team.test.js": 'test("renders", "src/team.js", "export")\n'
                                         'test("saves the team", "src/team.js", "save = \'ok\'")\n'
                                         "expect(x).toBeTruthy()\n"}
    fp.candidate(e.core, "S3", weak)
    reasons = decisions(e, fp.root, "S3")[-1]["reasons"] if g.land_one("S3") else []
    check(any("weakening" in r for r in reasons), f"weak assertion refused: {reasons}")
    fp.git("update-ref", "refs/heads/audit-fix-work", fp.pin)
    mig = {**FIX, "apps/api/src/migrations/0002_drop.sql": "ALTER TABLE teams DROP COLUMN name;\n",
           "apps/api/src/migrations/migration.test.js": 'test("migrates", "src/route.js", "route")\n'}
    fp.candidate(e.core, "S4", mig, needs_migration=True)
    g.land_one("S4")
    reasons = decisions(e, fp.root, "S4")[-1]["reasons"]
    check(any("not additive" in r and "DROP" in r for r in reasons), f"destructive migration refused: {reasons}")
    fp.git("update-ref", "refs/heads/audit-fix-work", fp.pin)
    fp.candidate(e.core, "S5", FIX)
    cand = e.core.rj(fp.root / "shared/candidates/S5.json", {})
    cand["recheck_evidence"]["viewport"] = "390x844"
    e.core.wj(fp.root / "shared/candidates/S5.json", cand)
    g.land_one("S5")
    check(any("verify-first" in r and "viewport" in r for r in decisions(e, fp.root, "S5")[-1]["reasons"]),
          "evidence on another viewport than the recheck's is refused before any test runs")
    check(not fp.calls("test"), "static rejections cost no test run")


SPELL_BASE = {"apps/api/src/migrations/0001_jobs.sql":
              "CREATE TABLE jobs (status text CHECK (status IN ('queued', 'cancelled')), cancelled_at timestamptz);\n",
              "apps/api/src/jobs.js": "export const isLive = (job) => job.cancelledAt == null\n"}
SPELL_HOW_BITS = ("exact quoted literal", "display text", "must be American")


def spell_project(e):
    """A fake project whose landing tip stores the British value 'cancelled' (a migration) and has cancelledAt."""
    fp = e.fake()
    fp.write(SPELL_BASE)
    fp.git("add", "-A")
    fp.git("commit", "-q", "-m", "jobs schema")
    base = fp.git("rev-parse", "HEAD")
    for branch in ("audit-fix-landing", "audit-fix-work"):
        fp.git("update-ref", f"refs/heads/{branch}", base)
    return fp, base


def spelling_reasons(e, fp, case):
    return [r for r in decisions(e, fp.root, case)[-1]["reasons"] if r.startswith("spelling")]


def sc_gate_spelling_stored_literal_allowed(e):
    """Row 117: a British value the landing tip already stores ('cancelled' in a migration), used as that exact literal
    in product code and a test, and an identifier that already exists (cancelledAt), pass the spelling rule and land."""
    fp, _ = spell_project(e)
    lg, g = gate(e, fp)
    allow = g.spelling_allow()
    check(allow["values"] == {"cancelled"} and "cancelledAt" in allow["idents"], f"allow-list from the tip: {allow}")
    ok = {"apps/api/src/route.js": "export const route = 'v2'\nexport const stopped = (job) => job.status === 'cancelled' && job.cancelledAt\n",
          "apps/api/src/route.test.js": API_FIX["apps/api/src/route.test.js"] + 'test("stored status", "src/route.js", "\'cancelled\'")\n'}
    fp.candidate(e.core, "SP1", ok)
    out = g.land_one("SP1")
    row = decisions(e, fp.root, "SP1")[-1]
    check(out == "landed" and not spelling_reasons(e, fp, "SP1"), f"stored literal refused: {out} {row.get('reasons')}")


def sc_gate_spelling_ui_copy_rejected_with_help(e):
    """Row 117: "Cancelled" in JSX text or UI copy is rejected; the reason names the word, the American form and how to
    comply. The allow-list is the landing tip's, so the candidate cannot allow-list its own copy."""
    fp, base = spell_project(e)
    _, g = gate(e, fp)
    ui = {"apps/web/src/team.js": FIX["apps/web/src/team.js"] + "export const label = 'Cancelled'\n",
          "apps/web/src/Badge.jsx": "export const Badge = () => <span>Cancelled</span>\n",
          "apps/web/src/team.test.js": FIX["apps/web/src/team.test.js"]}
    fp.candidate(e.core, "SP2", ui)
    check(g.land_one("SP2") == "rejected", "UI copy with British spelling landed")
    bad = spelling_reasons(e, fp, "SP2")
    check(len(bad) == 2 and any("JSX text" in r for r in bad) and any("UI copy" in r for r in bad), f"reasons: {bad}")
    check(all(len(r.split(" Line: ")[0]) <= 300 for r in bad), "the how-to-comply part must survive the 300/400-char caps")
    check(all("'Cancelled'" in r and "'Canceled'" in r and all(x in r for x in SPELL_HOW_BITS) for r in bad), f"message: {bad}")
    fp.git("update-ref", "refs/heads/audit-fix-work", base)
    own = {**FIX, "apps/api/src/migrations/0002_more.sql": "ALTER TABLE jobs ADD COLUMN reason text DEFAULT 'cancelling';\n",
           "apps/api/src/migrations/migration.test.js": 'test("migrates", "src/route.js", "route")\n'}
    fp.candidate(e.core, "SP3", own, needs_migration=True)
    g.land_one("SP3")
    check(any("'cancelling'" in r for r in spelling_reasons(e, fp, "SP3")), "a candidate's own migration allow-listed its value")
    check(not fp.calls("test"), "spelling rejections cost no test run")


def sc_gate_spelling_new_identifier_rejected(e):
    """Row 117: a new identifier isCancelled is rejected (naming isCanceled) even on a line whose stored literal passes."""
    fp, _ = spell_project(e)
    _, g = gate(e, fp)
    ident = {"apps/api/src/route.js": "export const route = 'v2'\nexport const isCancelled = (job) => job.status === 'cancelled'\n",
             "apps/api/src/route.test.js": API_FIX["apps/api/src/route.test.js"]}
    fp.candidate(e.core, "SP4", ident)
    check(g.land_one("SP4") == "rejected", "a new British identifier landed")
    bad = spelling_reasons(e, fp, "SP4")
    check(len(bad) == 1 and "new identifier" in bad[0] and "'isCanceled'" in bad[0], f"reasons: {bad}")
    check(all(x in bad[0] for x in SPELL_HOW_BITS), f"message lacks how to comply: {bad[0]}")


def sc_gate_infra_parked_not_charged(e):
    """Rows 75, 86: rc 137 and a runner exit without a report are infrastructure: parked with backoff, never charged."""
    fp = e.fake()
    _, g = gate(e, fp)
    for case, marker in (("I1", "OOM_ME"), ("I2", "NO_REPORT")):
        fp.git("update-ref", "refs/heads/audit-fix-work", fp.pin)
        fp.candidate(e.core, case, {**FIX, "apps/web/src/team.js": f"export const save = 'ok' // {marker}\n"})
        out = g.land_one(case)
        cand = e.core.rj(fp.root / f"shared/candidates/{case}.json", {})
        check(out == "infra-parked" and cand.get("infra") == 1 and cand["next_gate_at"] > time.time(),
              f"{marker}: parked with backoff, got {out}")
        check(e.core.Pipeline(fp.root).lease(case)["attempts"] == 0, f"{marker}: not charged")
    lg, g = gate(e, fp, max_infra_parks=2)
    g.land_one("I1")
    check(decisions(e, fp.root, "I1")[-1]["decision"] == "rejected", "after max_infra_parks the attempt is charged so the queue drains")


def sc_gate_typecheck_and_boot(e):
    """Row 79: a change the typecheck accepts but the runtime cannot load is refused by the boot check."""
    fp = e.fake()
    fp.candidate(e.core, "B1", {**FIX, "apps/web/src/team.js": "export const save = 'ok' // BOOT_FAIL\n"})
    _, g = gate(e, fp)
    g.land_one("B1")
    row = decisions(e, fp.root, "B1")[-1]
    check(row["checks"]["typecheck"]["web"] == "passed" and "boot failed in web" in row["reasons"][0], f"boot refused: {row['reasons']}")


def sc_gate_review_fix_in_place(e):
    """Rows 62, 76, 88: owner rules and the file:line rule in the reviewer prompt; a fixable rejection gets ONE review-fix
    turn in place, then the mechanical gates again and no second review round."""
    fp = e.fake()
    fp.candidate(e.core, "V1", FIX)
    fp.queue("reviewer-queue.json", [{"verdict": "reject", "fixable": True, "reasons": ["assert the saved name too"]}])
    fp.queue("fix-queue.json", [[{"path": "apps/web/src/team.test.js", "append": 'test("name kept", "src/team.js", "save")\n'}]])
    _, g = gate(e, fp)
    out = g.land_one("V1")
    rows = [r["decision"] for r in decisions(e, fp.root, "V1")]
    check(out == "landed-after-review-fix", f"review-fixed candidate lands: {rows}")
    check(rows == ["review-fix-started", "landed-after-review-fix"], f"one review round: {rows}")
    prompts = fp.prompts("reviewer")
    check(len(prompts) == 1, "the reviewer is asked once")
    check("last-write-wins on save" in prompts[0] and "file:line" in prompts[0], "owner rules and the file:line rule reach the reviewer")
    check("assert the saved name too" in fp.prompts("fix")[0], "the fix turn gets the findings")
    check("name kept" in fp.git("show", "audit-fix-landing:apps/web/src/team.test.js"), "the fix landed with the repair")
    fp.git("update-ref", "refs/heads/audit-fix-work", fp.pin)
    fp.candidate(e.core, "V2", API_FIX)
    fp.queue("reviewer-queue.json", [{"verdict": "reject", "fixable": False, "reasons": ["wrong dialog"]}])
    check(g.land_one("V2") == "rejected", "a non-fixable rejection is a rejection")


def sc_gate_no_change_routes(e):
    """Rows 55-57: a test-only commit with a no_change_proof whose tests pass on the tip lands and closes (or, in the loop,
    goes to a browser recheck); a test that fails on the tip means the defect reproduces."""
    fp = e.fake()
    _, g = gate(e, fp)
    passing = {"apps/web/src/team.test.js": FIX["apps/web/src/team.test.js"].replace("save = 'ok'", "save")}
    fp.candidate(e.core, "N0", {"apps/web/src/n0.test.js": 'test("z", "src/team.js", "save")\n'}, no_change_proof={"items": ["passes on the tip"]},
                 evidence=False)
    check(g.land_one("N0") == "recheck-without-change", "row 120: no verbatim-replay evidence -> a browser recheck decides")
    check(e.core.Pipeline(fp.root).recheck()["cases"]["N0"]["state"] == "landed", "not closed without replay evidence")
    fp.candidate(e.core, "N1", passing, no_change_proof={"items": ["passes on the tip"]})
    check(g.land_one("N1") == "landed-no-change", "outside the loop, with replay evidence: closed as passed")
    check(e.core.Pipeline(fp.root).recheck()["cases"]["N1"]["state"] == e.core.CNR, "closed: could not reproduce")
    fp.candidate(e.core, "N2", {"apps/web/src/extra.test.js": 'test("x", "src/team.js", "save")\n'},
                 no_change_proof={"items": [1]}, lease={"converge": True})
    check(g.land_one("N2") == "recheck-without-change", "inside the loop: routed to a browser recheck")
    fp.candidate(e.core, "N3", {"apps/web/src/n3.test.js": 'test("y", "src/team.js", "save = \'ok\'")\n'},
                 no_change_proof={"items": [1]})
    check(g.land_one("N3") == "rejected" and "reproduces" in decisions(e, fp.root, "N3")[-1]["reasons"][0],
          "a proof test that fails on the tip: the defect reproduces")


def sc_gate_two_slots(e):
    """Row 77: two slots with disjoint packages; slot 2 yields to an idle slot 1; a slot whose base moved replays its
    tested change onto the new tip under the landing lock."""
    fp = e.fake()
    api = API_FIX
    fp.candidate(e.core, "W1", FIX)
    fp.git("update-ref", "refs/heads/audit-fix-work", fp.pin)
    fp.candidate(e.core, "A1", api)
    _, g1 = gate(e, fp, slot=1)
    _, g2 = gate(e, fp, slot=2, slot_yield_s=3600)
    g1.write_slot(None, [])
    check(g2.claim() is None, "slot 2 leaves new work to an idle slot 1")
    check(g1.claim() == "W1", "slot 1 takes the oldest")
    _, g2 = gate(e, fp, slot=2)
    check(g2.claim() == "A1", "slot 2 takes a candidate in a disjoint package")
    base = g2.prep()
    g2.prep = lambda: base   # slot 2 checked A1 on the old tip while slot 1 landed W1 (the race, made deterministic)
    check(g1.land_one("W1") == "landed", "slot 1 lands first")
    check(g2.land_one("A1") == "landed", "slot 2 replays its tested change onto the moved tip")
    msg = fp.git("log", "-1", "--format=%B", "audit-fix-landing")
    check("Gate-Slot: 2" in msg and "replayed onto" in msg, "replay recorded")
    check(fp.git("show", "audit-fix-landing:apps/web/src/team.js").startswith("export const save = 'ok'"), "slot 1's landing kept")
    (g1.slots_dir / "1.json").unlink(missing_ok=True)


def sc_gate_stop_between_cases(e):
    """Row 78: SIGTERM never stops the gate inside a case; it finishes the case and exits before the next."""
    fp = e.fake()
    fp.candidate(e.core, "T1", FIX)
    fp.git("update-ref", "refs/heads/audit-fix-work", fp.pin)
    fp.candidate(e.core, "T2", {"apps/api/src/route.js": "export const route = 'v2'\n",
                                "apps/api/src/route.test.js": 'test("v2", "src/route.js", "v2")\n'})
    os.utime(fp.root / "shared/candidates/T2.json", (time.time() + 5, time.time() + 5))
    env = {**os.environ, "STUB_TEST_SLEEP": "0.4", "PYTHONPATH": str(e.bindir)}
    proc = subprocess.Popen([sys.executable, str(e.bindir / "landing_gate.py"), "--root", str(fp.root), "land"], env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    slot = fp.root / "shared/gate-slots/1.json"
    t0 = time.time()
    while time.time() - t0 < 30 and (e.core.rj(slot, {}).get("case") != "T1"):
        time.sleep(0.05)
    time.sleep(0.3)
    proc.send_signal(signal.SIGTERM)
    out = proc.communicate(timeout=120)[0]
    check(proc.returncode == 0, f"clean exit: {out[-600:]}")
    check([r["decision"] for r in decisions(e, fp.root, "T1")] == ["landed"], f"the case in flight finished: {out[-600:]}")
    check(not decisions(e, fp.root, "T2") and (fp.root / "shared/candidates/T2.json").exists(), "the next case waits")


def sc_gate_conflict_and_foreign_landings(e):
    """Row 70: only the gate lands (a hand merge is listed); a conflict with the tip is requeued once, refunded."""
    fp = e.fake()
    lg, g = gate(e, fp)
    fp.candidate(e.core, "X1", FIX)
    wt = fp.root / "hand"
    fp.git("worktree", "add", "-q", str(wt), "audit-fix-landing")
    fp.write({"apps/web/src/team.js": "export const save = 'hand'\n"}, wt)
    subprocess.run(["git", "-C", str(wt), "commit", "-qam", "hand merge"], check=True, capture_output=True)
    check(g.foreign_landings(fp.pin) == [fp.git("rev-parse", "audit-fix-landing")], "a hand merge is listed")
    check(g.land_one("X1") == "requeued", "a conflict with the tip is requeued")
    ls = e.core.Pipeline(fp.root).lease("X1")
    check(ls["state"] == "new" and ls["attempts"] == 0 and ls["requeues"] == 1, "refunded, once")


# ---- recheck runner -----------------------------------------------------------------------------------
def runner(e, fp, **cfg):
    rr = e.mod("recheck_runner")
    return rr, rr.Runner(fp.root, {**fp.recheck_setup(), **cfg}, fp.pipeline_cfg)


def landed(e, p, case, kind=None, **lease):
    p.save_lease(case, {"state": "landed", "attempts": 1, **lease})
    e.core.wj(p.handoffs / f"{case}.json", {"case": {"case_id": case, "result": {"role": "admin", "route": "/teams",
              "viewport": "1280x720", "steps": ["open /teams"], "expected": "saves"}}})
    p.set_recheck(case, state="landed", landed_ts=time.time(), **({"kind": kind} if kind else {}))


def sc_recheck_normal_hold_release_and_neighbors(e):
    """Hold landed cases until the batch threshold; one neighbor per touched unit; a failing neighbor gets a regression
    lease (row 112); a stalled check is rerun, never counted (row 80); a no-change failure says it reproduces."""
    fp = e.fake()
    _, r = runner(e, fp)
    p = r.p
    try:
        landed(e, p, "A")
        check("held" in r.tick() and not fp.checked(), "one landed case waits for the batch threshold")
        landed(e, p, "B", kind="no-change")
        landed(e, p, "C")
        fp.plan_checks({"A": "passed", "B": "failed", "C": "stall", "N1": "failed", "N3": "passed"})
        out = r.tick()
        checked = {c["case"] for c in fp.checked()}
        check(checked >= {"A", "B", "C", "N1", "N3"} and "N2" not in checked, f"batch + one neighbor per unit: {checked}")
        check(all(c["prompt_has_rules"] for c in fp.checked()), "the checker prompt carries the checker rules")
        st = p.recheck()["cases"]
        check(st["A"]["state"] == "repaired", f"pass -> repaired: {out}")
        check(p.lease("B")["state"] == "new" and "REPRODUCES" in p.handoff("B")["note"], "no-change failure reproduces")
        check(p.handoff("B")["case"]["result"]["actual"] == "still broken", "the fresh failing result is the next handoff")
        check(st["C"]["state"] == "landed" and not st["C"].get("rechecks"), "a stall is rerun next batch, never counted")
        check(p.lease("N1").get("regression") and p.lease("N1")["state"] == "new", "failing neighbor -> regression lease")
        check("N1" in e.core.rj(p.tracked, {}).get("cases", []), "the regression lease is tracked")
    finally:
        fp.stop_lanes()


def sc_recheck_rounds_runner(e):
    """Rows 89-91: frozen-tip sweep over two lanes, failures held then released, passes carried, the next sweep covers
    open cases plus one neighbor of the unit a repair touched."""
    fp = e.fake()
    _, r = runner(e, fp)
    p = r.p
    try:
        for c in ("O1", "O2", "O3"):
            landed(e, p, c)
        r.start_final(["O1", "O2", "O3"])
        fp.plan_checks({"O1": "passed", "O2": "failed", "O3": "stall"})
        out = r.tick()
        fr = p.final()
        check(fr["round"] == 1 and fr["phase"] == "fix", f"sweep 1 ends in the fix phase: {out} {fr.get('stalls')} "
              f"{(fp.root / 'shared/recheck.log').read_text()[-800:]}")
        check({c["lane"] for c in fp.checked()} == {"1", "2"}, "the sweep used both lanes")
        check(p.lease("O2")["state"] == "new" and p.lease("O2")["final_pass"], "held failure released into repair")
        check("O3" in fr["stalls"] and "O3" not in fr.get("unverifiable", {}), "first stall: rerun next sweep")
        new = fp.git("commit-tree", "audit-fix-landing^{tree}", "-p", "audit-fix-landing", "-m", "land audit-fix/O2")
        fp.git("update-ref", "refs/heads/audit-fix-landing", new)   # O2's repair lands: a new tip
        p.save_lease("O2", {**p.lease("O2"), "state": "landed"})
        p.set_recheck("O2", state="landed", landed_ts=time.time())
        (fp.state / "checked.jsonl").unlink()
        fp.plan_checks({"O2": "passed", "O3": "passed", "N1": "failed"})
        r.tick()
        checked = sorted(c["case"] for c in fp.checked())
        check(checked == ["N1", "O2", "O3"], f"sweep 2: open cases + the touched unit's neighbor only, O1 carried: {checked} "
              f"{p.final().get('stalls')} " + " | ".join((fp.root / f"lanes/{n}/logs/lane-stack.log").read_text()[-600:]
                                                         for n in (1, 2) if (fp.root / f"lanes/{n}/logs/lane-stack.log").exists())
              + " | " + (fp.root / "shared/recheck.log").read_text()[-900:])
        fr = p.final()
        check(fr["passed"]["O1"]["round"] == 1 and fr["passed"]["O2"]["round"] == 2, "passes carried across builds")
        check(p.lease("N1").get("regression") and "SUSPECTED REGRESSION" in p.handoff("N1")["note"], "regressed neighbor queued")
    finally:
        fp.stop_lanes()


def sc_recheck_broken_stack_is_infra(e):
    """Row 58: failures seen on a stack that broke during the window, or a stack that never came up, are stalls."""
    fp = e.fake()
    _, r = runner(e, fp, lanes=[1])
    p = r.p
    try:
        for c in ("A", "B", "C"):
            landed(e, p, c)
        fp.plan_checks({"A": "passed", "B": "failed", "C": "failed", "__break_stack__": True})
        r.tick()
        st = p.recheck()["cases"]
        check(st["A"]["state"] == "repaired", "a pass stands")
        check(st["B"]["state"] == "landed" and p.lease("B")["state"] == "landed", "failure on a broken stack is not a verdict")
        fp.stop_lanes()
        r.cfg["batch"]["min"] = 1
        res = r.run_window(1, r.tip(), ["B"])
        check(not res["verdicts"] and "not healthy" in res["stalled"]["B"], "a stack that does not come up checks nothing")
    finally:
        fp.stop_lanes()


def sc_recheck_memory_sustained_and_triage(e):
    """Row 81: one low memory poll never aborts; 60 s of continuous low readings does. Row 66: triage first."""
    rr = e.mod("recheck_runner")
    samples = iter([1000, 9000, 1000, 1000, 1000])
    w = rr.MemWatch(6500, 60, lambda: next(samples))
    check(not w.low(0) and not w.low(10), "a single low sample, then recovery")
    check(not w.low(20) and not w.low(50), "low for 30 s is not sustained")
    check(w.low(81), "low for 61 s is sustained")
    fp = e.fake()
    _, r = runner(e, fp, lanes=[1], batch={"min": 1, "max": 20, "wait_s": 900})
    p = r.p
    try:
        p.save_lease("Q", {"state": "new", "attempts": 0})
        check(r.triage() == ["Q"], "queued, never-landed case goes to the tip first")
        fp.plan_checks({"Q": "passed"})
        r.tick()
        check(p.recheck()["cases"]["Q"]["state"] == e.core.CNR, "already passing on the tip: closed as passed")
    finally:
        fp.stop_lanes()


# ---- lane stack and fixture kit ----------------------------------------------------------------------
def sc_lane_stack_hooks(e):
    """lane-stack.sh: per-lane ports, start proves the build, start is idempotent, stop kills by PID."""
    fp = e.fake()
    fp.recheck_setup()
    ls = ["bash", str(e.bindir / "lane-stack.sh")]
    run = lambda *a: subprocess.run([*ls, *a], capture_output=True, text=True)
    try:
        check(run("origin", "3").stdout.strip() == "http://127.0.0.1:20030", "lane 3's ports come from its number")
        check(run("start", "3", fp.pin).returncode == 0, "start")
        check(run("health", "3", fp.pin).returncode == 0, "healthy at the tip")
        check(run("health", "3", "0" * 40).returncode != 0, "health proves the build: another tip is unhealthy")
        pid = int((fp.root / "lanes/3/state/pids").read_text().split()[0])
        out = run("start", "3", fp.pin)
        check(out.returncode == 0 and "already serving" in out.stderr, "start on a healthy stack is a no-op")
        check(run("stop", "3").returncode == 0 and run("health", "3", fp.pin).returncode != 0, "stopped")
        try:
            os.kill(pid, 0)
            time.sleep(1.5)
            os.kill(pid, 0)
            alive = True
        except OSError:
            alive = False
        check(not alive, "the stack's processes are gone (killed by PID)")
    finally:
        fp.stop_lanes()


def sc_sweep_sees_current_scenario_and_fixtures(e):
    """Row 119: a corrected scenario and a new fixture seed both reach the next sweep. The checker gets the scenario's
    steps and expected text, not the wording the handoff failed against; a healthy lane whose fixture files changed is
    re-provisioned in place (same processes), and an unchanged one is left alone."""
    fp = e.fake()
    _, r = runner(e, fp, scenarios_file="scenarios.json")
    p = r.p
    try:
        landed(e, p, "A")   # its handoff result: steps ["open /teams"], expected "saves"
        (fp.root / "scenarios.json").write_text(json.dumps({"scenarios": [
            {"id": "A", "role": "member", "viewport": "1280x720", "route": "/library", "steps": ["open /library"], "expected": "corrected"}]}))
        work = Path(tempfile.mkdtemp(dir=fp.root))
        item = r.check_item("A", fp.pin, 1, work, work)
        check(item["expected"] == "corrected" and item["steps"] == ["open /library"] and item["role"] == "member",
              f"the checker got the handoff's old wording, not the scenario: {item['expected']} {item['steps']}")
        check("open /library" in item["prompt"] and "corrected" in item["prompt"], "the prompt carries the scenario's text")
        landed(e, p, "Z")
        check(r.check_item("Z", fp.pin, 1, work, work)["expected"] == "saves", "a case the inventory lacks keeps its handoff text")
        hooks = fp.root / "stack-hooks.sh"
        hooks.write_text(hooks.read_text() + 'stack_provision() { echo x >> "$LANE_DIR/provisioned.log"; }\n')
        (fp.root / "fixtures.json").write_text('{"seed": 1}')
        ls = ["bash", str(e.bindir / "lane-stack.sh")]
        run = lambda *a: subprocess.run([*ls, *a], capture_output=True, text=True)
        count = lambda: len((fp.root / "lanes/3/provisioned.log").read_text().split())
        check(run("start", "3", fp.pin).returncode == 0 and count() == 1, "first start provisions")
        pid = (fp.root / "lanes/3/state/pids").read_text()
        out = run("start", "3", fp.pin)
        check(out.returncode == 0 and "already serving" in out.stderr and count() == 1, "unchanged fixtures: start is a no-op")
        (fp.root / "fixtures.json").write_text('{"seed": 1, "failed_job": true}')
        out = run("start", "3", fp.pin)
        check(out.returncode == 0 and count() == 2 and "re-provisioned" in out.stderr, f"a new seed never reached the lane: {out.stderr[-300:]}")
        check((fp.root / "lanes/3/state/pids").read_text() == pid and run("health", "3", fp.pin).returncode == 0,
              "re-provisioning restarted the stack")
        check("already serving" in run("start", "3", fp.pin).stderr and count() == 2, "after re-provisioning the lane is current")
        # Row 122: the repair stack is never `start`ed again while writers use it; `fixtures` refreshes a healthy lane in place
        check(run("fixtures", "3").returncode == 0 and count() == 2, "unchanged fixtures: `fixtures` is a no-op")
        (fp.root / "fixtures.json").write_text('{"seed": 2}')
        out = run("fixtures", "3")
        check(out.returncode == 0 and count() == 3 and (fp.root / "lanes/3/state/pids").read_text() == pid,
              f"`fixtures` did not re-provision the healthy lane in place: {out.stderr[-300:]}")
        calls = []
        p.cfg["repair_stack"] = {"cmd": ["bin/lane-stack.sh"], "lane": 3}
        ok = lambda *a, **k: (calls.append(a[0]), subprocess.CompletedProcess(a[0], 0, "", ""))[1]
        check(p.refresh_repair_fixtures(run=ok) is None and calls == [["bin/lane-stack.sh", "fixtures", "3"]], f"writer start does not refresh: {calls}")
        bad = lambda *a, **k: subprocess.CompletedProcess(a[0], 1, "", "provision failed")
        check("failed" in (p.refresh_repair_fixtures(run=bad) or "") and "repair-stack" in (p.sh / "ALERT").read_text(), "a failed refresh is silent")
        # Row 121: a split-off part with no scenario is checked on its parent's CURRENT scenario, judged on its own item
        landed(e, p, "A--s2")
        e.core.wj(p.handoffs / "A--s2.json", {**p.handoff("A--s2"), "parent": "A", "split_item": {"item": "the save toast"}})
        part = r.check_item("A--s2", fp.pin, 1, work, work)
        check(part["steps"] == ["open /library"] and "corrected" in part["expected"] and "the save toast" in part["expected"],
              f"a split-off part did not get its parent's current scenario: {part['expected']}")
    finally:
        fp.stop_lanes()


def sc_fixture_kit_contract(e):
    """Phase 0: idempotent provisioners (run twice), probes through the app, explicit gaps; a bundle whose probe or
    second provisioner run fails is never recorded ready."""
    kit = e.mod("fixture_kit")
    root = e.tmp / "fx"
    root.mkdir()
    cfg = {"identities": {"admin": {"provisioner": "touch admin.made", "probe": "test -f admin.made", "revision": "r2"}},
           "bundles": {"teams": {"provisioner": "touch teams.made", "probe": "test -f teams.made", "revision": "r2",
                                 "notes": "kit/FIXTURES.md#teams"},
                       "payments": {"missing": "no sandbox", "affected_case_ids": ["PAY-01"]}},
           "smoke": [{"role": "admin", "route": "/teams", "cmd": "test \"$FIXTURE_ROUTE\" = /teams"}]}
    rec, errors = kit.Kit(root, cfg, lane=4, origin="http://127.0.0.1:20040").readiness()
    check(not errors, f"ready: {errors}")
    check(rec["identities"]["admin"] == {"probe": "ok", "revision": "r2"} and rec["fixture_bundles"]["teams"]["status"] == "ready",
          "record shape for record-readiness")
    check(rec["fixture_bundles"]["payments"]["affected_case_ids"] == ["PAY-01"], "an explicit gap")
    check(rec["stacks"] == ["http://127.0.0.1:20040"] and rec["smoke"][0]["status"] == "passed", "stack and smoke")
    cfg["bundles"]["teams"]["provisioner"] = "test ! -f once && touch once"
    rec, errors = kit.Kit(root, cfg).readiness()
    check("teams" not in rec["fixture_bundles"] and any("run 2 failed" in x for x in errors), "not idempotent: not ready")
    (root / "admin.made").unlink()
    check(kit.Kit(root, cfg).probe() == {"admin": "re-provisioned"}, "a failing identity is re-provisioned at the boundary")


# ---- supervision scripts -------------------------------------------------------------------------------
def stub_path(e, extra: dict) -> dict:
    """A PATH with stub systemctl/journalctl/loginctl/flock that log their argv to $STUB_LOG."""
    d = e.tmp / "stub-path"
    d.mkdir(exist_ok=True)
    scripts = {
        "systemctl": 'echo "systemctl $*" >> "$STUB_LOG"\n'
                     'if [ "$2" = is-active ]; then grep -qx "$3" "$STUB_ACTIVE" 2>/dev/null && echo active || echo inactive; fi\n',
        "journalctl": 'cat "$STUB_JOURNAL" 2>/dev/null\n',
        "loginctl": 'echo "Linger=yes"\n',
        "flock": 'exit 0\n',
        "free": 'echo "Mem: 1 1 1"\n',
        **extra}
    for name, body in scripts.items():
        (d / name).write_text("#!/bin/bash\n" + body)
        (d / name).chmod(0o755)
    return {**os.environ, "PATH": f"{d}:{os.environ['PATH']}", "STUB_LOG": str(e.tmp / "stub.log"),
            "STUB_ACTIVE": str(e.tmp / "active"), "STUB_JOURNAL": str(e.tmp / "journal.jsonl")}


def sc_watchdog_one_pass_wires(e):
    """Rows 34, 53, 94: a down pipeline timer is restarted (the overseer timer too, until run-complete); another
    program's crash loop on a shared host is ignored; this run's crash loop starts the overseer."""
    root = e.tmp / "wd"
    (root / "shared").mkdir(parents=True)
    e.core.wj(root / "pipeline.json", {"unit_prefix": "P", "disk": {"linux_stop_gb": 0, "host_stop_gb": 0},
                                       "timers": ["repair", "doctor"]})
    env = stub_path(e, {})
    (e.tmp / "active").write_text("P-repair.timer\n")
    t = int(time.time() * 1e6)
    tb = ["Traceback (most recent call last):", '  File "/x/recheck_runner.py", line 9, in tick', "KeyError: 'cases'"]

    def journal(unit):
        rows = []
        for i in range(3):
            rows += [{"MESSAGE": m, "_SYSTEMD_USER_UNIT": unit, "__REALTIME_TIMESTAMP": str(t - 60_000_000 + i * 1000 + j)}
                     for j, m in enumerate(tb)]
            rows.append({"MESSAGE": f"{unit}: Failed with result 'exit-code'.", "__REALTIME_TIMESTAMP": str(t - 50_000_000 + i)})
        return "\n".join(json.dumps(r) for r in rows) + "\n"

    (e.tmp / "journal.jsonl").write_text(journal("other-app-sync.service"))
    run = lambda: subprocess.run([sys.executable, str(e.bindir / "watchdog_wires.py")], env={**env, "AUDIT_RUNNER_ROOT": str(root)},
                                 capture_output=True, text=True, timeout=60)
    out = run()
    log = (e.tmp / "stub.log").read_text()
    check("start P-doctor.timer" in log and "start P-repair.timer" not in log, f"down timer restarted: {out.stdout}{out.stderr}")
    check("crash-loop" not in out.stdout, f"another program's crash loop is not this run's: {out.stdout}")
    (e.tmp / "journal.jsonl").write_text(journal("P-recheck.service"))
    out = run()
    check("crash-loop: started the doctor" in out.stdout, f"this run's crash loop starts the doctor: {out.stdout}{out.stderr}")
    (e.tmp / "stub.log").write_text("")
    e.core.wj(root / "shared/run-complete.json", {"ts": time.time()})
    out = run()
    check("run complete" in out.stdout and "start" not in (e.tmp / "stub.log").read_text(), "after run-complete the wires idle")


def sc_memguard_never_kills_a_main_process(e):
    """Row 50: the memory guard kills the largest child, never a unit's main process, and nothing above the line."""
    mg = e.mod("memguard")
    procs = [("x-repairturn-1.service", 10, 5000, True), ("x-repairturn-1.service", 11, 1200, False),
             ("x-gatecheck-2.service", 20, 2600, False), ("x-gatecheck-2.service", 21, 300, False)]
    check(mg.pick_victim(procs, 2000, 3000, 700) == ("x-gatecheck-2.service", 20, 2600), "largest child, not the 5 GB main")
    check(mg.pick_victim(procs, 4000, 3000, 700) is None, "above the line nothing is killed")
    check(mg.pick_victim([("u", 1, 9000, True)], 100, 3000, 700) is None, "only a main process: kill nothing")


def sc_overseer_report_is_verified(e):
    """Row 97: an overseer run that writes no report line with a verdict is itself an ALERT."""
    root = e.tmp / "ov"
    (root / "shared").mkdir(parents=True)
    (root / "bin").mkdir()
    for f in ("pipeline_core.py", "overseer-prompt.md"):
        (root / "bin" / f).write_text((e.bindir / f).read_text())
    env = {**stub_path(e, {}), "AUDIT_RUNNER_ROOT": str(root), "AUDIT_UNIT_PREFIX": "P"}
    run = lambda cmd: subprocess.run(["bash", str(e.bindir / "overseer.sh")], env={**env, "OVERSEER_CMD": cmd},
                                     capture_output=True, text=True, timeout=120)
    run("cat > /dev/null")
    check("verdict=MISSING" in (root / "shared/overseer.log").read_text(), "no report: logged as MISSING")
    check("wrote no valid report" in (root / "shared/ALERT").read_text(), "and ALERTed")
    (root / "shared/ALERT").unlink()
    good = (f"{sys.executable} -c \"import re,sys; rid=re.search(r'ov-[0-9]{{8}}T[0-9]{{6}}', sys.stdin.read()).group(0); "
            f"open('{root}/shared/overseer.log','a').write('t ' + rid + ' REPORT verdict=PROGRESSING\\\\n')\"")
    run(good)
    check(not (root / "shared/ALERT").exists(), f"a valid report raises nothing: {(root / 'shared/overseer.log').read_text()[-400:]}")


def sc_install_units_and_deploy_kit(e):
    """Rows 100-101: units render with no placeholder left (gate slots stop between cases); a kit change installs only
    after its replay test passes on the staging copy, with a verified backup named in ops-notes."""
    home = e.tmp / "home"
    env = {**stub_path(e, {}), "HOME": str(home), "USER": "u"}
    srv = e.tmp / "srv-run"
    r = subprocess.run(["bash", str(e.bindir / "install-units.sh"), str(srv), "P", f"{srv}/bin/repair", f"{srv}/bin/lane-stack.sh run",
                        f"{srv}/bin/boot", f"{srv}/model.env"], env=env, capture_output=True, text=True)
    check(r.returncode == 0, r.stderr)
    check("P-doctor.timer" in {p.name for p in (home / ".config/systemd/user").iterdir()}
          and "enable --now P-doctor.timer" in (e.tmp / "stub.log").read_text()
          and (srv / "doctor/doctor.sh").exists() and (srv / "doctor/doctor-prompt.md").exists(),
          "the doctor is installed and its timer enabled by default")
    units = {p.name: p.read_text() for p in (home / ".config/systemd/user").iterdir()}
    left = [n for n, t in units.items() if "@ROOT@" in t or "@PREFIX@" in t or "@REPAIR_CMD@" in t]
    check(not left and "P-gate@.service" in units and "P-recheck.timer" in units, f"rendered: {sorted(units)} {left}")
    check("KillMode=mixed" in units["P-gate@.service"], "a gate stop reaches the gate only, never its child check")
    check("enable --now P-recheck.timer" in (e.tmp / "stub.log").read_text(), "the recheck timer is enabled")
    import shutil
    stage = e.tmp / "stage"
    shutil.copytree(e.bindir, stage, ignore=shutil.ignore_patterns("__pycache__", ".replay.log"))
    root = e.tmp / "run"
    (root / "bin").mkdir(parents=True)
    (root / "bin/pipeline_core.py").write_text("# old\n")
    denv = {**os.environ, "REPLAY_TEST_ARGS": "-k sc_attempt_caps"}
    d = subprocess.run(["bash", str(e.bindir / "deploy-kit.sh"), str(stage), str(root), "test"], env=denv, capture_output=True, text=True)
    check(d.returncode == 0, d.stderr + d.stdout)
    note = (root / "shared/ops-notes.md").read_text()
    bak = note.split("Undo: cp -pR ")[1].split("/. ")[0]
    check((Path(bak) / "pipeline_core.py").read_text() == "# old\n", "the replaced file is in the named backup")
    check(os.access(root / "bin/landing_gate.py", os.X_OK), "exec bits kept")
    (stage / "pipeline_core.py").write_text("def broken(:\n")
    d = subprocess.run(["bash", str(e.bindir / "deploy-kit.sh"), str(stage), str(root)], env=denv, capture_output=True, text=True)
    check(d.returncode != 0 and "nothing installed" in d.stderr, "a failing replay test installs nothing")
    check("def broken" not in (root / "bin/pipeline_core.py").read_text(), "live copy untouched")
    (stage / "._pipeline_core.py").write_text("x")
    d = subprocess.run(["bash", str(e.bindir / "deploy-kit.sh"), str(stage), str(root)], env=denv, capture_output=True, text=True)
    check(d.returncode != 0 and "macOS metadata" in d.stderr, "resource-fork files refused")


def sc_lane_reservations(e):
    """Row 124: shared/lane-reservations.json hands a lane to other work during a pause. While reserved, the stack script, the
    recheck runner, the watchdog's systemctl and the repair-stack fixture refresh start, stop, restart, rebuild or re-provision
    nothing on it, read-only queries still answer, and releasing the entry restores normal handling on the next call."""
    fp = e.fake()
    cfg = fp.recheck_setup()
    root = fp.root
    reserve = lambda *lanes: e.core.wj(root / "shared" / "lane-reservations.json", {"lanes": {
        str(n): {"owner": "refactor agents", "purpose": "debt work", "since": "2026-12-02"} for n in lanes}})
    release = lambda: (root / "shared" / "lane-reservations.json").unlink()
    ls = lambda *a: subprocess.run(["bash", str(e.bindir / "lane-stack.sh"), *a], capture_output=True, text=True)
    _, r = runner(e, fp)
    p = r.p
    try:
        # stack script: a reserved lane is never started, stopped or re-provisioned; health/status/origin still answer
        check(ls("start", "3", fp.pin).returncode == 0, "an unreserved lane starts")
        reserve(3, 1)
        for verb in (("stop", "3"), ("fixtures", "3"), ("start", "3", fp.pin)):
            out = ls(*verb)
            check(out.returncode == 3 and "reserved" in out.stderr, f"lane-stack {verb[0]} on a reserved lane must refuse: {out.returncode} {out.stderr}")
        check(ls("health", "3", fp.pin).returncode == 0 and "healthy" in ls("status", "3").stdout, "the reserved stack was left running and is readable")
        check(ls("origin", "3").stdout.strip().endswith(":20030"), "origin is a read-only query")
        ls_start1 = ls("start", "1", fp.pin)
        check(ls_start1.returncode == 3 and not (root / "lanes/1").exists(), "a reserved lane that was never built is not built")
        # recheck runner: no window on a reserved lane; its cases are rerun later, never charged
        for c in ("A", "B", "C"):
            landed(e, p, c)
        fp.plan_checks({"A": "passed", "B": "passed", "C": "passed"})
        r.tick()
        check(not fp.checked() and not (root / "lanes/1").exists(), f"the recheck must not touch the reserved lane: {fp.checked()}")
        st = p.recheck()["cases"]
        check(all(st[c]["state"] == "landed" and "reserved" in st[c].get("last_stall", "") and not st[c].get("rechecks") for c in "ABC"),
              f"cases wait, uncharged: {st}")
        check(r.stack("stop", 3) is False and ls("health", "3", fp.pin).returncode == 0, "runner.stack stop on a reserved lane is refused")
        # watchdog: a mutating systemctl verb on a reserved lane's unit is never run; reads and other lanes are
        env = {**stub_path(e, {}), "AUDIT_RUNNER_ROOT": str(root)}
        probe = ("import sys; sys.path.insert(0, sys.argv[1]); import watchdog_wires as w; from pathlib import Path; w._RESERVE_ROOT = Path(sys.argv[2]); "
                 "[w.sctl(*a) for a in (('restart','P-lane@3.service'), ('stop','P-sup@1.timer'), ('start','--now','P-recheck@3.service'), "
                 "('is-active','P-lane@3.service'), ('show','P-lane@3.service'), ('restart','P-lane@4.service'))]")
        subprocess.run([sys.executable, "-c", probe, str(e.bindir), str(root)], env=env, check=True, capture_output=True)
        log = (e.tmp / "stub.log").read_text()
        check("restart P-lane@3" not in log and "stop P-sup@1" not in log and "P-recheck@3" not in log, f"watchdog touched a reserved lane: {log}")
        check("is-active P-lane@3" in log and "show P-lane@3" in log and "restart P-lane@4" in log, f"reads and unreserved lanes must pass: {log}")
        # watchdog one pass: timer-down does not restart a reserved lane's supervisor timer
        e.core.wj(root / "pipeline.json", {**fp.pipeline_cfg, "unit_prefix": "P", "disk": {"linux_stop_gb": 0, "host_stop_gb": 0},
                                           "timers": ["repair", "sup@3", "sup@4"]})
        (e.tmp / "stub.log").write_text("")
        subprocess.run([sys.executable, str(e.bindir / "watchdog_wires.py")], env=env, capture_output=True, text=True, timeout=60)
        log = (e.tmp / "stub.log").read_text()
        check("start P-sup@3.timer" not in log and "start P-sup@4.timer" in log and "start P-repair.timer" in log,
              f"timer-down must skip only the reserved lane's timer: {log}")
        # repair-stack fixture refresh
        calls = []
        rp = e.core.Pipeline(root, {"repair_stack": {"cmd": ["x"], "lane": 3}})
        fake_run = lambda cmd, **kw: calls.append(cmd) or subprocess.CompletedProcess(cmd, 0, "", "")
        check(rp.refresh_repair_fixtures(fake_run) is None and not calls, "a reserved repair stack is not re-provisioned")
        # release: normal handling returns on the next call
        release()
        check(ls("stop", "3").returncode == 0 and ls("health", "3", fp.pin).returncode != 0, "released: the stack script stops it again")
        check(rp.refresh_repair_fixtures(fake_run) is None and len(calls) == 1, "released: the fixture refresh runs again")
        subprocess.run([sys.executable, "-c", probe, str(e.bindir), str(root)], env=env, check=True, capture_output=True)
        check("restart P-lane@3" in (e.tmp / "stub.log").read_text(), "released: the watchdog restarts the lane again")
        r.tick()
        check({c["case"] for c in fp.checked()} >= {"A", "B", "C"}, "released: the recheck sweeps its cases on the lane")
        check(all(p.recheck()["cases"][c]["state"] == "repaired" for c in "ABC"), "released: the cases reach their verdicts")
    finally:
        fp.stop_lanes()


def sc_campaign_driver_core(e):
    """Rows 125-127: a campaign turn's prompt renders by one pass of plain replacement (braces in values survive); the same failure
    signature twice on the default model escalates, a regression of a fixed signature escalates, two strong-model failures park;
    phases are derived and idempotent; lessons append deduplicated; a held hand-off is never worked twice."""
    k = e.mod("campaign_core")
    out = k.render("{{A}} / {{B}}", {"A": '`.set({ status: "x" })`', "B": "{{A}}"})
    check(out == '`.set({ status: "x" })` / {{A}}', f"render rescanned or altered a value: {out}")
    try:
        k.render("{{MISSING}}", {})
        raise AssertionError("an unknown placeholder rendered")
    except ValueError:
        pass
    s1 = k.make_sig("jobs", ["web/src/Job.tsx"], "typecheck", "TS2322 at line 42 (abc1234def) /tmp/a/b.ts")
    s2 = k.make_sig("jobs", ["other/Job.tsx"], "typecheck ", "TS2322 at line 7 (ffee998877) /x/b.ts")
    check(s1 == s2, f"one failure, two signatures: {s1} / {s2}")
    D, S = k.DEFAULT_MODEL, k.STRONG_MODEL
    t = [{"model": D, "outcome": "failed", "sig": s1}]
    check(k.choose_model(t)[0] == D, "escalated after one failure")
    t.append({"model": D, "outcome": "failed", "sig": s2})
    check(k.choose_model(t)[0] == S, "the same signature twice did not escalate")
    check(k.choose_model(t + [{"model": S, "outcome": "ok"}])[0] == D, "a good turn did not reset the escalation")
    check(k.choose_model([{"model": D, "outcome": "failed", "sig": "a"}, {"model": D, "outcome": "failed", "sig": "b"}])[0] == D, "different signatures escalated")
    check(k.choose_model([], regression=s1)[0] == S, "a regression did not escalate")
    check(k.should_park(t + [{"model": S, "outcome": "failed", "sig": s1}]) is None, "parked after one strong failure")
    check("failed 2x" in (k.should_park(t + [{"model": S, "outcome": "failed", "sig": s1}] * 2) or ""), "two strong failures did not park")
    root = e.tmp / "campaign"
    root.mkdir(parents=True, exist_ok=True)
    led = k.SignatureLedger(root / "sigs.jsonl")
    led.failure(s1, "jobs", D, 1, files=["web/src/Job.tsx"], tried="first try")
    check(not led.is_regression(s1) and led.prior("other", scope=["web/src/"])[0]["tried"] == "first try", "prior failures by scope not found")
    led.fixed(s1, "jobs")
    check(led.is_regression(s2), "a fixed signature failing again is not a regression")
    phases = [("work", ["a", "b"]), ("gate", ["g"]), ("finish", ["f"])]
    st = {"a": "done", "b": "pending", "g": "pending", "f": "pending"}
    check(k.compute_phase(st, phases) == "work" == k.compute_phase(st, phases), "phase not idempotent")
    st["b"] = "done"
    check(k.compute_phase(st, phases) == "gate", "phase did not advance")
    st.update(g="done", f="done")
    check(k.compute_phase(st, phases) == "done", "not done")
    les = k.LessonsLedger(root / "lessons.md")
    (root / "lessons.md").write_text("- L001 [general] alpha {x} beta (evidence: a)\n- L002 [jobs] cancel overwrote (evidence: b)\n")
    check(les.append([{"text": "Alpha {x}  beta"}, {"text": "gamma 12", "tags": ["jobs"]}, "gamma 99"], "test") == 1, "lesson dedupe wrong")
    rel = les.relevant(["jobs"])
    check(any("L001" in l for l in rel) and any("L002" in l for l in rel) and any("L003" in l for l in rel), f"relevant lessons wrong: {rel}")
    hb, note = root / "x.heartbeat", root / "x.md"
    hb.write_text("")
    note.write_text("working")
    check(k.hand_off_held(hb, note)[0], "a fresh heartbeat is not held")
    note.write_text("STOPPED")
    check(not k.hand_off_held(hb, note)[0], "a STOPPED note is held")
    note.write_text("working")
    check(not k.hand_off_held(hb, note, taken_over=time.time() + 60)[0], "a heartbeat older than the takeover re-held the item")
    td = root / "turn"
    td.mkdir()
    (td / "events.jsonl").write_text("")
    check(k.classify_turn(td)[0] == "infra", "a turn that never reached the model is charged")
    (td / "events.jsonl").write_text('{"type":"system"}\n')
    check(k.classify_turn(td)[0] == "failed", "a turn without result.json is not a failure")
    (td / "result.json").write_text(json.dumps({"status": "progress", "summary": "s"}))
    check(k.classify_turn(td)[0] == "ok", "a progress result is not ok")


def sc_campaign_throughput(e):
    """Rows 128-130: concurrency follows memory with a projection for turns whose stacks are still coming up; lanes are one pool handed
    out one item per lane (last lane first, '' when none is free); the disk lines hold well before the floor; identical media objects
    are hardlinked atomically while multipart parts and different content are left alone."""
    k = e.mod("campaign_core")
    check([k.max_concurrent(m) for m in (13000, 12000, 11999, 10000, 9999, 6500, 6499, 0)] == [4, 4, 3, 3, 2, 2, 1, 1], "concurrency tiers (4 at >= 12 GB, row 138)")
    check(k.may_start(12500, 3)[0] and not k.may_start(11500, 3)[0] and not k.may_start(13000, 3, young=1)[0], "a 4th turn only at >= 12 GB projected")
    check(k.may_start(12000, 0, 0, 0)[0] and k.may_start(12000, 0, 0, 1)[0] and not k.may_start(12000, 0, 0, 2)[0],
          "12 GB, nothing running: two starts this tick, the third waits for measured memory")
    check(not k.may_start(12000, 1, young=1, n_new=1)[0], "a young turn's coming stack is not counted")
    check(k.may_start(10500, 2)[0] and not k.may_start(9000, 2)[0], "two settled turns: a third only at >= 10 GB")
    check(k.may_start(3000, 0)[0] and not k.may_start(3000, 1)[0], "below 6.5 GB exactly one turn")
    res = ["2", "3", "4", "5", "7"]
    a = k.pick_lane(res, {}, last="5")
    b = k.pick_lane(res, {"5": ["x"]}, last="5", taken={a})
    check(a == "5" and b not in ("5", "") , f"lane pool: last lane first, then any free one ({a}, {b})")
    check(k.pick_lane(res, {n: ["x"] for n in res}) == "", "no free lane gives ''")
    check(k.pick_lane(["2"], {}, last="9") == "2", "an unreserved last lane was handed out")
    check(k.disk_hold(30) is None and k.disk_hold(21) == "hold" and k.disk_hold(17) == "floor", "disk lines")
    m = e.mod("media_dedupe")
    root = e.tmp / "media"
    for d in ("l1/o", "l2/o/multipart"):
        (root / d).mkdir(parents=True, exist_ok=True)
    blob = bytes(range(256)) * 400
    for f in ("l1/o/a.mp4", "l2/o/a.mp4", "l2/o/multipart/part"):
        (root / f).write_bytes(blob)
    (root / "l2/o/b.mp4").write_bytes(blob[::-1])
    m.main(["--roots", str(root / "l*" / "o"), "--state-dir", str(root), "--quiet-s", "0"])
    ino = lambda f: (root / f).stat().st_ino
    check(ino("l1/o/a.mp4") == ino("l2/o/a.mp4"), "identical objects were not hardlinked")
    check(ino("l2/o/multipart/part") != ino("l1/o/a.mp4") and ino("l2/o/b.mp4") != ino("l1/o/a.mp4"), "a multipart part or different content was linked")
    check((root / "l2/o/a.mp4").read_bytes() == blob and (root / "dedupe-ledger.jsonl").read_text().count("\n") == 1, "content or ledger wrong")
    check(not list(root.rglob("*.dedupe-tmp")), "temp link left behind")


def sc_campaign_cleanup_phase(e):
    """Row 131: the general cleanup phase. Targets come from the campaign-start numbers; the driver picks chunk targets worst-first
    outside every unlanded item, other chunks and out-of-scope trees (shared baseline files never block); pass 2 waits for the other
    items; an idle item closes (never parks) at its target, budget, small/risky gains or no candidate; cleanup gets one slot beside the
    other items."""
    k = e.mod("campaign_core")
    t = k.ratchet_targets({"clones": 213, "files_over_limit": 160, "functions_over_limit": 781, "complexity": 921, "type_escapes": 38})
    check(t == {"clones": 106, "files_over_limit": 96, "functions_over_limit": 468, "complexity": 644, "type_escapes": 0}, f"targets: {t}")
    rows = {r["metric"]: r for r in k.ratchet_progress({"clones": 213}, {"clones": 100}, {"clones": 106})}
    check(rows["clones"]["reached"] and rows["clones"]["change_pct"] == -53, f"progress row: {rows}")
    forb = k.forbidden_paths({"area jobs": ["web/src/jobs/", "debt/baseline.json"], "chunk 3": ["web/src/ui/Big.tsx"]},
                             out_of_scope=["api/migrations"], shared={"debt/baseline.json"})
    check(k.blocked_by("web/src/jobs/List.tsx", forb) == "area jobs" and k.blocked_by("debt/baseline.json", forb) is None
          and k.blocked_by("api/migrations/001.sql", forb) == "out of scope" and k.blocked_by("web/src/", forb), "forbidden paths")
    ranked = [("web/src/jobs/Huge.tsx", 90), ("web/src/ui/Big.tsx", 80), ("web/src/a.tsx", 70), ("web/src/b.tsx", 60), ("web/src/c.tsx", 50)]
    got = k.next_chunk_targets(ranked, forb, skip={"web/src/a.tsx"}, max_items=2)
    check(got == ["web/src/b.tsx", "web/src/c.tsx"], f"targets must skip held, skipped and covered paths, worst first: {got}")
    check(k.cleanup_pass(2, 3) == (1, True, "") and k.cleanup_pass(3, 3)[:2] == (2, True) and k.cleanup_pass(3, 3, others_landed=True)[:2] == (2, True)
          and "budget" in k.cleanup_pass(6, 3, others_landed=True)[2], "pass gating")
    landed = lambda n, p, g: {"n": n, "pass": p, "outcome": "landed", "gain": g}
    check(k.cleanup_close_reason([], False, 3) is None, "a fresh item closed")
    check(k.cleanup_close_reason([landed(1, 1, 9)], True, 3) == "ratchet target reached", "target")
    check("budget" in k.cleanup_close_reason([landed(i, 1 + (i > 3), 9) for i in range(1, 7)], False, 3, others_landed=True), "budget")
    small = [landed(1, 1, 9), landed(2, 1, 9), landed(3, 1, 9), landed(4, 2, 1), {"n": 5, "pass": 2, "outcome": "reverted"}]
    check("small or risky" in k.cleanup_close_reason(small, False, 3, others_landed=True), "small/risky gains did not close")
    check(k.cleanup_close_reason([landed(1, 1, 9)], False, 3, no_candidate="nothing free") is None, "closed for no candidate before the others landed")
    check("no candidate" in k.cleanup_close_reason([landed(1, 1, 9)], False, 3, others_landed=True, no_candidate="nothing free"), "no candidate")
    check(k.cleanup_close_reason([landed(1, 1, 9)], False, 3, window_spent=True).startswith("time window"), "window")
    cl = lambda x: x.startswith("cleanup")
    check(k.order_with_share(["area-a", "cleanup-x", "area-b"], ["area-z"], cl) == ["cleanup-x", "area-a", "area-b"], "no share beside a running item")
    check(k.order_with_share(["area-a", "cleanup-x"], [], cl) == ["area-a", "cleanup-x"], "nothing runs: the critical path first")
    check(k.order_with_share(["area-a", "cleanup-x"], ["cleanup-y"], cl) == ["area-a", "cleanup-x"], "a second cleanup slot jumped the queue")


def sc_campaign_handoff_chain(e):
    """Row 132: the hand-off chain never deadlocks and a resume is proved, not assumed."""
    k = e.mod("campaign_core")
    check(k.dep_settled("parked", "area") and k.dep_settled("done", "final-gate") and not k.dep_settled("parked", "final-gate"),
          "a parked area must not hold the final gate; a parked hand-off item is not 'done'")
    check(not k.rearm_due(1000, 0, t=1000 + 1799) and k.rearm_due(1000, 0, t=1000 + 1800) and not k.rearm_due(1000, 3, t=1000 + 14399),
          "re-arm backoff 30 min, growing to 4 h")
    check(k.checkout_move("t", "t", False) == "ok" and k.checkout_move("t", "t", True, "T0", "T0", True) == "read-tree"
          and k.checkout_move("t", "t", True, "T9", "T0", True) == "refuse" and k.checkout_move("s", "t", False) == "ff"
          and k.checkout_move("s", "t", True) == "refuse", "checkout move rules")
    check(k.deps_source("L2", [("pin", "L1"), ("canon", "L2")]) == "canon" and k.deps_source("L3", [("pin", "L1")]) is None,
          "node_modules must come from a tree installed from the same lockfile")
    f = {"pause_present": False, "reserved_lanes": [], "repair_timer_enabled": True, "repair_timer_active": True, "watcher_enabled": True,
         "held_tips": [], "landing_tip": "t2", "final_phase": "sweep", "final_tip": "t2", "recheck_running": True}
    check(all(ok for _, ok in k.resume_checks(f)), "a running pipeline on the new tip failed the resume checks")
    for key, bad in (("held_tips", ["t1"]), ("final_tip", "t1"), ("recheck_running", False), ("pause_present", True), ("repair_timer_active", False)):
        check(not all(ok for _, ok in k.resume_checks({**f, key: bad})), f"resume verified with {key}={bad}")


def sc_campaign_ready_lands_compare_progress(e):
    """Row 133: ready items land first; a red base never blocks a candidate; a systemic revert is requeued; progress is landings, not turns."""
    k = e.mod("campaign_core")
    check(k.order_ready_first(["a", "b", "c"], [], lambda x: False, lambda x: x == "c")[0] == "c", "a ready item did not go first")
    check(k.after_landing("per-game actions remain", 0) == ("continue", 1) and k.after_landing("", 3) == ("done", 3) and k.after_landing("x", 6)[0] == "done",
          "landing with leftovers did not continue / the budget did not end")
    base = {"a": "passed", "b": "failed", "K1": "failed"}
    cand = {"a": "failed", "b": "failed", "K1": "failed", "c": "failed"}
    check(k.differing_tests(base, cand, ["K1"]) == ["a", "c"] and k.differing_tests(base, base) == [], "a red base produced a difference")
    check(k.rerun_verdict("passed", "passed") == "flaky" and k.rerun_verdict("failed", "passed") == "real"
          and k.rerun_verdict("failed", "failed") == "base-red" and k.rerun_verdict(None, None) == "pending", "rerun verdicts")
    check(k.revert_outcome("both unchanged-base billing sentinels failed twice") == "requeued" and k.revert_outcome("complexity stayed 22") == "reverted"
          and k.revert_outcome("systemd user scope bus", requeues=2) == "reverted", "systemic reverts")
    f1 = k.progress_fingerprint(["s1"], {"clones": 210}, {"x": "running", "y": "pending", "z": "ready"})
    check(f1 == k.progress_fingerprint(["s1"], {"clones": 210}, {"x": "pending", "y": "running", "z": "ready"}), "turn activity changed the progress fingerprint")
    check(f1 != k.progress_fingerprint(["s2"], {"clones": 210}, {"z": "ready"}), "a landing did not change the fingerprint")
    fp, since, stuck = k.stuck_for(f1, None, 0, 100)
    check(stuck is None and k.stuck_for(f1, fp, since, 100 + 7300)[2] and k.stuck_for(f1, fp, since, 100 + 60)[2] is None, "stuck_for")



def sc_campaign_hard_limit_tiers_and_cache(e):
    """Row 134: the area hard limit and follow-up chunks, the base-result cache and the gate_compare live-rerun rule."""
    import argparse, json, os, subprocess, sys
    k = e.mod("campaign_core")
    check(not k.hard_limit(2) and k.hard_limit(3) and k.hard_limit(7), "the land-now prompt starts at the 3rd used turn")
    check(k.hard_limit_outcome(True, "progress") == "split" and k.hard_limit_outcome(True, "failed") == "split"
          and k.hard_limit_outcome(True, "landed") == "normal" and k.hard_limit_outcome(False, "progress") == "normal", "only a land-now turn that did not land splits")
    rows = {f"apps/web/src/features/x{i}/f{j}.ts": 60 for i in range(6) for j in range(4)} | {"docs/debt/area.md": 10}
    ch = k.followup_chunks(rows, lambda f: "/".join(f.split("/")[:5]) + "/" if f.startswith("apps/") else f)
    check(ch[0]["files"] == ["docs/debt/area.md"] and sum(len(c["files"]) for c in ch) == len(rows)
          and all(len(c["files"]) <= k.FU_MAX_FILES and c["lines"] <= k.FU_MAX_LINES + 60 for c in ch), f"follow-up chunks must be small, lossless, docs first: {[(len(c['files']), c['lines']) for c in ch]}")
    check(k.chunk_after_turn(1, True) == "landed" and k.chunk_after_turn(1, False) == "continue" and k.chunk_after_turn(2, False) == "abandoned", "chunk lifecycle")
    bc = e.mod("base_cache")
    root = e.tmp / "bc"
    (root / "tree/app/e2e/safety-net/specs/a").mkdir(parents=True)
    (root / "tree/app/e2e/safety-net/specs/a/x.spec.ts").write_text("1")
    subprocess.check_call(["git", "init", "-q", str(root / "w")])
    for kv in (("user.email", "t@example.invalid"), ("user.name", "t")):
        subprocess.check_call(["git", "-C", str(root / "w"), "config", *kv])
    (root / "w/f").write_text("1")
    subprocess.check_call(["git", "-C", str(root / "w"), "add", "."]); subprocess.check_call(["git", "-C", str(root / "w"), "commit", "-qm", "c"])
    sha = subprocess.check_output(["git", "-C", str(root / "w"), "rev-parse", "HEAD"], text=True).strip()
    subprocess.check_call(["git", "init", "-q", "--bare", str(root / "repo.git")])
    subprocess.check_call(["git", "-C", str(root / "w"), "push", "-q", str(root / "repo.git"), "HEAD:refs/heads/debt/main"], stderr=subprocess.DEVNULL)
    bc.A, bc.C = root, root / "debt-campaign"; bc.CACHE = bc.C / "base-cache"
    os.environ["BASE_CACHE_FINGERPRINT_CMD"] = "echo fp1"
    bc.PROJ = "app"
    calls = []
    def runner(kind, tree, ws, files, lane):
        calls.append(list(files)); return {f"{files[0]}::t::p": "passed"}
    ns = lambda **kw: argparse.Namespace(**{**dict(kind="playwright", sha=sha, specs=["e2e/safety-net/specs/a/"], workspace="", lane="1", tree=str(root / "tree"),
                                                      out=str(root / "out.json"), item="t", lookup_only=False, no_cache=False), **kw})
    rc, s = bc.resolve(ns(), lambda m: None, runner)
    rc2, s2 = bc.resolve(ns(), lambda m: None, runner)
    check(s["misses"] == 1 and s2["hits"] == 1 and s2["misses"] == 0 and len(calls) == 1, f"a second gate must reuse the cached base: {s} {s2} {calls}")
    os.environ["BASE_CACHE_FINGERPRINT_CMD"] = "echo fp2"
    rc3, s3 = bc.resolve(ns(), lambda m: None, runner)
    check(s3["misses"] == 1 and len(calls) == 2, "a changed fixture fingerprint must invalidate the cache")
    gc = e.bindir / "gate_compare.py"
    for n, v in (("b", {"x::t": "passed"}), ("c", {"x::t": "failed"}), ("br", {"x::t": "passed"}), ("cr", {"x::t": "failed"})):
        (root / f"{n}.json").write_text(json.dumps(v))
    (root / "br.json.meta.json").write_text(json.dumps({"source": "cache"}))
    p = subprocess.run([sys.executable, str(gc), "diff", "--base", str(root / "b.json"), "--cand", str(root / "c.json"), "--base-rerun", str(root / "br.json"),
                        "--cand-rerun", str(root / "cr.json")], capture_output=True, text=True, env=dict(os.environ, DEBT_A=str(root)))
    check(p.returncode == 1 and "must be live" in p.stdout, "a cache-sourced base rerun must be refused")


def sc_campaign_efficiency_gates_preflight_caps(e):
    """Row 138: the efficiency report and its FLAG rules, the fail-fast gate order, the move-only tier, candidate preflight, the area turn cap and
    disjoint targets for every kind of chunk."""
    import json, os, subprocess, shutil, sys, tempfile
    k = e.mod("campaign_core")
    # turn cap
    check([k.turn_cap_action(a) for a in (60, 2699, 2700, 4200, 4320, 9000)] == ["ok", "ok", "soft", "soft", "kill", "kill"], "turn cap: 45 min soft, 70 min hard (+ grace)")
    check([k.capped_turn_outcome(True, True), k.capped_turn_outcome(False, True), k.capped_turn_outcome(False, False)] == ["chunk-budget", "split", "retry-small"], "capped turn outcome")
    # disjoint targets: running always blocks, an older idle holder blocks, a younger idle holder does not
    a = {"id": "area-fu", "files": ["apps/web/src/features/x/Y.tsx"], "since": 100, "running": False}
    b = {"id": "cleanup-structure", "files": ["apps/web/src/features/x/"], "since": 200, "running": False}
    c = {"id": "cleanup-clones", "files": ["apps/web/src/features/z/"], "since": 50, "running": True}
    check(k.disjoint_clash(b, [a, c]) is a and k.disjoint_clash(a, [b]) is None and k.disjoint_clash(a, [{**b, "running": True}]) is not None and k.disjoint_clash(b, [c]) is None,
          "disjoint targets: cleanup vs follow-up, older idle holder wins, running holder blocks, disjoint runs together")
    # preflight
    check([k.preflight_verdict(*x) for x in ((2, 5, 0), (0, 4, 0), (0, 0, 2), (0, 0, 2, True), (0, 0, 0))] == ["ok", "indirect", "ok", "base-red", "needs-characterization"], "preflight verdicts")
    check(k.preflight_order({"u": "needs-characterization", "r": "base-red", "i": "indirect", "o": "ok"}) == ["o", "i", "r", "u"], "preflight order")
    # fail-fast gate order (campaign_core view and the runnable helper)
    check(k.gate_allowed("browser", [{"tier": "typecheck", "rc": 0}])[0] is False and k.gate_allowed("unit", [{"tier": "typecheck", "rc": 0}])[0]
          and k.gate_allowed("browser", [{"tier": "typecheck", "rc": 0}, {"tier": "unit", "rc": 0}, {"tier": "debt", "rc": 0, "skipped": True}])[0]
          and not k.gate_allowed("unit", [{"tier": "typecheck", "rc": 1}])[0], "gate order")
    go = e.mod("gate_order")
    root, td = Path(tempfile.mkdtemp(prefix="go-", dir=e.tmp)), Path(tempfile.mkdtemp(prefix="go-td-", dir=e.tmp))
    os.environ["DEBT_TURN_DIR"] = str(td)
    try:
        g = lambda *x: subprocess.check_output(["git", "-C", str(root), *x], text=True).strip()
        g("init", "-q"); g("config", "user.email", "t@example.invalid"); g("config", "user.name", "t")
        (root / "a.ts").write_text("1\n"); g("add", "."); g("commit", "-qm", "b")
        check(go.begin("pw", "browser", root) == go.REFUSED and go.run("tsc", "typecheck", ["bash", "-c", "exit 0"], root) == 0
              and go.run("vt", "unit", ["bash", "-c", "exit 1"], root) == 1 and go.begin("dbt", "debt", root) == go.REFUSED, "helper: browser refused before the cheap gates, nothing after a failure")
        check(all("seconds" in r for r in go.rows(td)), "gate timings are recorded")
        r = subprocess.run([sys.executable, str(e.bindir / "gate_order.py"), "run", "cli", "--tier", "typecheck", "--tree", str(root), "--", "bash", "-c", "exit 5"],
                           env=dict(os.environ, DEBT_TURN_DIR=str(td)), capture_output=True, text=True)
        check(r.returncode == 5 or "FAIL-FAST" in r.stderr, f"CLI: options after the name, command after --: {r.returncode} {r.stderr[-200:]}")
    finally:
        os.environ.pop("DEBT_TURN_DIR", None)
    # efficiency report: healthy window quiet, wasteful window flags with a fix category
    ef = e.mod("efficiency")
    now = 10_000_000.0
    def turn(item, kind, n, ago, dur, result, outcome="ok", summary=""):
        return {"n": n, "item": item, "item_kind": kind, "started": now - ago * 60, "ended": now - (ago - dur) * 60, "outcome": outcome, "result_status": result, "summary": summary, "gates": [], "timings": []}
    data = lambda turns, **kw: {"turns": turns, "chunks": [], "ledger": [], "logs": [], "capacity": [], "engine": [], "conc": list(k.CONCURRENCY), "state_conc": None, "lanes": {}, **kw}
    ok = [turn("cleanup-clones", "cleanup", i, 300 - 40 * i, 25, "landed") for i in range(1, 4)]
    check(not ef.analyze(data(ok), 6 * 3600, now)["flags"], "a healthy window must raise no flag")
    bad = [turn("cleanup-structure", "cleanup", i, 340 - 60 * i, 100, "reverted", summary="base browser gate red on sentinel %d" % i) for i in range(1, 4)]
    rules = {f.split()[1] for f in ef.analyze(data(bad), 6 * 3600, now)["flags"]}
    check({"NONLANDING", "LONG_TURN", "REPEATED_REVERT"} <= rules and set(rules) <= set(k.EFFICIENCY_FLAG_RULES), f"waste flags: {rules}")
    # move-only verifier (needs node and a TypeScript install: MOVE_ONLY_TS, or skipped)
    ts = os.environ.get("MOVE_ONLY_TS")
    if shutil.which("node") and ts and Path(ts).exists():
        tool = e.bindir / "move_only.cjs"
        r2 = Path(tempfile.mkdtemp(prefix="mo-", dir=e.tmp))
        h = lambda *x: subprocess.check_output(["git", "-C", str(r2), *x], text=True).strip()
        h("init", "-q"); h("config", "user.email", "t@example.invalid"); h("config", "user.name", "t")
        P = "mvpvu/apps/web/src/f/"
        (r2 / P).mkdir(parents=True)
        (r2 / P / "a.ts").write_text('export function one() { return 1; }\nexport function two() { return 2; }\nconst side = Date.now();\nexport const x = side;\n')
        h("add", "."); h("commit", "-qm", "b"); base = h("rev-parse", "HEAD")
        def case(edits, expect):
            h("reset", "-q", "--hard", base); h("clean", "-fdq")
            for f, t in edits.items():
                (r2 / P / f).write_text(t)
            h("add", "-A"); h("commit", "-qm", "c")
            r = subprocess.run(["node", str(tool), str(r2), base, h("rev-parse", "HEAD"), ts], capture_output=True, text=True)
            check((r.returncode == 0) == expect, f"move-only expected {expect}: {r.stdout[-400:]}")
        case({"a.ts": 'import { one } from "./b";\nexport { one };\nexport function two() { return 2; }\nconst side = Date.now();\nexport const x = side;\n', "b.ts": "export function one() { return 1; }\n"}, True)
        case({"a.ts": 'import { one } from "./b";\nexport { one };\nexport function two() { return 2; }\nconst side = Date.now();\nexport const x = side;\n', "b.ts": "export function one() { return 11; }\n"}, False)
        case({"a.ts": 'import { one } from "./b";\nexport function two() { return 2; }\nexport const x = 1;\n', "b.ts": "export function one() { return 1; }\nexport const side = Date.now();\n"}, False)
        case({"a.ts": 'import { one } from "./b";\nexport function two() { return 2; }\nconst side = Date.now();\nexport const x = side;\n', "b.ts": "export function one() { return 1; }\n"}, False)   # `one` is no longer exported by a.ts
    else:
        print("  (sc_campaign_efficiency_gates_preflight_caps: move-only verifier skipped, set MOVE_ONLY_TS=<path to typescript> to run it)")


def sc_campaign_parallel_run_lessons(e):
    """Row 139: what a doctor learned running jobs in parallel, ported back. Every assertion below fails on the row-138 template (the helpers, flags and
    rules did not exist or behaved otherwise): candidate regressions are never retried, a split area owns only its ACTIVE chunk, a capped model turn cannot
    orphan live host gates, npm gates resolve their project directory first, a partial paired replay is rejected before any browser starts, a gate that
    ignores the known-red ledger or unexecuted coverage cannot pass, an empty selection is invalid, and every one of these has an efficiency FLAG."""
    import argparse, json, os, subprocess, sys, tempfile, types
    k = e.mod("campaign_core")
    # retry classification: base/infrastructure failures retry, a candidate regression never does, passing-gate detail and 'no regressions' are not evidence
    check(k.revert_outcome("candidate-only failure; base rerun passed, candidate failed") == "reverted", "candidate regression retried")
    check(k.revert_outcome("2 regressions; the unchanged base also failed other files") == "reverted", "a real regression must win over base noise")
    check(k.revert_outcome("no new regressions; browser lane 3 readiness failed") == "requeued", "'no new regressions' read as a finding")
    check(k.revert_outcome("anything", cause="infrastructure") == "requeued" and k.revert_outcome("anything", cause="candidate-regression") == "reverted"
          and k.revert_outcome("base failed", cause="infrastructure", requeues=2) == "reverted", "explicit cause / retry cap")
    # follow-up ownership: a split area owns its ACTIVE chunk + real edits, never its queued families
    split = {"kind": "area", "scope": ["apps/web/"], "fu_chunks": [{"state": "active", "files": ["apps/web/a/"]}, {"state": "pending", "files": ["apps/web/z/"]}], "fu_active": {"files": ["apps/web/a/"]}}
    other = {"kind": "cleanup", "scope": ["apps/web/z/x.ts"], "fu_chunks": None}
    check(k.overlap_scope(split, ["apps/web/support.ts"]) == ["apps/web/a/", "apps/web/support.ts"], "queued family leaked into the active scope")
    check(not k.areas_overlap(split, other) and k.areas_overlap(split, {"kind": "cleanup", "scope": ["apps/web/a/y.ts"]}), "false future-family overlap / real overlap lost")
    wa, wb = {"kind": "area", "scope": ["apps/api/routes/"], "fu_chunks": None}, {"kind": "area", "scope": ["apps/api/routes/schedule/"], "fu_chunks": None}
    check(not k.areas_overlap(wa, wb, ["apps/api/routes/teams.ts"], ["apps/api/routes/schedule/x.ts"]) and k.areas_overlap(wa, wb, ["a.ts"], ["a.ts"])
          and not k.areas_overlap(wa, wb, ["package-lock.json", "a/x.ts"], ["package-lock.json", "b/y.ts"], is_ratchet=lambda f: f.endswith("lock.json")), "two committed areas collide only on files both really changed")
    # capped model + live host gates: retain ownership, never infer a verdict
    it = {"status": "pending", "turns": [{"n": 3, "capped": True, "outcome": "ok"}]}
    check(k.capped_gate_recovery(it, it["turns"][-1], ["job-1.service"], "abc") and not k.capped_gate_recovery(it, it["turns"][-1], [], "abc")
          and not k.capped_gate_recovery({**it, "gate_wait": {"units": ["j"]}}, it["turns"][-1], ["j"], "abc") and not k.capped_gate_recovery({**it, "status": "running"}, it["turns"][-1], ["j"], "abc")
          and not k.capped_gate_recovery({**it, "turns": [{"capped": True, "outcome": "running"}]}, {"capped": True}, ["j"], "abc") and not k.capped_gate_recovery(it, {"capped": False}, ["j"], "abc"),
          "capped_gate_recovery policy")
    w = {"deadline": 100}
    check([k.gate_wait_state(w, ["j"], 50), k.gate_wait_state(w, ["j"], 150), k.gate_wait_state(w, [], 50), k.gate_wait_state({"ready": True, "deadline": 1}, ["j"], 0)]
          == ["keep", "timeout", "ready", "keep"], "gate wait states: live jobs override a stale ready marker")
    # npm project cwd: resolved before execution; none or several is a setup error before a compiler starts
    go = e.mod("gate_order")
    root = Path(tempfile.mkdtemp(prefix="cwd-", dir=e.tmp))
    check(go.command_cwd(["bash", "-c", "true"], root) == str(root.resolve()), "non-npm commands keep their cwd")
    try:
        go.command_cwd(["npm", "run", "x"], root); check(False, "npm with no manifest below the tree must be refused")
    except ValueError:
        pass
    (root / "web").mkdir(); (root / "web/package.json").write_text("{}")
    check(go.command_cwd(["npm", "run", "x"], root) == str((root / "web").resolve()), "nested npm project not resolved")
    (root / "api").mkdir(); (root / "api/package.json").write_text("{}")
    try:
        go.command_cwd(["npm", "test"], root); check(False, "two manifests are ambiguous")
    except ValueError:
        pass
    os.environ["GATE_NPM_SUBDIRS"] = "api"
    try:
        check(go.command_cwd(["npm", "test"], root) == str((root / "api").resolve()), "GATE_NPM_SUBDIRS pin")
    finally:
        os.environ.pop("GATE_NPM_SUBDIRS", None)
    (root / "package.json").write_text("{}")
    check(go.command_cwd(["npm", "test"], root) == str(root.resolve()), "a root manifest wins")
    # gate_compare: coverage and the known-red ledger
    gc = e.mod("gate_compare")
    check(gc.coverage_errors({"a": "passed"}, {}) and gc.coverage_errors({"a": "passed"}, {"a": "skipped"}) and not gc.coverage_errors({"a": "passed"}, {"a": "passed", "b": "failed"})
          and gc.coverage_errors({"a": "passed"}, {"a": "weird"}), "coverage errors")
    # replay selection: tags and trailing spaces survive, an empty or partial listing is rejected before any browser starts
    rs = e.mod("replay_selection")
    d = Path(tempfile.mkdtemp(prefix="rs-", dir=e.tmp))
    def report(titles):
        return {"suites": [{"title": "f.spec.ts", "file": "f.spec.ts", "specs": [{"title": t, "file": "f.spec.ts", "line": 10 + i, "tests": [{"projectName": "chromium", "results": [{"status": st}]}]}
                                                                              for i, (t, st) in enumerate(titles)]}]}
    titles = [("flow a @smoke", "passed"), ("flow b ", "passed"), ("flow c @slow", "passed"), ("flow d", "passed")]
    (d / "b.json").write_text(json.dumps(report(titles)))
    (d / "c.json").write_text(json.dumps(report([(t, "failed") for t, _ in titles[:3]] + titles[3:])))
    plan = rs.plan(str(d / "b.json"), str(d / "c.json"), side="candidate")
    check(len(plan["ids"]) == 3 and "flow\\ b\\ " in plan["grep"] and "(?: @\\S+)*$" in plan["grep"], f"plan keeps trailing spaces and tag suffixes: {plan['grep']}")
    (d / "plan.json").write_text(json.dumps(plan))
    (d / "list-full.json").write_text(json.dumps(report(titles[:3])))
    check(rs.validate(d / "plan.json", d / "list-full.json") == 3, "a complete listing validates")
    (d / "list-partial.json").write_text(json.dumps(report(titles[:1])))
    try:
        rs.validate(d / "plan.json", d / "list-partial.json"); check(False, "1 of 3 must be rejected")
    except ValueError as err:
        check("REPLAY SELECTION INVALID" in str(err), str(err))
    try:
        rs.plan(str(d / "b.json"), str(d / "b.json"), side="candidate"); check(False, "an empty selection must never be planned")
    except ValueError:
        pass
    # base cache: a misspelled or empty selection is invalid BEFORE any test runs (and replaces a stale success receipt)
    bc = e.mod("base_cache")
    br = Path(tempfile.mkdtemp(prefix="bcv-", dir=e.tmp))
    (br / "tree/app/e2e/safety-net/specs").mkdir(parents=True)
    bc.A, bc.C = br, br / "debt-campaign"; bc.CACHE = bc.C / "base-cache"; bc.PROJ = "app"
    gi = lambda *x: subprocess.check_output(["git", "-C", str(br / "w"), *x], text=True, stderr=subprocess.DEVNULL).strip()
    subprocess.check_call(["git", "init", "-q", str(br / "w")]); gi("config", "user.email", "t@example.invalid"); gi("config", "user.name", "t")
    (br / "w/f").write_text("1"); gi("add", "."); gi("commit", "-qm", "c")
    subprocess.check_call(["git", "init", "-q", "--bare", str(br / "repo.git")]); gi("push", "-q", str(br / "repo.git"), "HEAD:refs/heads/debt/main")
    ran = []
    ns = argparse.Namespace(kind="playwright", sha=gi("rev-parse", "HEAD"), specs=["e2e/safety-net/specs/typo.spec.ts"], workspace="", lane="1", tree=str(br / "tree"), out=str(br / "out.json"),
                            item="t", lookup_only=False, no_cache=False)
    (br / "out.json").write_text(json.dumps({"x::t": "passed"}))
    rc, summary = bc.resolve(ns, lambda m: None, lambda *a: ran.append(a) or {})
    check(rc == 1 and not ran and summary.get("invalid_files") and "(report errors)" in json.loads((br / "out.json").read_text()), f"invalid selection must run nothing and poison the receipt: {rc} {summary}")
    # efficiency: every new rule fires on its data and names a fix category; a healthy window stays quiet
    ef = e.mod("efficiency")
    now = 10_000_000.0
    t0 = {"n": 1, "item": "area-x", "item_kind": "area", "started": now - 3600, "ended": now - 3000, "outcome": "ok", "result_status": "landed", "summary": "", "gates": [], "timings": [],
          "setup_errors": [], "cwd_errors": [], "replay_errors": []}
    data = lambda turns, **kw: {"turns": turns, "chunks": [], "ledger": [], "logs": [], "capacity": [], "engine": [], "conc": list(k.CONCURRENCY), "state_conc": None, "lanes": {}, **kw}
    check(not ef.analyze(data([t0]), 6 * 3600, now)["flags"], "a healthy window raised a flag")
    bad = dict(t0, setup_errors=[{"log": "g.log", "ts": now - 3100}], cwd_errors=[{"log": "n.log", "ts": now - 3100}], replay_errors=[{"report": "c.json", "ts": now - 3100, "ids": ["f::t::p"]}])
    rep = ef.analyze(data([bad], queued_scope_waits=[{"item": "area-x", "holder": "area-y", "ts": now - 60}], orphan_gates=[{"item": "area-x", "turn": 1, "units": ["j.service"]}]), 6 * 3600, now)
    rules = {f.split()[1] for f in rep["flags"]}
    check({"GATE_SETUP", "GATE_CWD", "REPLAY_SELECTION", "QUEUED_SCOPE", "ORPHAN_GATE"} <= rules and rules <= set(k.EFFICIENCY_FLAG_RULES), f"new flag rules: {rules}")
    # the data gatherers behind QUEUED_SCOPE and ORPHAN_GATE (a fake driver: current ownership only)
    items = {"a": {"id": "a", "kind": "area", "branch": "ba", "scope": ["x/"], "fu_chunks": [{"state": "active", "files": ["x/1"]}, {"state": "pending", "files": ["y/"]}], "fu_active": {"files": ["x/1"]}},
             "b": {"id": "b", "kind": "area", "branch": "bb", "scope": ["y/q"], "fu_chunks": None}}
    K = types.SimpleNamespace(overlaps=lambda a, b: True, overlap_scope=lambda it, other=None: k.overlap_scope(it), is_ratchet_file=lambda p: False)
    qs = ef.queued_scope_waits(K, {"items": items}, [(100.0, "plan: a waits: files overlap with b")])
    check(len(qs) == 1 and qs[0]["item"] == "a", f"queued-only wait not detected: {qs}")
    K.overlap_scope = lambda it, other=None: ["x/1"] if it["id"] == "a" else ["x/1/z"]
    check(not ef.queued_scope_waits(K, {"items": items}, [(100.0, "plan: a waits: files overlap with b")]), "a real overlap is not a queued-scope wait")
    K2 = types.SimpleNamespace(capped_gate_jobs=lambda it, t: ["j.service"])
    st = {"items": {"a": {"id": "a", "status": "pending", "turns": [{"n": 2, "capped": True, "outcome": "ok"}]}, "b": {"id": "b", "status": "pending", "turns": [{"n": 1, "outcome": "ok"}]}}}
    og = ef.orphan_gates(K2, st)
    check(len(og) == 1 and og[0]["item"] == "a", f"orphan gates: {og}")


def sc_doctor_continuing_verdict_and_blocker_first(e):
    """The doctor has no STUCK verdict: OK, FIXED or CONTINUING. A STUCK entry is rejected and recorded as CONTINUING, a CONTINUING run always leaves
    doctor-plan.md and starts the next run at once (the plan opens that prompt), two runs in a row on one blocker make a BLOCKER-ONLY run that must try a
    different approach, a deadline file puts the deadline and the must-finish list at the top, the prompt puts the biggest blocker before waste work and lets
    the doctor change campaign policy (parks, budgets, dependencies, deferral), and a Codex-engine doctor can commit in its Praxis worktree (writable roots).
    Every assertion fails on the previous template, which wrote verdict=STUCK and let a parked or exhausted state stand as a reason to stop."""
    import subprocess, tempfile
    here = Path(__file__).resolve().parent
    sh = (here / "doctor.template.sh").read_text()
    prompt = (here / "doctor-prompt.template.md").read_text()
    check("verdict=STUCK model" not in sh, "the doctor template still writes a STUCK verdict")
    for must in ("BLOCKER-ONLY RUN", "DIFFERENT approach", "doctor-plan.md", "systemd-run --user", "DOCTOR_SERVICE", "DOCTOR_WRITE_DIRS", "ENGINE_ADD_DIRS",
                 "DEADLINE_HDR", "DOCTOR_DEADLINE_FILE", "MUST FINISH BY THEN"):
        check(must in sh, f"doctor.template.sh lost: {must}")
    for must in ("verdict=<OK|FIXED|CONTINUING>", "STUCK does not exist", "Do whatever it takes", "Biggest blocker first", "DEADLOCK", "nothing to start",
                 "Plan backwards", "Never cut", "none of them is a reason to stop"):
        check(must in prompt, f"doctor-prompt.template.md lost: {must}")
    check("verdict=<OK|FIXED|STUCK>" not in prompt, "the prompt template still offers STUCK")
    def snippet(start):
        a = sh.index(start)
        return sh[a:sh.index("\n)\n", a) + 3]
    d = Path(tempfile.mkdtemp(prefix="doctor-verd-", dir=e.tmp))
    def verd(entry, plan_text=None):
        log, plan = d / "doctor.log", d / "doctor-plan.md"
        plan.unlink(missing_ok=True)
        log.write_text("old\n" + entry)
        if plan_text is not None:
            plan.write_text(plan_text)
        code = snippet("VERD=$(python3").replace("$C/doctor-plan.md", str(plan))
        out = subprocess.run(["bash", "-c", f"DLOG={log}; RUN_ID=dr-1; lines_before=1; C={d}; T0=0\n{code}\necho $VERD"], capture_output=True, text=True, check=True).stdout.strip()
        return out, log.read_text(), plan
    v, lg, plan = verd("t dr-1 verdict=STUCK model=x\n    found: blocked\n")
    check(v == "CONTINUING" and "verdict=CONTINUING" in lg and "verdict=STUCK" not in lg and plan.exists(), "STUCK must be rejected and become CONTINUING with a plan")
    v, lg, plan = verd("t dr-1 verdict=CONTINUING model=x\n    found: f\n", plan_text="mine")
    check(v == "CONTINUING" and plan.read_text() == "mine", "a plan the run wrote must be kept")
    v, lg, plan = verd("t dr-1 verdict=FIXED model=x\n    found: f\n")
    check(v == "FIXED" and not plan.exists(), "FIXED needs no plan and no re-run")
    def blk(text):
        log = d / "b.log"
        log.write_text(text)
        return subprocess.run(["bash", "-c", f"DLOG={log}\n{snippet('BLK=$(python3')}\necho \"$BLK\""], capture_output=True, text=True, check=True).stdout.strip()
    check(blk("t r1 verdict=CONTINUING model=o\n    found: final gate blocked\nt r2 verdict=CONTINUING model=o\n    found: nothing to start, blocked\n").startswith("2\t"),
          "two CONTINUING runs on one blocker must trigger the blocker-only header")
    check(blk("t r1 verdict=FIXED model=o\n    found: blocked\nt r2 verdict=CONTINUING model=o\n    found: blocked\n") == "", "one CONTINUING run must not")
    check(blk("t r1 verdict=CONTINUING model=o\n    found: blocked\nt r2 verdict=OK model=o\n    found: on pace\n") == "", "an OK run ends the chain")
    import json
    dlf = d / "deadline.json"
    dlf.write_text(json.dumps({"deadline": "2999-01-01T00:00:00+00:00", "must_finish": ["close-out"], "may_skip": "x", "never_skip": "y"}))
    out = subprocess.run(["bash", "-c", f"A={d}; DOCTOR_DEADLINE_FILE={dlf}\n{snippet('DEADLINE_HDR=$(python3')}\necho \"$DEADLINE_HDR\""], capture_output=True, text=True, check=True).stdout
    check("DEADLINE: 2999" in out and "MUST FINISH BY THEN: close-out" in out and "NEVER SKIP: y" in out, f"deadline header: {out}")


SCENARIOS = [sc_gate_lands_with_baseline_and_owning_package, sc_gate_regression_proof_and_flake, sc_gate_static_rules,
             sc_gate_spelling_stored_literal_allowed, sc_gate_spelling_ui_copy_rejected_with_help, sc_gate_spelling_new_identifier_rejected,
             sc_gate_infra_parked_not_charged, sc_gate_typecheck_and_boot, sc_gate_review_fix_in_place,
             sc_gate_no_change_routes, sc_gate_two_slots, sc_gate_stop_between_cases, sc_gate_conflict_and_foreign_landings,
             sc_recheck_normal_hold_release_and_neighbors, sc_recheck_rounds_runner, sc_recheck_broken_stack_is_infra,
             sc_recheck_memory_sustained_and_triage, sc_lane_stack_hooks, sc_sweep_sees_current_scenario_and_fixtures, sc_fixture_kit_contract,
             sc_watchdog_one_pass_wires, sc_memguard_never_kills_a_main_process, sc_overseer_report_is_verified,
             sc_install_units_and_deploy_kit, sc_lane_reservations, sc_campaign_driver_core,
             sc_campaign_throughput, sc_campaign_cleanup_phase, sc_campaign_handoff_chain, sc_campaign_ready_lands_compare_progress,
             sc_campaign_hard_limit_tiers_and_cache, sc_campaign_efficiency_gates_preflight_caps, sc_campaign_parallel_run_lessons,
             sc_doctor_continuing_verdict_and_blocker_first]
