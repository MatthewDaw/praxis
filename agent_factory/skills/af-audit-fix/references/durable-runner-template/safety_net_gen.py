#!/usr/bin/env python3
"""Phase 0 safety-net generator: Playwright page-load specs from the audit scenarios that last PASSED.

    safety_net_gen.py --scenarios results.json --out <repo>/e2e/safety-net [--area A ...] [--init]

results.json: a list of {"case_id", "area", "role", "route", "viewport", "expected", "steps", "verdict"}. Only verdict "passed"
becomes a spec: a passing case is a guard, so a consolidation that breaks it is a real regression. Failing cases are written as
`test.fixme` so a consolidation that fixes them is reported, never blocked. Specs are OWNED AS CODE once written: an existing file
is never overwritten (`kept` in the summary). `--init` also copies safety-net-template/ (config, support/fixtures.ts, flows/
example) into --out when absent. The generated spec only signs in as the role, opens the page and compares landmarks (final
path, error state, h1/h2 headings, tab names) with baselines/<area>.json, failing on script errors and 5xx responses; record
baselines on the UNCHANGED base with SAFETY_RECORD=1. That is shallow on purpose: for every FLOW a consolidation changes, write a
real flow spec by hand in specs/<area>/flows/ (steps and expected outcome from the scenario text); the landing gate's safety_net
step runs both kinds and compares with the base by NEW failures only."""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(text).lower()).strip("-")[:60] or "root"


def spec_text(s: dict) -> str:
    passed = s.get("verdict") == "passed"
    head = "test" if passed else "test.fixme"
    meta = {k: s.get(k) for k in ("case_id", "area", "role", "route", "viewport")}
    title = f'{s.get("case_id")}: {s.get("route")} as {s.get("role")}'
    return (f'import {{ test }} from "../../support/fixtures";\n\n'
            f'// Generated from audit case {s.get("case_id")} (verdict {s.get("verdict")}); owned as code from here on.\n'
            f'{head}({json.dumps(title)}, '
            f'async ({{ visit }}) => {{\n'
            f'  test.info().annotations.push({{ type: "steps", description: {json.dumps(json.dumps(s.get("steps") or []))} }});\n'
            f'  test.info().annotations.push({{ type: "expected", description: {json.dumps(str(s.get("expected") or ""))} }});\n'
            f'  await visit({json.dumps(meta)});\n'
            f'}});\n')


def generate(scenarios: list[dict], out: Path, areas=None, init: bool = False) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    if init:
        for src in (HERE / "safety-net-template").rglob("*"):
            dst = out / src.relative_to(HERE / "safety-net-template")
            if src.is_file() and not dst.exists():
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(src, dst)
    made, kept, skipped = [], [], 0
    for s in scenarios:
        if areas and s.get("area") not in areas:
            skipped += 1
            continue
        if not s.get("route") or not s.get("role"):
            skipped += 1
            continue
        path = out / "specs" / slug(s.get("area") or "general") / f"{slug(s['route'])}--{slug(s['role'])}--{slug(s.get('case_id'))}.spec.ts"
        if path.exists():
            kept.append(str(path))
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(spec_text(s))
        made.append(str(path))
    return {"generated": len(made), "kept": len(kept), "skipped": skipped,
            "passed_guards": sum(1 for s in scenarios if s.get("verdict") == "passed"), "files": made[:20]}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--scenarios", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--area", action="append")
    ap.add_argument("--init", action="store_true")
    a = ap.parse_args(argv)
    print(json.dumps(generate(json.loads(Path(a.scenarios).read_text()), Path(a.out), a.area, a.init), indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
