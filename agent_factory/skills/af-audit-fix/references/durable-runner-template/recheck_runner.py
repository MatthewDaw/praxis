#!/usr/bin/env python3
"""Recheck runner: browser verification of landed repairs and the final pass in rounds. Project-neutral; the project
plugs in through <root>/recheck.json (see recheck.example.json): lane stack hooks (lane-stack.sh or its own), the
browser checker command, the inventory's units and original verdicts. The decision rules live in pipeline_core.py;
this file drives them. Ported from the run that swept 97 checks in 164 min (../final-pass-and-close.md).

    recheck_runner.py --root R tick            # one bounded pass (run it from the repair wake or its own timer)
    recheck_runner.py --root R start-final [CASE ...]   # freeze the final pass in rounds (default: tracked cases)
    recheck_runner.py --root R triage [CASE ...]        # queued, never-landed cases go to the next sweep first

Normal rechecks (before the final pass): landed cases are HELD until batch.min of them wait or the oldest has waited
batch.wait_s, then released as one batch (at most batch.max) on the first lane, plus one neighbor per unit a batch case
touched. pass -> repaired (a no-change or triage case closes as passed); fail -> back to repair with the fresh result
(a no-change claim's failure says THE FAILURE REPRODUCES); max_rechecks failures -> failing. A failing neighbor gets a
regression lease (pipeline_core: a missing lease is always queued).
Final pass in rounds: a sweep on a FROZEN tip over every lane (extra_lanes only here), windows of window.min-max
checks; each healthy completed window publishes to pipeline_core.record_verdict while other windows continue.
Passes carry to later builds; configured streaming prepares repairs during the sweep. A separate opt-in admits only exact failed-case gates beside independently pinned live windows.
Without streaming, failures release together at sweep end. Only open cases and affected neighbors are rechecked.
Every check: stall skip after stall_skip_s with no progress (rerun next sweep, never counted); a stack that fails its
health check before or after a window turns that window's failures into stalls (a broken stack is infrastructure,
never a verdict, row 58); a memory abort needs mem_sustain_s of continuous low readings, never one poll (row 81).
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import pipeline_core as core  # noqa: E402
import sweep_gate  # noqa: E402
import lane_handoff  # noqa: E402
import recheck_capacity, sweep_boundary  # noqa: E402

RECHECK_DEFAULTS = {
    "lanes": [1],                 # recheck stacks used for normal rechecks and every sweep
    "max_actual_auditors": 4,     # configured alternatives never create a fifth actual audit
    "boundary_census_cmd": [],    # authoritative inactive models/claims/controllers proof for an owner partial slice
    "extra_lanes": [],            # repurposed audit lanes: final-pass sweeps only, and only with memory to spare
    "extra_lane_min_mem_mb": 9000,
    "extra_lane_stack_mb": 3000,   # projected cost until an extra stack is healthy
    "extra_lane_warmup_s": 900,
    "stack_cmd": [],              # e.g. ["bin/lane-stack.sh"]: + start|health|stop LANE [TIP]; empty = a stack you run
    "origin_cmd": [],             # + LANE: prints the lane's web origin (default http://127.0.0.1)
    "checker_cmd": [],            # runs one window's browser checks (env AUDIT_CHECKS_FILE, AUDIT_VERDICTS_DIR, ...)
    "checker_prompt": "prompts/checker-turn.md",
    "tip_cmd": [],                # prints the landing tip; default: git rev-parse of gate.json's landing branch
    "scenarios_file": "",         # {"scenarios": [{"id", "role", "route", "viewport", "steps", "expected"}]}
    "units_file": "",             # {unit: [case ids]}: which sub-checks share a unit (neighbors)
    "original_verdicts_file": "",  # {case: "passed"|"failed"}: the original audit's verdicts
    "batch": {"min": 6, "max": 20, "wait_s": 900},
    "max_rechecks": 3,
    "window_timeout_s": 5400,
    "poll_s": 2,
    "mem_floor_mb": 6500,
    "mem_sustain_s": 60,
    "stop_stacks_after": True,
}


def mem_available_mb() -> int:
    if os.environ.get("AUDIT_MEM_AVAILABLE_MB"):
        return int(os.environ["AUDIT_MEM_AVAILABLE_MB"])
    try:
        for line in open("/proc/meminfo"):
            if line.startswith("MemAvailable"):
                return int(line.split()[1]) // 1024
    except OSError:
        pass
    return 10 ** 6


class MemWatch:
    """Low memory counts only when it stays below the floor for sustain_s (row 81: one low poll aborted a batch)."""

    def __init__(self, floor_mb: int, sustain_s: float, sample=mem_available_mb):
        self.floor, self.sustain, self.sample, self.low_since = floor_mb, sustain_s, sample, None

    def low(self, t: float | None = None) -> bool:
        t = t or core.now()
        if self.sample() >= self.floor:
            self.low_since = None
            return False
        self.low_since = self.low_since or t
        return t - self.low_since >= self.sustain


class Runner:
    def __init__(self, root, config: dict | None = None, pipeline_config: dict | None = None, mem_sample=None):
        self.root = Path(root).resolve()
        self.p = core.Pipeline(self.root, pipeline_config)
        self.cfg = core.merge(RECHECK_DEFAULTS, core.rj(self.root / "recheck.json", {}) if config is None else config)
        self.sh = self.p.sh
        self.mem_sample = mem_sample or mem_available_mb

    # ---- project inputs ---------------------------------------------------------------------------
    def _json(self, key: str, default):
        name = self.cfg.get(key)
        return core.rj(self.root / name, default) if name else default

    def scenarios(self) -> dict:
        return {s["id"]: s for s in self._json("scenarios_file", {}).get("scenarios", [])}

    def units(self) -> dict:
        return self._json("units_file", {})

    def original(self) -> dict:
        return self._json("original_verdicts_file", {})

    def tip(self) -> str:
        cmd = self.cfg["tip_cmd"]
        if not cmd:
            gate = core.rj(self.root / "gate.json", {})
            cmd = ["git", "-C", str(self.root / gate.get("repo", "repo.git")), "rev-parse",
                   gate.get("landing_branch", "audit-fix-landing")]
        return subprocess.run(cmd, capture_output=True, text=True, cwd=self.root).stdout.strip()

    def log(self, msg: str) -> None:
        line = f"{time.strftime('%Y-%m-%dT%H:%M:%S%z')} [recheck] {msg}"
        print(line, flush=True)
        with (self.sh / "recheck.log").open("a") as handle:
            handle.write(line + "\n")

    def check_item(self, case: str, tip: str, lane, verdicts: Path, progress: Path) -> dict:
        """What the checker replays: the inventory scenario as it reads NOW; the handoff's latest failing result only fills a
        field the scenario lacks. A corrected scenario must reach the next sweep (row 119): the failing result carries the
        wording it failed against, so preferring it re-runs the old steps and expected text forever."""
        hand = self.p.handoff(case)
        res = (hand.get("case") or {}).get("result") or {}
        scen = self.scenarios()
        sc = scen.get(case, {})
        root = hand.get("parent") or core.split_root(case)
        if not sc and root:
            # A split-off part has no scenario of its own: its parent's scenario as it reads NOW, judged on the part's own
            # item, so the sweep can verify it (row 121: parts were settled through a parent pass from BEFORE their fix)
            sc = dict(scen.get(root) or {})
            part = (hand.get("split_item") or {}).get("item")
            if part and (sc.get("expected") or res.get("expected")):
                sc["expected"] = f"{sc.get('expected') or res.get('expected')} This check is the split-off item '{part}' of {root}: judge it on that item."
        item = {"case": case, **{k: sc.get(k) or res.get(k) for k in ("role", "viewport", "route", "steps", "expected")}}
        steps = item["steps"] if isinstance(item["steps"], list) else [item["steps"]] if item["steps"] else []
        text = (HERE / self.cfg["checker_prompt"]).read_text()
        for key, value in {"{tip}": tip, "{origin}": self.origin(lane), "{case}": case, "{role}": item["role"],
                           "{viewport}": item["viewport"], "{route}": item["route"],
                           "{steps}": "\n".join(f"{i + 1}. {s}" for i, s in enumerate(steps)),
                           "{expected}": item["expected"], "{verdict_file}": str(verdicts / f"{case}.json"),
                           "{progress_file}": str(progress / case)}.items():
            text = text.replace(key, str(value or ""))
        item["prompt"] = text.replace("{checker_rules}", self.p.checker_rules())
        return item

    # ---- lane stacks (hooks) ----------------------------------------------------------------------
    def stack(self, action: str, lane, tip: str = "") -> bool:
        if not self.cfg["stack_cmd"]:
            return True
        if action not in ("health", "status", "origin") and (hold := self.p.lane_reserved(lane)) is not None:
            self.log(f"lane {lane}: reserved by {hold.get('owner')}; stack {action} not run")   # row 124
            return False
        r = subprocess.run([*self.cfg["stack_cmd"], action, str(lane), *([tip] if tip else [])], capture_output=True,
                           text=True, cwd=self.root, timeout=1800)
        if r.returncode:
            self.log(f"lane {lane}: stack {action} failed: {(r.stdout + r.stderr)[-300:]}")
        return r.returncode == 0

    def origin(self, lane) -> str:
        if not self.cfg["origin_cmd"]:
            return "http://127.0.0.1"
        return subprocess.run([*self.cfg["origin_cmd"], str(lane)], capture_output=True, text=True, cwd=self.root).stdout.strip()

    # ---- one window on one lane --------------------------------------------------------------------
    def run_window(self, lane, tip: str, cases: list[str]) -> dict:
        """{"verdicts": {case: (verdict, result)}, "stalled": {case: why}}. Never raises for a project failure."""
        out = {"verdicts": {}, "stalled": {}}
        if not cases:
            return out
        if (hold := self.p.lane_reserved(lane)) is not None:
            return {"verdicts": {}, "stalled": {c: f"lane {lane} is reserved by {hold.get('owner')} (not infrastructure; rerun when released)"
                                                for c in cases}}
        if not self.stack("start", lane, tip) or not self.stack("health", lane, tip):
            out["stalled"] = {c: f"lane {lane} stack not healthy at {tip[:12]} (infrastructure)" for c in cases}
            return out
        self.p.mark_recheck_warmup(lane)   # health confirmed: actual memory now includes this stack
        work = Path(tempfile.mkdtemp(prefix=f"window-{lane}-", dir=self.sh))
        verdicts, progress = work / "verdicts", work / "progress"
        verdicts.mkdir()
        progress.mkdir()
        todo = list(cases)
        t_window = core.now()
        mem = MemWatch(int(self.cfg["mem_floor_mb"]), float(self.cfg["mem_sustain_s"]), self.mem_sample)
        while todo and core.now() - t_window < self.cfg["window_timeout_s"]:
            if sweep_boundary.held(self.root,lane=lane,build=tip):
                out['deferred']={c:'owner after-current-turn publication boundary' for c in todo}
                break  # no new subprocess; current checker has already naturally exited
            checks = work / f"checks-{int(core.now() * 1000)}.json"
            core.wj(checks, [self.check_item(c, tip, lane, verdicts, progress) for c in todo])
            env = {**os.environ, "AUDIT_CHECKS_FILE": str(checks), "AUDIT_VERDICTS_DIR": str(verdicts),
                   "AUDIT_PROGRESS_DIR": str(progress), "AUDIT_LANE": str(lane), "AUDIT_TIP": tip,
                   "AUDIT_ORIGIN": self.origin(lane)}
            if sweep_gate.enabled(self.p) and self.p.final().get("phase") == "sweep":
                config = sweep_gate.ensure_inputs(self.p, self.p.final())
                env.update(AUDIT_RUN_CONFIG=str(config), AUDIT_RECHECK_RUN=self.p.final()["run"])
            proc = subprocess.Popen(self.cfg["checker_cmd"], env=env, cwd=self.root, start_new_session=True,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            last = core.now()
            stop_why = None
            while proc.poll() is None:
                time.sleep(self.cfg["poll_s"])
                marks = [f.stat().st_mtime for f in list(progress.iterdir()) + list(verdicts.iterdir())]
                last = max([last, *marks])
                if core.now() - last >= self.p.cfg["stall_skip_s"]:
                    stop_why = f"no progress for {int(core.now() - last)} s"
                elif mem.low():
                    stop_why = f"host memory below {self.cfg['mem_floor_mb']} MB for {self.cfg['mem_sustain_s']} s"
                if stop_why:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except OSError:
                        pass
                    proc.wait()
            done = {}
            for c in todo:
                v = core.rj(verdicts / f"{c}.json", None)
                if isinstance(v, dict) and v.get("verdict") in ("passed", "failed", "blocked"):
                    done[c] = (v["verdict"], v.get("result") or {})
            out["verdicts"].update(done)
            left = [c for c in todo if c not in done]
            if not left:
                break
            if stop_why and stop_why.startswith("host memory"):
                out["stalled"].update({c: stop_why for c in left})
                break
            # the check the checker was on when it stopped (no verdict, no progress) is skipped; the rest are rerun
            current = next((c for c in left if (progress / c).exists()), left[0])
            out["stalled"][current] = stop_why or "the checker ended without a verdict"
            todo = [c for c in left if c != current]
        for c in todo:
            if c not in out["verdicts"]:
                out["stalled"].setdefault(c, "window time limit")
        if not self.stack("health", lane, tip):   # a stack that broke during the window: its failures prove nothing
            for c, (v, _) in list(out["verdicts"].items()):
                if v == "failed":
                    out["verdicts"].pop(c)
                    out["stalled"][c] = f"lane {lane} stack unhealthy after the window (infrastructure, not a failure)"
        return out

    def run_windows(self, tip: str, cases: list[str], lanes: list, on_window=None) -> dict:
        """Split cases into windows (window.min-max per lane) and run the lanes in parallel."""
        w = self.p.cfg["window"]
        free = [ln for ln in lanes if self.p.lane_reserved(ln) is None]   # a reserved lane is never given a window (row 124)
        if not free:
            return {"verdicts": {}, "stalled": {c: "every recheck lane is reserved by another owner" for c in cases}}
        limit=int(self.cfg["max_actual_auditors"])
        if limit!=4:raise ValueError("four-auditor bound required")
        lanes = free[: min(limit,max(1, -(-len(cases) // int(w["min"]))))]
        for lane in lanes:
            if lane in self.cfg["extra_lanes"]:
                self.p.mark_recheck_warmup(lane, int(self.cfg["extra_lane_stack_mb"]), float(self.cfg["extra_lane_warmup_s"]))
        size = max(int(w["min"]), min(int(w["max"]), -(-len(cases) // len(lanes))))
        merged = {"verdicts": {}, "stalled": {}}
        if self.p.final().get("mode")=="rounds" and self.p.final().get("phase")=="sweep":
            import sweep_units
            unit_by_case={case:str(unit) for unit,members in self.units().items() for case in members}
            pending=sweep_units.partition(cases,unit_by_case,size,int(w["max"]))
        else:
            pending = [cases[i:i + size] for i in range(0, len(cases), size)]

        def lane_loop(lane):
            while True:
                if sweep_boundary.held(self.root,lane=lane,build=tip):return
                with lock:
                    if not pending:
                        return
                    chunk = pending.pop(0)
                stop_lane = False
                try:
                    declared=list(dict.fromkeys(self.cfg['lanes']+self.cfg['extra_lanes']))
                    with recheck_capacity.claim(self.root/'shared',lane,declared,limit=4) as capacity:
                        if not capacity.ok:raise lane_handoff.LaneHandoffWaiting(capacity.why)
                        with sweep_gate.window(self.p, tip, lane, chunk):
                            res = self.run_window(lane, tip, chunk)
                except lane_handoff.LaneHandoffWaiting:
                    res = {"verdicts": {}, "stalled": {c: "lane ownership changed before window start" for c in chunk}}
                    stop_lane = True
                except (OSError, ValueError, KeyError, TypeError) as exc:
                    res = {"verdicts": {}, "stalled": {c: "lane/window proof unavailable: " + type(exc).__name__ for c in chunk}}
                with lock:
                    merged["verdicts"].update(res["verdicts"])
                    merged["stalled"].update(res["stalled"])
                    if res.get('deferred'):merged.setdefault('deferred',{}).update(res['deferred'])
                    if on_window:
                        on_window(res)   # serialize ledger writes; other lanes may still check the frozen tip
                if stop_lane:
                    return

        lock = threading.Lock()
        threads = [threading.Thread(target=lane_loop, args=(lane,)) for lane in lanes]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        for chunk in pending:
            target=merged.setdefault('deferred',{}) if sweep_boundary.held(self.root,build=tip) else merged['stalled']
            target.update({c: "owner publication boundary" if sweep_boundary.held(self.root,build=tip) else "all selected lanes became owned before window start" for c in chunk})
        return merged

    def close_publication_boundary(self):
        req=sweep_boundary.request(self.root)
        if not req:return False
        command=self.cfg.get('boundary_census_cmd')
        if not command:return False  # never infer external model/claim completion
        result=subprocess.run(command,cwd=self.root,capture_output=True,text=True,timeout=30)
        if result.returncode:return False
        census=json.loads(result.stdout)
        import fcntl
        with (self.sh/'final.lock').open('a') as handle:
            fcntl.flock(handle,fcntl.LOCK_EX|fcntl.LOCK_NB)
            req=sweep_boundary.request(self.root)
            if not req:return False
            updated,event=sweep_boundary.transition(self.p.final(),req,census=census,stamp=core.now())
            directory=self.sh/'publication-slices';directory.mkdir(exist_ok=True)
            artifact=directory/(str(time.time_ns())+'.json');core.wj(artifact,event)
            import hashlib
            updated['publication_boundary_proof']={'path':str(artifact),'sha256':hashlib.sha256(artifact.read_bytes()).hexdigest()}
            core.wj(self.p.final_file,updated)
        return True

    # ---- neighbors --------------------------------------------------------------------------------
    def touched_units(self, cases: list[str]) -> dict:
        """{unit: [sub-checks]} for the units these cases belong to."""
        units = self.units()
        return {u: members for u, members in units.items() if set(members) & set(cases)}

    def landed_since(self, t: float) -> list[str]:
        return sorted(c for c, v in self.p.recheck()["cases"].items() if float(v.get("landed_ts") or 0) > t)

    # ---- normal rechecks: hold and release with a batch threshold ----------------------------------
    def due_batch(self, t: float | None = None) -> list[str]:
        t = t or core.now()
        landed = sorted(((float(v.get("landed_ts") or 0), c) for c, v in self.p.recheck()["cases"].items()
                         if v.get("state") == "landed"))
        b = self.cfg["batch"]
        if not landed or (len(landed) < int(b["min"]) and t - landed[0][0] < float(b["wait_s"])):
            return []
        return [c for _, c in landed[: int(b["max"])]]

    def normal_tick(self) -> dict:
        batch = self.due_batch()
        if not batch:
            return {"held": len([1 for v in self.p.recheck()["cases"].values() if v.get("state") == "landed"])}
        tip = self.tip()
        orig = self.original()
        neighbors = []
        for unit, members in sorted(self.touched_units(batch).items()):
            pool = [m for m in members if orig.get(m) == "passed" and m not in batch and m not in neighbors]
            neighbors += pool[: self.p.cfg["neighbors_per_unit"]]
        for c in batch:
            self.p.set_recheck(c, state="rechecking", recheck_tip=tip)
        res = self.run_windows(tip, batch + neighbors, self.cfg["lanes"][:1])
        out = {}
        for c in batch:
            v, result = res["verdicts"].get(c, (None, None))
            out[c] = self.record_normal(c, v, result, tip, res["stalled"].get(c))
        for n in neighbors:
            v, result = res["verdicts"].get(n, (None, None))
            if v == "failed":
                out[n] = self.p.final_failed(n, f"neighbor recheck on {tip[:12]} failed: suspected regression of a "
                                                f"landed repair in its unit ({', '.join(batch[:6])})", result)
        if self.cfg["stop_stacks_after"]:
            self.stack("stop", self.cfg["lanes"][0])
        self.log(f"normal recheck on {tip[:12]}: {out}")
        return out

    def record_normal(self, case: str, verdict, result, tip: str, stalled) -> str:
        cs = self.p.recheck()["cases"].get(case, {})
        if verdict == "passed":
            if cs.get("kind") in ("no-change", "triage"):
                self.p.set_recheck(case, state=core.CNR, recheck_tip=tip, closed_ts=core.now())
                lease = self.p.lease(case)
                lease.update(state="landed", closed_cannot_reproduce=core.now())
                self.p.save_lease(case, lease)
                self.p.decide(case, core.CNR, reasons=["passed its browser recheck on the tip without a change"])
                return "closed (passed without a change)"
            self.p.set_recheck(case, state="repaired", recheck_tip=tip, recheck_verdict="passed")
            self.p.decide(case, "recheck-passed", reasons=[f"passed on {tip[:12]}"])
            return "repaired"
        if verdict != "failed":   # stalled, blocked, unhealthy stack: rerun in the next batch, never counted
            self.p.set_recheck(case, state="landed", last_stall=str(stalled or verdict)[:200])
            return f"rerun next batch ({stalled or verdict})"
        rechecks = int(cs.get("rechecks") or 0) + 1
        lease = self.p.lease(case)
        hand = self.p.handoff(case)
        hand.setdefault("original_failure", hand.get("case"))
        hand["case"] = {"case_id": case, "result": result or {}}
        reproduces = cs.get("kind") in ("no-change", "triage") or lease.pop("no_change_routed", None)
        hand["note"] = (f"recheck {rechecks} on {tip[:12]} failed" +
                        (": THE FAILURE REPRODUCES ON THE TIP: a product change is required." if reproduces else
                         "; the landed fix is on the landing branch: improve on it."))
        core.wj(self.p.handoffs / f"{case}.json", hand)
        if rechecks >= int(self.cfg["max_rechecks"]) and not (lease.get("converge") or lease.get("owner_hands_on")):
            self.p.set_recheck(case, state="failed-after-repair", rechecks=rechecks)
            lease.update(state="failing", last_note=hand["note"][:200])
            self.p.save_lease(case, lease)
            return "failing (recheck budget used)"
        self.p.set_recheck(case, state="requeued", rechecks=rechecks)
        lease.update(state="new", last_note=hand["note"][:200])
        self.p.save_lease(case, lease)
        self.p.decide(case, "recheck-failed", reasons=[hand["note"][:300]])
        return "requeued"

    def sweep_lanes(self) -> list:
        """Admit extra stacks against real memory minus all warming-stack projections, even with writers active."""
        lanes = [n for n in self.cfg["lanes"] if not self.p.lane_reserved(n)]
        reserve = self.p.warming_recheck_reserve_mb()
        if reserve is None:
            return lanes
        available = self.mem_sample() - reserve
        for lane in self.cfg["extra_lanes"]:
            if lane in lanes or self.p.lane_reserved(lane):
                continue
            if available < int(self.cfg["extra_lane_min_mem_mb"]):
                break
            lanes.append(lane)
            available -= int(self.cfg["extra_lane_stack_mb"])
        import prepublication_audit
        fr=self.p.final()
        if prepublication_audit.pending(fr):lanes=[n for n in lanes if str(n) in fr["unpublished_audit"].get("lanes",[])]
        return lanes

    # ---- final pass in rounds ----------------------------------------------------------------------------
    def rounds_tick(self) -> dict:
        fr = self.p.final()
        tip = self.tip()
        touched = self.touched_units(self.landed_since(float(fr.get("frozen_ts") or fr.get("started_ts") or 0)))
        fr = self.p.rounds_advance(tip, touched, self.original())
        if fr.get("phase") != "sweep":
            return {"phase": fr.get("phase"), "why": self.p.fix_wait()}
        if sweep_gate.enabled(self.p):
            sweep_gate.ensure_inputs(self.p, fr)
        left = self.p.sweep_left(fr)
        lanes = self.sweep_lanes()
        neighbors = set(fr.get("run_neighbors") or [])
        def record_window(result):
            for case, (verdict, evidence) in sorted(result["verdicts"].items()):
                if verdict == "failed" and case in neighbors:
                    evidence = {**(evidence or {}), "regression_of": sorted(touched)}
                self.p.record_verdict(case, verdict, fr["tip"], evidence if verdict == "failed" else None)
        res = self.run_windows(fr["tip"], left, lanes, on_window=record_window)
        self.close_publication_boundary()
        if res["stalled"]:
            fr = self.p.final()
            for case, why in res["stalled"].items():
                self.p.note_stall(fr, case, why)
            core.wj(self.p.final_file, fr)
        if self.cfg["stop_stacks_after"]:
            for lane in lanes:
                if self.stack("stop", lane):
                    self.p.mark_recheck_warmup(lane)
        fr = self.p.rounds_advance(tip, {}, self.original())
        summary = {"round": fr.get("round"), "phase": fr.get("phase"), "checked": len(res["verdicts"]),
                   "stalled": sorted(res["stalled"])}
        self.log(f"final-pass sweep: {summary}")
        return summary

    def tick(self) -> dict:
        if self.p.complete_file.exists():
            return {"idle": "run complete"}
        if self.p.final().get("mode") == "rounds":
            return self.rounds_tick()
        return self.normal_tick()

    def start_final(self, cases: list[str] | None = None) -> dict:
        originals = cases or core.rj(self.p.tracked, {}).get("cases") or sorted(self.p.recheck()["cases"])
        return self.p.start_final_pass(originals)

    def triage(self, cases: list[str] | None = None) -> list[str]:
        """Queued cases that never had a repair land are checked on the tip first (many already pass)."""
        if not cases:
            cases = [c for c, ls in self.p.all_leases().items() if ls.get("state") in ("new", "retry") and not ls.get("landed")]
        return self.p.triage(cases)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", default=os.environ.get("AUDIT_RUNNER_ROOT", str(HERE.parent)))
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("tick")
    sf = sub.add_parser("start-final")
    sf.add_argument("cases", nargs="*")
    tr = sub.add_parser("triage")
    tr.add_argument("cases", nargs="*")
    args = ap.parse_args(argv)
    r = Runner(args.root)
    lock = r.sh / "recheck.lock"
    r.sh.mkdir(parents=True, exist_ok=True)
    import fcntl
    with open(lock, "a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("another recheck runner holds the lock")
            return 0
        if args.cmd == "tick":
            print(json.dumps(r.tick(), default=str))
        elif args.cmd == "start-final":
            print(json.dumps(r.start_final(args.cases), default=str)[:2000])
        else:
            print(json.dumps(r.triage(args.cases)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
