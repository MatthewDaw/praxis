#!/usr/bin/env python3
"""Seal actual full contract inventory evidence; inherited finding MULTISET only."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import subprocess
import xml.etree.ElementTree as ET

import junit_pair as J

EXPECTED = {
    "the committed proofs cover every candidate and agree with the repo-wide search": "deep-equal",
    "the CLI exits 0 on the committed proofs and 1 when a candidate has no proof": "strictly equal",
}


def read(path): return json.loads(Path(path).read_text())
def require(ok, why):
    if not ok: raise ValueError(why)
def digest(path): return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def inventory(value):
    require(isinstance(value, dict) and set(value) == {"problems", "lines"}, "unknown full-checker JSON schema")
    require(all(isinstance(value[k], list) and all(isinstance(s, str) and s and s.strip() == s for s in value[k]) for k in value), "malformed checker census")
    entities = {}
    pattern = r"^([A-Za-z0-9_.-]+): (\d+) live site\(s\); proof kept (\d+), moved (\d+), deleted (\d+); (not yet droppable|zero live sites)$"
    for line in value["lines"]:
        m = re.fullmatch(pattern, line)
        require(m is not None and m[1] not in entities, "missing/duplicate/unknown candidate coverage line")
        require((int(m[2]) > 0) == (m[6] == "not yet droppable"), "drop disposition disagrees with live census")
        entities[m[1]] = line
    require(entities, "empty candidate coverage")
    require(all(p.split(": ", 1)[0] in entities and ": " in p for p in value["problems"]), "problem outside covered candidate catalog")
    return Counter(value["problems"]), entities


def multiset_subset(base, candidate):
    b, be = inventory(base); c, ce = inventory(candidate)
    require(set(be) == set(ce), "candidate entity coverage changed")
    added = c - b
    require(not added, "new or duplicate-excess finding: " + repr(dict(added)))
    return {"base_findings": sum(b.values()), "candidate_findings": sum(c.values()), "candidate_entities": sorted(ce),
            "removed_findings": dict(b-c), "new_findings": [], "all_candidate_occurrences_in_base": True}


def guard(path, project, expected_cases):
    cases, failures, report_hash = J.census(path, project)
    require(len(cases) == expected_cases and len(failures) == len(EXPECTED), "guard assertion/positive census changed")
    require({k[1] for k in failures} == set(EXPECTED), "unexpected guard failure identities")
    xml = ET.parse(path).getroot()
    for case in xml.findall(".//testcase"):
        failure = case.find("failure")
        if failure is None: continue
        name = case.get("name"); text = failure.text or ""; message = failure.get("message", "")
        require(failure.get("type") == "testCodeFailure" and "ERR_ASSERTION" in text
                and EXPECTED[name] in message and "AssertionError" in text,
                "inventory assertion replaced by unknown failure/error")
    return set(cases), {k for k, v in cases.items() if v["status"] == "passed"}, report_hash


def seal(base_json, candidate_json, *, base_guard, candidate_guard, candidate_cli, base_cli=None,
         base_project, candidate_project, base_sha, candidate_sha, expected_base=None, expected_cases=7,
         checker="scripts/contract-proof-check.ts", guard_test="scripts/contract-proof-check.test.ts", execution=None):
    bp, br = J.root_identity(base_project, base_sha); cp, cr = J.root_identity(candidate_project, candidate_sha)
    require(br == cr and bp != cp, "different project scope")
    for rel in (checker, guard_test):
        require(not Path(rel).is_absolute() and ".." not in Path(rel).parts, "invalid checker source path")
        require((bp/rel).read_bytes() == (cp/rel).read_bytes(), "checker or assertions changed")
    base = read(base_json); candidate = read(candidate_json)
    result = multiset_subset(base, candidate)
    require(type(expected_base) is int and result["base_findings"] == expected_base, "baseline full finding census mismatch")
    bk, bpos, bh = guard(base_guard, bp, expected_cases); ck, cpos, ch = guard(candidate_guard, cp, expected_cases)
    require(bk == ck and bpos == cpos and len(cpos) == expected_cases - len(EXPECTED), "missing/skipped/changed positive guard cases")
    cli = Path(candidate_cli).read_text()
    # These are actual checker CLI logs: preserve every occurrence, not contains().
    printed_reports = [(candidate, cli)]
    if base_cli: printed_reports.append((base, Path(base_cli).read_text()))
    for report, text in printed_reports:
        printed = Counter(line[2:] for line in text.splitlines() if line.startswith("  "))
        require(printed == Counter(report["problems"]), "CLI finding occurrences differ from fresh full JSON")
        require(f'contract:proof-check: {len(report["problems"])} problem(s):' in text, "CLI failure count missing")
    require(execution, "actual fresh execution receipt required")
    rows = read(execution)
    require(isinstance(rows, list), "unknown execution receipt schema")
    for name, path, project, rc in (("contract-proof-candidate-json", candidate_json, cp, 0),
                                    ("contract-proof-base-json", base_json, bp, 0),
                                    ("contract-proof-cli", candidate_cli, cp, int(bool(candidate["problems"])))):
        found = [r for r in rows if r.get("name") == name]
        require(len(found) == 1 and Path(found[0].get("log", "")).resolve() == Path(path).resolve()
                and Path(found[0].get("cwd", "")).resolve() == project and found[0].get("rc") == rc,
                "missing/unknown actual JSON/CLI execution")
        command = found[0].get("command", [])
        require(command and command[0] == "node" and
                ((name == "contract-proof-cli" and command[1:] == [checker]) or
                 (name != "contract-proof-cli" and len(command) == 4 and command[1:3] == ["--input-type=module", "-e"]
                  and "checkProofs(process.cwd())" in command[3])), "unexpected checker execution command")
    result.update(complete=True, verdict="inherited-subset", source="actual-retained-execution", base_sha=base_sha,
                  candidate_sha=candidate_sha, actual_guard_cases=expected_cases, actual_positive_cases=len(cpos),
                  candidate_cli_rc=int(bool(candidate["problems"])), base_cli_rc=int(bool(base["problems"])),
                  note="Full checker remains nonzero for inherited findings; this is not a clean catalog or a message/title waiver.",
                  base_cli_evidence="retained direct CLI" if base_cli else "retained base JUnit CLI exit1 assertion; not newly executed",
                  artifacts={str(p): digest(p) for p in (base_json,candidate_json,base_guard,candidate_guard,base_cli,candidate_cli,execution) if p})
    return result


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for flag in ("base-json","candidate-json","base-guard","candidate-guard","candidate-cli",
                 "base-project","candidate-project","base-sha","candidate-sha","execution","out"):
        p.add_argument("--"+flag,required=True)
    p.add_argument("--base-cli");p.add_argument("--expected-base",type=int,required=True);p.add_argument("--expected-cases",type=int,default=7)
    a=p.parse_args();kwargs=vars(a);out=kwargs.pop("out");base=kwargs.pop("base_json");candidate=kwargs.pop("candidate_json")
    try: result=seal(base,candidate,**kwargs);rc=0
    except (ValueError,KeyError,TypeError,OSError,ET.ParseError,subprocess.SubprocessError) as exc:
        result=dict(complete=False,verdict="hold",reason=str(exc));rc=1
    Path(out).write_text(json.dumps(result,indent=2)+"\n");print(json.dumps(result));return rc


if __name__=="__main__":raise SystemExit(main())
