#!/usr/bin/env python3
"""Compose formal unit evidence across one explicitly authorized test-only correction.

This is content reuse, never a new execution of unchanged tests or a replay.
The formal runner supplies source-bound execution manifests; diagnostics cannot
be promoted by this module. All referenced artifacts are reread and hashed.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import tempfile


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read(path):
    return json.loads(Path(path).read_text())


def require(ok, why):
    if not ok:
        raise ValueError(why)


def artifact(path):
    p = Path(path).resolve()
    data = p.read_bytes()
    require(bool(data), "empty evidence artifact")
    return {"path": str(p), "sha256": digest(data)}


def checked_artifact(row):
    require(isinstance(row, dict) and isinstance(row.get("path"), str), "missing artifact identity")
    require(artifact(row["path"]) == row, "evidence artifact changed")
    return Path(row["path"])


def git(repo, *args):
    return subprocess.check_output(["git", "-C", str(repo), *args], stderr=subprocess.PIPE).decode().strip()


def relative(value):
    require(isinstance(value, str) and value and "\\" not in value, "invalid relative file")
    p = PurePosixPath(value)
    require(not p.is_absolute() and str(p) == value and ".." not in p.parts, "invalid relative file")
    return value


def tracked(repo, sha):
    require(bool(re.fullmatch(r"[0-9a-f]{40}", sha or "")), "source must be a full commit SHA")
    require(git(repo, "rev-parse", sha + "^{commit}") == sha, "source commit mismatch")
    raw = subprocess.check_output(["git", "-C", str(repo), "ls-tree", "-rz", "--full-tree", sha])
    out = {}
    for row in raw.split(b"\0"):
        if row:
            mode, kind, rest = row.decode().split(" ", 2)
            oid, name = rest.split("\t", 1)
            require(kind == "blob", "submodules are not supported by content reuse")
            out[relative(name)] = {"mode": mode, "blob": oid}
    return out


def canonical_file(name, workspace, report_root):
    require(isinstance(name, str), "missing report file name")
    if Path(name).is_absolute():
        try:
            name = Path(name).relative_to(Path(report_root)).as_posix()
        except ValueError:
            raise ValueError("report file outside recorded source root")
    elif not name.startswith(workspace + "/"):
        name = workspace + "/" + name
    return relative(name)


def census(report, workspace, report_root, *, allow_nonpositive=False):
    """Retained Vitest raw JSON: one actual nonempty assertion census per file."""
    require(isinstance(report, dict) and isinstance(report.get("testResults"), list), "retained raw unit report required")
    require(not report.get("errors") and not report.get("unhandledErrors")
            and report.get("numRuntimeErrorTestSuites", 0) == 0, "runner errors in report")
    out = {}
    for suite in report["testResults"]:
        name = canonical_file(suite.get("name"), workspace, report_root)
        require(name not in out, "duplicate report file")
        assertions = suite.get("assertionResults")
        require(isinstance(assertions, list), "unknown assertion census")
        if not assertions:
            require(allow_nonpositive and suite.get("status") == "failed" and isinstance(suite.get("message"), str)
                    and suite["message"], "empty or uncollected file without actual retained collection error")
            out[name] = {name + "::(file failed to collect)": "failed"}
            continue
        require(suite.get("status") in ("passed", "failed") and not suite.get("message"), "file collection/runner error")
        results = {}
        for row in assertions:
            title = row.get("fullName") or row.get("title")
            status = row.get("status")
            require(isinstance(title, str) and title and "::" not in name, "missing test identity")
            require(status in ("passed", "failed", "pending", "skipped", "todo", "disabled"), "unknown/interrupted test status")
            key = name + "::" + title
            require(key not in results or results[key] == status, "conflicting duplicate assertion identity")
            results[key] = status
        require(allow_nonpositive or "passed" in results.values(), "file has no actual positive assertions")
        if suite["status"] == "failed":
            require("failed" in results.values(), "runner failed without assertion failure")
        out[name] = results
    require(out, "empty unit report")
    require(report.get("numTotalTests") == sum(len(s.get("assertionResults", [])) for s in report["testResults"]), "raw assertion total mismatch")
    require(report.get("numPassedTests") == sum(a.get("status") == "passed" for s in report["testResults"] for a in s.get("assertionResults", [])), "raw positive total mismatch")
    return out


def atomic(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(value, f, indent=1)
            f.write("\n"); f.flush(); os.fsync(f.fileno())
        os.replace(tmp, path)
        fd = os.open(path.parent, os.O_RDONLY)
        try: os.fsync(fd)
        finally: os.close(fd)
    finally:
        if os.path.exists(tmp): os.unlink(tmp)


def validate_manifest(path, repo, *, allow_nonpositive=False):
    m = read(path)
    require(m.get("schema") == 1 and m.get("kind") == "vitest" and m.get("tier") == "unit"
            and m.get("formal") is True and m.get("complete") is True and m.get("source") in ("live", "cache", "mixed")
            and m.get("source_clean") is True, "manifest is not complete formal live unit evidence")
    sha = m.get("sha"); objects = tracked(repo, sha)
    workspace = relative(m.get("workspace"))
    files = m.get("files")
    require(isinstance(files, list) and files and len(files) == len(set(files)), "missing/duplicate file inventory")
    require(all(relative(f) in objects and f.startswith(workspace + "/") for f in files), "inventory not in committed workspace")
    require(isinstance(m.get("environment"), dict) and m["environment"], "missing environment identity")
    require(isinstance(m.get("harness"), dict) and m["harness"], "missing harness identity")
    require(all(isinstance(v, str) and re.fullmatch(r"[a-f0-9]{64}", v) for v in m["harness"].values()), "invalid harness digest")
    for key in ("report", "inventory", "job", "source_receipt", "execution", "formal_gate"):
        checked_artifact(m.get(key))
    job = read(m["job"]["path"])
    require(job.get("unit") == m.get("unit") and isinstance(job.get("unit"), str)
            and job["unit"].endswith(".service") and job.get("turn_dir"), "unregistered formal unit")
    turn = Path(job["turn_dir"]).resolve()
    for key in ("report", "inventory", "source_receipt", "execution"):
        require(Path(m[key]["path"]).is_relative_to(turn), "formal artifact outside registered turn")
    require(Path(m["source_receipt"]["path"]).read_text().strip() == sha, "formal source receipt mismatch")
    execution = read(m["execution"]["path"])
    gate = read(m["formal_gate"]["path"])
    require(gate.get("tier") == "unit" and gate.get("tree") == git(repo, "rev-parse", m["gate_source_sha"] + "^{tree}"), "formal gate/source mismatch")
    require(execution.get("formal_gate") == m["formal_gate"], "execution not bound to formal tier")
    for key in ("driver", "runner_log"):
        if execution.get(key): checked_artifact(execution[key])
    require(execution.get("sha") == sha and execution.get("unit") == job["unit"]
            and execution.get("tier") == "unit" and execution.get("formal") is True
            and execution.get("report_sha256") == m["report"]["sha256"]
            and execution.get("environment") == m["environment"] and execution.get("harness") == m["harness"]
            and execution.get("source_clean_before") is True and execution.get("source_clean_after") is True
            and type(execution.get("returncode")) is int and execution["returncode"] in (0, 1), "execution provenance mismatch")
    inventory = read(m["inventory"]["path"])
    require(isinstance(inventory, list), "invalid discovery inventory")
    discovered = [canonical_file(row if isinstance(row, str) else row["file"], workspace, m["report_root"]) for row in inventory]
    require(len(discovered) == len(set(discovered)) and set(discovered) == set(files), "discovery inventory mismatch")
    report = read(m["report"]["path"])
    if "testResults" in report:
        rows = census(report, workspace, m["report_root"], allow_nonpositive=allow_nonpositive)
    else:
        # A normalized full base run may have deleted its transient raw reporter.
        # Every retained exact-source per-file cache record must substantiate it.
        metadata = read(checked_artifact(m.get("metadata")))
        require(metadata.get("complete") is True and metadata.get("sha") == sha
                and metadata.get("kind") == "vitest" and metadata.get("specs") == len(files)
                and not metadata.get("runner_error") and not metadata.get("unreported_files"), "incomplete normalized full receipt")
        entries = m.get("cache_entries")
        require(isinstance(entries, list) and len(entries) == len(files), "missing per-file cache proof")
        rows = {}
        for entry in entries:
            cache = read(checked_artifact(entry))
            spec = relative(cache.get("spec"))
            f = workspace + "/" + spec
            content = subprocess.check_output(["git", "-C", str(repo), "show", sha + ":" + f])
            require(f in files and f not in rows and cache.get("sha") == sha and cache.get("kind") == "vitest"
                    and cache.get("workspace") == m.get("cache_workspace") and cache.get("fp") == metadata.get("fingerprint")
                    and cache.get("spec_sha") == digest(content), "cache source/content/config mismatch")
            results = cache.get("results")
            require(isinstance(results, dict) and results and (allow_nonpositive or "passed" in results.values())
                    and all(k.startswith(m["cache_workspace"] + "/" + spec + "::")
                            and v in ("passed", "failed", "skipped", "pending", "todo", "disabled")
                            and (allow_nonpositive or "(file failed to collect)" not in k) for k, v in results.items()), "empty/nonpositive/error cache file")
            rows[f] = {workspace + "/" + k[len(m["cache_workspace"]) + 1:]: v for k, v in results.items()}
        require(report == {k[len(workspace) - len(m["cache_workspace"]):]: v for rs in rows.values() for k, v in rs.items()},
                "normalized report differs from exact per-file proof")
    require(set(rows) == set(files), "raw report did not execute entire declared file inventory")
    if m.get("normalized"):
        normalized = checked_artifact(m["normalized"])
        require(read(normalized) == {k: v for rs in rows.values() for k, v in rs.items()}, "raw/normalized census mismatch")
    return m, objects, rows


def compose(repo, original, corrected, changed_file, out, *, expected_files, expected_positive, identity_aliases=None):
    """Validate everything before publishing; manifests come from the normal formal runner."""
    out = Path(out)
    protected = {Path(original).resolve(), Path(corrected).resolve()}
    def protect(value):
        if isinstance(value, dict):
            if "path" in value and "sha256" in value: protected.add(Path(value["path"]).resolve())
            for child in value.values(): protect(child)
        elif isinstance(value, list):
            for child in value: protect(child)
    try:
        protect(read(original)); protect(read(corrected))
        old, old_objects, old_rows = validate_manifest(original, repo, allow_nonpositive=True)
        new, new_objects, new_rows = validate_manifest(corrected, repo)
        require(out.resolve() not in protected and Path(str(out) + ".meta.json").resolve() not in protected
                and not out.resolve().is_relative_to(Path(repo).resolve()), "output would mutate source or retained input evidence")
        require(new["source"] == "live", "corrected file must execute live in its formal tier")
        changed_files = [changed_file] if isinstance(changed_file, str) else changed_file
        require(isinstance(changed_files, list) and changed_files and len(changed_files) == len(set(changed_files)), "explicit unique test allowlist required")
        changed_files = [relative(f) for f in changed_files]
        require(all(re.search(r"\.(?:test|spec)\.[cm]?[jt]sx?$", f) for f in changed_files), "only explicit test files may change")
        require(old["sha"] != new["sha"], "test correction did not change source")
        changed = {f for f in set(old_objects) | set(new_objects) if old_objects.get(f) != new_objects.get(f)}
        require(changed == set(changed_files) and all(f in old_objects and f in new_objects for f in changed_files),
                "source diff is not exactly the authorized existing test allowlist")
        require(all(old_objects[f]["mode"] == new_objects[f]["mode"] == "100644" for f in changed_files), "test file mode changed")
        require(git(repo, "rev-parse", "HEAD") == new["sha"] and not git(repo, "status", "--porcelain", "--untracked-files=normal"), "new source is not clean exact HEAD")
        require(old["workspace"] == new["workspace"] and old["environment"] == new["environment"] and old["harness"] == new["harness"], "workspace/config/lock/environment changed")
        require(type(expected_files) is int and expected_files >= 2 and len(old_rows) == expected_files, "original full file count mismatch")
        require(set(new_rows) == set(changed_files) and set(changed_files) <= set(old_rows), "corrected report does not exactly cover test allowlist")
        counts = {changed_files[0]: expected_positive} if type(expected_positive) is int and len(changed_files) == 1 else expected_positive
        require(isinstance(counts, dict) and set(counts) == set(changed_files), "explicit per-file positive counts required")
        require(all(type(counts[f]) is int and counts[f] > 0 and len(new_rows[f]) == counts[f]
                    and set(new_rows[f].values()) == {"passed"} for f in changed_files)
                and read(new["execution"]["path"])["returncode"] == 0, "corrected files lack exact required positive execution")
        # Every old identity in the corrected file must remain, including its failures.
        supplied_aliases = identity_aliases or {}
        require(isinstance(supplied_aliases, dict) and all(isinstance(k, str) and isinstance(v, str) for k, v in supplied_aliases.items()), "invalid explicit identity aliases")
        prefix = old.get("identity_prefix", "")
        aliases = {((prefix + k) if prefix and not k.startswith(prefix) else k):
                   ((prefix + v) if prefix and not v.startswith(prefix) else v) for k, v in supplied_aliases.items()}
        require(isinstance(aliases, dict) and len(set(aliases.values())) == len(aliases), "identity aliases must be one-to-one")
        old_changed = {k for f in changed_files for k in old_rows[f]}
        fresh = {k: v for f in changed_files for k, v in new_rows[f].items()}
        require(all(k in old_changed and v in fresh and k.split("::")[0] == v.split("::")[0] for k, v in aliases.items()), "identity alias outside executed changed file")
        mapped = {aliases.get(k, k) for k in old_changed}
        require(len(mapped) == len(old_changed) and mapped <= set(fresh), "corrected tests removed or collapsed original identities")
        result = {k: v for f, rows in old_rows.items() if f not in changed_files for k, v in rows.items()}
        result.update(fresh)
        # Keep the comparator's original project-relative identities.
        require(isinstance(prefix, str) and (not prefix or workspace_prefix(old["workspace"], prefix)), "invalid identity prefix")
        if prefix:
            result = {k[len(prefix):]: v for k, v in result.items()}
        provenance = {f: {"source": "live" if f in changed_files else "content-reused",
                          "sha": new["sha"] if f in changed_files else old["sha"],
                          "blob": new_objects[f]["blob"], "report": new["report"] if f in changed_files else old["report"],
                          "positive_ids": sorted(k for k, v in (new_rows[f] if f in changed_files else old_rows[f]).items() if v == "passed")}
                      for f in sorted(old_rows)}
        meta = {"complete": True, "source": "content-reused", "sha": new["sha"], "original_sha": old["sha"],
                "kind": "vitest", "specs": expected_files, "reused_files": expected_files - len(changed_files), "executed_files": len(changed_files),
                "changed_files": changed_files, "identity_aliases": aliases, "supplied_identity_aliases": supplied_aliases,
                "original_manifest": artifact(original), "corrected_manifest": artifact(corrected),
                "environment_authority": old.get("environment_authority", "recorded execution environment"),
                "original_failures": {k: v for rows in old_rows.values() for k, v in rows.items() if v == "failed"},
                "files": provenance, "results_sha256": digest((json.dumps(result, indent=1) + "\n").encode()),
                "nonpositive_files": {f: rows for f, rows in old_rows.items() if "passed" not in rows.values()},
                "file_errors": {f: rows for f, rows in old_rows.items() if any("::(file failed to collect)" in k for k in rows)},
                "note": "Unchanged content evidence retains original source/report identity; not newly executed and never a live paired replay."}
        raw_original = read(old["report"]["path"])
        if "testResults" in raw_original:
            meta["original_file_errors"] = {canonical_file(s["name"], old["workspace"], old["report_root"]): s["message"]
                                            for s in raw_original["testResults"] if not s.get("assertionResults") and s.get("message")}
            meta["original_raw_assertions"] = raw_original["numTotalTests"]
            meta["original_duplicate_occurrences"] = {}
            for s in raw_original["testResults"]:
                names = [a.get("fullName") or a.get("title") for a in s.get("assertionResults", [])]
                duplicates = {name: names.count(name) for name in set(names) if names.count(name) > 1}
                if duplicates:
                    meta["original_duplicate_occurrences"][canonical_file(s["name"], old["workspace"], old["report_root"])] = duplicates
        # Revalidate byte identities immediately before publication.
        require(validate_manifest(original, repo, allow_nonpositive=True)[0] == old and validate_manifest(corrected, repo)[0] == new, "inputs drifted during composition")
        require(git(repo, "rev-parse", "HEAD") == new["sha"] and not git(repo, "status", "--porcelain", "--untracked-files=normal"), "source drifted before publication")
        atomic(str(out) + ".meta.json", {"complete": False, "source": "pending"})
        atomic(out, result)
        atomic(str(out) + ".meta.json", meta)
        return meta
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError) as exc:
        # Never poison a caller's original input when its output aliases evidence.
        if out.resolve() not in protected and Path(str(out) + ".meta.json").resolve() not in protected and not out.resolve().is_relative_to(Path(repo).resolve()):
            atomic(str(out) + ".meta.json", {"complete": False, "source": "invalid", "note": str(exc)})
            atomic(out, {"(report errors)": "error"})
        raise ValueError(str(exc)) from exc


def workspace_prefix(workspace, prefix):
    return prefix.endswith("/") and workspace.startswith(prefix) and not prefix.startswith("/") and ".." not in prefix.split("/")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for flag in ("repo", "original", "corrected", "out"):
        p.add_argument("--" + flag, required=True)
    p.add_argument("--expected-files", required=True, type=int)
    p.add_argument("--changed-file", required=True, nargs="+")
    p.add_argument("--expected-positive", type=int)
    p.add_argument("--positive-counts", help="JSON file mapping every changed repository-relative path to its required positive count")
    p.add_argument("--identity-aliases", help="explicit reviewed old-ID to new-ID JSON mapping; no fuzzy inference")
    a = p.parse_args()
    try:
        meta = compose(a.repo, a.original, a.corrected, a.changed_file, a.out,
                       expected_files=a.expected_files, expected_positive=read(a.positive_counts) if a.positive_counts else a.expected_positive,
                       identity_aliases=read(a.identity_aliases) if a.identity_aliases else None)
        print(json.dumps({k: meta[k] for k in ("complete", "source", "sha", "reused_files", "executed_files")}))
        return 0
    except ValueError as exc:
        print("unit-content: HOLD " + str(exc)); return 1


if __name__ == "__main__":
    raise SystemExit(main())
