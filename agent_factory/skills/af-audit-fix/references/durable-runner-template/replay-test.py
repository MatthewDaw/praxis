#!/usr/bin/env python3
"""Replay test for the pipeline's decision code. ANY change to a pipeline script must pass this BEFORE it is installed.

    python3 replay-test.py                    # test the scripts next to this file
    python3 replay-test.py --bindir STAGING   # test a staging copy (the install discipline: stage, test, back up, mv)

Every scenario builds its own temp root, so live state is never touched. Prints `replay-test: PASS n/n` and exits 0,
or `replay-test: FAIL <scenario>: <first error>` and exits 1. When you change a path these scenarios do not cover,
add a scenario that fails on the old code first. In a live run, also replay RECORDED state: copy shared/ into a temp
root and drive the recording paths (record a verdict, end a sweep, release held failures) against it.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent


def load(bindir: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, bindir / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def check(cond, msg):
    if not cond:
        raise AssertionError(msg)


class Env:
    def __init__(self, core, wires, bindir):
        self.core, self.wires, self.bindir = core, wires, bindir
        self.tmp = Path(tempfile.mkdtemp(prefix="replay-"))

    def pipeline(self, **cfg):
        return self.core.Pipeline(self.tmp, cfg)

    def lease(self, p, case, **fields):
        p.save_lease(case, {"state": "new", "attempts": 0, **fields})
        self.core.wj(p.handoffs / f"{case}.json", {"case": {"result": {"route": "/teams", "role": "admin", "expected": "Team saves"}}})

    def mod(self, name):
        return load(self.bindir, name)

    def fake(self):
        """A fake project (fake_project.py): git repo, stub test runner, reviewer, review-fix turn and checker."""
        return self.mod("fake_project").FakeProject(self.tmp, self.bindir)

    def close(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


def sc_convergence_stop(e):
    p = e.pipeline()
    e.lease(p, "A", converge=True)
    check(p.converge_gate("A") is None, "no attempt yet: go ahead")
    p.charge("A", "reviewer: the test asserts a helper, not the screen (attempt 1 of 2)")
    check(p.converge_gate("A") is None, "first failure only records its signature")
    p.charge("A", "reviewer: the test asserts a helper, not the screen (attempt 2 of 2)")
    check(p.lease("A")["state"] == "retry", "converge lease has no cap")
    q = p.converge_gate("A")
    check(q and q.startswith("hands-on"), f"the same failure twice without a product-choice claim goes hands-on: {q}")
    check(p.lease("A")["owner_hands_on"] and p.lease("A")["state"] == "new", "hands-on lease, waiting for a person")
    check(not e.core.rows(p.owner_list), "no owner question without a product-choice claim")
    check(any(r["case"] == "A" for r in e.core.rows(p.handson_queue)), "on the hands-on queue")
    e.lease(p, "B", converge=True)
    p.charge("B", "usage limit reached, attempt refunded")
    check(p.converge_gate("B") is None, "a refund is not a failure signature")
    e.lease(p, "T", converge=True)
    p.charge("T", "rejected: test-only change without a no_change_proof (first)")
    check(p.converge_gate("T") is None, "one test-only failure: try again")
    p.charge("T", "rejected: test-only change without a no_change_proof: a test cannot repair (second, other text)")
    check((p.converge_gate("T") or "").startswith("hands-on: two test-only"), "two test-only failures go hands-on")
    e.lease(p, "Q", converge=True, product_choice={"question": "Keep single-use reset links?", "recommendation": "Yes"})
    for i in (1, 2):
        p.charge("Q", f"reviewer: two-tab step contradicts single-use links (attempt {i})")
        q = p.converge_gate("Q")
    check(q and "Recommendation: Yes" in q and p.lease("Q")["state"] == "needs-design", "a product-choice claim is an owner question")
    check([r["case"] for r in e.core.rows(p.owner_list)] == ["Q"], "only the product-choice case is on the owner list")
    e.lease(p, "W")
    route = p.on_writer_result("W", {"changed_files": [], "needs_design": "Which behavior is right?"}, e.tmp)
    check(route == "hands-on" and p.lease("W")["owner_hands_on"], "a decision asked for without a change goes hands-on")
    e.lease(p, "X")
    route = p.on_writer_result("X", {"changed_files": [], "needs_design": {"question": "Allow two tabs?", "recommendation": "No"}}, e.tmp)
    check(route == "needs-design" and "Recommendation: No" in p.lease("X")["question"], "an explicit claim with a recommendation asks the owner")


def sc_attempt_caps(e):
    p = e.pipeline()
    e.lease(p, "N")
    p.charge("N", "typecheck failed")
    check(p.lease("N")["state"] == "retry", "first failure retries")
    p.charge("N", "typecheck failed again")
    check(p.lease("N")["state"] == "failing", "ordinary case fails at max_attempts")
    e.lease(p, "H", owner_hands_on=True)
    for i in range(5):
        p.charge("H", f"reason {i}")
    check(p.lease("H")["state"] == "retry", "hands-on case is never capped")


def sc_cannot_reproduce_closes(e):
    """Row 120: could-not-reproduce closes as passed ONLY with verbatim-replay evidence; without it the case goes to a
    browser recheck on the tip; a writer that ran out of time or gave up is a spent attempt, and two give-ups go hands-on."""
    p = e.pipeline()
    e.lease(p, "C")
    route = p.on_writer_result("C", {"changed_files": [], "summary": "tried the steps twice; it saves"}, e.tmp)
    check(route == "routed-to-recheck" and p.recheck()["cases"]["C"]["state"] == "landed", f"a claim without replay evidence closed: {route}")
    shot = e.tmp / "replay.png"
    shot.write_bytes(b"png")
    e.lease(p, "D")
    ev = {"role": "admin", "steps": ["open /teams"], "expected": "Team saves", "passed": True, "evidence": [str(shot)]}
    route = p.on_writer_result("D", {"changed_files": [], "summary": "replayed verbatim; it saves", "recheck_evidence": ev}, e.tmp)
    check(route == "cannot-reproduce-closed", f"a replayed no-change claim closes, got {route}")
    check(p.lease("D").get("attempts") == 0 and p.recheck()["cases"]["D"].get("replay_verified"), "no attempt charged; evidence recorded")
    check(p.case_status("D", {}, p.recheck()["cases"]["D"], p.lease("D"), {}) == "closed", "counted as closed (passed)")
    e.lease(p, "E", converge=True)
    for text in ("NOT REPAIRED: 9-minute budget exhausted during diagnosis; no product or test change made.",
                 "INCOMPLETE - time budget ran out before reproduction. I did NOT reproduce the 422"):
        check(p.converge_gate("E") is None, "go ahead before the repeat")
        route = p.on_writer_result("E", {"changed_files": [], "summary": text, "recheck_evidence": ev}, e.tmp)
        check(route == "not-submitted" and p.recheck()["cases"].get("E", {}).get("state") != e.core.CNR, f"a give-up closed or routed: {route}")
    q = p.converge_gate("E")
    check(q and q.startswith("hands-on") and p.lease("E")["owner_hands_on"], f"two give-ups did not go hands-on: {q}")
    p.close_cannot_reproduce("F", "direct call")
    check(p.recheck()["cases"]["F"]["state"] == "landed", "close_cannot_reproduce closed without evidence")


def sc_no_change_in_loop_goes_to_recheck(e):
    p = e.pipeline()
    p.start_final_pass(["L", "M"])
    for c in ("L", "M"):
        e.lease(p, c, converge=True, final_pass=True)
        p.on_writer_result(c, {"changed_files": ["apps/web/src/x.test.tsx"], "summary": "already fixed"}, e.tmp)
        check(p.lease(c)["state"] == "landed" and p.lease(c).get("no_change_routed"), "loop no-change goes to a recheck, not a reject")
    p.rounds_advance("tip1")
    check(p.final()["phase"] == "sweep" and set(p.final()["run_cases"]) == {"L", "M"}, "next sweep checks both")
    p.record_verdict("L", "passed", "tip1")
    check(p.recheck()["cases"]["L"]["state"] == e.core.CNR, "pass without a change closes as passed")
    p.record_verdict("M", "failed", "tip1")
    check("M" in e.core.rj(p.held_file, {}), "sweep failure is held")
    p.rounds_advance("tip1")
    check(p.lease("M")["state"] == "new", "released after the sweep")
    check("REPRODUCES" in p.handoff("M")["note"], "requeue says the failure reproduces")


def sc_verify_first(e):
    p = e.pipeline()
    e.lease(p, "V", converge=True)
    res = {"changed_files": ["apps/web/src/Team.tsx", "apps/web/src/Team.test.tsx"]}
    check(p.on_writer_result("V", res, e.tmp) == "not-submitted", "no recheck_evidence: not submitted")
    check(p.lease("V")["attempts"] == 1 and "verify-first" in p.lease("V")["last_note"], "charged with the reason")
    shot = e.tmp / "after.png"
    shot.write_bytes(b"png")
    res["recheck_evidence"] = {"role": "admin", "steps": ["open /teams", "save"], "observed": "saved", "expected": "Team saves",
                               "passed": True, "evidence": [str(shot)]}
    check(p.on_writer_result("V", res, e.tmp) == "candidate", "passing evidence: candidate")
    check((p.candidates / "V.json").exists(), "candidate file written")


def sc_verify_first_verbatim(e):
    """Incident 111: verify-first replays the handoff's role, viewport, every step and the whole expected text."""
    p = e.pipeline(speed_targets={"/messages": 2.5})
    shot = e.tmp / "after.png"
    shot.write_bytes(b"png")
    hand = {"case": {"result": {"role": "coach", "viewport": "390x844", "route": "/club/messages",
                                "steps": ["model: fast", "Open /club/messages", "Click Compose", "Send to Team A"],
                                "expected": "Compose opens; the message is sent and shown in the thread"}}}
    good = {"role": "Coach", "viewport": "390x844", "passed": True, "evidence": [str(shot)],
            "steps": [{"step": "1. open /club/messages", "observed": "ok"}, {"step": "Click Compose", "observed": "ok"},
                      {"step": "Send to Team A", "observed": "sent"}],
            "expected": "Compose opens; the message is sent and shown in the thread"}
    check(p.verify_first({"recheck_evidence": good}, e.tmp, hand) is None, "verbatim replay passes (model line dropped)")
    for key, bad, word in (("role", "admin", "role"), ("viewport", "1440x900", "viewport"),
                           ("steps", good["steps"][:2], "missing: Send to Team A"), ("expected", "it opens", "expected")):
        why = p.verify_first({"recheck_evidence": {**good, key: bad}}, e.tmp, hand) or ""
        check(word in why, f"wrong {key} must be refused, got {why!r}")
    timed = {"case": {"result": {**hand["case"]["result"], "expected": "Messages content within 2 s"}}}
    ev = {**good, "expected": "Messages content within 2 s"}
    why = p.verify_first({"recheck_evidence": {**ev, "load_times_s": [1.2, 1.3]}}, e.tmp, timed) or ""
    check("at least 3 loads" in why, f"two loads are not enough: {why!r}")
    why = p.verify_first({"recheck_evidence": {**ev, "load_times_s": [1.2, 1.9, 1.3]}}, e.tmp, timed) or ""
    check("75%" in why and "1.875" in why, f"1.9 s is over 75% of the owner's 2.5 s target: {why!r}")
    check(p.verify_first({"recheck_evidence": {**ev, "load_times_s": [1.2, 1.8, 1.3]}}, e.tmp, timed) is None,
          "every load at or under 75% of the page target passes")
    e.core.wj(p.handoffs / "W.json", hand)
    p.save_lease("W", {"state": "new", "converge": True})
    res = {"changed_files": ["apps/web/src/C.tsx", "apps/web/src/C.test.tsx"], "recheck_evidence": {**good, "role": "admin"}}
    check(p.on_writer_result("W", res, e.tmp) == "not-submitted", "the writer route checks against the handoff")


def sc_missing_lease_is_queued(e):
    """Incident 112: a failing check with no lease is never 'already in the pipeline'; it gets a regression lease."""
    p = e.pipeline()
    e.core.wj(p.tracked, {"cases": ["A"]})
    p.set_recheck("N1", state="requeued")   # stale recheck-state must not read as in the pipeline
    p.start_final_pass(["A"])
    fr = p.final()
    fr.update(phase="sweep", round=1, tip="tip1", run_cases=["A"], run_neighbors=["N1"])
    e.core.wj(p.final_file, fr)
    failing = {"role": "admin", "route": "/teams", "steps": ["Open /teams"], "expected": "Teams list"}
    p.record_verdict("N1", "failed", "tip1", result=failing)
    p.record_verdict("A", "passed", "tip1")
    p.rounds_advance("tip1")
    lease = p.lease("N1")
    check(lease.get("state") == "new" and lease.get("regression") and lease.get("converge"), f"regression lease queued: {lease}")
    check("N1" in e.core.rj(p.tracked, {})["cases"], "the regression joins the tracked set")
    hand = p.handoff("N1")
    check(hand["case"]["result"] == failing and "REGRESSION" in hand["note"], "handoff carries the failing result")
    check(any(r["decision"] == "regression-lease" for r in e.core.rows(p.decisions)), "decision logged")
    check(p.completion_blockers(), "the run cannot close over it")
    e.lease(p, "R", state="running", attempts=1)
    check(p.final_failed("R", "neighbor failed") == "already-in-pipeline", "a live lease is not queued twice")
    check(p.lease("R")["state"] == "running" and p.lease("R")["attempts"] == 1, "live lease untouched")


def sc_rejudge_speed_pass(e):
    """Incident 113: a speed failure against a generic 2 s budget is re-judged against the page's 2.5 s target."""
    p = e.pipeline(speed_targets={"/messages": 2.5, "/schedule": 2.0})
    p.start_final_pass(["M", "S"])
    for c, route in (("M", "/club/messages/compose"), ("S", "/club/schedule")):
        e.lease(p, c, state="landed")
        e.core.wj(p.handoffs / f"{c}.json", {"case": {"result": {"route": route, "expected": "content within 2 s"}}})
    fr = p.final()
    fr.update(phase="sweep", round=1, tip="tip1", run_cases=["M", "S"])
    e.core.wj(p.final_file, fr)
    p.record_verdict("M", "failed", "tip1")
    check("M" in e.core.rj(p.held_file, {}), "held first")
    why = p.rejudge_speed_pass("M", [2.04, 2.28, 2.11])
    check(why and "2.5 s" in why, f"within the owner's target: closed ({why})")
    check(p.final()["passed"]["M"]["build"] == "tip1" and "M" not in e.core.rj(p.held_file, {}), "carried pass, hold dropped")
    check(p.recheck()["cases"]["M"]["state"] == "repaired" and p.lease("M")["state"] == "landed", "settled")
    check(p.case_status("M", p.final(), p.recheck()["cases"]["M"], p.lease("M"), {}) == "passed", "counts as passed")
    check(p.rejudge_speed_pass("S", [2.04, 2.28]) is None, "over the schedule target: not re-judged")
    check(p.rejudge_speed_pass("M", [1.0], route="/club/roster") is None, "no target for the page: not re-judged")
    check(p.speed_target("/club/league/messages") == 2.5 and p.speed_target("/teams") is None, "route regex lookup")


def sc_checker_rules(e):
    rules = e.pipeline(speed_targets={"/messages": 2.5}).checker_rules()
    check("Settled-page rule" in rules and "networkidle" in rules, "settled-page rule")
    check("Source-backed locations" in rules and "feature_absent" in rules, "source-backed locations")
    check("`/messages` pass at 2.5 s" in rules and "{speed_targets}" not in rules, "operator's per-page targets rendered")
    check("scenario's own budget" in e.pipeline().checker_rules(), "no targets configured: the scenario's budget")
    check("Preconditions about you" in rules and "redirects for your role by design" in rules, "precondition and by-design redirect rule")


def sc_gate_mechanical(e):
    p = e.pipeline()
    r = p.gate_mechanical(["apps/web/src/a.test.tsx"], [], {}, 10)
    check(any("test-only" in x for x in r), "test-only change rejected")
    check(not p.gate_mechanical(["apps/web/src/a.test.tsx"], [], {"no_change_proof": {"items": [1]}}, 10), "test-only with proof passes")
    r = p.gate_mechanical(["apps/web/src/a.tsx"], [], {}, 10)
    check(any("regression test" in x for x in r), "product change needs a test")
    r = p.gate_mechanical(["apps/web/src/a.tsx", "apps/web/src/a.test.tsx"], ["it.skip('x', () => {})"], {}, 10)
    check(any("weakening" in x for x in r), "skip is test weakening")
    r = p.gate_mechanical(["apps/web/package.json", "apps/web/src/a.test.tsx"], [], {}, 10)
    check(any("outside" in x for x in r), "package.json is out of scope")


def sc_rounds_cycle(e):
    p = e.pipeline()
    for c in ("A", "B", "C"):
        e.lease(p, c, state="landed")
        p.set_recheck(c, state="landed")
    p.start_final_pass(["A", "B", "C"])
    fr = p.rounds_advance("tip1")
    check(fr["phase"] == "sweep" and fr["round"] == 1 and sorted(fr["run_cases"]) == ["A", "B", "C"], "round 1 sweeps all")
    p.record_verdict("A", "passed", "tip1")
    p.record_verdict("B", "failed", "tip1")
    check(p.lease("B")["state"] == "landed", "held failure leaves the lease alone during a sweep")
    skipped = p.skip_stalled({"C": time.time() - 400})
    check(skipped == ["C"], "stalled check skipped")
    fr = p.rounds_advance("tip1")
    check(fr["phase"] == "fix", "every check accounted -> fix phase")
    check(p.lease("B")["state"] == "new" and p.lease("B")["final_pass"], "held failure released into repair")
    check(p.fix_wait(), "fix phase waits while B is queued")
    p.save_lease("B", {**p.lease("B"), "state": "landed", "attempts": 1})
    p.set_recheck("B", state="landed")
    fr = p.rounds_advance("tip2", touched_units={"U1": ["N1", "N2"], "U9": ["A"]}, original_verdicts={"N1": "passed", "N2": "passed", "A": "failed"})
    check(fr["round"] == 2 and sorted(fr["run_cases"]) == ["B", "C"], f"round 2 covers only cases not yet passed: {fr.get('run_cases')}")
    check(fr["run_neighbors"] == ["N1"], f"one neighbor per touched unit: {fr.get('run_neighbors')}")
    check("A" in fr["passed"] and fr["passed"]["A"]["build"] == "tip1", "A's pass carried from tip1")
    p.record_verdict("B", "passed", "tip2")
    p.record_verdict("N1", "passed", "tip2")
    p.skip_stalled({"C": time.time() - 400})
    check("C" in p.final()["unverifiable"], "second stall settles an ordinary case unverifiable")
    fr = p.rounds_advance("tip2")
    fr = p.rounds_advance("tip2")
    check(fr["phase"] == "done", f"nothing open -> done, got {fr['phase']}")


def sc_later_failure_supersedes_pass(e):
    p = e.pipeline()
    e.lease(p, "S", state="landed")
    p.start_final_pass(["S"])
    p.rounds_advance("tip1")
    p.record_verdict("S", "passed", "tip1")
    p.final_failed("S", "neighbor regression")   # outside a sweep: goes straight back
    fr = p.final()
    fr["phase"] = "sweep"
    fr["tip"] = "tip2"
    e.core.wj(p.final_file, fr)
    p.record_verdict("S", "failed", "tip2")
    check("S" not in p.final()["passed"], "a later failure removes the carried pass")


def sc_converge_stall_never_unverifiable(e):
    p = e.pipeline()
    e.lease(p, "K", state="landed", converge=True)
    p.start_final_pass(["K"])
    for rnd in (1, 2):
        fr = p.final()
        fr.update(phase="sweep", round=rnd, tip=f"t{rnd}", run_cases=["K"])
        e.core.wj(p.final_file, fr)
        p.skip_stalled({"K": time.time() - 999})
    check("K" not in p.final().get("unverifiable", {}), "a converge case is rerun, never unverifiable")


def sc_hands_on_stale_release(e):
    p = e.pipeline()
    e.lease(p, "H1", owner_hands_on=True)
    e.lease(p, "H2", owner_hands_on=True)
    e.core.wj(p.stack_hold, {"until": time.time() + 3600})
    p.heartbeats.mkdir(parents=True, exist_ok=True)
    (p.heartbeats / "H2").touch()
    out = p.release_stale_hands_on()
    check([r["case"] for r in out["released"]] == ["H1"], "stale heartbeat released, fresh kept")
    check(p.lease("H1")["converge"] and not p.lease("H1")["owner_hands_on"], "released as a converge lease")
    check(not out["stack_hold_released"], "hold kept while a heartbeat is fresh")
    check(p.writers_allowed(20000, 0) == 0, "stack hold keeps writers off")
    os.utime(p.heartbeats / "H2", (time.time() - 4000, time.time() - 4000))
    out = p.release_stale_hands_on()
    check(out["stack_hold_released"] and not p.stack_hold.exists(), "no fresh heartbeat -> hold released")


def _hb(p, case, mtime):
    p.heartbeats.mkdir(parents=True, exist_ok=True)
    (p.heartbeats / case).touch()
    os.utime(p.heartbeats / case, (mtime, mtime))


def sc_hands_on_auto_dispatch(e):
    """Row 116: no coordinator heartbeat within after_s -> an automatic hands-on turn; a coordinator heartbeat -> no
    dispatch and no park ever; an old heartbeat or the turn's own is not a coordinator; a failed turn -> one retry turn;
    a handed-back turn ends hands-on; the queue row is a hands-on handoff note, not an owner question."""
    p = e.pipeline()
    t = time.time()
    e.core.wj(p.final_file, {"mode": "rounds", "phase": "fix", "fix_started_ts": t - 7200})
    e.lease(p, "A", converge=True, attempts=2)
    for i in (1, 2):
        p.charge("A", "rejected: no focused regression test file with a known runner")
        p.converge_gate("A")
    la = p.lease("A")
    check(la["owner_hands_on"] and la["auto_handson_turns"] == 0 and la["handson_clock_since"], f"escalation did not start the clock: {la}")
    row = e.core.rows(p.handson_queue)[-1]
    check("hands-on handoff" in row["detail"] and "Owner question" not in row["detail"], f"queue detail: {row}")
    check(p.handson_decision("A", la, t)[0] == "wait", "dispatched inside the coordinator grace")
    check(p.handson_decision("A", la, t + 400)[0] == "dispatch", "no dispatch without a coordinator")
    _hb(p, "A", la["hands_on_since"] - 1000)
    check(p.handson_decision("A", la, t + 400)[0] == "dispatch", "an old heartbeat counted as a coordinator")
    e.lease(p, "C", converge=True, owner_hands_on=True, hands_on_since=t - 400, handson_clock_since=t - 7000, auto_handson_turns=2)
    _hb(p, "C", t - 60)
    check(p.handson_decision("C", None, t)[0] == "coordinator", "coordinator heartbeat ignored")
    check("C" not in p.handson_tick(t)["parked"] and p.lease("C")["owner_hands_on"], "the coordinator's case was parked")
    check("A" in p.handson_tick(t + 400)["dispatch"], "handson_tick did not list the due case")
    p.start_auto_handson("A", "test", t + 400)
    _hb(p, "A", t + 500)
    check(p.coordinator_age("A", p.lease("A"), t + 500) is None, "the automatic turn's heartbeat counted as a coordinator")
    check(p.handson_decision("A", None, t + 500)[0] == "busy", "a running automatic turn dispatched again")
    check(not p.release_stale_hands_on(ages={"A": 60})["released"], "a live automatic turn was released")
    la = p.lease("A"); la.update(state="retry", last_note="verify-first: the recheck steps still fail"); p.save_lease("A", la)
    la = p.auto_handson_turn_end("A", t + 600)
    check(la["owner_hands_on"] and not la["auto_handson_active"], f"turn end: {la}")
    check(p.handson_decision("A", la, t + 601)[0] == "dispatch", "no retry turn after a failed automatic turn")
    prompt = p.handson_prompt("A", ["refs/audit-wip/1-A-unverified"])
    check("refs/audit-wip/1-A-unverified" in prompt and "known runner" in prompt and "75%" in prompt and "{" + "recheck}" not in prompt, "hands-on prompt")
    e.lease(p, "B", converge=True, owner_hands_on=True, hands_on_since=t - 400)
    p.start_auto_handson("B", "test", t)
    lb = p.lease("B"); lb["state"] = "candidate"; p.save_lease("B", lb)
    lb = p.auto_handson_turn_end("B", t + 5)
    check(not lb["owner_hands_on"] and lb["state"] == "candidate", "a handed-back turn stayed hands-on")


def sc_hands_on_auto_stale_retry_then_park(e):
    """Row 116: a stale heartbeat after an automatic turn retries hands-on once (never a plain converge case); the second
    parks the case for the next sweep's browser recheck, and it no longer holds the fix phase."""
    p = e.pipeline()
    t = time.time()
    e.core.wj(p.final_file, {"mode": "rounds", "phase": "fix", "fix_started_ts": t - 600})
    e.lease(p, "A", converge=True, owner_hands_on=True, hands_on_since=t - 400)
    p.start_auto_handson("A", "test")
    out = p.release_stale_hands_on(ages={"A": 4000})
    la = p.lease("A")
    check([r["action"] for r in out["released"]] == ["retry-hands-on"], f"not retried hands-on: {out}")
    check(la["owner_hands_on"] and la["state"] == "new" and not la.get("hands_on_released"), f"retry state: {la}")
    check(p.handson_decision("A")[0] == "dispatch", "retry turn not due")
    p.start_auto_handson("A", "retry")
    out = p.release_stale_hands_on(ages={"A": 4000})
    la, cs = p.lease("A"), p.recheck()["cases"]["A"]
    check([r["action"] for r in out["released"]] == ["parked"], f"second stale not parked: {out}")
    check(la["state"] == "landed" and not la["owner_hands_on"] and cs["kind"] == "handson-parked", f"park: {la} {cs}")
    check(p.fix_wait() is None and e.core.failure_sig(la["last_note"]) is None, "a parked case holds the fix phase or reads as a failure")


def sc_hands_on_fix_phase_cap(e):
    """Row 116: without a coordinator one case never holds the fix phase past cap_s (a simulated run where every turn
    takes its worst case and fails is parked in time); a case too deep into its clock is parked at once by handson_tick;
    the clock restarts in a new fix phase."""
    p = e.pipeline()
    t0 = time.time()
    auto = p.cfg["hands_on_auto"]
    e.core.wj(p.final_file, {"mode": "rounds", "phase": "fix", "fix_started_ts": t0 - 4000})
    ls = {"state": "new", "attempts": 3, "converge": True, "owner_hands_on": True, "hands_on_since": t0, "handson_clock_since": t0}
    t, end, parked, turns = t0, None, None, 0
    while t < t0 + 3 * auto["cap_s"]:
        if end and t >= end:
            ls.update(state="retry", auto_handson_active=False, auto_hb_end=t); end = None
        act, _ = p.handson_decision("S", ls, t)
        if act == "dispatch":
            since, n, r = p.handson_clock(ls, t)
            ls.update(handson_clock_since=since, auto_handson_turns=n + 1, auto_handson_active=True, state="running")
            end, turns = t + auto["turn_s"], turns + 1
        elif act == "park":
            parked = t; break
        t += 60
    check(parked is not None and parked - t0 <= auto["cap_s"] and turns >= 1, f"held {parked and (parked - t0) / 60} min, {turns} turns")
    e.lease(p, "L", converge=True, owner_hands_on=True, state="retry", hands_on_since=t0 - 2600, handson_clock_since=t0 - 2600)
    check(p.handson_tick(t0)["parked"] == ["L"] and p.lease("L")["state"] == "landed", "a case 43 min into its clock was not parked")
    e.lease(p, "N", converge=True, owner_hands_on=True, hands_on_since=t0 - 400, handson_clock_since=t0 - 9000, auto_handson_turns=2)
    e.core.wj(p.final_file, {"mode": "rounds", "phase": "fix", "fix_started_ts": t0 - 600})
    check(p.handson_clock(p.lease("N"), t0) == (t0, 0, 0) and p.handson_decision("N", None, t0)[0] == "dispatch", "clock did not restart")


def sc_writers_by_memory(e):
    p = e.pipeline(writers={"max": 6, "floor_mb": 3500, "per_writer_mb": 1500, "starts_per_wake": 2})
    check(p.writers_allowed(3000, 0) == 0, "below the floor nothing starts")
    check(p.writers_allowed(5100, 0) == 1, "one writer's share above the floor")
    check(p.writers_allowed(20000, 0) == 2, "at most two starts per wake")
    check(p.writers_allowed(20000, 6) == 0, "never past max")
    check(p.writers_allowed(20000, 0, sweep_running=True) == 0, "no writer during a sweep")
    (p.sh / "disk-paused").parent.mkdir(parents=True, exist_ok=True)
    (p.sh / "disk-paused").write_text("host drive low")
    check(p.writers_allowed(20000, 0) == 0, "a disk pause stops writer starts")


def sc_triage(e):
    p = e.pipeline()
    p.start_final_pass(["T1", "T2"])
    e.lease(p, "T1")
    e.lease(p, "T2")
    check(sorted(p.triage(["T1", "T2"])) == ["T1", "T2"], "queued cases go to the sweep first")
    p.rounds_advance("tip1")
    p.record_verdict("T1", "passed", "tip1")
    p.record_verdict("T2", "failed", "tip1")
    p.rounds_advance("tip1")
    check(p.recheck()["cases"]["T1"]["state"] == e.core.CNR, "already passing on the tip: closed")
    check(p.lease("T2")["state"] == "new" and "REPRODUCES" in p.handoff("T2")["note"], "still failing: repaired with fresh evidence")


def sc_completion_guard(e):
    p = e.pipeline()
    e.core.wj(p.tracked, {"cases": ["G1", "G2", "G3--s1"]})
    p.start_final_pass(["G1", "G2"])
    e.lease(p, "G1", state="landed")
    e.lease(p, "G2", state="new")
    check(not p.complete_check(), "blocked while work remains")
    check((p.sh / "completion-blockers.json").exists() and not p.complete_file.exists(), "blockers written, no run-complete")
    fr = p.final()
    fr.update(phase="done", passed={"G1": {"build": "t"}})
    e.core.wj(p.final_file, fr)
    p.save_lease("G2", {"state": "needs-design"})
    p.set_recheck("G3--s1", state="covered-by-parent", landed_ts=5.0)
    check(any("G3--s1" in b for b in p.completion_blockers()), "split part open while its parent is not settled")
    p.set_recheck("G3", state=e.core.CNR)
    check(any("G3" in b and "could-not-reproduce" in b for b in p.completion_blockers()), "a CNR without evidence settles nothing")
    p.set_recheck("G3", state=e.core.CNR, replay_verified=1.0)
    check(any("G3--s1" in b for b in p.completion_blockers()), "a part is covered only by a parent PASS on a build with its fix")
    fr = p.final()
    fr.update(passed={**fr["passed"], "G3": {"build": "t", "round": 1}}, rounds=[{"round": 1, "frozen_ts": 10.0}])
    e.core.wj(p.final_file, fr)
    check(p.completion_blockers() == [], f"settled: {p.completion_blockers()}")
    stopped = []
    check(p.complete_check(lambda: stopped.append(1)), "complete")
    check(p.complete_file.exists() and stopped and (p.sh / "FINAL-SUMMARY.md").exists(), "run-complete, summary and stop hook")


def sc_verification_guard_reopens(e):
    """Row 121: the run closed over cases awaiting a sweep, repaired without a browser check, split parts 'covered' by a
    parent that passed BEFORE their fix landed, exhausted, still failing and unverifiable. The guard reports every one;
    a done pass reopens them into the next sweep (fix phase, then a sweep that takes them, scenario or not); a reopened
    could-not-reproduce that passes is a genuine one; a case reopened guard.reopen_max times goes hands-on."""
    p = e.pipeline()
    p.start_final_pass(["A", "N"])
    fr = p.final()
    fr.update(phase="done", round=2, passed={"A": {"build": "t1", "round": 1}}, rounds=[{"round": 1, "frozen_ts": 100.0}],
              unverifiable={"U": {"why": "no verdict in 2 sweeps"}})
    e.core.wj(p.final_file, fr)
    e.lease(p, "A", state="landed")
    e.lease(p, "A--s1", state="landed")
    p.set_recheck("A--s1", state="covered-by-parent", landed_ts=500.0)   # landed AFTER the parent's sweep froze
    e.lease(p, "FEAT-1", state="landed")
    p.set_recheck("FEAT-1", state="repaired", recheck_verdict="not rechecked: feature landed through the gate")
    e.lease(p, "N", state="landed")
    p.set_recheck("N", state=e.core.CNR, reason="Not repaired within the 9-minute budget")
    e.lease(p, "X", state="failing", attempts=2)
    e.lease(p, "U", state="landed")
    p.set_recheck("U", state="unverifiable")
    bad = p.unclean_cases()
    want = {"A--s1": "covered", "FEAT-1": "not browser-verified", "N": "could-not-reproduce", "X": "exhausted", "U": "unverifiable"}
    for case, word in want.items():
        check(word in str(bad.get(case)), f"{case} not unclean ({word}): {bad.get(case)}")
    check("A" not in bad, "a passed case reported unclean")
    check(not p.complete_check() and not p.complete_file.exists(), "completed over unclean cases")
    fr = p.final()
    check(fr["phase"] == "fix" and "U" not in fr.get("unverifiable", {}), f"the done pass did not reopen: {fr['phase']}")
    for case in want:
        check(p.recheck()["cases"][case]["state"] == "landed" and p.lease(case)["final_pass"] and p.lease(case)["converge"],
              f"{case} not back in the sweep")
    fr = p.rounds_advance("t2")
    check(fr["phase"] == "sweep" and set(want) <= set(fr["run_cases"]), f"reopened cases not swept: {fr.get('run_cases')}")
    p.record_verdict("N", "passed", "t2")
    check(p.recheck()["cases"]["N"]["state"] == e.core.CNR and p.browser_verified("N", p.final(), p.recheck()),
          "a reopened could-not-reproduce that passed is not genuine")
    fr = p.final()
    fr.update(phase="done")
    e.core.wj(p.final_file, fr)
    p.set_recheck("X", state="failed-after-repair", guard_reopens=p.cfg["guard"]["reopen_max"])
    p.save_lease("X", {**p.lease("X"), "state": "failing"})
    p.reopen_unclean()
    check(p.lease("X").get("owner_hands_on") and p.lease("X")["state"] == "new", f"repeat reopen did not go hands-on: {p.lease('X')}")


def sc_crash_loop(e):
    w = e.wires
    tb = ["Traceback (most recent call last):", '  File "/x/autorecheck.py", line 558, in record',
          "    regression(n, res)", "TypeError: regression() missing 1 required positional argument: 'st'"]
    fps = w.parse_tracebacks(tb * 3)
    check(len(fps) == 3 and len({f for f, _ in fps}) == 1, "same bug -> same fingerprint")
    t = time.time()
    runs = [(t - 300 + i, "x-recheck.service", "fail") for i in range(3)]
    tbs = [(t - 300 + i, fp, tail) for i, (fp, tail) in enumerate(fps)]
    check(w.crash_loop(runs, tbs, t)["fire"], "3 failed runs with one fingerprint fire")
    check(not w.crash_loop(runs + [(t - 1, "x-recheck.service", "ok")], tbs, t)["fire"], "a success resets the run count")
    other = w.parse_tracebacks(["Traceback (most recent call last):", '  File "/x/a.py", line 9, in f', "KeyError: 'remedies'"])
    check(not w.crash_loop(runs, tbs[:2] + [(t, other[0][0], "")], t)["fire"], "different bugs do not add up")


def sc_no_progress(e):
    w = e.wires
    work = {"queued": 3, "at_gate": 0, "awaiting_recheck": 0, "final_open": True, "final_phase": "fix", "held": 0,
            "hands_on_waiting": [], "next_due_in_s": None}
    st = {}
    t = time.time()
    check(not w.no_progress(st, "fp", work, [], t=t)["fire"], "first look starts the clock")
    check(w.no_progress(st, "fp", work, [], t=t + 21 * 60)["fire"], "20 min idle with work -> fire")
    st = {}
    w.no_progress(st, "fp", work, [], t=t)
    check(not w.no_progress(st, "fp", work, ["x-turn-1"], t=t + 21 * 60)["fire"], "a running turn holds the clock")
    st = {}
    ho = {**work, "queued": 0, "hands_on_waiting": ["H"]}
    w.no_progress(st, "fp", ho, [], t=t)
    check(not w.no_progress(st, "fp", ho, [], t=t + 60 * 60)["fire"], "only hands-on cases left is a legitimate wait")
    st = {}
    w.no_progress(st, "fp", work, [], limit_until=t + 3600, t=t)
    check(not w.no_progress(st, "fp", work, [], limit_until=t + 3600, t=t + 25 * 60)["fire"], "usage-limit backoff is a wait")


def sc_overseer_limits(e):
    w = e.wires
    t = time.time()
    check(w.overseer_gate({}, "k", True, 0, 9000, t=t), "never while one runs")
    check(w.overseer_gate({}, "k", False, t - 600, 9000, t=t), "one start per 30 min")
    check(w.overseer_gate({}, "k", False, 0, 2000, t=t), "not below the memory floor")
    check(w.overseer_gate({}, "k", False, 0, 9000, limit_until=t + 60, t=t), "not during a usage-limit backoff")
    st = {}
    for _ in range(3):
        w.note_kick(st, "k", t)
    check("already started 3 times" in (w.overseer_gate(st, "k", False, 0, 9000, t=t) or ""), "3 per episode, then ALERT")
    check(w.overseer_gate({}, "k", False, 0, 9000, escalations_last_hour=4, t=t), "4 agent starts per hour")
    check(w.overseer_gate({}, "k", False, 0, 9000, t=t) is None, "otherwise go")


def sc_disk_wire(e):
    w = e.wires
    check(not w.disk_decision(300, 59.6)["pause"], "59.6 GB free on the host must not pause (a 60 GB line once paused repair 6 h)")
    d = w.disk_decision(300, 10)
    check(d["pause"] and "Windows host" in d["alert"], "host drive below its line pauses, loudly")
    check(w.disk_decision(10, None)["pause"], "Linux filesystem below its line pauses")
    check(w.disk_decision(300, 25)["warn"], "nearing the host line warns")


def sc_tsc_slot(e):
    node = shutil.which("node")
    if not node:
        print("  (tsc-slot: node not installed, skipped)")
        return
    fake = e.tmp / "bin" / "tsc"
    fake.parent.mkdir(parents=True)
    fake.write_text("const t=Date.now();while(Date.now()-t<700){};console.log(Date.now()-t)\n")
    env = {**os.environ, "AUDIT_TSC_SLOTS": str(e.tmp / "slots"), "AUDIT_TSC_SLOTS_N": "1"}
    cmd = [node, "--require", str(e.bindir / "tsc-slot.cjs"), str(fake)]
    t0 = time.time()
    procs = [subprocess.Popen(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for _ in range(2)]
    errs = [pr.communicate(timeout=60)[1] for pr in procs]
    took = time.time() - t0
    check(took >= 1.4, f"one slot: two 0.7 s typechecks must run one after the other (took {took:.2f} s)")
    check(any("waits for a host-wide typecheck slot" in x for x in errs), "the second one says it waits")
    check(not list((e.tmp / "slots").glob("slot*")), "slots released on exit")


def sc_prompts_render(e):
    """Incident 118: a brace in prompt text rendered with str.format killed every writer (KeyError(' status')). Every prompt declares its
    placeholders (PROMPT_FIELDS), renders through render_prompt with literal JSON braces intact, the real renderers leave none unfilled,
    and no template script renders text with str.format / format_map."""
    import ast, re
    core = e.core
    pdir = Path(core.__file__).resolve().parent / "prompts"
    check({p.name for p in pdir.glob("*.md")} == set(core.PROMPT_FIELDS), f"prompts without declared fields: {sorted(p.name for p in pdir.glob('*.md'))}")
    for name, declared in core.PROMPT_FIELDS.items():
        text = (pdir / name).read_text()
        check(set(re.findall(r"\{([a-z_]+)\}", text)) == declared, f"{name}: placeholders differ from PROMPT_FIELDS")
        out = core.render_prompt(name, {k: f"<<{k}>>" for k in declared})
        check(all(f"{{{k}}}" not in out and f"<<{k}>>" in out for k in declared), f"{name}: a placeholder was not filled")
        literal = text.count("{") - sum(text.count(f"{{{k}}}") for k in declared)
        check(out.count("{") == literal, f"{name}: literal braces changed by rendering")
    try:
        core.render_prompt("review-rules.md", {"status": "x"})
        check(False, "an undeclared field was accepted")
    except KeyError:
        pass
    p = e.pipeline()
    e.lease(p, "PR-1", owner_hands_on=True)
    check("{" + "case}" not in p.handson_prompt("PR-1") and "{" + "speed_targets}" not in p.checker_rules(), "a real renderer left a placeholder")
    for py in sorted(Path(core.__file__).resolve().parent.glob("*.py")):
        for n in ast.walk(ast.parse(py.read_text())):
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in ("format", "format_map"):
                recv = n.func.value
                literal_tpl = isinstance(recv, ast.Constant) and isinstance(recv.value, str) and "\n" in recv.value
                check(not (literal_tpl or n.func.attr == "format_map" or (isinstance(recv, ast.Call) and getattr(recv.func, "attr", "") == "read_text")),
                      f"{py.name}:{n.lineno} renders text with str.{n.func.attr}; use render_prompt / str.replace")


def sc_writer_crash_before_turn_refunded(e):
    """Incident 118: a writer that raises before its model turn is infrastructure (refunded, backed off, ALERTed, never a failure
    signature); after the turn started it is an attempt used."""
    p = e.pipeline()
    e.lease(p, "WC-1", attempts=4, state="running", converge=True)
    check(p.on_writer_crash("WC-1", KeyError(" status"), False, t=1000.0) == "refunded", "pre-turn crash not refunded")
    ls = p.lease("WC-1")
    check(ls["attempts"] == 3 and ls["state"] == "retry" and ls["next_at"] >= 1240, f"pre-turn crash lease: {ls}")
    check(e.core.failure_sig(ls["last_note"]) is None, "pre-turn crash became a failure signature")
    check("WC-1" in (p.sh / "ALERT").read_text(), "no ALERT for a pre-turn crash")
    e.lease(p, "WC-2", attempts=4, state="running")
    check(p.on_writer_crash("WC-2", RuntimeError("boom"), True, t=1000.0) == "charged", "in-turn crash not charged")
    check(p.lease("WC-2")["attempts"] == 4 and e.core.failure_sig(p.lease("WC-2")["last_note"]), "in-turn crash changed")


def sc_deliberate_pause(e):
    """Row 123: an owner pauses fixing after a sweep. The sweep finishes and its failures stay held; no writer, no next
    sweep, no guard reopen, no completion; the no-progress wire reads the pause as deliberate; lifting it resumes."""
    p = e.pipeline()
    p.start_final_pass(["A", "B"])
    e.lease(p, "A", state="landed")
    e.lease(p, "B", state="landed")
    p.set_recheck("A", state="landed")
    p.set_recheck("B", state="landed")
    p.rounds_advance("t1")
    e.core.wj(p.pause_file, {"since": time.time(), "why": "technical debt", "resume": "mv shared/deliberate-pause.json away"})
    p.record_verdict("A", "passed", "t1")
    p.record_verdict("B", "failed", "t1")
    fr = p.rounds_advance("t1")
    check(fr["phase"] == "fix" and "B" in e.core.rj(p.held_file, {}) and p.lease("B")["state"] == "landed", "a paused sweep end released its failures")
    check(p.writers_allowed(99999, 0) == 0 and "deliberate pause" in str(p.fix_wait()), "writers or a next sweep start under a pause")
    fr = p.rounds_advance("t2")
    check(fr["phase"] == "fix", "the next sweep started under a pause")
    check(not p.complete_check() and any("deliberate pause" in b for b in p.completion_blockers()), "completion not blocked by the pause")
    check(any("DELIBERATE PAUSE" in x for x in p.status_lines()), "status does not show the pause")
    work = {"queued": 0, "at_gate": 0, "awaiting_recheck": 0, "final_open": True, "hands_on_waiting": [], "held": 1,
            "final_phase": "fix", "deliberate_pause": True}
    state = {"progress": {"fp": "x", "ts": time.time() - 7200}}
    check(not e.wires.no_progress(state, "x", work, [])["fire"], "the no-progress wire fired on a deliberate pause")
    p.pause_file.unlink()
    p.rounds_advance("t2")
    check(p.lease("B")["state"] == "new" and not e.core.rj(p.held_file, {}), f"lifting the pause did not release the held failure: {p.lease('B')}")


def sc_reverify_stale_held(e):
    """Row 132: failures held under a deliberate pause while foreign code (a debt merge) lands are re-verified by a sweep on the new
    tip BEFORE any writer: a pass closes as fixed-by-merge, a failure is held on the new tip and released at that sweep's end, a case
    that passed before and fails now goes hands-on as a REGRESSION. Without the marker an older held tip is released as before."""
    p = e.pipeline()
    p.start_final_pass(["A", "B", "C"])
    for c in ("A", "B", "C"):
        e.lease(p, c, state="landed")
        p.set_recheck(c, state="landed")
    p.rounds_advance("t1")
    e.core.wj(p.pause_file, {"since": time.time(), "why": "technical debt"})
    p.record_verdict("C", "passed", "t1")
    fr = p.final(); fr["passed"].pop("C"); e.core.wj(p.final_file, fr)   # C passed in an earlier round, then failed: a carried pass superseded
    fr = p.final(); fr.setdefault("passed", {})["C"] = {"build": "t0", "round": 0}; e.core.wj(p.final_file, fr)
    for c in ("A", "B", "C"):
        p.record_verdict(c, "failed", "t1")
    p.rounds_advance("t1")
    check(set(e.core.rj(p.held_file, {})) == {"A", "B", "C"}, "the paused sweep did not keep its failures held")
    p.pause_file.unlink()
    e.core.wj(p.reverify_file, {"why": "debt/main merged", "tip": "t2"})
    fr = p.rounds_advance("t2")
    check(all(p.lease(c)["state"] == "landed" for c in ("A", "B", "C")), f"a failure held on the old tip went to a writer: {[p.lease(c)['state'] for c in 'ABC']}")
    check(fr["phase"] == "sweep" and fr["tip"] == "t2" and set(fr["run_cases"]) == {"A", "B", "C"}, f"no sweep on the new tip: {fr.get('phase')} {fr.get('run_cases')}")
    check(not p.reverify_file.exists() and list(p.sh.glob("reverify-held.done-*.json")), "the marker was not moved away after use")
    p.record_verdict("A", "passed", "t2")
    p.record_verdict("B", "failed", "t2")
    p.record_verdict("C", "failed", "t2")
    fr = p.rounds_advance("t2")
    check(p.recheck()["cases"]["A"].get("closed_as") == "fixed-by-merge", "a pass on the new tip did not close as fixed-by-merge")
    check(p.lease("B")["state"] == "new" and not p.lease("B").get("regression"), f"a real failure was not released to writers: {p.lease('B')}")
    check(p.lease("C").get("regression") and p.lease("C").get("owner_hands_on"), f"a case that passed before did not go hands-on as a regression: {p.lease('C')}")
    p2 = e.pipeline()   # without the marker: an older held tip (a repair landed mid-sweep) is released to writers as before
    e.core.wj(p2.held_file, {"D": {"note": "x", "tip": "t1"}})
    e.lease(p2, "D", state="landed")
    check(p2.reverify_stale_held("t3") == [], "re-verified without the marker")


SCENARIOS = [sc_reverify_stale_held, sc_convergence_stop, sc_attempt_caps, sc_cannot_reproduce_closes, sc_no_change_in_loop_goes_to_recheck,
             sc_verify_first, sc_verify_first_verbatim, sc_missing_lease_is_queued, sc_rejudge_speed_pass,
             sc_checker_rules, sc_gate_mechanical, sc_rounds_cycle, sc_later_failure_supersedes_pass,
             sc_converge_stall_never_unverifiable, sc_hands_on_stale_release, sc_writers_by_memory, sc_triage,
             sc_completion_guard, sc_crash_loop, sc_no_progress, sc_overseer_limits, sc_disk_wire, sc_tsc_slot,
             sc_hands_on_auto_dispatch, sc_hands_on_auto_stale_retry_then_park, sc_hands_on_fix_phase_cap,
             sc_prompts_render, sc_writer_crash_before_turn_refunded, sc_verification_guard_reopens,
             sc_deliberate_pause]
# The reusable gate, recheck runner, lane stack, fixture kit and supervision scripts, each against a fake project.
_kit = load(HERE, "replay_kit_scenarios")
SCENARIOS += _kit.SCENARIOS
# Clean repair (debt ratchets, consolidation credit, hotspot trigger, cleanup lane) and the doctor every unattended run gets.
_clean = load(HERE, "replay_clean_scenarios")
SCENARIOS += _clean.SCENARIOS
# Durable transfer of parked campaign families into required audit consolidation work.
_handoff = load(HERE, "replay_campaign_handoff_scenarios")
SCENARIOS += _handoff.SCENARIOS
# Explicit extra worktrees need their own Git administrative writable roots.
_engine_worktrees = load(HERE, "replay_engine_worktree_scenarios")
SCENARIOS += _engine_worktrees.SCENARIOS
# Frozen-tip repair preparation with projected extra-stack memory admission.
_sweep_concurrency = load(HERE, "replay_sweep_concurrency_scenarios")
SCENARIOS += _sweep_concurrency.SCENARIOS
# Registered independent-helper receipt objects normalize into canonical gate waits.
_wait_normalization = load(HERE, "replay_wait_normalization_scenarios")
SCENARIOS += _wait_normalization.SCENARIOS

# Disjoint frozen-source full browser suites retain shard lane ownership and exact coverage.
_final_browser = load(HERE, "replay_final_browser_scenarios")
SCENARIOS += _final_browser.SCENARIOS

# Isolated integration preparation overlaps frozen sweeps; publication remains at a safe boundary.
_integration_overlap = load(HERE, "replay_integration_overlap_scenarios")
SCENARIOS += _integration_overlap.SCENARIOS

_streamed_gates = load(HERE, "replay_streamed_gate_scenarios")
SCENARIOS += _streamed_gates.SCENARIOS

_lane_handoff = load(HERE, "replay_lane_handoff_scenarios")
SCENARIOS += _lane_handoff.SCENARIOS

_unit_content = load(HERE, "replay_unit_content_scenarios")
SCENARIOS += _unit_content.SCENARIOS

# Committed main-document transitions release only older request lifetimes.
_navigation_readiness = load(HERE, "replay_nav_readiness_scenarios")
SCENARIOS += _navigation_readiness.SCENARIOS

_early_overlap = load(HERE, "replay_early_overlap_scenarios")
SCENARIOS += _early_overlap.SCENARIOS
_gate_launcher = load(HERE, "replay_gate_launcher_scenarios")
SCENARIOS += _gate_launcher.SCENARIOS

_junit_pair = load(HERE, "replay_junit_pair_scenarios")
SCENARIOS += _junit_pair.SCENARIOS
_early_integration = load(HERE, "replay_early_integration_scenarios")
SCENARIOS += _early_integration.SCENARIOS

_input_reuse = load(HERE, "replay_input_reuse_scenarios")
SCENARIOS += _input_reuse.SCENARIOS

_contract_pair = load(HERE, "replay_contract_proof_scenarios")
SCENARIOS += _contract_pair.SCENARIOS


_supplements = load(HERE, "replay_consolidation_supplement_scenarios")
SCENARIOS += _supplements.SCENARIOS

_browser_content = load(HERE, "replay_browser_content_scenarios")
SCENARIOS += _browser_content.SCENARIOS


_writer_preparation = load(HERE, "replay_writer_preparation_scenarios")
SCENARIOS += _writer_preparation.SCENARIOS


_native_positive = load(HERE, 'replay_native_positive_scenarios')
SCENARIOS += _native_positive.SCENARIOS

# Adversarial controls copy artifacts and reject writes outside their fixture root.
_fixture_isolation = load(HERE, "replay_fixture_isolation_scenarios")
SCENARIOS += _fixture_isolation.SCENARIOS


_joint_integration = load(HERE, 'replay_joint_integration_scenarios')
SCENARIOS += _joint_integration.SCENARIOS

_failed_final = load(HERE, 'replay_failed_final_scenarios')
SCENARIOS += _failed_final.SCENARIOS

_heavy_check=load(HERE, 'replay_heavy_check_scenarios')
SCENARIOS += _heavy_check.SCENARIOS

_browser_env=load(HERE,'replay_browser_env_scenarios')
SCENARIOS += _browser_env.SCENARIOS
_recheck_capacity=load(HERE,'replay_recheck_capacity_scenarios')
SCENARIOS += _recheck_capacity.SCENARIOS
_sweep_boundary=load(HERE,'replay_sweep_boundary_scenarios')
SCENARIOS += _sweep_boundary.SCENARIOS

_reload=load(HERE,'replay_coordinator_reload_scenarios')
SCENARIOS += _reload.SCENARIOS

_post_publication=load(HERE,'replay_post_publication_scenarios')
SCENARIOS += _post_publication.SCENARIOS

_area_successor=load(HERE,'replay_area_successor_scenarios')
SCENARIOS += _area_successor.SCENARIOS

_corrected_prepublication=load(HERE,'replay_corrected_prepublication_scenarios')
SCENARIOS += _corrected_prepublication.SCENARIOS

_readonly_parallel=load(HERE,'replay_readonly_parallel_scenarios')
SCENARIOS += _readonly_parallel.SCENARIOS

_prepublication_audit=load(HERE,'replay_prepublication_audit_scenarios')
SCENARIOS += _prepublication_audit.SCENARIOS

_gate_infrastructure=load(HERE,'replay_gate_infrastructure_scenarios')
SCENARIOS += _gate_infrastructure.SCENARIOS

def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--bindir", default=str(HERE))
    ap.add_argument("-k", help="run scenarios whose name contains this")
    args = ap.parse_args()
    bindir = Path(args.bindir).resolve()
    sys.path.insert(0, str(bindir))
    core = load(bindir, "pipeline_core")
    wires = load(bindir, "watchdog_wires")
    chosen = [s for s in SCENARIOS if not args.k or args.k in s.__name__]
    for sc in chosen:
        env = Env(core, wires, bindir)
        try:
            sc(env)
            print(f"  ok  {sc.__name__}")
        except Exception as exc:  # report the first failure with its location
            print(f"replay-test: FAIL {sc.__name__}: {type(exc).__name__}: {exc}")
            traceback.print_exc(limit=3)
            return 1
        finally:
            env.close()
    print(f"replay-test: PASS {len(chosen)}/{len(chosen)}")
    return 0



_publication_boundary=load(HERE,'replay_publication_boundary_scenarios')
SCENARIOS += _publication_boundary.SCENARIOS

_sweep_units=load(HERE,'replay_sweep_units_scenarios')
SCENARIOS += _sweep_units.SCENARIOS


_recheck_prompt_focus=load(HERE,'replay_recheck_prompt_focus_scenarios')
SCENARIOS += _recheck_prompt_focus.SCENARIOS


_lane_role=load(HERE,'replay_lane_role_scenarios')
SCENARIOS += _lane_role.SCENARIOS

_recheck_source_bindings=load(HERE,'replay_recheck_source_bindings_scenarios')
SCENARIOS += _recheck_source_bindings.SCENARIOS

_response_drain=load(HERE,'replay_response_drain_scenarios')
SCENARIOS += _response_drain.SCENARIOS


_recheck_stall_budget=load(HERE,'replay_recheck_stall_budget_scenarios')
SCENARIOS += _recheck_stall_budget.SCENARIOS

_readonly_worker_argv=load(HERE,'replay_readonly_worker_argv_scenarios')
SCENARIOS += _readonly_worker_argv.SCENARIOS

_corrected_batch_hold=load(HERE,'replay_corrected_batch_hold_scenarios')
SCENARIOS += _corrected_batch_hold.SCENARIOS

_unpublished_preparation=load(HERE,'replay_unpublished_preparation_scenarios')
SCENARIOS += _unpublished_preparation.SCENARIOS

_browser_content_modes=load(HERE,'replay_browser_content_modes_scenarios')
SCENARIOS += _browser_content_modes.SCENARIOS

_worktree_reaper=load(HERE,'replay_worktree_reaper_scenarios')
SCENARIOS += _worktree_reaper.SCENARIOS

if __name__ == "__main__":
    raise SystemExit(main())
