import copy
import hashlib

import pytest

from agent_factory.af_audit_fix import Audit


_ARTIFACT = {}


@pytest.fixture(autouse=True)
def retained_evidence(tmp_path):
    path = tmp_path / "team.png"
    path.write_bytes(b"actual browser screenshot bytes")
    _ARTIFACT.clear()
    _ARTIFACT.update(uri=path.as_uri(), sha256=hashlib.sha256(path.read_bytes()).hexdigest())


class MemoryPraxis:
    def __init__(self):
        self.rows = {}
        self.next_id = 0

    def ensure_space(self, *args, **kwargs):
        pass

    def facts_by(self, category, meta, state, space, snapshot):
        return copy.deepcopy([r for (s, n, _), r in self.rows.items() if s == space and n == snapshot
                              and all(r['meta'].get(k) == v for k, v in meta.items())])

    def _request(self, method, path, body, space, snapshot):
        assert method == 'POST' and path in ('/insights', '/insights/batch')
        assert body['raw'] is True  # no semantic dedup of similarly named distinct cases
        self.calls = getattr(self, 'calls', []) + [path]
        for item in body['insights'] if path == '/insights/batch' else [body]:
            self.next_id += 1
            row = {'id': str(self.next_id), 'meta': copy.deepcopy(item['meta'])}
            self.rows[(space, snapshot, row['id'])] = row
        return {'id': str(self.next_id)}

    def patch_meta(self, cid, data, space, snapshot):
        self.rows[(space, snapshot, cid)]['meta'].update(copy.deepcopy(data))


def evidence(status='passed', build='sha1'):
    return {'status': status, 'build': build, 'role': 'admin', 'route': '/teams',
            'steps': ['Click add team', 'Enter a name', 'Save', 'Reload'],
            'expected': 'Team persists', 'actual': 'Team persists' if status == 'passed' else 'Save returns 500',
            'evidence': [copy.deepcopy(_ARTIFACT)],
            'viewport': '1280x720', 'console': [], 'network': [], 'cleanup': 'No mutations',
            **({'blocker': 'Missing payment sandbox'} if status == 'blocked' else {})}


@pytest.fixture
def audit():
    a = Audit('sports', 'run-1', MemoryPraxis())
    a.init({'scenarios': [{'id': 'A', 'title': 'Create team'}, {'id': 'B', 'title': 'Read team'}]},
           'https://example.test', 'sha1')
    return a


def freeze(a):
    a.advance({'observed_build': 'sha1', 'discovery_reconciled': True, 'discovery_evidence': 'trace:index'})


def deploy(a):
    a.advance({'observed_build': 'sha1', 'fixes': {'A': {'commit': 'sha2', 'validation': 'test:regression'}}})
    a.advance({'observed_build': 'sha1', 'deployment': {'target': 'https://example.test', 'build': 'sha2',
                'healthy': True, 'migrations_verified': True, 'evidence': 'release:sha2'}})


def test_no_page_load_pass_or_incomplete_freeze(audit):
    with pytest.raises(ValueError, match='unexecuted'):
        freeze(audit)
    bad = evidence()
    bad.pop('steps')
    with pytest.raises(ValueError, match='steps'):
        audit.record('A', bad)
    assert audit.status()['counts']['not_run'] == 2


def test_build_drift_and_evidence_hash_required(audit):
    with pytest.raises(ValueError, match='drift'):
        audit.record('A', evidence(build='other'))
    bad = evidence()
    bad['evidence'][0]['sha256'] = 'fake'
    with pytest.raises(ValueError, match='SHA256'):
        audit.record('A', bad)


def test_frozen_failures_and_deployment_gate(audit):
    audit.record('A', evidence('failed'))
    audit.record('B', evidence())
    freeze(audit)
    assert audit.status()['failed_ids'] == ['A']
    with pytest.raises(ValueError, match='only writable'):
        audit.record('A', evidence())
    with pytest.raises(ValueError, match='every frozen failure'):
        audit.advance({'observed_build': 'sha1', 'fixes': {}})
    deploy(audit)
    with pytest.raises(ValueError, match='frozen initial failures'):
        audit.record('B', evidence(build='sha2'))
    audit.record('A', evidence('failed', 'sha2'))
    with pytest.raises(ValueError, match='must pass'):
        audit.advance({'observed_build': 'sha2', 'cleanup_verified': True, 'cleanup_evidence': 'cleanup:all', 'open_work': []})
    with pytest.raises(ValueError, match='rerun_reason'):
        audit.record('A', evidence(build='sha2'))
    audit.record('A', {**evidence(build='sha2'), 'rerun_reason': 'Repeat after correcting the fixture'})
    audit.advance({'observed_build': 'sha2', 'cleanup_verified': True, 'cleanup_evidence': 'cleanup:all', 'open_work': []})
    assert audit.status()['phase'] == 'complete'
    assert audit.one('case:A')['meta']['initial']['status'] == 'failed'
    assert len(audit.one('case:A')['meta']['reaudit_attempts']) == 2


def test_blocked_never_green_and_partial_completion(audit):
    audit.record('A', evidence('failed'))
    audit.record('B', evidence('blocked'))
    freeze(audit)
    deploy(audit)
    audit.record('A', evidence(build='sha2'))
    audit.advance({'observed_build': 'sha2', 'cleanup_verified': True, 'cleanup_evidence': 'cleanup:all', 'open_work': []})
    assert audit.status()['phase'] == 'partial'
    assert not audit.status()['full_coverage']
    assert audit.status()['counts']['blocked'] == 1


def test_isolated_run_scope_and_retry_init(audit):
    other = Audit('foreign', 'run-1', audit.client)
    with pytest.raises(ValueError, match='found 0'):
        other.status()
    status = audit.init({'scenarios': [{'id': 'A', 'title': 'Create team'}, {'id': 'B', 'title': 'Read team'}]},
                       'https://example.test', 'sha1')
    assert status['counts']['not_run'] == 2
    with pytest.raises(ValueError, match='different inventory'):
        audit.init({'scenarios': [{'id': 'C'}]}, 'https://example.test', 'sha1')


def test_discovered_cases_freeze_and_credential_rejection(audit):
    audit.add_case({'id': 'C', 'title': 'Newly discovered control', 'discovered_control': 'New control', 'behavior_id': 'new-control', 'role': 'admin', 'sport': 'n/a', 'viewport': '1280x720'})
    bad = evidence()
    bad['actual'] = 'password=DoNotUpload123'
    with pytest.raises(ValueError, match='credentials'):
        audit.record('A', bad)
    for case in ['A', 'B', 'C']:
        audit.record(case, {**evidence(), **({'sport': 'n/a'} if case == 'C' else {})})
    freeze(audit)
    with pytest.raises(ValueError, match='frozen'):
        audit.add_case({'id': 'D'})


def test_cleanup_and_healthy_migrations_required(audit):
    audit.record('A', evidence('failed'))
    audit.record('B', evidence())
    freeze(audit)
    audit.advance({'observed_build': 'sha1', 'fixes': {'A': {'commit': 'sha2', 'validation': 'test'}}})
    with pytest.raises(ValueError, match='migration'):
        audit.advance({'observed_build': 'sha1', 'deployment': {'build': 'sha2', 'healthy': True,
                                                             'target': 'https://example.test'}})


def test_failed_reaudit_returns_to_fix_and_neighbors_cannot_hide_failures(audit):
    audit.record('A', evidence('failed'))
    audit.record('B', evidence())
    freeze(audit)
    deploy(audit)
    audit.add_case({'id': 'NEIGHBOR', 'regression_for': 'A', 'title': 'List teams still works'})
    with pytest.raises(ValueError, match='cannot replace'):
        audit.add_case({'id': 'A', 'regression_for': 'A'})
    audit.record('A', evidence('failed', 'sha2'))
    audit.record('NEIGHBOR', evidence(build='sha2'))
    audit.advance({'observed_build': 'sha2', 'retry_fixes': True})
    assert audit.status()['phase'] == 'fix'
    audit.advance({'observed_build': 'sha2', 'fixes': {'A': {'commit': 'sha3', 'validation': 'test:retry'}}})
    audit.advance({'observed_build': 'sha2', 'deployment': {'target': 'https://example.test', 'build': 'sha3',
                  'healthy': True, 'migrations_verified': True, 'evidence': 'release:sha3'}})
    audit.record('A', evidence(build='sha3'))
    with pytest.raises(ValueError, match='adjacent'):
        audit.advance({'observed_build': 'sha3', 'cleanup_verified': True, 'cleanup_evidence': 'cleanup:all', 'open_work': []})
    audit.record('NEIGHBOR', evidence(build='sha3'))
    audit.advance({'observed_build': 'sha3', 'cleanup_verified': True, 'cleanup_evidence': 'cleanup:all', 'open_work': []})
    assert audit.status()['phase'] == 'complete'
    assert audit.one('run')['meta']['failed_ids'] == ['A']
    assert audit.one('run')['meta']['deployment_history'][0]['build'] == 'sha2'


def test_wrong_origin_and_expanded_role_sport_viewport_rejected(audit):
    audit.add_case({'id': 'TUPLE', 'parent_id': 'A', 'behavior_id': 'create-team', 'required_role': 'official', 'required_sport': 'basketball',
                    'required_viewport': '1280x720'})
    wrong = evidence()
    wrong['route'] = 'https://unrelated.example/teams'
    with pytest.raises(ValueError, match='origin'):
        audit.record('A', wrong)
    with pytest.raises(ValueError, match='role'):
        audit.record('TUPLE', evidence())
    wrong = evidence()
    wrong['role'] = 'official'
    wrong['sport'] = 'baseball'
    with pytest.raises(ValueError, match='sport'):
        audit.record('TUPLE', wrong)
    wrong['sport'] = 'basketball'
    wrong['viewport'] = '320x480'
    with pytest.raises(ValueError, match='viewport'):
        audit.record('TUPLE', wrong)
    wrong['viewport'] = '1280x720'
    audit.record('TUPLE', wrong)


def test_evidence_bytes_exist_and_hash_matches(audit, tmp_path):
    wrong = evidence()
    wrong['evidence'][0]['uri'] = (tmp_path / 'nonexistent.png').as_uri()
    with pytest.raises(ValueError, match='does not exist'):
        audit.record('A', wrong)
    wrong = evidence()
    wrong['evidence'][0]['sha256'] = 'b' * 64
    with pytest.raises(ValueError, match='mismatch'):
        audit.record('A', wrong)
    wrong = evidence()
    wrong['evidence'][0]['uri'] = 'https://example.test/evidence.png'
    with pytest.raises(ValueError, match='evidence_path'):
        audit.record('A', wrong)
    wrong['evidence'][0]['evidence_path'] = str(tmp_path / 'bytes.png')
    (tmp_path / 'bytes.png').write_bytes(b'actual browser screenshot bytes')
    audit.record('A', wrong)


def test_report_contains_reaudit_deployment_and_cleanup(audit):
    audit.record('A', evidence('failed'))
    audit.record('B', evidence())
    freeze(audit)
    deploy(audit)
    audit.add_case({'id': 'NEIGHBOR', 'regression_for': 'A', 'title': 'List teams'})
    audit.record('A', evidence(build='sha2'))
    audit.record('NEIGHBOR', evidence(build='sha2'))
    audit.advance({'observed_build': 'sha2', 'cleanup_verified': True, 'cleanup_evidence': 'cleanup:all', 'open_work': []})
    report = audit.report()
    assert 'Re-audit attempt 1: passed' in report
    assert 'Adjacent regression for: A' in report
    assert 'release:sha2' in report
    assert 'cleanup:all' in report
    assert _ARTIFACT['sha256'] in report

def test_reuse_and_partial_inventory_coverage(audit):
    case = dict(id="C", parent_id="A", behavior_id="create-team", role="admin",
                sport="n/a", viewport="1280x720")
    audit.add_case(case)
    with pytest.raises(ValueError, match="reuse C"):
        audit.add_case({**case, "id": "D", "behavior_id": " Create-team "})
    assert not audit.check("C")["reuse"]
    audit.record("C", {**evidence(), "sport": "n/a"})
    assert audit.check("C")["reuse"]
    assert audit.check("A")["linked_evidence"][0]["case_id"] == "C"
    assert audit.status()["inventory_counts"] == dict(untouched=1, partial=1, blocked=0, passed=0, failed=0)
    with pytest.raises(ValueError, match="unexecuted"):
        freeze(audit)


def test_provisioning_cannot_freeze_stale_identity_blocks(audit):
    audit.record('A', evidence('blocked'))
    audit.record('B', evidence())
    audit.patch(audit.one('run'), {'identity_prerequisite': {'status': 'available', 'revision': 'fixture2',
                                                          'affected_original_ids': ['A']}})
    with pytest.raises(ValueError, match='reconsider previously blocked'):
        freeze(audit)
    # A real newly observed external prerequisite can remain partial after rechecking.
    renewed = evidence('blocked')
    renewed['prerequisite_revision'] = 'fixture2'
    renewed['blocking_prerequisites'] = ['controlled-inbox']
    renewed['blocker'] = 'Sign-in works; controlled reset inbox not configured'
    audit.record('A', renewed)
    freeze(audit)
    assert audit.status()['phase'] == 'fix'


def test_external_dependency_change_prevents_freezing_unchanged_blocker(audit):
    from agent_factory.af_audit_fix import digest
    old = evidence('blocked')
    old.update(prerequisite_revision='fixture2', blocking_prerequisites=['controlled-inbox'])
    audit.record('A', old)
    audit.record('B', evidence())
    audit.patch(audit.one('run'), {'identity_prerequisite': {
        'status': 'available', 'revision': 'fixture2', 'affected_original_ids': ['A'],
        'external_deferred': {'A': {'result_fingerprint': digest(old),
                                   'dependency_fingerprint': digest({'controlled-inbox': {'status': 'missing'}})}}},
        'audit_prerequisites': {'controlled-inbox': {'status': 'available'}}})
    with pytest.raises(ValueError, match='prerequisite changes'):
        freeze(audit)
    new = evidence('blocked')
    new.update(prerequisite_revision='fixture2', blocking_prerequisites=['controlled-inbox'],
               actual='New issued reset link works, outbound inbox delivery still unverified')
    audit.record('A', new)
    freeze(audit)


def test_batch_check_reuses_one_status_snapshot(audit, monkeypatch):
    status = audit.status()
    reads = []
    def read():
        reads.append(True)
        return status
    monkeypatch.setattr(audit, "status", read)
    checks = audit.check_many(["B", "A"])
    assert [c["case_id"] for c in checks] == ["B", "A"]
    assert len(reads) == 1


def test_receipt_avoids_full_status_read_after_record(audit, monkeypatch):
    monkeypatch.setattr(audit, 'status', lambda: pytest.fail("unexpected inventory read"))
    result = evidence()
    receipt = audit.record("A", result, receipt=True)
    assert receipt == {"case_id": "A", "phase": "audit", "build": "sha1", "status": "passed"}
    assert audit.record("A", result, receipt=True) == receipt


def test_sweep_replay_scope_and_close_first(audit, tmp_path):
    import json
    from agent_factory.af_audit_queue import audit_queue, next_visits
    path = tmp_path / "sweep.json"
    action = dict(id="save", caseId="A", action="save", expected="saved", actual="saved", verified=True,
                  equivalentRoles=["coach"], equivalenceBasis="same scoped display")
    report = dict(origin="https://example.test", build="sha1", role="admin", sport="soccer", viewport="desktop",
                  fixtureState="owned", batchStartedAt=1, browserStartedAt=2, elapsedMs=3,
                  visits=[dict(path="/teams", actions=[action])], remaining={"A": ["reload"]})
    path.write_text(json.dumps(report))
    with pytest.raises(ValueError, match="shared checks"):
        audit.record_sweep(path)
    action["permissionBoundary"] = False
    path.write_text(json.dumps(report))
    for _ in range(2):
        audit.record_sweep(path)
    status = audit.status()
    assert len(status["sweeps"]) == 1
    status["cases"][0]["scenario"].update(roles=["coach", "outsider"], route="/teams")
    q = audit_queue(status)
    first = next_visits(status, q)[0]
    assert first["close_first"] == ["A"]
    assert [x["role"] for x in first["case_focus"]["A"]["verified_checks"]] == ["coach"]
    assert q["progress"]["completed"] == 0


def test_record_batch_validates_all_verdicts_before_writing(audit):
    a = {"case_id": "A", "result": evidence()}
    b = {"case_id": "B", "result": evidence(build="wrong-build")}
    with pytest.raises(ValueError, match="drift"):
        audit.record_batch([a, b])
    assert audit.status()["counts"]["not_run"] == 2
    b["result"]["build"] = "sha1"
    assert audit.record_batch([a, b]) == audit.record_batch([a, b])
    assert audit.status()["counts"]["passed"] == 2


def test_smoke_results_do_not_close_original_scenarios(audit):
    result = {"case_id": "A", "result": evidence()}
    assert audit.record_smoke([result]) == audit.record_smoke([result])
    status = audit.status()
    assert status["smoke"]["A"]["result"]["status"] == "passed"
    assert status["inventory_counts"]["passed"] == 0
    with pytest.raises(ValueError, match="unexecuted"):
        freeze(audit)
    audit.record("B", evidence())
    from agent_factory.af_audit_queue import audit_queue
    assert audit_queue(audit.status())["smoke_progress"] == {
        "total": 2, "passed": 1, "failed": 0, "blocked": 0, "reused_full": 1, "pending": 0,
    }


def test_blocked_smoke_can_be_retried_after_a_fixture_change(audit):
    from agent_factory.af_audit_queue import audit_queue

    audit.record_smoke([{"case_id": "A", "result": evidence("blocked")}])
    with pytest.raises(ValueError, match="already recorded"):
        audit.record_smoke([{"case_id": "A", "result": evidence()}])
    audit.patch(audit.one("run"), {"smoke_retries": {"A": "Owned fixture is ready"}})
    assert audit_queue(audit.status())["smoke_progress"]["pending"] == 2
    audit.record_smoke([{"case_id": "A", "result": evidence()}])
    smoke = audit.status()["smoke"]["A"]
    assert smoke["result"]["status"] == "passed"
    assert smoke["prior_attempts"][0]["result"]["status"] == "blocked"


DONE = {'observed_build': 'sha2', 'cleanup_verified': True, 'cleanup_evidence': 'cleanup:all', 'open_work': []}


def test_completion_guard_refuses_open_work(audit):
    audit.record('A', evidence('failed'))
    audit.record('B', evidence())
    freeze(audit)
    deploy(audit)
    audit.record('A', evidence(build='sha2'))
    with pytest.raises(ValueError, match='completion guard'):
        audit.advance({**DONE, 'open_work': ['lease C-1 running']})
    with pytest.raises(ValueError, match='completion guard'):
        audit.advance({k: v for k, v in DONE.items() if k != 'open_work'})
    audit.advance(DONE)
    assert audit.status()['phase'] == 'complete'


def test_cannot_reproduce_counts_as_passed_and_needs_no_fix(audit):
    audit.record('A', evidence('failed'))
    audit.record('B', evidence())
    freeze(audit)
    with pytest.raises(ValueError, match='what was tried'):
        audit.resolve('A', {'kind': 'cannot_reproduce'})
    with pytest.raises(ValueError, match='frozen failure'):
        audit.resolve('B', {'kind': 'cannot_reproduce', 'attempt': 'x', 'build': 'sha1'})
    out = audit.resolve('A', {'kind': 'cannot_reproduce', 'attempt': 'Saved a team twice in a browser; it persisted', 'build': 'sha1'})
    assert out['settlement'] == 'cannot_reproduce'
    audit.advance({'observed_build': 'sha1', 'fixes': {}})   # nothing open, nothing to fix
    audit.advance({'observed_build': 'sha1', 'deployment': {'target': 'https://example.test', 'build': 'sha2',
                   'healthy': True, 'migrations_verified': True, 'evidence': 'release:sha2'}})
    audit.advance(DONE)
    status = audit.status()
    assert status['phase'] == 'complete'
    assert audit.one('run')['meta']['closed_cannot_reproduce'] == ['A']
    assert 'Closed: could not reproduce' in audit.report()


def test_failure_after_cannot_reproduce_reopens_the_case(audit):
    audit.record('A', evidence('failed'))
    audit.record('B', evidence())
    freeze(audit)
    deploy(audit)
    audit.resolve('A', {'kind': 'cannot_reproduce', 'attempt': 'tried', 'build': 'sha2'})
    audit.record('A', evidence('failed', 'sha2'))
    assert audit.status()['settlements']['A'] == 'open'
    with pytest.raises(ValueError, match='A is open'):
        audit.advance(DONE)


def test_owner_accepted_closes_as_passed_by_decision_and_shows_separately(audit):
    audit.record('A', evidence('failed'))
    audit.record('B', evidence())
    freeze(audit)
    with pytest.raises(ValueError, match='decision text'):
        audit.resolve('A', {'kind': 'owner_accepted', 'date': '2026-12-01'})
    with pytest.raises(ValueError, match='decision date'):
        audit.resolve('A', {'kind': 'owner_accepted', 'decision': 'Reset links stay single-use', 'date': 'yesterday'})
    out = audit.resolve('A', {'kind': 'owner_accepted', 'date': '2026-12-01',
                              'decision': "Reset links stay single-use; the two-tab step doesn't apply"})
    assert out['settlement'] == 'owner_accepted'
    assert audit.status()['owner_accepted'] == {'A': {'decision': "Reset links stay single-use; the two-tab step doesn't apply",
                                                      'date': '2026-12-01'}}
    audit.advance({'observed_build': 'sha1', 'fixes': {}})
    audit.advance({'observed_build': 'sha1', 'deployment': {'target': 'https://example.test', 'build': 'sha2',
                   'healthy': True, 'migrations_verified': True, 'evidence': 'release:sha2'}})
    audit.advance(DONE)
    run = audit.one('run')['meta']
    assert run['phase'] == 'complete' and run['accepted_by_owner']['A']['date'] == '2026-12-01'
    assert run['closed_cannot_reproduce'] == [] and run['owner_questions'] == {}
    report = audit.report()
    assert 'Passed by owner decision' in report and "two-tab step doesn't apply" in report


def test_owner_question_only_through_the_convergence_rule(audit):
    audit.record('A', evidence('failed'))
    audit.record('B', evidence())
    freeze(audit)
    deploy(audit)
    with pytest.raises(ValueError, match='convergence rule'):
        audit.resolve('A', {'kind': 'owner_question', 'question': 'Which is right?',
                            'failures': ['reviewer: test asserts a helper (attempt 1)', 'typecheck failed in apps/web']})
    audit.resolve('A', {'kind': 'owner_question', 'question': 'Should the page keep the old layout?',
                        'failures': ['reviewer: page still shows 3 rows (attempt 1 of 2)', 'reviewer: page still shows 4 rows (attempt 2 of 2)']})
    assert audit.status()['completion_blockers'] == []
    audit.advance(DONE)
    assert audit.status()['phase'] == 'partial'
    assert 'Should the page keep the old layout?' in audit.report()


def test_reopen_after_owner_answer_requires_a_fix(audit):
    audit.record('A', evidence('failed'))
    audit.record('B', evidence())
    freeze(audit)
    audit.resolve('A', {'kind': 'owner_question', 'question': 'Q?', 'failures': ['same reason 1', 'same reason 2']})
    audit.resolve('A', {'kind': 'reopen', 'owner_answer': 'Keep the new layout'})
    with pytest.raises(ValueError, match='still open'):
        audit.advance({'observed_build': 'sha1', 'fixes': {}})
    history = audit.one('case:A')['meta']['resolution_history']
    assert history[-1]['owner_answer'] == 'Keep the new layout'


def test_pass_carries_across_deployments_and_untouched_neighbors_carry(audit):
    audit.add_case({'id': 'C', 'title': 'Other', 'discovered_control': 'c', 'behavior_id': 'c', 'role': 'admin', 'sport': 'n/a', 'viewport': '1280x720'})
    audit.record('A', evidence('failed'))
    audit.record('B', evidence('failed'))
    audit.record('C', {**evidence(), 'sport': 'n/a'})
    freeze(audit)
    audit.advance({'observed_build': 'sha1', 'fixes': {'A': {'commit': 'a', 'validation': 't'}, 'B': {'commit': 'b', 'validation': 't'}}})
    audit.advance({'observed_build': 'sha1', 'deployment': {'target': 'https://example.test', 'build': 'sha2',
                   'healthy': True, 'migrations_verified': True, 'evidence': 'release:sha2'}})
    audit.add_case({'id': 'NA', 'regression_for': 'A', 'title': 'guards A'})
    audit.record('A', evidence(build='sha2'))
    audit.record('NA', evidence(build='sha2'))
    audit.record('B', evidence('failed', 'sha2'))
    audit.advance({'observed_build': 'sha2', 'retry_fixes': True})
    audit.advance({'observed_build': 'sha2', 'fixes': {'B': {'commit': 'b2', 'validation': 't'}}})   # A already passed: not re-fixed
    audit.advance({'observed_build': 'sha2', 'deployment': {'target': 'https://example.test', 'build': 'sha3',
                   'healthy': True, 'migrations_verified': True, 'evidence': 'release:sha3'}})
    audit.record('B', evidence(build='sha3'))
    # A passed on sha2 and NA guards A, which this round did not touch: both carry
    audit.advance({**DONE, 'observed_build': 'sha3'})
    assert audit.status()['phase'] == 'complete'


def test_readiness_gate_blocks_discovery_until_phase0(tmp_path):
    a = Audit('sports', 'run-r', MemoryPraxis())
    a.init({'scenarios': [{'id': 'A', 'roles': ['admin', 'coach']}, {'id': 'B', 'role': 'coach'}]},
           'https://example.test', 'sha1', require_readiness=True)
    with pytest.raises(ValueError, match='Phase 0'):
        a.record('A', evidence())
    ready = {'identities': {'admin': {'probe': 'ok', 'revision': 'r1'}, 'coach': {'probe': 'ok', 'revision': 'r1'}},
             'fixture_bundles': {'teams': {'status': 'ready', 'provisioner': 'kit/fixture-tool.mjs team', 'probe': 'kit/probe.mjs teams',
                                           'revision': 'r1', 'notes': 'kit/FIXTURES.md#teams'},
                                 'payments': {'status': 'missing', 'reason': 'no sandbox key', 'affected_case_ids': ['B']}},
             'stacks': ['http://127.0.0.1:5291'],
             'smoke': [{'role': 'admin', 'route': '/teams', 'status': 'passed'}]}
    with pytest.raises(ValueError, match='roles: coach'):
        a.record_readiness(ready)
    ready['smoke'].append({'role': 'coach', 'route': '/home', 'status': 'passed'})
    del ready['identities']['coach']
    with pytest.raises(ValueError, match='no seeded identity for roles: coach'):
        a.record_readiness(ready)
    ready['identities']['coach'] = {'probe': 'ok', 'revision': 'r1'}
    assert a.record_readiness(ready)['gaps'] == {'payments': ['B']}
    a.record('A', evidence())


def test_init_registers_cases_in_bulk_and_resumes():
    client = MemoryPraxis()
    a = Audit('sports', 'run-bulk', client)
    scenarios = [{'id': f'C{i}'} for i in range(250)]
    a.init({'scenarios': scenarios}, 'https://example.test', 'sha1')
    assert client.calls.count('/insights/batch') == 3 and client.calls.count('/insights') == 1
    a.init({'scenarios': scenarios}, 'https://example.test', 'sha1')   # interrupted-init retry writes nothing new
    assert client.calls.count('/insights/batch') == 3
    assert a.status()['counts']['not_run'] == 250
