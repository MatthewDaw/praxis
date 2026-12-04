"""Frozen sweep repair preparation and projected extra-stack memory (incident 172)."""
from __future__ import annotations

import json
import threading
from unittest.mock import patch


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def sc_stream_sweep_failures_keep_tip_frozen(e):
    p = e.pipeline(stream_sweep_failures=True)
    for case in ("A", "B"):
        e.lease(p, case, state="landed", final_pass=True)
        p.set_recheck(case, state="landed")
    p.start_final_pass(["A", "B"])
    p.start_sweep("frozen-tip", {}, {})
    result = {"role": "admin", "steps": ["save"], "expected": "saved"}
    p.record_verdict("A", "failed", "frozen-tip", result)
    check(p.lease("A")["state"] == "new" and not e.core.rj(p.held_file, {}), "streamed failure stayed held until sweep end")
    check(p.final()["phase"] == "sweep" and p.final()["tip"] == "frozen-tip", "preparing a repair moved the frozen sweep")
    check(p.handoff("A")["case"]["result"] == {**result, "status": "failed"}, "streamed writer lost observed reproduction")
    check(p.writers_allowed(20000, 0, sweep_running=True) > 0, "streaming sweep blocked new writers")
    e.core.wj(p.pause_file, {"why": "owner pause"})
    p.record_verdict("B", "failed", "frozen-tip", result)
    check("B" in e.core.rj(p.held_file, {}) and p.writers_allowed(20000, 0, True) == 0, "streaming bypassed deliberate pause")
    # Explicit and ordinary landing paths both preserve the frozen tip and queued candidate.
    fp = e.fake()
    fp.candidate(e.core, "C", {"apps/web/src/team.js": "export const save = 'ok'\n"})
    e.core.wj(fp.root / "shared/final-pass.json", {"mode": "rounds", "phase": "sweep", "tip": fp.pin})
    gate = e.mod("landing_gate").Gate(fp.root, fp.gate_cfg, fp.pipeline_cfg)
    check(gate.land_one("C") in ("sweep-held", "pause-held"), "direct landing changed a frozen sweep")
    check(gate.run_slot(once="C") == 0, "explicit once landing bypassed the frozen sweep")
    check(fp.git("rev-parse", "audit-fix-landing") == fp.pin and (gate.p.candidates / "C.json").exists(), "held candidate or frozen tip changed")
    check(not list((fp.root / "shared").glob("gate-decision-C*")), "held candidate charged a gate attempt")


def sc_recheck_publishes_healthy_windows_before_sweep_end(e):
    rr = e.mod("recheck_runner")
    fp = e.fake()
    r = rr.Runner(fp.root, {"lanes": [1, 2], "stop_stacks_after": False},
                  {**fp.pipeline_cfg, "stream_sweep_failures": True, "window": {"min": 1, "max": 1}})
    for case in ("A", "B"):
        e.lease(r.p, case, state="landed", final_pass=True)
        r.p.set_recheck(case, state="landed")
    r.p.start_final_pass(["A", "B"])
    r.tip = lambda: fp.pin
    r.touched_units = lambda cases: {}
    ready = threading.Event()
    observed = []
    original = r.p.final_failed
    def published(*args, **kwargs):
        value = original(*args, **kwargs)
        ready.set()
        return value
    r.p.final_failed = published
    def window(lane, tip, cases):
        if cases == ["A"]:
            return {"verdicts": {"A": ("failed", {"expected": "saved"})}, "stalled": {}}
        observed.append(ready.wait(2) and r.p.lease("A")["state"] == "new"
                        and r.p.final()["phase"] == "sweep" and r.p.final()["tip"] == fp.pin)
        return {"verdicts": {"B": ("passed", {})}, "stalled": {}}
    r.run_window = window
    out = r.rounds_tick()
    check(observed == [True], "failure was not available to writers while another frozen window remained")
    check(out["checked"] == 2 and out["phase"] == "fix", "streamed results were omitted from sweep completion")
    # The generic template already carries passes without a resample marker or redundant resweep.
    e.lease(r.p, "A", state="landed", final_pass=True)
    r.p.set_recheck("A", state="landed")
    next_sweep = r.p.start_sweep("next-tip", {"teams": ["NEIGHBOR"]}, {"NEIGHBOR": "passed"})
    check(next_sweep["run_cases"] == ["A"] and "B" not in next_sweep["run_neighbors"], "carried pass was automatically resampled")
    check(next_sweep["run_neighbors"] == ["NEIGHBOR"], "affected adjacent behavior was omitted")


def sc_recheck_warmup_reserves_writer_and_extra_lane_memory(e):
    rr = e.mod("recheck_runner")
    p = e.pipeline(stream_sweep_failures=True)
    p.mark_recheck_warmup(2, 3000)
    p.mark_recheck_warmup(3, 3000)
    check(p.warming_recheck_reserve_mb() == 6000 and p.writers_allowed(6500, 0) == 0, "writers consumed warming-stack memory")
    p.mark_recheck_warmup(2)
    check(p.warming_recheck_reserve_mb() == 3000 and p.writers_allowed(6500, 0) == 0, "one ready stack released both projections")
    p.mark_recheck_warmup(3)
    check(p.writers_allowed(6500, 0) == 2, "ready stacks kept a projected reserve after memory became observable")
    r = rr.Runner(e.tmp, {"lanes": [1], "extra_lanes": [2, 3], "extra_lane_min_mem_mb": 9000,
                          "extra_lane_stack_mb": 3000}, {"stream_sweep_failures": True}, mem_sample=lambda: 9000)
    check(r.sweep_lanes() == [1, 2], "extra stacks admitted against the same unspent memory")
    r.mem_sample = lambda: 12000
    check(r.sweep_lanes() == [1, 2, 3], "memory-safe extra stack was excluded")
    p.mark_recheck_warmup(9, 3000)
    check(r.sweep_lanes() == [1, 2], "extra stack admission ignored an existing warmup projection")
    p.mark_recheck_warmup(9)
    r.p.cfg["window"] = {"min": 1, "max": 1}
    sampled = []
    def window(lane, tip, cases):
        sampled.append(r.p.warming_recheck_reserve_mb())
        return {"verdicts": {c: ("passed", {}) for c in cases}, "stalled": {}}
    r.run_window = window
    r.run_windows("tip", ["A", "B", "C"], [1, 2, 3])
    check(sampled and sampled[0] == 6000, "extra-stack projections were not recorded before launch")
    data = json.loads(p.recheck_warmup.read_text())
    future = max(v["until"] for v in data.values()) + 1
    check(p.warming_recheck_reserve_mb(future) == 0, "expired warmup retained an indefinite admission hold")
    p.recheck_warmup.write_text('{"broken":')
    check(p.warming_recheck_reserve_mb() is None and p.writers_allowed(20000, 0) == 0, "unknown warmup census admitted writers")
    check(r.sweep_lanes() == [1], "unknown warmup census admitted extra stacks")


SCENARIOS = [sc_stream_sweep_failures_keep_tip_frozen, sc_recheck_publishes_healthy_windows_before_sweep_end,
             sc_recheck_warmup_reserves_writer_and_extra_lane_memory]
