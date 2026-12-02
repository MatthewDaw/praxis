#!/usr/bin/env python3
"""Fixture kit interface: the probe and provisioner contract behind Phase 0 readiness (../phase0-harness-and-fixtures.md).

The project declares its fixtures in <root>/fixtures.json (see fixtures.example.json); this runs them and writes the
readiness record `af_audit_fix record-readiness` accepts, so the Praxis gate and the lanes agree on one definition.

    fixture_kit.py --root R readiness [--lane N] [--origin URL] [--out readiness.json]
    fixture_kit.py --root R probe [--lane N] [--origin URL]     # identity probe at a batch boundary; re-provisions

Contract (each command is a shell string run with FIXTURE_LANE, FIXTURE_ORIGIN, FIXTURE_ROLE / FIXTURE_BUNDLE /
FIXTURE_ROUTE in its environment; exit 0 = ok):
  identities.<role>.provisioner  creates or repairs the role's login THROUGH THE APP; idempotent (run twice, both 0)
  identities.<role>.probe        signs in as the role and loads its home page
  bundles.<area>.provisioner     creates the area's owned data; idempotent; prints ids, never credentials
  bundles.<area>.probe           opens the page that must show the bundle (verified through the app, not by id)
  bundles.<area>.missing         instead of the above: why it cannot exist yet, plus affected_case_ids (an explicit gap)
  smoke[]                        {role, route, cmd}: a key page per role reached on this stack
A ready bundle needs provisioner, probe, revision and notes; a bundle whose probe fails is never recorded ready.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def run(cmd: str, env: dict, cwd: Path, timeout: int = 600) -> tuple[bool, str]:
    try:
        r = subprocess.run(["bash", "-c", cmd], cwd=cwd, env={**os.environ, **env}, capture_output=True, text=True,
                           timeout=timeout)
    except subprocess.TimeoutExpired:
        return False, "timeout"
    return r.returncode == 0, (r.stdout + r.stderr)[-400:]


class Kit:
    def __init__(self, root, config: dict | None = None, lane: str = "", origin: str = ""):
        self.root = Path(root).resolve()
        self.cfg = config if config is not None else json.loads((self.root / "fixtures.json").read_text())
        self.env = {"FIXTURE_LANE": str(lane), "FIXTURE_ORIGIN": origin}

    def provision_twice(self, cmd: str, env: dict) -> str | None:
        """None when the provisioner is idempotent (two runs, both succeed), else why not."""
        for attempt in (1, 2):
            ok, out = run(cmd, {**self.env, **env}, self.root)
            if not ok:
                return f"provisioner run {attempt} failed: {out}"
        return None

    def readiness(self) -> tuple[dict, list[str]]:
        """(record, errors). The record has the exact shape af_audit_fix record-readiness checks."""
        errors, identities, bundles = [], {}, {}
        for role, spec in sorted((self.cfg.get("identities") or {}).items()):
            env = {"FIXTURE_ROLE": role}
            why = self.provision_twice(spec["provisioner"], env) if spec.get("provisioner") else None
            ok, out = run(spec["probe"], {**self.env, **env}, self.root) if not why else (False, why)
            if ok:
                identities[role] = {"probe": "ok", "revision": spec.get("revision", "r1")}
            else:
                errors.append(f"identity {role}: {out}")
        for area, spec in sorted((self.cfg.get("bundles") or {}).items()):
            if spec.get("missing"):
                bundles[area] = {"status": "missing", "reason": spec["missing"],
                                 "affected_case_ids": list(spec.get("affected_case_ids") or [])}
                continue
            lacking = [k for k in ("provisioner", "probe", "revision", "notes") if not spec.get(k)]
            if lacking:
                errors.append(f"bundle {area}: needs {', '.join(lacking)}")
                continue
            env = {"FIXTURE_BUNDLE": area}
            why = self.provision_twice(spec["provisioner"], env)
            ok, out = run(spec["probe"], {**self.env, **env}, self.root) if not why else (False, why)
            if not ok:
                errors.append(f"bundle {area}: {out}")
                continue
            bundles[area] = {"status": "ready", **{k: spec[k] for k in ("provisioner", "probe", "revision", "notes")}}
        smoke = []
        for s in self.cfg.get("smoke") or []:
            ok, out = run(s["cmd"], {**self.env, "FIXTURE_ROLE": s["role"], "FIXTURE_ROUTE": s["route"]}, self.root)
            smoke.append({"role": s["role"], "route": s["route"], "status": "passed" if ok else "failed"})
            if not ok:
                errors.append(f"smoke {s['role']} {s['route']}: {out}")
        stacks = list(self.cfg.get("stacks") or ([self.env["FIXTURE_ORIGIN"]] if self.env["FIXTURE_ORIGIN"] else []))
        return {"identities": identities, "fixture_bundles": bundles, "stacks": stacks, "smoke": smoke}, errors

    def probe(self) -> dict:
        """Identity probe at a batch boundary: a failing identity is re-provisioned once and probed again."""
        out = {}
        for role, spec in sorted((self.cfg.get("identities") or {}).items()):
            env = {**self.env, "FIXTURE_ROLE": role}
            ok, _ = run(spec["probe"], env, self.root)
            if not ok and spec.get("provisioner"):
                run(spec["provisioner"], env, self.root)
                ok, _ = run(spec["probe"], env, self.root)
                out[role] = "re-provisioned" if ok else "failing"
            else:
                out[role] = "ok" if ok else "failing"
        return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", default=os.environ.get("AUDIT_RUNNER_ROOT", str(HERE.parent)))
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("readiness", "probe"):
        sp = sub.add_parser(name)
        sp.add_argument("--lane", default="")
        sp.add_argument("--origin", default="")
        if name == "readiness":
            sp.add_argument("--out")
    args = ap.parse_args(argv)
    kit = Kit(args.root, lane=args.lane, origin=args.origin)
    if args.cmd == "probe":
        res = kit.probe()
        print(json.dumps(res))
        return 1 if "failing" in res.values() else 0
    record, errors = kit.readiness()
    if errors:
        print("NOT READY:\n" + "\n".join(f"- {e}" for e in errors), file=sys.stderr)
        return 1
    text = json.dumps(record, indent=1, sort_keys=True)
    if args.out:
        Path(args.out).write_text(text)
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
