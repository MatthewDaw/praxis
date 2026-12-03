#!/usr/bin/env python3
"""Debt guards: ratchets that only tighten, baselined in Phase 0, enforced by the landing gate, checked again at the close.

    debt_guard.py init    --root R [--tree T]     measure every configured metric, write the baseline (Phase 0)
    debt_guard.py metrics --root R [--tree T]     print the current metrics as JSON
    debt_guard.py check   --root R [--tree T]     exit 1 when any metric is worse than the baseline
    debt_guard.py tighten --root R [--tree T]     lower the baseline to the current numbers where they are better
    debt_guard.py close   --root R                the final-pass report: Phase 0 metrics vs now, exit 1 on any regression
    debt_guard.py lockfile --root R [--tree T]    lockfile sanity (`npm ci` works) -- a repo whose lock cannot install cannot be gated

<root>/debt.json (see debt.example.json): one shell command per metric; it prints a number (last line) or {"count": n}.
Lower is better for every metric. Metrics: duplication (clones), complexity, file length, function length, type escapes,
dead code, restricted-import violations. A project that already has its own ratchet (`npm run check:debt`) sets
`check_cmd` instead: the gate then runs it on the candidate and, if it fails, on the base, and rejects only NEW failure lines.
The baseline lives in the repo (`baseline_path`) so the ratchet travels with the code; Phase 0's copy is frozen in
<root>/shared/debt-phase0.json for the close."""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

METRICS = ("clones", "complexity", "files_over_limit", "functions_over_limit", "type_escapes", "dead_code", "restricted_imports")
DEFAULTS = {
    "path": ".", "timeout_s": 900, "baseline_path": "debt/baseline.json", "check_cmd": "", "lockfile_cmd": "npm ci --dry-run --ignore-scripts",
    "metrics": {}, "slack": {}, "env": {},
}


def rj(path, default):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return default


def wj(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(value, indent=1, sort_keys=True))
    os.replace(tmp, path)


def config(root: Path) -> dict:
    cfg = {**DEFAULTS, **{k: v for k, v in rj(Path(root) / "debt.json", {}).items() if not k.startswith("_")}}
    return cfg


def parse_number(out: str):
    """A metric command's result: the last line as a number, or JSON {"count": n}. None when neither."""
    for line in reversed([l.strip() for l in (out or "").splitlines() if l.strip()]):
        try:
            v = json.loads(line)
        except ValueError:
            m = re.fullmatch(r"-?\d+(?:\.\d+)?", line)
            if not m:
                continue
            v = float(line)
        if isinstance(v, dict):
            v = v.get("count", v.get("total"))
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            return int(v) if float(v).is_integer() else v
    return None


def measure(cfg: dict, tree: Path, prefix=()) -> dict:
    """Run every metric command in tree/path. A metric that cannot be measured is recorded as None (and fails check): an
    unmeasurable ratchet must be loud, never silently green."""
    out = {}
    env = {**os.environ, **{k: str(v) for k, v in (cfg.get("env") or {}).items()}}
    for name, spec in (cfg.get("metrics") or {}).items():
        cmd = spec if isinstance(spec, str) else spec.get("cmd", "")
        try:
            r = subprocess.run([*prefix, "bash", "-c", cmd], cwd=str(Path(tree) / cfg["path"]), env=env, capture_output=True, text=True,
                               timeout=int(cfg["timeout_s"]))
            out[name] = parse_number(r.stdout)
        except subprocess.TimeoutExpired:
            out[name] = None
    return out


def regressions(base: dict, cand: dict, slack: dict | None = None) -> list[str]:
    """Metrics that got worse. Lower is better. A metric that is None on the candidate but measured on the base is a regression
    (unmeasurable); one missing from the base is new and only recorded."""
    out = []
    for k, b in sorted((base or {}).items()):
        if not isinstance(b, (int, float)):
            continue
        c = (cand or {}).get(k)
        if not isinstance(c, (int, float)):
            out.append(f"{k}: baseline {b}, now unmeasurable")
        elif c > b + float((slack or {}).get(k, 0)):
            out.append(f"{k}: {b} -> {c} (+{c - b:g})")
    return out


def tighten(baseline: dict, current: dict) -> dict:
    out = dict(baseline)
    for k, c in current.items():
        if isinstance(c, (int, float)) and (not isinstance(out.get(k), (int, float)) or c < out[k]):
            out[k] = c
    return out


def new_failure_lines(base_rc: int, base_out: str, cand_rc: int, cand_out: str) -> list[str]:
    """check_cmd mode: a candidate that fails is rejected only for failure lines the base does not already print."""
    if cand_rc == 0:
        return []
    norm = lambda s: {re.sub(r"\d+", "#", l.strip()) for l in (s or "").splitlines() if l.strip()}
    if base_rc == 0:
        return [l.strip() for l in cand_out.splitlines() if l.strip()][-6:] or [f"exit {cand_rc}"]
    base = norm(base_out)
    fresh = [l.strip() for l in cand_out.splitlines() if l.strip() and re.sub(r"\d+", "#", l.strip()) not in base]
    return fresh[-6:]


def tree_of(root: Path, tree: str | None) -> Path:
    return Path(tree) if tree else Path(root)


def baseline_file(root: Path, cfg: dict, tree: Path) -> Path:
    return tree / cfg["baseline_path"]


def cmd_init(root: Path, tree: Path) -> dict:
    cfg = config(root)
    cur = measure(cfg, tree)
    snap = {"ts": time.time(), "tree": str(tree), "metrics": cur}
    wj(baseline_file(root, cfg, tree), cur)
    wj(root / "shared/debt-phase0.json", snap)   # frozen: the final pass compares to THIS, not to the ratcheted baseline
    return snap


def close_report(root: Path, tree: Path | None = None) -> dict:
    """The close's debt block: Phase 0 metrics, the metrics now, per-metric delta, and any regression since Phase 0."""
    cfg = config(root)
    p0 = rj(root / "shared/debt-phase0.json", {})
    if not p0.get("metrics"):
        return {"ok": False, "reason": "no Phase 0 debt baseline recorded (shared/debt-phase0.json): run `debt_guard.py init`", "rows": []}
    now = measure(cfg, tree or Path(p0["tree"]))
    rows = [{"metric": k, "before": b, "after": now.get(k), "delta": (now[k] - b) if isinstance(now.get(k), (int, float)) and isinstance(b, (int, float)) else None}
            for k, b in sorted(p0["metrics"].items())]
    bad = regressions(p0["metrics"], now, cfg.get("slack"))
    return {"ok": not bad, "regressions": bad, "rows": rows, "phase0_at": p0.get("ts")}


def lockfile_sane(cfg: dict, tree: Path) -> tuple[bool, str]:
    r = subprocess.run(["bash", "-c", cfg["lockfile_cmd"]], cwd=str(Path(tree) / cfg["path"]), capture_output=True, text=True,
                       timeout=int(cfg["timeout_s"]))
    return r.returncode == 0, (r.stdout + r.stderr)[-400:]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("cmd", choices=["init", "metrics", "check", "tighten", "close", "lockfile"])
    ap.add_argument("--root", required=True)
    ap.add_argument("--tree")
    a = ap.parse_args(argv)
    root = Path(a.root)
    cfg, tree = config(root), tree_of(root, a.tree)
    if a.cmd == "init":
        print(json.dumps(cmd_init(root, tree), indent=1))
        return 0
    if a.cmd == "metrics":
        print(json.dumps(measure(cfg, tree), indent=1))
        return 0
    if a.cmd == "lockfile":
        ok, tail = lockfile_sane(cfg, tree)
        print(("lockfile ok" if ok else "lockfile FAILS: " + tail))
        return 0 if ok else 1
    if a.cmd == "close":
        rep = close_report(root, tree if a.tree else None)
        wj(root / "shared/debt-close.json", {**rep, "ts": time.time()})   # read by Pipeline.completion_blockers and the final summary
        print(json.dumps(rep, indent=1))
        return 0 if rep["ok"] else 1
    base = rj(baseline_file(root, cfg, tree), None)
    if base is None:
        print("no baseline: run `debt_guard.py init`")
        return 1
    cur = measure(cfg, tree)
    if a.cmd == "tighten":
        wj(baseline_file(root, cfg, tree), tighten(base, cur))
        print(json.dumps(tighten(base, cur), indent=1))
        return 0
    bad = regressions(base, cur, cfg.get("slack"))
    print("\n".join(bad) if bad else "debt guards: no metric worse than the baseline")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
