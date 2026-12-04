#!/usr/bin/env python3
"""Compare retained paired JUnit evidence, normalizing only verified project roots."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import xml.etree.ElementTree as ET


def require(ok, why):
    if not ok: raise ValueError(why)


def root_identity(project, sha):
    project = Path(project).resolve()
    require(project.is_dir() and re.fullmatch(r"[a-f0-9]{40}", sha or ""), "explicit project root and full source SHA required")
    def git(*args):
        return subprocess.check_output(["git", "-C", str(project), *args], stderr=subprocess.PIPE).decode().strip()
    top = Path(git("rev-parse", "--show-toplevel")).resolve()
    require(git("rev-parse", "HEAD") == sha and not git("status", "--porcelain", "--untracked-files=normal"), "project source is not clean exact SHA")
    return project, project.relative_to(top).as_posix()


def normalize(text, root):
    # Preserve URI spelling, stack indentation, file/line/code and every message
    # byte. A substring in another path or a sibling root is never normalized.
    pattern = r"(?:(?<=file://)|(?<![A-Za-z0-9_./-]))" + re.escape(str(root)) + r"(?=$|[/\s:)'\"\]}<])"
    return re.sub(pattern, "<PROJECT>", text or "")


def census(path, root):
    data = Path(path).read_bytes()
    require(data and b"<!DOCTYPE" not in data.upper() and b"<!ENTITY" not in data.upper(), "unsafe/empty XML")
    document = ET.fromstring(data)
    require(document.tag in ("testsuites", "testsuite"), "unknown JUnit document")
    require(not document.findall(".//error"), "runner error is not inherited assertion evidence")
    cases = {}; failures = {}; positives = 0
    for node in document.iter():
        require(node.tag in ("testsuites", "testsuite", "testcase", "failure", "error", "skipped", "system-out", "system-err", "properties", "property"), "unknown runner element")
        if node.tag in ("failure", "error"):
            require(any(node in list(c) for c in document.findall(".//testcase")), "runner error outside a testcase")
        if node.tag in ("testsuites", "testsuite"):
            descendants = node.findall(".//testcase")
            for field, actual in (("tests", len(descendants)), ("errors", len(node.findall(".//testcase/error"))),
                                  ("failures", len(node.findall(".//testcase/failure"))), ("skipped", 0)):
                if field in node.attrib: require(int(node.attrib[field]) == actual, "inconsistent runner count: " + field)
        if node.tag in ("system-err", "system-out") and node.text:
            require(any(node in list(c) for c in document.findall(".//testcase")), "unknown runner output outside testcase")
    for case in document.findall(".//testcase"):
        require(case.get("name"), "missing test identity")
        key = (case.get("classname", ""), case.get("name"))
        require(key not in cases, "duplicate test identity")
        require(case.find("skipped") is None and case.get("status", "") not in ("skipped", "disabled", "pending"), "skipped paired evidence")
        children = list(case)
        bad = [c for c in children if c.tag in ("failure", "error")]
        require(len(bad) <= 1, "ambiguous testcase failures")
        attrs = {k: normalize(v, root) for k, v in case.attrib.items() if k != "time"}
        detail = []
        for child in children:
            require(child.tag in ("failure", "error", "system-out", "system-err"), "unknown testcase element")
            require(not list(child), "unknown nested failure structure")
            detail.append((child.tag, {k: normalize(v, root) for k, v in child.attrib.items()}, normalize(child.text, root)))
        row = {"attributes": attrs, "details": detail, "status": "failed" if bad else "passed"}
        cases[key] = row
        if bad:
            require(bad[0].text or bad[0].get("message"), "unknown empty failure")
            failures[key] = row
        else: positives += 1
    require(cases and positives, "no actual positive testcase census")
    return cases, failures, hashlib.sha256(data).hexdigest()


def compare(base, candidate, *, base_project, candidate_project, base_sha, candidate_sha):
    bp, brel = root_identity(base_project, base_sha); cp, crel = root_identity(candidate_project, candidate_sha)
    require(brel == crel and bp != cp, "paired project roots must be distinct with the same repository-relative location")
    b, bf, bh = census(base, bp); c, cf, ch = census(candidate, cp)
    require(set(b) == set(c), "paired testcase identities missing or added")
    for key in b:
        require(b[key]["attributes"] == c[key]["attributes"], "testcase attributes changed: " + repr(key))
        require(b[key] == c[key], "testcase outcome/message/type/file/line/code changed: " + repr(key))
    return {"complete": True, "equivalent": True, "tests": len(c), "inherited_failures": len(cf),
            "base_sha": base_sha, "candidate_sha": candidate_sha, "base_project": str(bp), "candidate_project": str(cp),
            "base_report_sha256": bh, "candidate_report_sha256": ch,
            "normalization": "Only declared verified absolute project roots on path component boundaries; all stack/message/type/relative location bytes retained."}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for key in ("base", "candidate", "base-project", "candidate-project", "base-sha", "candidate-sha"):
        p.add_argument("--" + key, required=True)
    p.add_argument("--out")
    a = p.parse_args()
    try:
        result = compare(a.base, a.candidate, base_project=a.base_project, candidate_project=a.candidate_project,
                         base_sha=a.base_sha, candidate_sha=a.candidate_sha)
        rc = 0
    except (ValueError, OSError, ET.ParseError, subprocess.SubprocessError) as exc:
        result = {"complete": False, "equivalent": False, "reason": str(exc)}; rc = 1
    if a.out: Path(a.out).write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result)); return rc


if __name__ == "__main__": raise SystemExit(main())
