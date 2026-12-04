"""Isolated aggregate preparation may overlap a frozen sweep; publication may not.

Pure policy for a project's normal serialized integration controller. Callers
verify producer receipts and exact source, own the publication locks, reread
these facts under those locks, and use the existing landing transaction/CAS.
No service, source, queue, pin, window, budget or verdict is changed here.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import uuid
from pathlib import Path
import time


def _sha(value):
    return isinstance(value, str) and re.fullmatch(r"[a-f0-9]{40}", value) is not None


def preparation_admission(items, producers, *, census_known, early_snapshot=None, failed_snapshot=None, transition_ids=("final-gate", "merge-landing")):
    """Return blockers before isolated preparation, without waiting for a sweep.

    verified_source_sha/production_ready are authoritative receipt-validator
    outputs, never model declarations. Final state, live sweep windows and
    foreign publication holds deliberately do not gate isolated preparation.
    """
    blockers = []
    if census_known is not True or not isinstance(items, dict) or not isinstance(producers, list) or not producers:
        return ["producer/transition census unknown"]
    if not verified_early_snapshot(early_snapshot) and not verified_failed_preparation(failed_snapshot):
        for key in transition_ids:
            if not isinstance(items.get(key), dict) or items[key].get("status") != "done":
                blockers.append("waiting final transition: " + key)
    required = set()
    for producer in producers:
        if not isinstance(producer, dict):
            blockers.append("producer proof malformed")
            continue
        sha = producer.get("source_sha")
        ids = producer.get("required_ids")
        catalog, executed = producer.get("obligation_catalog"), producer.get("verified_obligations")
        if (not isinstance(catalog, list) or not catalog or not isinstance(executed, list)
                or any(not isinstance(x, str) or not x for x in catalog + executed)
                or len(catalog) != len(set(catalog)) or len(executed) != len(set(executed))
                or set(catalog) != set(executed)):
            blockers.append("required obligation census incomplete")
        if (not _sha(sha) or producer.get("verified_source_sha") != sha or producer.get("source_dirty") is not False
                or producer.get("production_ready") is not True or producer.get("positive_characterization") is not True
                or producer.get("producer_state") != "inactive" or producer.get("live_jobs") != []
                or producer.get("census_known") is not True):
            blockers.append("producer is not exact-source ready")
        if not isinstance(ids, list) or not ids or any(not isinstance(x, str) or not x for x in ids):
            blockers.append("required-family census malformed")
        elif len(ids) != len(set(ids)) or required.intersection(ids):
            blockers.append("required-family ownership duplicated")
        else:
            required.update(ids)
    return blockers


def verify_union_coverage(required_ids, coverage, unit_selection, browser_selection):
    """Coverage manifest for one final-area gate union; no receipt is inferred."""
    if (not isinstance(required_ids, list) or not required_ids or len(required_ids) != len(set(required_ids))
            or not isinstance(coverage, dict) or set(coverage) != set(required_ids)):
        raise ValueError("final union required-family census differs")
    def valid_selection(value):
        return isinstance(value, list) and bool(value) and all(isinstance(x, str) and x for x in value)
    if not valid_selection(unit_selection) or not valid_selection(browser_selection):
        raise ValueError("final union selection malformed")
    for family, row in coverage.items():
        if (not isinstance(row, dict) or not valid_selection(row.get("unit_specs")) or not valid_selection(row.get("browser_specs"))
                or not set(row["unit_specs"]).issubset(unit_selection)
                or not set(row["browser_specs"]).issubset(browser_selection)):
            raise ValueError("final union omitted critical selectors: " + family)
    return True


def publication_boundary_ready(final_state, windows, *, census_known):
    """Only a known empty live-window map in fix phase is a safe boundary."""
    return (census_known is True and isinstance(final_state, dict) and final_state.get("phase") == "fix"
            and isinstance(windows, dict) and not any(windows.values()))


def publication_plan(final_state, windows, *, census_known, owner_unit, expected_owner_unit, owner_state,
                     aggregate_sha, aggregate_verified, expected_tip, observed_tip, owner_pause,
                     current_hold_bytes=None, prior_receipt=None, final_transition_closed=None, repair_publication=None, stamp):
    """Plan a 300s owned hold only at the actual gated publication boundary.

    Caller holds final/landing/queue locks, supplies freshly observed facts, then
    persists receipt + hold atomically before the normal landing-tip CAS. An
    unexpected CAS or ownership change aborts publication. Keeping this pure
    makes waiting incapable of modifying a foreign hold or the frozen sweep.
    """
    if (not isinstance(owner_unit, str) or not owner_unit.endswith(".service") or owner_unit != expected_owner_unit
            or owner_state != "active" or owner_pause is not False
            or not _sha(aggregate_sha) or aggregate_verified is not True
            or not _sha(expected_tip) or not _sha(observed_tip)):
        raise ValueError("publication identity/source/authorization unknown")
    if final_transition_closed is not True and not verified_failed_publication(repair_publication, aggregate_sha, expected_tip):
        return {"status": "waiting-full-final-closure"}
    if observed_tip != expected_tip:
        raise ValueError("landing tip changed; rebuild/re-gate aggregate before publication")
    if not publication_boundary_ready(final_state, windows, census_known=census_known):
        return {"status": "waiting-boundary"}
    if not isinstance(stamp, (int, float)) or not math.isfinite(stamp):
        raise ValueError("publication clock unknown")
    if current_hold_bytes is not None and not isinstance(current_hold_bytes, bytes):
        raise ValueError("original hold must be retained as exact bytes")
    old = json.loads(current_hold_bytes) if current_hold_bytes is not None else {}
    if not isinstance(old, dict):
        raise ValueError("publication hold malformed")
    until = float(old.get("until") or 0)
    if not math.isfinite(until):
        raise ValueError("publication hold expiry unknown")
    prior = prior_receipt or {}
    if not isinstance(prior, dict) or prior.get("token") and prior.get("owner_unit") != owner_unit:
        raise ValueError("publication receipt owner differs")
    ours = bool(prior.get("token")) and old.get("token") == prior["token"] and old.get("owner_unit") == owner_unit
    if until > stamp and not ours:
        return {"status": "waiting-foreign-hold"}
    token = prior["token"] if ours else uuid.uuid4().hex
    receipt = dict(prior) if ours else {"token": token, "owner_unit": owner_unit, "approved_ts": stamp,
                                      "prior_hold_bytes": current_hold_bytes.decode() if current_hold_bytes is not None else None,
                                      "prior_hold_sha256": hashlib.sha256(current_hold_bytes).hexdigest() if current_hold_bytes is not None else None}
    return {"status": "ready", "expected_tip": expected_tip, "aggregate_sha": aggregate_sha, "receipt": receipt,
            "hold": {"until": stamp + 300, "why": "gated aggregate ready for publication", "owner_unit": owner_unit, "token": token}}


def startup_rollback_safe(owner_state, own_jobs):
    """A failed client response cannot revoke active/unknown host ownership."""
    return owner_state == "inactive" and isinstance(own_jobs, list) and not own_jobs


def verified_early_snapshot(facts):
    """Only authoritative read_published_preparation outputs admit isolation."""
    return (isinstance(facts, dict) and facts.get('validated') is True and _sha(facts.get('sha'))
            and facts.get('verified_source_sha') == facts['sha'] and facts.get('parent_state') == 'active'
            and facts.get('source_clean') is True and facts.get('published_ancestor') is True
            and facts.get('cheap_tiers_passed') is True and facts.get('required_queue_bound') is True
            and facts.get('registered_parent') is True and facts.get('publication_receipt_bound') is True
            and facts.get('allows_publication') is False)


def read_published_preparation(root, unit_state):
    """Read-only adapter reuses configured early_audit's actual source validator.

    No marker or model declaration alone is proof. The normal caller serializes
    admission and revalidates producer readiness separately. No pipeline files,
    live windows, queue rows or holds are changed here.
    """
    import early_audit as E
    root = Path(root); cfg = E.config(root)
    marker = root/'shared/early-audit-overlap.json'; data = E.validate(root, E.read(marker), source=True)
    td = Path(data['turn_dir']).resolve(); items = E.read(root/cfg['campaign_dir']/'state.json')['items']
    final = items.get('final-gate', {})
    owned = {str(Path(turn['dir']).resolve()) for turn in final.get('turns', [])}
    if final.get('gate_wait', {}).get('dir'): owned.add(str(Path(final['gate_wait']['dir']).resolve()))
    if str(td) not in owned: raise ValueError('early final turn ownership unknown')
    jobs = [E.read(path) for path in (td/'jobs').glob('*.json')]
    jobs = [job for job in jobs if job.get('unit') == data['parent_unit'] and Path(job.get('turn_dir','')).resolve() == td]
    if len(jobs) != 1 or unit_state(data['parent_unit']) != 'active': raise ValueError('early final parent inactive/unregistered/unknown')
    row = E.obligation(root, data['sha'])
    if row.get('sha') != data['sha'] or row.get('unit') != data['parent_unit'] or Path(row.get('helper_dir','')).resolve() != td:
        raise ValueError('required early final queue source/owner differs')
    receipt_path = td/'early-publication-receipt.json'; receipt = E.read(receipt_path); stamp = receipt.get('ts')
    if (receipt.get('sha') != data['sha'] or receipt.get('pending_full_gate') is not True
            or receipt.get('queue_id') != row['id'] or not _sha(receipt.get('old_landing')) or not _sha(receipt.get('old_debt_main'))
            or not isinstance(stamp,(int,float)) or not math.isfinite(stamp) or not 0 < stamp <= time.time()+5
            or stamp < data.get('created_ts',0) or not set(cfg['publication_locks']).issubset(receipt.get('locks',[]))):
        raise ValueError('early source-bound locked publication receipt invalid')
    return dict(validated=True,sha=data['sha'],verified_source_sha=data['sha'],parent_unit=data['parent_unit'],parent_state='active',
                source_clean=True,published_ancestor=True,cheap_tiers_passed=True,required_queue_bound=True,registered_parent=True,
                publication_receipt_bound=True,allows_publication=False,marker_sha256=hashlib.sha256(marker.read_bytes()).hexdigest(),
                publication_receipt_sha256=hashlib.sha256(receipt_path.read_bytes()).hexdigest())


def verified_failed_publication(facts, aggregate_sha, expected_tip):
    """Only the fresh sealed-reader output can replace a failed-final dependency.

    Call read_failed_publication under the existing publication locks; never build
    these authority facts from model declarations or source-summary booleans.
    This grants repair publication, never global completion.
    """
    return (isinstance(facts, dict) and facts.get('validated') is True
            and facts.get('aggregate_sha') == aggregate_sha and facts.get('publication_base_sha') == expected_tip
            and _sha(facts.get('old_sha')) and facts['old_sha'] != aggregate_sha
            and facts.get('full_final_pending') is True and facts.get('old_row_retained') is True
            and facts.get('required_replacement') is True and facts.get('old_native_lineage_verified') is True
            and isinstance(facts.get('failed_ids'), list) and bool(facts['failed_ids'])
            and len(facts['failed_ids']) == len(set(facts['failed_ids']))
            and isinstance(facts.get('expected_cases'), int) and facts['expected_cases'] >= len(facts['failed_ids'])
            and re.fullmatch(r'[a-f0-9]{64}', facts.get('transition_sha256', '')) is not None)


def read_failed_publication(root, run, unit_state):
    """Re-read native lineage, all idle owners, exact gates/CAS and durable queue."""
    import final_repair as R
    root, run = Path(root).resolve(), Path(run).resolve()
    request = R.read(run/'approved-request.json');ref = request['failed_final_repair_transition']
    if not R.publication_ready(root, run, unit_state):
        raise ValueError('sealed failed-final publication proof refused')
    path, _ = R.artifact(root, ref)
    d, old, new, failed, expected = R.validate(root, path, run, publication=True, state=unit_state)
    return dict(validated=True,aggregate_sha=d['aggregate_sha'],publication_base_sha=d['publication_base_sha'],
                old_sha=d['old_sha'],full_final_pending=True,old_row_retained=old.get('status')!='done',
                required_replacement=new.get('required') is True,old_native_lineage_verified=True,
                failed_ids=failed,expected_cases=len(expected),transition_sha256=ref['sha256'])


def read_failed_preparation(root, unit_state):
    """Complete failed native census admits isolation; no queue or source writes."""
    import final_repair as R
    return dict(R.preparation_ready(root, unit_state), validated=True)


def corrected_full_final_closed(root, unit_state):
    """Strict global transition still needs actual replacement full PASS and merge."""
    try:
        import final_repair as R
        root = Path(root);cfg = R.configuration(root)
        items = R.read(root/cfg['campaign_dir']/'state.json')['items']
        if not all(items.get(k,{}).get('status')=='done' for k in ('final-gate','merge-landing')):
            return False
        rows = R.queue(root);old = [r for r in rows.values() if r.get('repair_transition')]
        return bool(old) and all(R.retained_obligation_closed(root, row, state=unit_state) for row in old)
    except (OSError,ValueError,KeyError,TypeError):
        return False


def verified_failed_preparation(facts):
    """Actual sealed old census admits isolation without claiming a positive."""
    return (isinstance(facts, dict) and facts.get('validated') is True
            and facts.get('kind') == 'completed-failed-final-isolation' and _sha(facts.get('sha'))
            and facts.get('allows_publication') is False and facts.get('full_final_pending') is True
            and isinstance(facts.get('failed_test_ids'), list) and bool(facts['failed_test_ids'])
            and len(facts['failed_test_ids']) == len(set(facts['failed_test_ids']))
            and isinstance(facts.get('expected_cases'), int) and facts['expected_cases'] >= len(facts['failed_test_ids'])
            and re.fullmatch(r'[a-f0-9]{64}',facts.get('preparation_receipt_sha256','')) is not None)
