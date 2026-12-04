"""Independent helper checkpoint schemas at the generic gate-wait seam (incident 173)."""
from __future__ import annotations

import copy
import hashlib
import json
from unittest.mock import patch


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def sc_registered_helper_wait_schema_normalization(e):
    k = e.mod("campaign_core")
    check(k.gate_wait_state({"ready": True, "deadline": 200}, ["active-or-unknown-job"], 100) == "keep",
          "stale ready checkpoint bypassed authoritative live ownership")
    sha = "a" * 40
    unit = "audit-job-teams-fu01-characterization.service"
    receipt = {"unit": unit, "expected_candidate_sha": sha, "turn_dir": "/retained/turn"}
    checkpoint = {"status": "running", "current_family": 1, "candidate_sha": sha,
                  "live_jobs": [dict(receipt)], "correction_budget_exhausted": True,
                  "executed_replays": 1, "gates": [{"name": "unit", "rc": 1}], "ready": True}
    original = copy.deepcopy(checkpoint)
    facts = {"job_prefix": "audit-job-teams", "candidate_sha": sha, "source_dirty": False}
    for active in ("active", "unknown"):
        result = k.normalize_wait(checkpoint, [receipt], {unit: active}, **facts)
        check(result["checkpoint"]["wait_for_jobs"] == [unit], "registered live_jobs object did not become an exact unit wait")
        check(result["ownership_retained"] and not result["may_continue"], "live/unknown gate released helper ownership")
        check(checkpoint == original and result["original_checkpoint"] == original, "normalizer mutated original evidence")
        check({key: value for key, value in result["checkpoint"].items() if key != "wait_for_jobs"} == original,
              "normalization changed source, failed receipts or spent budgets")
        check(not result["pass_inferred"] and not result["queue_completed"], "normalization inferred success")
        check(k.gate_wait_state({"ready": True, "deadline": 200}, result["checkpoint"]["wait_for_jobs"], 100) == "keep",
              "stale ready flag bypassed active/unknown registered jobs")
        again = k.normalize_wait(result["checkpoint"], [receipt], {unit: active}, previous_state=result["state"], **facts)
        check(not again["changed"] and not again["wake_driver"], "unchanged collector observation woke another model turn")
        finished = k.normalize_wait(again["checkpoint"], [receipt], {unit: "inactive"}, previous_state=again["state"], **facts)
        check(finished["may_continue"] and not finished["checkpoint"]["wait_for_jobs"] and finished["wake_driver"],
              "definite exit did not release the ordinary driver's continuation wait")
        check(finished["checkpoint"]["gates"] == original["gates"] and not finished["pass_inferred"], "job exit inferred gate pass")
    # Missing observations and legacy exact-unit arrays are retained, not silently treated as exit.
    result = k.normalize_wait({"live_job_units": [unit]}, [receipt], {}, **facts)
    check(result["checkpoint"]["wait_for_jobs"] == [unit] and not result["may_continue"], "missing manager census released jobs")
    drift = k.normalize_wait(checkpoint, [receipt], {unit: "inactive"}, **{**facts, "candidate_sha": "b" * 40})
    check(drift["ownership_retained"] and not drift["may_continue"] and drift["state"]["source_drift"], "source drift lost lane ownership")
    check(drift["checkpoint"]["candidate_sha"] == sha, "normalizer relabeled retained candidate source")
    for cp, receipts, states, extra in ((checkpoint, [], {unit: "active"}, {}),
                                      (checkpoint, [receipt], {unit: "inactive"}, {"source_dirty": None}),
                                      ({}, [{**receipt, "expected_candidate_sha": None}], {unit: "inactive"}, {})):
        value = k.normalize_wait(cp, receipts, states, **{**facts, **extra})
        check(value["ownership_retained"] and not value["may_continue"] and value["state"]["errors"], "unknown receipt/source admission did not fail closed")
    mismatch = {**checkpoint, "live_jobs": [{**receipt, "turn_dir": "/different/turn"}]}
    check(k.normalize_wait(mismatch, [receipt], {unit: "inactive"}, **facts)["state"]["errors"], "copied receipt turn identity mismatch accepted")
    for broken in ({"live_jobs": "unknown"}, {"live_jobs": [{}]}, {"wait_for_jobs": [None]}):
        try:
            k.normalize_wait(broken, [receipt], {}, **facts)
            raise AssertionError("malformed helper wait schema accepted")
        except ValueError:
            pass
    try:
        k.normalize_wait(checkpoint, [{**receipt, "unit": "audit-job-other-fu01.service"}], {}, **facts)
        raise AssertionError("unrelated owner receipt accepted")
    except ValueError:
        pass


def sc_helper_wait_checkpoint_retains_original_bytes(e):
    k = e.mod("campaign_core")
    sha, unit = "c" * 40, "audit-job-teams-fu02-unit.service"
    receipt = {"unit": unit, "expected_candidate_sha": sha}
    path = e.tmp / "checkpoint.json"
    original = (json.dumps({"live_jobs": [receipt], "budget": 0, "failed": ["original-unit-receipt"]}, indent=4) + "\n").encode()
    path.write_bytes(original)
    facts = {"job_prefix": "audit-job-teams", "candidate_sha": sha, "source_dirty": False}
    with patch.object(k.os, "replace", side_effect=OSError("simulated install failure")):
        try:
            k.normalize_wait_checkpoint(path, [receipt], {unit: "unknown"}, **facts)
            raise AssertionError("failed normalization install accepted")
        except OSError:
            pass
    check(path.read_bytes() == original, "failed install changed original checkpoint")
    result = k.normalize_wait_checkpoint(path, [receipt], {unit: "unknown"}, **facts)
    evidence = path.parent / "normalizer-evidence" / ("checkpoint-" + hashlib.sha256(original).hexdigest() + ".json")
    check(evidence.read_bytes() == original and result["original_checkpoint_evidence"] == str(evidence), "original bytes were not retained by hash before normalization")
    saved = path.read_bytes()
    again = k.normalize_wait_checkpoint(path, [receipt], {unit: "unknown"}, previous_state=result["state"], **facts)
    check(path.read_bytes() == saved and not again["changed"] and not again["wake_driver"], "idempotent normalization rewrote checkpoint or woke driver")
    check(json.loads(saved)["budget"] == 0, "normalization reset exhausted budget")


SCENARIOS = [sc_registered_helper_wait_schema_normalization, sc_helper_wait_checkpoint_retains_original_bytes]
