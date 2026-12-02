#!/usr/bin/env python3
"""Fast host-memory guard (Linux/WSL, systemd user units). Every 5 s (1 s near the line): when host MemAvailable is below
GUARD_MB, kill the largest node/tsc/vitest/browser child (> VICTIM_MB) inside a repair-turn or gate-check unit, never a
unit's main process. Repair turns run with OOMPolicy=continue, so the turn survives and its model sees exit 137; a gate
check killed this way is infrastructure (re-gated, never charged). Without this, a 24 GB host with no swap went to
MemAvailable 0.5 GB and the kernel OOM killer took whole turns (11 of 25 repair turns in one hour).

Run it as a transient unit kept alive by the repair wake:  systemd-run --user --unit=<prefix>-memguard python3 memguard.py
Config (env): AUDIT_UNIT_PREFIX, AUDIT_GUARD_MB (3000), AUDIT_VICTIM_MB (700), AUDIT_GUARD_UNITS (repairturn,gatecheck)."""
import os
import subprocess
import time
from pathlib import Path

PREFIX = os.environ.get("AUDIT_UNIT_PREFIX", "audit-run")
GUARD_MB = int(os.environ.get("AUDIT_GUARD_MB", "3000"))
VICTIM_MB = int(os.environ.get("AUDIT_VICTIM_MB", "700"))
KINDS = os.environ.get("AUDIT_GUARD_UNITS", "repairturn,gatecheck").split(",")
LOG = Path(os.environ.get("AUDIT_RUNNER_ROOT", Path(__file__).resolve().parent.parent)) / "shared" / "watchdog.log"


def mem_available_mb():
    for line in open("/proc/meminfo"):
        if line.startswith("MemAvailable"):
            return int(line.split()[1]) // 1024
    return 10 ** 6


def rss_mb(pid):
    try:
        for line in open(f"/proc/{pid}/status"):
            if line.startswith("VmRSS"):
                return int(line.split()[1]) // 1024
    except OSError:
        pass
    return 0


def candidates():
    units = subprocess.run(["systemctl", "--user", "list-units", "--no-legend", "--plain", "--state=active",
                            *[f"{PREFIX}-{k}-*" for k in KINDS]], capture_output=True, text=True).stdout.split()
    for unit in [u for u in units if u.endswith(".service")]:
        show = dict(l.split("=", 1) for l in subprocess.run(["systemctl", "--user", "show", "-p", "ControlGroup,MainPID", unit],
                                                           capture_output=True, text=True).stdout.splitlines() if "=" in l)
        procs = Path("/sys/fs/cgroup") / show.get("ControlGroup", "/nonexistent").lstrip("/") / "cgroup.procs"
        try:
            pids = [int(p) for p in procs.read_text().split()]
        except OSError:
            continue
        for pid in pids:
            yield unit, pid, rss_mb(pid), str(pid) == show.get("MainPID")


def pick_victim(procs, avail_mb, guard_mb=GUARD_MB, victim_mb=VICTIM_MB):
    """The process to kill: the largest child above victim_mb, only below the memory line, NEVER a unit's main process
    (a dead main process is a lost turn or gate case; a killed child is exit 137 the turn survives). procs:
    [(unit, pid, rss_mb, is_main)]. None = kill nothing."""
    if avail_mb >= guard_mb:
        return None
    victims = sorted((c for c in procs if not c[3] and c[2] > victim_mb), key=lambda c: -c[2])
    return victims[0][:3] if victims else None


def guard_once():
    avail = mem_available_mb()
    victim = pick_victim(list(candidates()), avail)
    if not victim:
        return None
    unit, pid, rss = victim
    try:
        os.kill(pid, 9)
    except OSError:
        return None
    with LOG.open("a") as f:
        f.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S%z')} ACTION wire=memory-guard MemAvailable {avail} MB < {GUARD_MB}: "
                f"killed pid {pid} ({rss} MB) in {unit}\n")
    return pid


if __name__ == "__main__":
    while True:
        try:
            guard_once()
        except Exception as exc:  # a /proc race must never kill the guard
            print("memguard:", type(exc).__name__, exc)
        time.sleep(1 if mem_available_mb() < GUARD_MB + 500 else 5)
