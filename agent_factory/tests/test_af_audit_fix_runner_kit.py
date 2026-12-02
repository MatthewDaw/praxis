"""Unit tests of the runner template's reusable pieces (landing_gate, recheck_runner, fixture_kit) against a fake
project. The end-to-end scenarios run in the template's replay test (test_af_audit_fix_runner_template.py)."""
import importlib.util
import json
import sys
import time
from pathlib import Path

import pytest

from agent_factory.af_audit_fix import Audit

TEMPLATE = Path(__file__).resolve().parents[1] / "skills/af-audit-fix/references/durable-runner-template"
sys.path.insert(0, str(TEMPLATE))


def load(name):
    spec = importlib.util.spec_from_file_location(name, TEMPLATE / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


core, lg, rr, kit, fake = (load(n) for n in ("pipeline_core", "landing_gate", "recheck_runner", "fixture_kit", "fake_project"))


@pytest.fixture
def fp(tmp_path, monkeypatch):
    monkeypatch.setenv("AUDIT_MEM_AVAILABLE_MB", "20000")
    return fake.FakeProject(tmp_path, TEMPLATE)


def test_vitest_report_with_null_failure_messages_and_suite_errors(fp):
    g = lg.Gate(fp.root, fp.gate_cfg, fp.pipeline_cfg)
    pkg = fp.gate_cfg["packages"][0]
    wt = str(g.wt)
    data = {"testResults": [
        {"name": f"{wt}/apps/web/src/a.test.tsx", "status": "failed",
         "assertionResults": [{"fullName": "saves", "status": "failed", "failureMessages": [None], "location": {"line": 4}}]},
        {"name": f"{wt}/apps/web/src/b.test.tsx", "status": "failed", "message": "SyntaxError: bad import", "assertionResults": []}]}
    res = g.parse_report(data, pkg)
    assert res["tests"]["apps/web/src/a.test.tsx > saves"] == {"status": "failed", "file": "apps/web/src/a.test.tsx", "line": 4, "msg": ""}
    assert res["file_errors"] == {"apps/web/src/b.test.tsx": "SyntaxError: bad import"}
    data["testResults"][1]["message"] = "Error: JavaScript heap out of memory"
    with pytest.raises(lg.Infra):
        g.parse_report(data, pkg)


def test_changed_tests_by_added_lines_and_titles():
    res = {"tests": {"f > a": {"file": "f", "line": 1, "status": "passed"}, "f > b": {"file": "f", "line": 5, "status": "failed"},
                     "f > new title": {"file": "f", "line": 9, "status": "failed"}}}
    assert lg.Gate.changed_tests(res, ["f"], {"f": {6}}, ["new title"]) == ["f > b", "f > new title"]


def test_sql_destructive_allows_additive_and_refuses_the_rest():
    assert lg.sql_destructive("CREATE TABLE t (id int NOT NULL, team int REFERENCES x ON DELETE CASCADE);"
                              "ALTER TABLE teams ADD COLUMN note text;") == []
    bad = lg.sql_destructive("ALTER TABLE teams ADD COLUMN n int NOT NULL; UPDATE teams SET n = 1; DROP TABLE old;")
    assert any("NOT NULL" in b for b in bad) and "UPDATE (rewrites existing data)" in bad and "DROP" in bad


def test_review_prompt_carries_owner_rules_evidence_and_gate_facts(fp):
    g = lg.Gate(fp.root, fp.gate_cfg, fp.pipeline_cfg)
    hand = {"case": {"result": {"route": "/teams", "role": "admin", "expected": "saves"}},
            "owner_outdated_assertions": [{"file": "x.test.ts", "match": "toHaveValue('soccer')"}]}
    text = g.review_prompt({"recheck_evidence": {"passed": True}, "covers": ["item 1"]}, hand,
                           {"preexisting_failures": {"web": 2}}, "diff --git a b")
    for needle in ("last-write-wins on save", "file:line", '"route": "/teams"', "OWNER-SANCTIONED", "SCOPE DECLARED",
                   "preexisting_failures", "diff --git a b"):
        assert needle in text
    assert "{owner_rules}" not in text


def test_slot_conflicts_keep_shared_and_unknown_packages_apart(fp):
    g = lg.Gate(fp.root, fp.gate_cfg, fp.pipeline_cfg)
    assert not g.conflicts(["apps/web"], ["apps/api"])
    assert g.conflicts(["apps/web"], ["apps/web"]) and g.conflicts([], ["apps/api"]) and g.conflicts(["packages/ui"], ["apps/api"])


def test_recheck_batch_threshold_holds_then_releases(fp):
    r = rr.Runner(fp.root, {**fp.recheck_setup(), "batch": {"min": 3, "max": 2, "wait_s": 100}}, fp.pipeline_cfg)
    now = time.time()
    r.p.set_recheck("A", state="landed", landed_ts=now - 10)
    assert r.due_batch(now) == []
    assert r.due_batch(now + 95) == ["A"]          # the oldest waited wait_s
    r.p.set_recheck("B", state="landed", landed_ts=now - 5)
    r.p.set_recheck("C", state="landed", landed_ts=now - 1)
    assert r.due_batch(now) == ["A", "B"]          # threshold reached, capped at max


def test_fixture_kit_readiness_is_accepted_by_the_praxis_gate(tmp_path):
    spec = importlib.util.spec_from_file_location("af_audit_fix_tests", Path(__file__).with_name("test_af_audit_fix.py"))
    tests_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tests_mod)
    MemoryPraxis = tests_mod.MemoryPraxis
    cfg = {"identities": {"admin": {"probe": "true", "revision": "r1"}},
           "bundles": {"teams": {"provisioner": "true", "probe": "true", "revision": "r1", "notes": "kit/FIXTURES.md#teams"},
                       "payments": {"missing": "no sandbox", "affected_case_ids": ["B"]}},
           "smoke": [{"role": "admin", "route": "/teams", "cmd": "true"}]}
    record, errors = kit.Kit(tmp_path, cfg, lane=5, origin="http://127.0.0.1:20050").readiness()
    assert errors == []
    a = Audit("sports", "run-k", MemoryPraxis())
    a.init({"scenarios": [{"id": "A", "title": "Create team", "role": "admin"}, {"id": "B", "title": "Pay", "role": "admin"}]},
           "https://example.test", "sha1", require_readiness=True)
    assert a.record_readiness(json.loads(json.dumps(record)))["gaps"] == {"payments": ["B"]}
