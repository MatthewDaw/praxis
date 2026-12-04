"""A frozen sweep can coexist with gated repairs only with exact independent inputs (176)."""
from __future__ import annotations

import copy
import fcntl
import json
import threading
from types import SimpleNamespace
from unittest.mock import patch


def check(condition, message):
    if not condition: raise AssertionError(message)


FIX = {"apps/web/src/team.js": "export const save = 'ok'\n",
       "apps/web/src/team.test.js": 'test("renders", "src/team.js", "export")\n'
                                    'test("old red on the tip", "src/gone.js", "x")\n'
                                    'test("saves the team", "src/team.js", "save = \'ok\'")\n'}


def prepared(e):
    fp = e.fake(); fp.candidate(e.core, "C", FIX, lease={"final_pass": True})
    p = e.core.Pipeline(fp.root, {**fp.pipeline_cfg, "stream_sweep_failures": True})
    fr = {"mode": "rounds", "phase": "sweep", "tip": fp.pin, "run": "final-test-source", "round": 2,
          "frozen_ts": e.core.now()-20, "originals": ["C", "B"], "run_cases": ["C", "B"], "run_neighbors": [],
          "cases": {"C": {"verdict": "failed", "build": fp.pin, "run": "final-test-source", "round": 2,
                            "handled_ts": e.core.now()-5}}, "passed": {}, "stalls": {}, "progress": {}}
    e.core.wj(p.final_file, fr)
    hand = p.handoff("C"); hand.update(final_pass=True, build=fp.pin, run=fr["run"])
    hand["case"]["result"]["status"] = "failed"; e.core.wj(p.handoffs/"C.json", hand)
    e.core.wj(p.sh/"stream-sweep-gates.json", {"enabled": True})
    target = fp.root/"lanes/7/target"; target.parent.mkdir(parents=True)
    fp.git("worktree", "add", "-q", "--detach", str(target), fp.pin)
    e.core.wj(target.parent/"state/build", fp.pin)  # replace JSON quoting with the lane adapter's raw build receipt
    (target.parent/"state/build").write_text(fp.pin+"\n")
    sg = e.mod("sweep_gate"); sg.ensure_inputs(p, fr)
    return fp, p, fr, sg, target


def sc_streamed_gate_lands_without_mutating_frozen_sweep(e):
    fp, p, fr, sg, target = prepared(e)
    g = e.mod("landing_gate").Gate(fp.root, fp.gate_cfg, fp.pipeline_cfg)
    with sg.window(p, fp.pin, "7", ["B"]):
        config = p.sh/"frozen-sweeps"/fr["run"]/"config.json"
        registry = config.with_name("windows.json")
        before = [p.final_file.read_bytes(), config.read_bytes(), registry.read_bytes(), (target.parent/"state/build").read_bytes()]
        result = g.land_one("C")
        check(result == "landed", "verified repair remained held until the frozen sweep ended: "+result)
        tip = fp.git("rev-parse", "audit-fix-landing")
        check(tip != fp.pin, "ordinary landing branch did not advance")
        check(before == [p.final_file.read_bytes(), config.read_bytes(), registry.read_bytes(), (target.parent/"state/build").read_bytes()],
              "landing mutated frozen tip, run config, live windows or verdicts")
        check(fp.git("-C", str(target), "rev-parse", "HEAD") == fp.pin, "sweep target moved to landing tip")
        check(p.lease("C")["state"] == "landed" and p.recheck()["cases"]["C"]["state"] == "landed", "gated repair was not awaiting verification")
        check("C" not in p.final().get("passed", {}) and p.final()["cases"]["C"]["verdict"] == "failed", "landing inferred a browser pass")
        check(p.final_failed("C", "old frozen failure") == "awaiting-next-sweep", "old sweep failure requeued an already landed repair")
        check(e.core.rows(p.sh/"stream-sweep-gate-admissions.jsonl")[-1]["tip"] == fp.pin, "admission lacked original source evidence")
    # A later sweep owns the repaired case; the old round never passed it.
    e.lease(p, "B", state="landed"); p.set_recheck("B", state="landed")
    p.record_verdict("B", "passed", fp.pin); p.end_sweep()
    nxt = p.start_sweep(tip, {}, {})
    check(nxt["tip"] == tip and "C" in nxt["run_cases"], "landed repair escaped next-sweep verification")


def sc_streamed_gate_admission_rejects_missing_or_stale_proof(e):
    fp, p, fr, sg, target = prepared(e)
    with sg.window(p, fp.pin, "7", ["B"]):
        call = lambda: sg.admission(p, "C", mem_mb=20000)
        check(call()[0], "complete pinned failure refused")
        check(not sg.admission(p, "C", mem_mb=20000, landing_tree=target)[0], "landing tree aliases live frozen source")
        for path, mutate in ((p.final_file, lambda d: d["cases"]["C"].update(build="b"*40)),
                             (p.final_file, lambda d: d["cases"]["C"].update(run="prior-run")),
                             (p.final_file, lambda d: d.update(passed={"C": {"build": fp.pin}})),
                             (p.final_file, lambda d: d.update(unverifiable={"C": {"round": 2}})),
                             (p.final_file, lambda d: d["cases"]["C"].update(round=1)),
                             (p.final_file, lambda d: d["cases"]["C"].pop("handled_ts")),
                             (p.handoffs/"C.json", lambda d: d.update(run="prior-run")),
                             (p.handoffs/"C.json", lambda d: d["case"]["result"].update(status="passed")),
                             (p.leases/"C.json", lambda d: d.update(final_pass=False)),
                             (p.leases/"C.json", lambda d: d.update(state="new"))):
            raw = path.read_bytes(); data = json.loads(raw); mutate(data); e.core.wj(path, data)
            check(not call()[0], "stale failure/handoff/lease was admitted"); path.write_bytes(raw)
        for path in (p.sh/"stream-sweep-gates.json", p.sh/"frozen-sweeps"/fr["run"]/"config.json"):
            raw = path.read_bytes(); path.write_text("{}")
            check(not call()[0], "missing opt-in or pinned config admitted"); path.write_bytes(raw)
        e.core.wj(p.pause_file, {}); check(not call()[0], "owner pause bypassed"); p.pause_file.unlink()
        check(not sg.admission(p, "B", mem_mb=20000)[0], "unobserved case admitted")
        check(not sg.admission(p, "C", mem_mb=4999)[0], "gate/headroom memory floor bypassed")
        p.mark_recheck_warmup(9, 3000)
        check(not sg.admission(p, "C", mem_mb=7999)[0], "warming reserve consumed twice"); p.mark_recheck_warmup(9)
        build = target.parent/"state/build"; build.write_text("b"*40)
        check(not call()[0], "changed served build admitted"); build.write_text(fp.pin)
        (target/"drift.txt").write_text("dirty")
        check(not call()[0], "dirty live window admitted"); (target/"drift.txt").unlink()
        fp.git("-C", str(target), "switch", "-q", "-c", "attached-window")
        check(not call()[0], "attached window source admitted")
        fp.git("-C", str(target), "checkout", "-q", "--detach", fp.pin)
        # EVERY declared window is validated, even if another one is healthy/live.
        registry = p.sh/"frozen-sweeps"/fr["run"]/"windows.json"; raw = registry.read_bytes()
        data = json.loads(raw); data["windows"]["8"] = {"cases": ["other"], "run": fr["run"]}; e.core.wj(registry, data)
        check(not call()[0], "unknown second window was ignored"); registry.write_bytes(raw)
    check(not sg.admission(p, "C", mem_mb=20000)[0], "settled/no-live window admitted sweep gate")


def sc_streamed_gate_runner_emits_pinned_run_and_filters_slots(e):
    fp, p, fr, sg, target = prepared(e)
    lg = e.mod("landing_gate"); g = lg.Gate(fp.root, fp.gate_cfg, fp.pipeline_cfg)
    g.cfg["mem_wait_s"] = 0
    p.mark_recheck_warmup(9, 3000)
    with patch.object(lg, "mem_available_mb", return_value=5999):
        check(not g.wait_mem(3000), "actual gate check consumed warming-stack reserve")
    p.mark_recheck_warmup(9)
    with patch.object(lg, "mem_available_mb", return_value=3000):
        check(g.wait_mem(3000), "ready stack retained projected memory")
    p.recheck_warmup.write_text("{")
    with patch.object(lg, "mem_available_mb", return_value=20000):
        check(not g.wait_mem(3000), "actual gate check ignored unknown warming census")
    p.recheck_warmup.unlink()
    # A stale queued case must not occupy the only gate slot ahead of an eligible failure.
    e.core.wj(p.candidates/"A-stale.json", {"sha": "a"*40, "changed_files": ["apps/web/src/team.js"]})
    with sg.window(p, fp.pin, "7", ["B"]):
        check(g.claim() == "C", "eligible current failure queued behind unrelated held case")
        g.write_slot(None, [])
        with patch.object(g, "land_one", wraps=g.land_one) as landed:
            check(g.run_slot(once="A-stale") == 0 and not landed.called, "explicit once bypassed admission")
    rr = e.mod("recheck_runner")
    r = rr.Runner(fp.root, {"lanes": [7], "extra_lanes": [], "stop_stacks_after": False}, {"stream_sweep_failures": True})
    observed = []
    def run_window(lane, tip, cases):
        meta, directory, config, registry = sg.paths(r.p, r.p.final())
        state = json.loads(registry.read_text())
        observed.append(config.is_file() and str(lane) in state["windows"] and sg._live(directory/("lane-"+str(lane)+".lock")))
        return {"verdicts": {c: ("passed", {}) for c in cases}, "stalled": {}}
    r.run_window = run_window
    r.run_windows(fp.pin, ["B"], [7])
    check(observed == [True], "runner executed without pinned config/live window ownership")
    check(json.loads((p.sh/"frozen-sweeps"/fr["run"]/"windows.json").read_text())["windows"] == {}, "completed window ownership leaked")
    # The real checker subprocess receives the independently pinned source/run config.
    environments = []
    def checker(cmd, **kwargs):
        env = kwargs["env"]; environments.append(env)
        e.core.wj(__import__("pathlib").Path(env["AUDIT_VERDICTS_DIR"])/"B.json", {"verdict": "passed"})
        return SimpleNamespace(poll=lambda: 0)
    with sg.window(p, fp.pin, "7", ["B"]), patch.object(r, "stack", return_value=True), patch.object(r, "origin", return_value="http://example.invalid"), patch.object(rr.subprocess, "Popen", side_effect=checker):
        result = rr.Runner.run_window(r, 7, fp.pin, ["B"])
    check(result["verdicts"]["B"][0] == "passed" and environments[0]["AUDIT_RECHECK_RUN"] == fr["run"]
          and json.loads(__import__("pathlib").Path(environments[0]["AUDIT_RUN_CONFIG"]).read_text())["build"] == fp.pin,
          "checker launched on mutable or missing source/run config")
    # Actual producer path stamps matching run/build into the failure and handoff.
    p.record_verdict("B", "failed", fp.pin, fp.handoff_result("B"))
    hand = p.handoff("B"); verdict = p.final()["cases"]["B"]
    check(hand["final_pass"] and hand["build"] == fp.pin and hand["run"] == fr["run"]
          and verdict["run"] == fr["run"] and verdict["handled_ts"], "failure emitter omitted exact source/run identity")


def sc_streamed_gate_recheck_publication_uses_shared_state_lock(e):
    p = e.pipeline(); p.set_recheck("A", state="repaired")
    started, done = threading.Event(), threading.Event()
    def publish():
        started.set(); p.set_recheck("B", state="landed"); done.set()
    with (p.sh/"recheck-state.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        worker = threading.Thread(target=publish); worker.start(); started.wait(1)
        premature = done.wait(.1)
        fcntl.flock(lock, fcntl.LOCK_UN)
    worker.join(2)
    check(not premature and done.is_set(), "gate publication ignored concurrent sweep state lock")
    check(p.recheck()["cases"]["A"]["state"] == "repaired" and p.recheck()["cases"]["B"]["state"] == "landed",
          "landing publication lost a concurrent sweep result")


SCENARIOS = [sc_streamed_gate_lands_without_mutating_frozen_sweep,
             sc_streamed_gate_admission_rejects_missing_or_stale_proof,
             sc_streamed_gate_runner_emits_pinned_run_and_filters_slots, sc_streamed_gate_recheck_publication_uses_shared_state_lock]
