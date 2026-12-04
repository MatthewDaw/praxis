"""Opt-in admission of an observed failed case beside independently pinned sweep windows.

No gate waiver or verdict change: ordinary isolated landing transactions remain
mandatory and a repair is verified only by the next sweep on its newer source.
"""
from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import math
import os
import re
import subprocess
import uuid
from pathlib import Path


def enabled(p):
    try:
        return json.loads((p.sh / "stream-sweep-gates.json").read_text()).get("enabled") is True
    except (OSError, ValueError, AttributeError):
        return False


@contextlib.contextmanager
def lock(path, shared=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_SH if shared else fcntl.LOCK_EX)
        yield


def atomic(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    with temp.open("x") as handle:
        handle.write(json.dumps(value, sort_keys=True) + "\n"); handle.flush(); os.fsync(handle.fileno())
    os.replace(temp, path)
    fd = os.open(path.parent, os.O_RDONLY)
    try: os.fsync(fd)
    finally: os.close(fd)


def identity(fr):
    tip, run, rnd = fr.get("tip"), fr.get("run"), fr.get("round")
    if (not isinstance(tip, str) or not re.fullmatch(r"[a-f0-9]{40}", tip)
            or not isinstance(run, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", run)
            or type(rnd) is not int or rnd < 1 or isinstance(fr.get("frozen_ts"), bool)
            or not isinstance(fr.get("frozen_ts"), (int, float)) or not math.isfinite(fr["frozen_ts"]) or fr["frozen_ts"] <= 0):
        raise ValueError("unknown frozen source/run")
    return {"build": tip, "run": run, "round": rnd}


def paths(p, fr):
    meta = identity(fr)
    directory = p.sh / "frozen-sweeps" / meta["run"]
    return meta, directory, directory / "config.json", directory / "windows.json"


def ensure_inputs(p, fr):
    """Runner creates one immutable run config; retries must match its original bytes."""
    meta, directory, config, windows = paths(p, fr)
    with lock(directory / "registry.lock"):
        if config.exists():
            if json.loads(config.read_text()) != meta:
                raise ValueError("frozen run configuration changed")
        else:
            atomic(config, meta)
        if not windows.exists(): atomic(windows, {**meta, "windows": {}})
    return config


@contextlib.contextmanager
def window(p, tip, lane, cases):
    """Exact live-window ownership; the lock stays held through source setup and execution."""
    fr = p.final()
    if not enabled(p) or fr.get("mode") != "rounds" or fr.get("phase") != "sweep":
        yield
        return
    meta, directory, config, registry = paths(p, fr)
    if tip != meta["build"] or not re.fullmatch(r"[0-9]+", str(lane)):
        raise ValueError("window differs from frozen source/lane")
    ensure_inputs(p, fr)
    with lock(directory / ("lane-" + str(lane) + ".lock")):
        with lock(directory / "registry.lock"):
            state = json.loads(registry.read_text())
            if any(state.get(k) != v for k, v in meta.items()) or not isinstance(state.get("windows"), dict):
                raise ValueError("window registry source unknown")
            if str(lane) in state["windows"]: raise ValueError("window lane already registered")
            state["windows"][str(lane)] = {"cases": list(cases), "run": meta["run"]}
            atomic(registry, state)
        try:
            yield
        finally:
            with lock(directory / "registry.lock"):
                state = json.loads(registry.read_text())
                state["windows"].pop(str(lane), None)
                atomic(registry, state)


def _live(path):
    with path.open("a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
    return False


def _git(tree, *args):
    return subprocess.run(["git", "-C", str(tree), *args], capture_output=True, text=True, timeout=20)


def admission(p, case, *, mem_mb, gate_mb=3000, headroom_mb=2000, landing_tree=None):
    """(allowed, reason, evidence); missing/malformed proof defaults held during a sweep."""
    if p.pause_file.exists(): return False, "deliberate pause", {}
    import integration_source_hold,prepublication_audit
    if integration_source_hold.active(p.root):return False,"bounded integration source hold",{}
    fr = p.final()
    if prepublication_audit.pending(fr):return False,"candidate audit awaits exact genuine publication",{}
    if fr.get("phase") != "sweep": return True, "normal fix phase", {}
    if fr.get("mode") != "rounds": return False, "unknown sweep mode", {}
    try:
        if not enabled(p): raise ValueError("streamed sweep gates are not enabled")
        meta, directory, config, registry = paths(p, fr)
        tip, run, rnd = meta["build"], meta["run"], meta["round"]
        if case not in set(fr.get("run_cases") or []) | set(fr.get("run_neighbors") or []):
            raise ValueError("case outside current frozen sweep")
        if case in (fr.get("passed") or {}) or case in (fr.get("unverifiable") or {}):
            raise ValueError("case already settled in frozen sweep")
        verdict = fr["cases"][case]
        if (verdict.get("verdict") != "failed" or verdict.get("build") != tip or verdict.get("run") != run
                or verdict.get("round") != rnd or not verdict.get("handled_ts")):
            raise ValueError("no handled verified frozen failure")
        hand, lease = p.handoff(case), p.lease(case)
        if (hand.get("final_pass") is not True or hand.get("build") != tip or hand.get("run") != run
                or (hand.get("case") or {}).get("result", {}).get("status") != "failed"
                or lease.get("final_pass") is not True or lease.get("state") != "candidate"
                or not (p.candidates / (case + ".json")).is_file()):
            raise ValueError("stale failure handoff/lease")
        if p.recheck()["cases"].get(case, {}).get("landed_ts", 0) > fr["frozen_ts"]:
            raise ValueError("case already landed since freeze")
        with lock(directory / "registry.lock", shared=True):
            raw = config.read_bytes()
            if json.loads(raw) != meta: raise ValueError("run config is not independently frozen")
            state = json.loads(registry.read_text())
            if any(state.get(k) != v for k, v in meta.items()) or not isinstance(state.get("windows"), dict) or not state["windows"]:
                raise ValueError("no independently pinned windows")
            proof, live = {}, False
            for lane, row in state["windows"].items():
                if not re.fullmatch(r"[0-9]+", lane) or not isinstance(row, dict) or not row.get("cases") or row.get("run") != run:
                    raise ValueError("malformed window census")
                live = _live(directory / ("lane-" + lane + ".lock")) or live
                lane_dir = p.root / "lanes" / lane
                if (lane_dir / "state/build").read_text().strip() != tip: raise ValueError("live lane build moved")
                tree = (lane_dir / "target").resolve(strict=True)
                if landing_tree is not None and Path(landing_tree).resolve() == tree:
                    raise ValueError("landing tree aliases a live sweep target")
                head, dirty, attached = _git(tree, "rev-parse", "HEAD"), _git(tree, "status", "--porcelain"), _git(tree, "symbolic-ref", "-q", "HEAD")
                if head.returncode or head.stdout.strip() != tip or dirty.returncode or dirty.stdout.strip() or attached.returncode != 1:
                    raise ValueError("live window source is not clean detached frozen HEAD")
                proof[lane] = {"build": tip, "run": run, "tree": str(tree)}
            if not live: raise ValueError("no live pinned window")
        reserve = p.warming_recheck_reserve_mb()
        if reserve is None: raise ValueError("warming stack census unknown")
        floor = int(gate_mb) + int(headroom_mb) + reserve
        if mem_mb < floor: raise ValueError("memory below gate/headroom/warming reserve")
        return True, "verified streamed failure; next sweep verification required", {"tip": tip, "run": run, "round": rnd,
                    "windows": proof, "config_sha256": hashlib.sha256(raw).hexdigest(), "memory_floor_mb": floor}
    except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError) as exc:
        return False, str(exc), {}
