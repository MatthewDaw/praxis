#!/usr/bin/env python3
"""Watchdog trip wires that keep an unattended audit alive, and the rules for starting the overseer.

Run one pass every 30 s from a systemd timer (`<prefix>-watchdog.timer`). Every wire is model-free; when a wire
needs judgment it starts the overseer (one bounded headless agent turn with the runbook in overseer-prompt.md),
under strict rate limits. Wires (each earned by an outage, see ../incident-ledger.md):

  guard-heartbeat  the watchdog touches shared/watchdog.heartbeat; watchdog-guard.sh (its own timer) restarts the
                   watchdog when that is stale, and this pass restarts the guard when guard.heartbeat is stale
  timer-down       a pipeline timer that should be active is not (restart it)
  tip-health       the landing tip must boot (a configurable command, e.g. a boot-import-graph check); checked on every
                   new tip and every 10 min while work remains -> overseer
  no-progress      work remains and for 20 min nothing advanced and no pipeline turn ran -> overseer
                   (timed waits, usage-limit backoff, hands-on waits and held failures during a sweep are NOT stalls)
  crash-loop       a pipeline unit failed >= 3 consecutive runs within 10 min with the same traceback fingerprint
                   -> overseer at once, with the traceback tail (one start per fingerprint per 24 h)
  hands-on-stale   a hands-on lease whose heartbeat is older than 30 min goes back to the pipeline (pipeline_core); after
                   an automatic hands-on turn it is retried hands-on once, then parked (incident-ledger row 116)
  hands-on-cap     a hands-on case with no coordinator whose automatic turns are spent, or that reached the cap, is parked
                   for the next sweep's browser recheck (Pipeline.handson_tick), so no case holds the fix phase past it
  disk             WSL free space AND the Windows host drive (df inside WSL is the virtual disk, not C:; when C: fills
                   the distro dies). Below a stop line repair writers pause AND the overseer is started: a disk pause
                   is never a silent "expected" state (one run sat paused 6 h on a line set above the real free space)
  lane-reserved    not a wire: while shared/lane-reservations.json reserves a lane, sctl never starts, stops or restarts
                   its units and timer-down skips them (pipeline_core.lane_reservation, row 124)
  memory           below the floor, the memory guard (memguard.py) kills the largest child process of a repair or
                   gate unit, never a unit's main process

Overseer limits: at most one start per 30 min (the hourly timer included), never while one runs, at most 4 agent
starts per hour (overseer + escalations), at most 3 per stall episode (then ALERT for the owner), none during a
model usage-limit backoff, none below the memory floor.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pipeline_core as core  # noqa: E402

PROGRESS_S = 20 * 60
OV_MIN_GAP_S = 30 * 60
OV_MAX_PER_HOUR = 4
OV_MAX_PER_EPISODE = 3
CRASH_N = 3
CRASH_WINDOW_S = 10 * 60
CRASH_KICK_KEEP_S = 24 * 3600
TIP_EVERY_S = 10 * 60
HEARTBEAT_STALE_S = 180
OV_MIN_MEM_MB = 3500


def now() -> float:
    return time.time()


# ---- crash-loop ----------------------------------------------------------------------------------
def parse_tracebacks(lines: list[str]) -> list[tuple[str, str]]:
    """[(fingerprint, tail)] for every Python traceback. fingerprint = '<Exc>: <message, digits/hashes masked> @ <file>:<line>'
    of the innermost frame, so the same bug at different moments matches and different bugs do not."""
    out, i, n = [], 0, len(lines)
    while i < n:
        if not lines[i].lstrip().startswith("Traceback (most recent call last):"):
            i += 1
            continue
        j, frames = i + 1, []
        while j < n and (lines[j].startswith((" ", "\t")) or not lines[j].strip()):
            if lines[j].lstrip().startswith("File "):
                frames.append(lines[j].strip())
            j += 1
        if j < n and frames:
            exc = lines[j].strip()
            if exc.startswith(("During handling", "The above exception")):
                i = j + 1
                continue
            m = re.match(r'File "(.+?)", line (\d+)', frames[-1])
            etype, _, msg = exc.partition(":")
            msg = re.sub(r"\b[0-9a-f]{7,40}\b", "H", re.sub(r"0x[0-9a-f]+", "H", msg.strip()))
            msg = re.sub(r"\d+", "N", msg)[:160]
            if m and re.match(r"^[\w.]+$", etype.strip()):
                out.append((f"{etype.strip()}: {msg} @ {os.path.basename(m.group(1))}:{m.group(2)}",
                            " | ".join(frames[-3:]) + " | " + exc[:300]))
            i = j + 1
        else:
            i = max(j, i + 1)
    return out


def crash_loop(runs: list[tuple[float, str, str]], tracebacks: list[tuple[float, str, str]], t: float) -> dict:
    """runs: [(ts, unit, 'fail'|'ok')]; tracebacks: [(ts, fingerprint, tail)]. Fires when some unit has >= CRASH_N
    consecutive failures inside the window AND one fingerprint occurred >= CRASH_N times in it."""
    fails: dict[str, int] = {}
    for ts, unit, kind in sorted(runs):
        if ts >= t - CRASH_WINDOW_S:
            fails[unit] = fails.get(unit, 0) + 1 if kind == "fail" else 0
    bad = {u: k for u, k in fails.items() if k >= CRASH_N}
    by_fp: dict[str, dict] = {}
    for ts, fp, tail in tracebacks:
        if ts >= t - CRASH_WINDOW_S:
            d = by_fp.setdefault(fp, {"n": 0, "tail": tail})
            d["n"] += 1
            d["tail"] = tail
    hits = {fp: d for fp, d in by_fp.items() if d["n"] >= CRASH_N}
    if not (bad and hits):
        return {"fire": False, "failed_runs": fails}
    fp, d = max(hits.items(), key=lambda kv: kv[1]["n"])
    units = ", ".join(f"{u} x{k}" for u, k in sorted(bad.items()))
    return {"fire": True, "fingerprint": fp,
            "reason": f"crash-loop: {units} failed {max(bad.values())} consecutive runs within {CRASH_WINDOW_S // 60} min with the "
                      f"same error ({d['n']} identical tracebacks): {fp}. Traceback tail: {d['tail']}"[:1400]}


# ---- no-progress -----------------------------------------------------------------------------------
def progress_fingerprint(p: core.Pipeline) -> tuple[str, dict]:
    """A digest of everything that moves when the pipeline makes progress, and a summary of outstanding work."""
    fr, st, leases = p.final(), p.recheck(), p.all_leases()
    held = core.rj(p.held_file, {})
    try:
        decisions = p.decisions.stat().st_size
    except OSError:
        decisions = 0
    sig = json.dumps([decisions, sorted((c, l.get("state"), l.get("attempts")) for c, l in leases.items()),
                      sorted((c, v.get("state")) for c, v in st["cases"].items()), sorted(held),
                      fr.get("phase"), fr.get("round"), len(fr.get("passed") or {}), sorted(fr.get("stalls") or {}),
                      sorted(x.stem for x in p.candidates.glob("*.json"))], sort_keys=True, default=str)
    hands_on = sorted(c for c, l in leases.items() if l.get("owner_hands_on") and l.get("state") in ("new", "retry"))
    work = {
        "queued": sum(1 for c, l in leases.items() if l.get("state") in ("new", "retry") and c not in hands_on),
        "running": sum(1 for l in leases.values() if l.get("state") == "running"),
        "at_gate": len(list(p.candidates.glob("*.json"))),
        "awaiting_recheck": sum(1 for v in st["cases"].values() if v.get("state") in ("landed", "rechecking")),
        "final_open": fr.get("mode") == "rounds" and fr.get("phase") != "done",
        "final_phase": fr.get("phase"),
        "held": len(held),
        "hands_on_waiting": hands_on,
        "deliberate_pause": p.paused() is not None,
        "next_due_in_s": next_due(leases),
    }
    return hashlib.sha256(sig.encode()).hexdigest()[:16], work


def next_due(leases: dict) -> int | None:
    """Seconds until the first timed wait (retry backoff) ends, when EVERYTHING queued is waiting on a time."""
    waits = [float(l.get("next_at") or 0) - now() for l in leases.values() if l.get("state") in ("new", "retry")]
    if not waits or any(w <= 0 for w in waits):
        return None
    return int(min(waits))


def no_progress(state: dict, fp: str, work: dict, inflight: list[str], limit_until: float = 0, t: float | None = None,
                sweep_live_windows: bool = False) -> dict:
    """Advance the idle clock in `state` and decide. Legitimate waits hold the clock; anything else trips at PROGRESS_S."""
    t = t or now()
    ps = state.setdefault("progress", {})
    if ps.get("fp") != fp or inflight:
        ps["ts"], ps["why"] = t, ("a pipeline turn is running" if inflight else "state advanced")
    ps["fp"] = fp
    pending = work["queued"] or work["at_gate"] or work["awaiting_recheck"] or work["final_open"] or work["hands_on_waiting"]
    if limit_until > t:
        ps["ts"], ps["why"] = max(ps.get("ts", t), limit_until), "model usage-limit backoff (legitimate)"
    if not pending:
        ps["ts"], ps["why"] = t, "no work remains"
    elif work.get("next_due_in_s"):
        ps["ts"], ps["why"] = max(ps.get("ts", t), t + work["next_due_in_s"]), "timed wait"
    if work["hands_on_waiting"] and not (work["queued"] or work["at_gate"] or work["awaiting_recheck"]) and work.get("final_phase") != "sweep":
        ps["ts"], ps["why"] = t, "only hands-on cases remain (waiting for the person repairing them or the automatic hands-on turn; capped)"
    if work.get("deliberate_pause") and work.get("final_phase") != "sweep":
        ps["ts"], ps["why"] = t, "deliberate pause (shared/deliberate-pause.json): not a stall"
    if work["held"] and sweep_live_windows:
        ps["ts"], ps["why"] = t, "failures held until the sweep ends; sweep windows running"
    idle = t - ps.get("ts", t)
    fire = bool(pending) and idle >= PROGRESS_S
    return {"fire": fire, "idle_min": round(idle / 60, 1), "why": ps.get("why"),
            "reason": (f"no-progress: nothing advanced for {int(idle // 60)} min while work remains: {json.dumps(work, sort_keys=True)}"
                       if fire else None)}


# ---- disk ----------------------------------------------------------------------------------------
def disk_decision(linux_free_gb: float, host_free_gb: float | None, linux_stop_gb: float = 20, host_stop_gb: float = 15) -> dict:
    """pause: stop starting writers/stacks. alert: tell the owner (and start the overseer) -- a pause is never silent.
    host_free_gb is None off WSL. Lines must sit well BELOW the free space at run start (check before setting them)."""
    reasons = []
    if linux_free_gb < linux_stop_gb:
        reasons.append(f"Linux filesystem {linux_free_gb:.0f} GB free < {linux_stop_gb} GB")
    if host_free_gb is not None and host_free_gb < host_stop_gb:
        reasons.append(f"Windows host drive {host_free_gb:.0f} GB free < {host_stop_gb} GB (WSL dies when it fills)")
    warn = []
    if host_free_gb is not None and host_free_gb < 2 * host_stop_gb:
        warn.append(f"host drive {host_free_gb:.0f} GB free, nearing the {host_stop_gb} GB line")
    return {"pause": bool(reasons), "alert": "; ".join(reasons) or None, "warn": "; ".join(warn) or None}


def free_gb(path: str) -> float | None:
    try:
        st = os.statvfs(path)
    except OSError:
        return None
    return st.f_bavail * st.f_frsize / 2 ** 30


# ---- overseer start limits -------------------------------------------------------------------------
def overseer_gate(state: dict, key: str, running: bool, last_start: float, mem_mb: int, limit_until: float = 0,
                  escalations_last_hour: int = 0, t: float | None = None) -> str | None:
    """None when the watchdog may start the overseer now, else why not."""
    t = t or now()
    if running:
        return "an overseer run is in progress"
    if t - last_start < OV_MIN_GAP_S:
        return f"last overseer start {int((t - last_start) // 60)} min ago (at most one per {OV_MIN_GAP_S // 60} min)"
    kicks = [k for k in state.get("ov_kicks", []) if k > t - 3600]
    if len(kicks) + escalations_last_hour >= OV_MAX_PER_HOUR:
        return f"agent budget: {len(kicks)} overseer + {escalations_last_hour} escalation starts in the last hour"
    ep = state.get("ov_episode") or {}
    if ep.get("key") == key and ep.get("n", 0) >= OV_MAX_PER_EPISODE:
        return f"already started {ep['n']} times for this stall; ALERT the owner, the hourly timer keeps trying"
    if limit_until > t:
        return "model usage-limit backoff"
    if mem_mb < OV_MIN_MEM_MB:
        return f"MemAvailable {mem_mb} MB < {OV_MIN_MEM_MB}"
    return None


def note_kick(state: dict, key: str, t: float | None = None) -> None:
    t = t or now()
    state["ov_kicks"] = [k for k in state.get("ov_kicks", []) if k > t - 3600] + [t]
    ep = state.get("ov_episode") or {}
    state["ov_episode"] = {"key": key, "n": (ep.get("n", 0) if ep.get("key") == key else 0) + 1, "ts": t}


# ---- host probes (seams; replaced in tests) ----------------------------------------------------------
def mem_available_mb() -> int:
    try:
        for line in open("/proc/meminfo"):
            if line.startswith("MemAvailable"):
                return int(line.split()[1]) // 1024
    except OSError:
        pass
    return 10 ** 6


_RESERVE_ROOT: Path | None = None   # set by one_pass: the run whose lane reservations sctl honours


def sctl(*args: str, timeout: int = 30) -> subprocess.CompletedProcess:
    """systemctl --user. A mutating verb on a reserved lane's unit is not run (row 124); read-only queries always are."""
    hit = core.reserved_systemctl(_RESERVE_ROOT, args) if _RESERVE_ROOT else None
    if hit:
        return subprocess.CompletedProcess(["systemctl", "--user", *args], 0, "", f"lane {hit[0]} is reserved by {hit[1].get('owner')}")
    return subprocess.run(["systemctl", "--user", *args], capture_output=True, text=True, timeout=timeout)


def journal_runs(prefix: str) -> tuple[list, list]:
    """Unit outcomes and tracebacks of the pipeline units from the user journal (last CRASH_WINDOW_S)."""
    r = subprocess.run(["journalctl", "--user", "-o", "json", "--no-pager", "--since", f"-{CRASH_WINDOW_S // 60 + 1}min",
                        "-u", f"{prefix}-*"], capture_output=True, text=True, timeout=25)
    runs, per_unit = [], {}
    for line in r.stdout.splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue
        msg, ts = e.get("MESSAGE"), int(e.get("__REALTIME_TIMESTAMP", 0)) / 1e6
        if not isinstance(msg, str):
            continue
        m = re.match(r"^(\S+\.service): (Failed with result|Deactivated successfully|Succeeded)", msg)
        if m and not m.group(1).startswith(prefix + "-"):
            continue   # a shared host: other software's failing units are never this run's crash loop (row 53)
        if m:
            runs.append((ts, m.group(1), "fail" if m.group(2) == "Failed with result" else "ok"))
            continue
        unit = e.get("_SYSTEMD_USER_UNIT") or e.get("USER_UNIT") or ""
        if unit.startswith(prefix):
            per_unit.setdefault(unit, []).append((ts, msg))
    tbs = []
    for unit, items in per_unit.items():
        for fp, tail in parse_tracebacks([m for _, m in sorted(items)]):
            tbs.append((items[-1][0], fp, tail))
    return runs, tbs


# ---- one pass -------------------------------------------------------------------------------------
def one_pass(root: Path) -> list[str]:
    global _RESERVE_ROOT
    _RESERVE_ROOT = Path(root)
    p = core.Pipeline(root)
    prefix = p.cfg["unit_prefix"]
    sh = p.sh
    state_file = sh / "watchdog-state.json"
    state = core.rj(state_file, {})
    (sh / "watchdog.heartbeat").touch()
    actions = []
    if (sh / "run-complete.json").exists():
        core.wj(state_file, state)
        return ["run complete: wires idle"]
    # guard-heartbeat: restart the guard when its heartbeat is stale
    try:
        guard_age = now() - (sh / "guard.heartbeat").stat().st_mtime
    except OSError:
        guard_age = float("inf")
    if guard_age > HEARTBEAT_STALE_S:
        sctl("restart", f"{prefix}-guard.timer")
        actions.append(f"guard-heartbeat: guard heartbeat {int(min(guard_age, 10 ** 6))} s old, restarted its timer")
    # timer-down
    for timer in p.cfg.get("timers", ["repair", "guard", "doctor"]):
        if timer == "repair" and p.paused():
            continue   # the repair timer is stopped on purpose during a deliberate pause (row 123)
        unit = f"{prefix}-{timer}.timer"
        if core.reserved_systemctl(root, ["start", unit]):
            continue   # a reserved lane's supervisor timer belongs to its owner (row 124)
        if sctl("is-active", unit).stdout.strip() != "active":
            sctl("start", unit)
            actions.append(f"timer-down: started {unit}")
    # disk: pause writers (shared/disk-paused) and make it loud
    disk = disk_decision(free_gb("/") or 10 ** 6, free_gb("/mnt/c") if os.path.isdir("/mnt/c") else None,
                         p.cfg.get("disk", {}).get("linux_stop_gb", 20), p.cfg.get("disk", {}).get("host_stop_gb", 15))
    if disk["pause"]:
        (sh / "disk-paused").write_text(disk["alert"])
        actions.append(f"disk: writers paused: {disk['alert']}")
    elif (sh / "disk-paused").exists():
        (sh / "disk-paused").unlink()
        actions.append("disk: space recovered, writers resume")
    # hands-on-stale
    rel = p.release_stale_hands_on()
    if rel["released"] or rel["stack_hold_released"]:
        actions.append(f"hands-on-stale: {rel}")
    # hands-on-cap (parks only; the repair driver dispatches the automatic hands-on turns)
    tick = p.handson_tick()
    if tick["parked"]:
        actions.append(f"hands-on-cap: parked {', '.join(tick['parked'])} for the next sweep's browser recheck")
    # crash-loop, tip-health, no-progress -> overseer
    mem = mem_available_mb()
    limit_until = float(core.rj(sh / "model-limit.json", {}).get("until") or 0)
    fixer = p.cfg.get("fixer", "doctor")   # the ONE AI fixer the wires kick: the doctor (default) or the legacy hourly overseer
    running = sctl("is-active", f"{prefix}-{fixer}.service").stdout.strip() in ("active", "activating")
    last_start = float(state.get("ov_last_start") or 0)
    wants = []
    if disk["pause"]:
        wants.append(("disk", f"disk:{disk['alert'][:40]}", f"disk pause: {disk['alert']}; free space without deleting run data"))
    runs, tbs = journal_runs(prefix)
    crash = crash_loop(runs, tbs, now())
    if crash["fire"] and now() - (state.get("crash_kicked") or {}).get(crash["fingerprint"], 0) > CRASH_KICK_KEEP_S:
        wants.append(("crash-loop", f"crash-loop:{crash['fingerprint']}", crash["reason"]))
    tip_cmd = p.cfg.get("tip_health_cmd")
    tip = subprocess.run(p.cfg.get("tip_ref_cmd", ["git", "-C", str(root / "repo.git"), "rev-parse", "HEAD"]),
                         capture_output=True, text=True).stdout.strip() if tip_cmd else ""
    if tip_cmd and (tip != state.get("tip_checked") or now() - float(state.get("tip_ts") or 0) > TIP_EVERY_S):
        r = subprocess.run(tip_cmd, capture_output=True, text=True, timeout=120)
        state.update(tip_checked=tip, tip_ts=now())
        if r.returncode:
            wants.append(("tip-health", f"tip-health:{tip}", f"landing tip {tip[:12]} does not load: {(r.stdout + r.stderr)[-600:]}"))
    fp, work = progress_fingerprint(p)
    inflight = [u for u in sctl("list-units", "--no-legend", "--plain", "--state=active,activating", f"{prefix}-*turn*",
                                f"{prefix}-gate*", f"{prefix}-recheck*").stdout.split("\n") if u.strip()]
    prog = no_progress(state, fp, work, inflight, limit_until)
    if prog["fire"]:
        wants.append(("no-progress", f"no-progress:{int(state['progress']['ts'])}", prog["reason"]))
    for kind, key, reason in wants[:1]:
        why_not = overseer_gate(state, key, running, last_start, mem, limit_until)
        if why_not:
            actions.append(f"{kind}: overseer wanted but not started ({why_not})")
            if "ALERT" in why_not:
                with (sh / "ALERT").open("a") as f:
                    f.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S%z')} {kind} persists: {reason[:300]}\n")
            continue
        core.wj(sh / f"{fixer}-trigger.json", {"ts": now(), "kind": kind, "reason": reason, "key": key})
        sctl("reset-failed", f"{prefix}-{fixer}.service")
        sctl("start", "--no-block", f"{prefix}-{fixer}.service")
        note_kick(state, key)
        state["ov_last_start"] = now()
        if kind == "crash-loop":
            state.setdefault("crash_kicked", {})[crash["fingerprint"]] = now()
        actions.append(f"{kind}: started the {fixer}: {reason[:200]}")
    core.wj(state_file, state)
    with (sh / "watchdog.log").open("a") as f:
        for a in actions:
            f.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S%z')} {a}\n")
    return actions


if __name__ == "__main__":
    root = Path(os.environ.get("AUDIT_RUNNER_ROOT", Path(__file__).resolve().parent.parent))
    for line in one_pass(root):
        print(line)
