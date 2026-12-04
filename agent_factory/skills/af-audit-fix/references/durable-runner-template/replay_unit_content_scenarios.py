"""Exact test-only correction reuses full formal unit content without relabeling execution."""
import copy
import json
import subprocess
from pathlib import Path


def check(value, why):
    if not value: raise AssertionError(why)


def fixture(e):
    u = e.mod("unit_content")
    repo = e.tmp / "repo"; repo.mkdir()
    def git(*args):
        return subprocess.check_output(["git", "-C", str(repo), *args], stderr=subprocess.PIPE).decode().strip()
    git("init", "-q"); git("config", "user.email", "unit@example.test"); git("config", "user.name", "Unit")
    for name, data in {".gitignore": "node_modules/\n", "app/a.test.ts": "old test", "app/b.test.ts": "unchanged test", "app/production.ts": "production", "app/package.json": "{}"}.items():
        p = repo / name; p.parent.mkdir(exist_ok=True); p.write_text(data)
    git("add", "."); git("commit", "-qm", "original"); old = git("rev-parse", "HEAD")
    (repo / "app/a.test.ts").write_text("corrected test")
    git("add", "."); git("commit", "-qm", "test correction"); new = git("rev-parse", "HEAD")
    def manifest(label, sha, rows):
        turn = e.tmp / label; turn.mkdir()
        source = turn / "source.sha"; source.write_text(sha + "\n")
        gate = turn / "gate.json"; u.atomic(gate, {"tier": "unit", "tree": git("rev-parse", sha + "^{tree}")})
        job = turn / "job.json"; u.atomic(job, {"unit": label + ".service", "turn_dir": str(turn)})
        inventory = turn / "inventory.json"; u.atomic(inventory, list(rows))
        report = turn / "raw.json"
        raw = {"numTotalTests": sum(map(len, rows.values())), "numPassedTests": sum(v == "passed" for rs in rows.values() for v in rs.values()),
               "testResults": [{"name": str(repo / f), "status": "failed" if "failed" in rs.values() else "passed", "message": "",
                                "assertionResults": [{"fullName": k, "status": v} for k, v in rs.items()]} for f, rs in rows.items()]}
        u.atomic(report, raw)
        execution = turn / "execution.json"
        env = {"TEST_FULL_CENSUS": "1", "VITEST_MAX_WORKERS": "1"}; harness = {"config": "a" * 64}
        u.atomic(execution, dict(sha=sha, unit=label + ".service", tier="unit", formal=True, report_sha256=u.artifact(report)["sha256"],
                                environment=env, harness=harness, source_clean_before=True, source_clean_after=True, returncode=1 if label == "old" else 0,
                                formal_gate=u.artifact(gate)))
        m = dict(schema=1, kind="vitest", tier="unit", formal=True, complete=True, source="live", source_clean=True,
                 sha=sha, workspace="app", files=list(rows), report_root=str(repo), environment=env, harness=harness, unit=label + ".service",
                 report=u.artifact(report), inventory=u.artifact(inventory), job=u.artifact(job), source_receipt=u.artifact(source),
                 execution=u.artifact(execution), formal_gate=u.artifact(gate), gate_source_sha=sha)
        path = turn / "manifest.json"; u.atomic(path, m)
        return path
    original = manifest("old", old, {"app/a.test.ts": {"kept": "passed", "fixed": "failed"}, "app/b.test.ts": {"other": "passed"}})
    corrected = manifest("new", new, {"app/a.test.ts": {"kept": "passed", "fixed": "passed", "new positive": "passed"}})
    def compose():
        return u.compose(repo, original, corrected, "app/a.test.ts", e.tmp / "composed.json", expected_files=2, expected_positive=3)
    return u, repo, git, original, corrected, compose


def sc_unit_content_test_only_full_census_provenance(e):
    try:
        u, repo, git, old, new, compose = fixture(e)
    except FileNotFoundError:
        raise AssertionError("exact-SHA-only unit cache cannot compose unchanged full-suite content after one test-only correction")
    before = {p: p.read_bytes() for m in (old, new) for p in (m, Path(json.loads(m.read_text())["report"]["path"]))}
    meta = compose(); result = u.read(e.tmp / "composed.json")
    check(meta["source"] == "content-reused" and meta["complete"] and meta["reused_files"] == 1 and meta["executed_files"] == 1, "reuse mislabeled as a full new execution")
    check(meta["files"]["app/b.test.ts"]["sha"] == u.read(old)["sha"] and meta["files"]["app/b.test.ts"]["report"] == u.read(old)["report"], "original source/report provenance lost")
    check(meta["original_failures"] == {"app/a.test.ts::fixed": "failed"} and result["app/a.test.ts::fixed"] == "passed", "original failure history lost")
    check(all(p.read_bytes() == b for p, b in before.items()), "composition mutated original execution evidence")


def sc_unit_content_refuses_partial_diagnostic_changed_inputs(e):
    u, repo, git, old, new, compose = fixture(e)
    original = u.read(old); corrected = u.read(new)
    for key, value in (("formal", False), ("complete", False), ("source", "cache"), ("source_clean", False),
                       ("environment", {"TEST_FULL_CENSUS": "0"}), ("harness", {"config": "b"*64}),
                       ("files", ["app/a.test.ts", "app/b.test.ts"]), ("unit", "diagnostic.service")):
        u.atomic(new, {**corrected, key: value})
        try: compose(); raise AssertionError("invalid correction accepted: " + key)
        except ValueError: pass
        check(not u.read(str(e.tmp / "composed.json") + ".meta.json")["complete"], "stale successful composition survived refusal")
    u.atomic(new, corrected)
    for name in ("app/production.ts", "app/package.json", "app/b.test.ts"):
        p = repo / name; p.write_text("changed")
        git("add", "."); git("commit", "-qm", "unrelated change")
        try: compose(); raise AssertionError("unrelated production/config/test change accepted")
        except ValueError: pass
        git("reset", "--hard", u.read(new)["sha"])
    (repo / "dirty").write_text("dirty")
    try: compose(); raise AssertionError("dirty source accepted")
    except ValueError: pass
    (repo / "dirty").unlink()
    # A raw file with all skipped assertions, a missing file, errors or duplicate IDs
    # cannot hide behind aggregate counts or complete metadata.
    report = Path(corrected["report"]["path"]); data = u.read(report)
    for mutate in (lambda x: x.update(errors=["runner failure"]),
                   lambda x: x.update(testResults=[]),
                   lambda x: x["testResults"][0].update(assertionResults=[]),
                   lambda x: x["testResults"][0]["assertionResults"][0].update(status="interrupted"),
                   lambda x: x["testResults"][0]["assertionResults"].append({**x["testResults"][0]["assertionResults"][0], "status": "failed"})):
        changed = copy.deepcopy(data); mutate(changed)
        try: u.census(changed, "app", repo); raise AssertionError("bad raw census accepted")
        except ValueError: pass
    u.atomic(report, data)
    # Changing old artifact bytes invalidates their sealed content identity.
    Path(original["inventory"]["path"]).write_text("[]")
    try: compose(); raise AssertionError("old inventory drift accepted")
    except ValueError: pass


def sc_unit_content_normalized_full_requires_exact_per_file_proof(e):
    u, repo, git, old, new, compose = fixture(e)
    m = u.read(old); sha = m["sha"]
    raw = u.read(m["report"]["path"])
    by = u.census(raw, "app", repo)
    normalized = {k: v for rows in by.values() for k, v in rows.items()}
    u.atomic(m["report"]["path"], normalized)
    m["report"] = u.artifact(m["report"]["path"])
    metadata = old.parent / "full-meta.json"
    u.atomic(metadata, dict(complete=True, sha=sha, kind="vitest", specs=2, fingerprint="fingerprint", unreported_files=[]))
    entries = []
    for f, results in by.items():
        p = old.parent / (Path(f).name + ".cache.json")
        content = subprocess.check_output(["git", "-C", str(repo), "show", sha + ":" + f])
        u.atomic(p, dict(sha=sha, kind="vitest", workspace="app", spec=f[len("app/"):], fp="fingerprint", spec_sha=u.digest(content), results=results))
        entries.append(u.artifact(p))
    m.update(source="mixed", metadata=u.artifact(metadata), cache_workspace="app", cache_entries=entries)
    execution = u.read(m["execution"]["path"]); execution["report_sha256"] = m["report"]["sha256"]
    u.atomic(m["execution"]["path"], execution); m["execution"] = u.artifact(m["execution"]["path"])
    u.atomic(old, m)
    check(compose()["complete"], "authentic normalized full receipt and all exact per-file proofs refused")
    for key, value in (("cache_entries", entries[:1]), ("cache_workspace", "other")):
        u.atomic(old, {**m, key: value})
        try: compose(); raise AssertionError("incomplete or wrong-workspace normalized proof accepted")
        except ValueError: pass
    u.atomic(old, m)
    # No input report may be selected as the composite output.
    before = Path(m["report"]["path"]).read_bytes()
    try:
        u.compose(repo, old, new, "app/a.test.ts", m["report"]["path"], expected_files=2, expected_positive=3)
        raise AssertionError("composition overwrote original evidence")
    except ValueError: pass
    check(Path(m["report"]["path"]).read_bytes() == before, "refusal poisoned original report")


def sc_unit_content_retains_known_nonpositive_and_collection_errors(e):
    u, repo, git, old, new, compose = fixture(e)
    m = u.read(old); report = Path(m["report"]["path"]); raw = u.read(report)
    original = copy.deepcopy(raw)
    for suite in ({"status": "failed", "message": "actual retained import error", "assertionResults": []},
                  {"status": "passed", "message": "", "assertionResults": [{"fullName": "known skip", "status": "skipped"}]},
                  {"status": "failed", "message": "", "assertionResults": [{"fullName": "known failure", "status": "failed"}]}):
        raw = copy.deepcopy(original); raw["testResults"][1].update(suite)
        raw["numTotalTests"] = sum(len(s["assertionResults"]) for s in raw["testResults"])
        raw["numPassedTests"] = sum(a["status"] == "passed" for s in raw["testResults"] for a in s["assertionResults"])
        u.atomic(report, raw); m["report"] = u.artifact(report)
        execution = u.read(m["execution"]["path"]); execution["report_sha256"] = m["report"]["sha256"]
        u.atomic(m["execution"]["path"], execution); m["execution"] = u.artifact(m["execution"]["path"]); u.atomic(old, m)
        meta = compose()
        check("app/b.test.ts" in meta["nonpositive_files"] and not meta["files"]["app/b.test.ts"]["positive_ids"], "known nonpositive evidence relabeled positive")
        if not suite["assertionResults"]:
            check(meta["file_errors"], "actual original collection failure vanished")
    broken = copy.deepcopy(raw); broken["testResults"][1].update(assertionResults=[], message="")
    try: u.census(broken, "app", repo, allow_nonpositive=True); raise AssertionError("unknown empty file treated as known collection error")
    except ValueError: pass


def sc_unit_content_explicit_allowlist_and_reviewed_identity_aliases(e):
    u, repo, git, old, new, compose = fixture(e)
    (repo / "app/b.test.ts").write_text("second explicit test correction")
    git("add", "."); git("commit", "-qm", "second test correction"); sha = git("rev-parse", "HEAD")
    m = u.read(new); m["sha"] = sha; m["gate_source_sha"] = sha
    Path(m["source_receipt"]["path"]).write_text(sha + "\n"); m["source_receipt"] = u.artifact(m["source_receipt"]["path"])
    u.atomic(m["formal_gate"]["path"], {"tier": "unit", "tree": git("rev-parse", sha + "^{tree}")}); m["formal_gate"] = u.artifact(m["formal_gate"]["path"])
    raw = u.read(m["report"]["path"])
    raw["testResults"][0]["assertionResults"][1]["fullName"] = "restored title"
    raw["testResults"].append({"name": str(repo / "app/b.test.ts"), "status": "passed", "message": "", "assertionResults": [{"fullName": "other", "status": "passed"}]})
    raw["numTotalTests"] = raw["numPassedTests"] = 4
    u.atomic(m["report"]["path"], raw); m["report"] = u.artifact(m["report"]["path"])
    m["files"] = ["app/a.test.ts", "app/b.test.ts"]
    u.atomic(m["inventory"]["path"], m["files"]); m["inventory"] = u.artifact(m["inventory"]["path"])
    execution = u.read(m["execution"]["path"])
    execution.update(sha=sha, formal_gate=m["formal_gate"], report_sha256=m["report"]["sha256"])
    u.atomic(m["execution"]["path"], execution); m["execution"] = u.artifact(m["execution"]["path"]); u.atomic(new, m)
    counts = {"app/a.test.ts": 3, "app/b.test.ts": 1}; aliases = {"app/a.test.ts::fixed": "app/a.test.ts::restored title"}
    def call(files, ids):
        return u.compose(repo, old, new, files, e.tmp / "composed.json", expected_files=2, expected_positive=counts, identity_aliases=ids)
    for files, ids in ((["app/a.test.ts"], aliases), (m["files"], {}),
                       (m["files"], {"app/a.test.ts::fixed": "app/b.test.ts::other"}),
                       (m["files"], {"app/a.test.ts::fixed": "app/a.test.ts::kept"})):
        try: call(files, ids); raise AssertionError("missing allowlist/alias or collapsed identity accepted")
        except ValueError: pass
    meta = call(m["files"], aliases)
    check(meta["executed_files"] == 2 and meta["reused_files"] == 0 and meta["supplied_identity_aliases"] == aliases,
          "explicit all-file execution or reviewed alias provenance missing")


SCENARIOS = [sc_unit_content_test_only_full_census_provenance, sc_unit_content_refuses_partial_diagnostic_changed_inputs,
             sc_unit_content_normalized_full_requires_exact_per_file_proof, sc_unit_content_retains_known_nonpositive_and_collection_errors]
SCENARIOS += [sc_unit_content_explicit_allowlist_and_reviewed_identity_aliases]


def sc_unit_content_formal_runner_rejects_diagnostic_context(e):
    import argparse
    from unittest.mock import patch
    u, repo, git, old, new, compose = fixture(e)
    runner = e.mod("unit_content_runner"); m = u.read(new)
    job_path = Path(m["job"]["path"]); job = u.read(job_path)
    script = new.parent / "formal.sh"; script.write_text("formal test tier\n")
    log = new.parent / "job.log"; log.write_text("registered job active\n")
    job.update(script=str(script), log=str(log)); u.atomic(job_path, job)
    a = argparse.Namespace(job=job_path, gate=m["formal_gate"]["path"], repo=repo, gate_sha=m["sha"], sha=m["sha"],
                           workspace="app", changed_file=["app/a.test.ts"], label="actual-correction", identity_prefix="",
                           out=new.parent / "formal-manifest.json", timeout=10)
    env = {"DEBT_TURN_DIR": str(new.parent), "DEBT_ITEM": "final"}
    with patch.dict("os.environ", env):
        try: runner.run_corrected(a); raise AssertionError("diagnostic shell borrowed registered formal receipt")
        except ValueError: pass


SCENARIOS += [sc_unit_content_formal_runner_rejects_diagnostic_context]


def sc_unit_content_hoisted_vitest_formal_cli(e):
    """Actual CLI parser + subprocess execution; only host ownership is mocked."""
    import os
    import sys
    from unittest.mock import patch
    u, repo, git, old, new, compose = fixture(e)
    runner = e.mod("unit_content_runner"); m = u.read(new)
    turn = new.parent; job_path = Path(m["job"]["path"]); job = u.read(job_path)
    script = turn / "formal.sh"; script.write_text("formal tier\n")
    log = turn / "job.log"; log.write_text("registered active job\n")
    job.update(script=str(script), log=str(log)); u.atomic(job_path, job)
    # The root-hoisted install is the only launcher; workspace stays app/.
    exe = repo / "node_modules/.bin/vitest"; exe.parent.mkdir(parents=True)
    body = '''#!/usr/bin/env python3
import json,pathlib,sys
out=pathlib.Path(next(x.split('=',1)[1] for x in sys.argv if x.startswith('--outputFile=')))
cwd=pathlib.Path.cwd();(out.parent/'actual-cwd.txt').write_text(str(cwd))
rows=[{'fullName':x,'status':'passed'} for x in ['kept','fixed','new positive']]
out.write_text(json.dumps({'numTotalTests':3,'numPassedTests':3,'testResults':[{'name':str(cwd/'a.test.ts'),'status':'passed','message':'','assertionResults':rows}]}))
print('actual stub runner executed all three assertions')
'''
    exe.write_text(body); exe.chmod(0o755)
    real_check = subprocess.check_output; real_read = Path.read_text
    def host_check(cmd, *args, **kwargs):
        if cmd[0] == "systemctl": return f'Id={job["unit"]}\nLoadState=loaded\nActiveState=active\n'.encode()
        return real_check(cmd, *args, **kwargs)
    def host_read(path, *args, **kwargs):
        if str(path) == "/proc/self/cgroup": return f'0::/user.slice/{job["unit"]}\n'
        return real_read(path, *args, **kwargs)
    args = ["unit_content_runner.py", "run-corrected", "--repo", str(repo), "--sha", m["sha"], "--job", str(job_path),
            "--gate", m["formal_gate"]["path"], "--gate-sha", m["sha"], "--workspace", "app", "--label", "hoisted-formal",
            "--out", str(turn / "hoisted-manifest.json"), "--changed-file", "app/a.test.ts"]
    with patch.dict(os.environ, {"DEBT_TURN_DIR": str(turn), "DEBT_ITEM": "final"}), patch.object(sys, "argv", args), \
         patch.object(Path, "read_text", host_read), patch.object(subprocess, "check_output", host_check):
        check(runner.main() == 0, "formal CLI refused the actual root-hoisted Vitest launcher")
    check((turn / "actual-cwd.txt").read_text() == str(repo / "app"), "hoisted launcher changed the workspace cwd")
    check(u.validate_manifest(turn / "hoisted-manifest.json", repo)[0]["source"] == "live", "actual corrected execution not sealed live")
    # Workspace install takes precedence over the valid root launcher.
    local = repo / "app/node_modules/.bin/vitest"; local.parent.mkdir(parents=True); local.write_text(body); local.chmod(0o755)
    check(runner.vitest_executable(repo, "app") == local, "nearest workspace launcher lost precedence")
    local.unlink(); exe.unlink()
    outside = repo.parent / "node_modules/.bin/vitest"; outside.parent.mkdir(parents=True); outside.write_text(body); outside.chmod(0o755)
    for workspace in ("app", "../outside"):
        try: runner.vitest_executable(repo, workspace); raise AssertionError("outside/global fallback or workspace escape accepted")
        except ValueError: pass
    local.symlink_to(outside)
    try: runner.vitest_executable(repo, "app"); raise AssertionError("launcher symlink escaped explicit repository")
    except ValueError: pass
    local.unlink(); local.symlink_to(repo / "absent")
    try: runner.vitest_executable(repo, "app"); raise AssertionError("broken nearest launcher ignored")
    except ValueError: pass


SCENARIOS += [sc_unit_content_hoisted_vitest_formal_cli]
