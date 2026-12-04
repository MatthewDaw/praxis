#!/usr/bin/env python3
"""Formal runner adapter for unit_content; never imports diagnostic reports.

`seal-original` binds completed original artifacts to their registered driver.
`run-corrected` executes the one file, within an already begun formal unit tier.
An owner may authorize the retained driver's fixed semantic environment when
its historical ambient environment was not recorded; that limitation is kept.
"""
import argparse
import ast
import json
import os
from pathlib import Path
import subprocess

import unit_content as u

SEMANTIC = {"TEST_FULL_CENSUS": "1", "VITEST_MAX_WORKERS": "1"}


def gate_row(path):
    try: return u.read(path)
    except json.JSONDecodeError:
        rows = [json.loads(line) for line in Path(path).read_text().splitlines() if line.strip()]
        rows = [r for r in rows if r.get("tier") == "unit"]
        u.require(rows, "no formal unit receipt")
        return rows[-1]


def formal_context(job_path, gate_path, repo, gate_sha):
    job = u.read(job_path); gate = gate_row(gate_path)
    u.require(job.get("unit", "").endswith(".service") and job.get("turn_dir"), "registered formal job required")
    turn = Path(job["turn_dir"]).resolve()
    u.require(Path(job_path).resolve().is_relative_to(turn) and Path(gate_path).resolve().is_relative_to(turn), "foreign formal context")
    u.require(gate.get("tier") == "unit" and gate.get("tree") == u.git(repo, "rev-parse", gate_sha + "^{tree}"), "formal unit tier/source mismatch")
    u.require(Path(job["script"]).is_file() and Path(job["log"]).is_file(), "registered formal script/log missing")
    return job, turn


def harness(repo, sha):
    objects = u.tracked(repo, sha)
    selected = {name: row for name, row in objects.items()
                if Path(name).name in ("package.json", "package-lock.json", "pnpm-lock.yaml", "yarn.lock")
                or "vitest.config" in Path(name).name or "vite.config" in Path(name).name}
    u.require(selected, "no tracked unit harness identity")
    return {name: u.digest(subprocess.check_output(["git", "-C", str(repo), "show", sha + ":" + name])) for name in selected}


def vitest_executable(repo, workspace):
    """Nearest workspace/ancestor install, bounded by the explicit source tree.

    Return the in-tree launcher path so the subprocess keeps its normal module
    resolution. A linked launcher may resolve to its package in node_modules;
    no PATH/global/outside-tree search is performed.
    """
    root = Path(repo).resolve()
    cwd = (root / u.relative(workspace)).resolve()
    u.require(cwd.is_dir() and cwd.is_relative_to(root), "workspace outside explicit source tree")
    current = cwd
    while True:
        exe = current / "node_modules/.bin/vitest"
        if exe.exists() or exe.is_symlink():
            u.require(exe.is_file() and os.access(exe, os.X_OK) and exe.resolve().is_relative_to(root), "nearest Vitest launcher is invalid or outside explicit source tree")
            return exe
        if current == root:
            break
        current = current.parent
    raise ValueError("Vitest executable missing within explicit source tree")


def make_manifest(a, *, report, inventory, execution, source, report_root, normalized=False):
    job, turn = formal_context(a.job, a.gate, a.repo, a.gate_sha)
    files = [u.canonical_file(r if isinstance(r, str) else r["file"], a.workspace, report_root) for r in u.read(inventory)]
    snapshot = turn / (a.label + "-gate.json")
    u.atomic(snapshot, gate_row(a.gate))
    execution["formal_gate"] = u.artifact(snapshot)
    source_file = turn / (a.label + "-source.sha")
    u.atomic(turn / (a.label + "-execution.json"), execution)
    source_file.write_text(a.sha + "\n")
    m = dict(schema=1, kind="vitest", tier="unit", formal=True, complete=True, source=source,
             source_clean=True, sha=a.sha, workspace=a.workspace, files=files, report_root=str(report_root),
             environment=execution["environment"], harness=execution["harness"], unit=job["unit"],
             report=u.artifact(report), inventory=u.artifact(inventory), job=u.artifact(a.job),
             source_receipt=u.artifact(source_file), execution=u.artifact(turn / (a.label + "-execution.json")),
             formal_gate=u.artifact(snapshot), gate_source_sha=a.gate_sha,
             identity_prefix=a.identity_prefix, environment_authority=execution.get("environment_authority", "recorded formal execution"))
    if normalized:
        meta = u.read(str(report) + ".meta.json")
        m.update(metadata=u.artifact(str(report) + ".meta.json"), cache_workspace=a.cache_workspace)
        entries = []
        for p in Path(a.cache_root).glob(a.sha[:12] + "/vitest/" + meta["fingerprint"] + "/*.json"):
            row = u.read(p)
            if row.get("workspace") == a.cache_workspace and a.workspace + "/" + row.get("spec", "") in files:
                entries.append(u.artifact(p))
        m["cache_entries"] = entries
    u.atomic(a.out, m)
    u.validate_manifest(a.out, a.repo, allow_nonpositive=normalized or a.action == "seal-original")
    return m


def seal_original(a):
    job, turn = formal_context(a.job, a.gate, a.repo, a.gate_sha)
    driver = Path(a.driver).resolve()
    u.require(driver.is_relative_to(turn) and a.accept_recorded_semantic_environment, "explicit retained-driver environment authority required")
    text = driver.read_text(); parsed = ast.parse(text)
    # This adapter deliberately recognizes the retained driver's actual contract.
    env_calls = [node for node in ast.walk(parsed) if isinstance(node, ast.Call)
                 and isinstance(node.func, ast.Name) and node.func.id == "dict"
                 and any(isinstance(arg, ast.Attribute) and isinstance(arg.value, ast.Name)
                         and arg.value.id == "os" and arg.attr == "environ" for arg in node.args)]
    u.require(any({kw.arg: ast.literal_eval(kw.value) for kw in node.keywords} == SEMANTIC for node in env_calls), "unknown original semantic environment")
    u.require("--maxWorkers=1" in text and "--reporter=json" in text and "--reporter=default" in text
              and "status" in text and "--porcelain" in text and "identity()" in text,
              "original driver does not prove the required command/clean-source contract")
    constants = {node.targets[0].id: node.value.value for node in parsed.body
                 if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)
                 and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)}
    recorded = (turn / "candidate-sha.txt").read_text().strip()
    u.require(a.sha == recorded or a.sha == constants.get("BASE"), "original source is not the registered driver's base/candidate")
    u.require(a.gate_sha == recorded and str(driver) in Path(job["script"]).read_text().replace('"$TD/units.py"', str(driver)), "driver not invoked by registered formal script")
    report = Path(a.report).resolve(); inventory = Path(a.inventory).resolve()
    u.require(report.is_relative_to(turn) and inventory.is_relative_to(turn), "original report outside formal turn")
    data = u.read(report)
    normalized = "testResults" not in data
    if normalized:
        meta = u.read(str(report) + ".meta.json")
        u.require(a.cache_root and a.cache_workspace and meta.get("complete") is True, "normalized original needs full metadata and per-file cache")
    else:
        u.census(data, a.workspace, a.report_root, allow_nonpositive=True)
    e = dict(sha=a.sha, unit=job["unit"], tier="unit", formal=True, report_sha256=u.artifact(report)["sha256"],
             environment=SEMANTIC, harness=harness(a.repo, a.sha), source_clean_before=True, source_clean_after=True,
             returncode=1 if any(v == "failed" for rows in u.census(data, a.workspace, a.report_root, allow_nonpositive=True).values() for v in rows.values()) else 0,
             driver=u.artifact(driver), formal_gate=u.artifact(a.gate),
             environment_authority="Retained registered driver and launcher/config, fixed semantic environment only; original ambient environment was not recorded.") if not normalized else dict(
                 sha=a.sha, unit=job["unit"], tier="unit", formal=True, report_sha256=u.artifact(report)["sha256"], environment=SEMANTIC,
                 harness=harness(a.repo, a.sha), source_clean_before=True, source_clean_after=True, returncode=0,
                 driver=u.artifact(driver), formal_gate=u.artifact(a.gate),
                 environment_authority="Retained registered driver and launcher/config, fixed semantic environment only; original ambient environment was not recorded.")
    return make_manifest(a, report=report, inventory=inventory, execution=e, source="live" if not normalized else "mixed", report_root=a.report_root, normalized=normalized)


def run_corrected(a):
    job, turn = formal_context(a.job, a.gate, a.repo, a.gate_sha)
    u.require(a.gate_sha == a.sha and u.git(a.repo, "rev-parse", "HEAD") == a.sha
              and not u.git(a.repo, "status", "--porcelain", "--untracked-files=normal"), "formal corrected source must be clean exact HEAD")
    u.require(os.environ.get("DEBT_TURN_DIR") == str(turn) and os.environ.get("DEBT_ITEM"), "run inside the registered normal formal tier")
    # A diagnostic shell cannot borrow a prior job receipt and rename its report
    # formal. The command must execute under the exact registered systemd unit.
    cgroups = Path("/proc/self/cgroup").read_text()
    u.require(any(job["unit"] in line.split("/") for line in cgroups.splitlines()), "process is not inside the registered formal job unit")
    shown = subprocess.check_output(["systemctl", "--user", "show", job["unit"], "--property=Id,LoadState,ActiveState"], stderr=subprocess.PIPE).decode()
    state = dict(line.split("=", 1) for line in shown.splitlines() if "=" in line)
    u.require(state.get("Id") == job["unit"] and state.get("LoadState") == "loaded" and state.get("ActiveState") == "active", "formal job owner is not authoritatively active")
    for key, value in SEMANTIC.items():
        u.require(os.environ.get(key, value) == value, "known relevant semantic environment changed")
    cwd = Path(a.repo).resolve() / u.relative(a.workspace)
    changed = [u.relative(f) for f in a.changed_file]
    u.require(all(f.startswith(a.workspace + "/") for f in changed), "changed file outside workspace")
    selectors = [f[len(a.workspace) + 1:] for f in changed]
    report = turn / (a.label + "-raw.json"); inventory = turn / (a.label + "-files.json")
    exe = vitest_executable(a.repo, a.workspace)
    env = {**os.environ, **SEMANTIC}
    log = turn / (a.label + "-runner.log")
    with log.open("w") as output:
        rc = subprocess.run([str(exe), "run", "--maxWorkers=1", "--reporter=default", "--reporter=json", "--outputFile=" + str(report), *selectors],
                            cwd=cwd, env=env, stdout=output, stderr=subprocess.STDOUT, timeout=a.timeout).returncode
    u.require(u.git(a.repo, "rev-parse", "HEAD") == a.sha and not u.git(a.repo, "status", "--porcelain", "--untracked-files=normal"), "corrected source drifted during formal execution")
    u.require(rc == 0, "formal corrected test failed")
    u.atomic(inventory, changed)
    e = dict(sha=a.sha, unit=job["unit"], tier="unit", formal=True, report_sha256=u.artifact(report)["sha256"],
             environment=SEMANTIC, harness=harness(a.repo, a.sha), source_clean_before=True, source_clean_after=True,
             returncode=rc, command=["vitest", "run", "--maxWorkers=1", "--reporter=default", "--reporter=json", *selectors],
             runner_log=u.artifact(log), formal_gate=u.artifact(a.gate))
    return make_manifest(a, report=report, inventory=inventory, execution=e, source="live", report_root=Path(a.repo).resolve())


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=["seal-original", "run-corrected"])
    for key in ("repo", "sha", "job", "gate", "gate-sha", "workspace", "label", "out"):
        p.add_argument("--" + key, required=True)
    for key in ("report", "inventory", "report-root", "driver", "cache-root", "cache-workspace"):
        p.add_argument("--" + key)
    p.add_argument("--changed-file", nargs="+")
    p.add_argument("--identity-prefix", default="")
    p.add_argument("--timeout", type=int, default=300)
    p.add_argument("--accept-recorded-semantic-environment", action="store_true")
    a = p.parse_args()
    try:
        (seal_original if a.action == "seal-original" else run_corrected)(a)
        print("unit-content-runner: COMPLETE " + a.out); return 0
    except (ValueError, TypeError, OSError, KeyError, subprocess.SubprocessError) as exc:
        u.atomic(a.out, {"complete": False, "source": "invalid", "note": str(exc)})
        print("unit-content-runner: HOLD " + str(exc)); return 1


if __name__ == "__main__":
    raise SystemExit(main())
