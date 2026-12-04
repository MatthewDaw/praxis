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


def _sha(value):
    return isinstance(value, str) and re.fullmatch(r"[a-f0-9]{40}", value) is not None


def preparation_admission(items, producers, *, census_known, transition_ids=("final-gate", "merge-landing")):
    """Return blockers before isolated preparation, without waiting for a sweep.

    verified_source_sha/production_ready are authoritative receipt-validator
    outputs, never model declarations. Final state, live sweep windows and
    foreign publication holds deliberately do not gate isolated preparation.
    """
    blockers = []
    if census_known is not True or not isinstance(items, dict) or not isinstance(producers, list) or not producers:
        return ["producer/transition census unknown"]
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
                     current_hold_bytes=None, prior_receipt=None, stamp):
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
