"""Isolated aggregate preparation overlaps sweeps; publication stays serialized (175)."""
from __future__ import annotations

import copy
import hashlib
import json


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def refuse(call, message):
    try:
        call()
    except ValueError:
        return
    raise AssertionError(message)


def producer():
    return {"source_sha": "a"*40, "verified_source_sha": "a"*40, "source_dirty": False,
            "production_ready": True, "positive_characterization": True, "producer_state": "inactive",
            "live_jobs": [], "census_known": True, "required_ids": ["family-1"],
            "obligation_catalog": ["private-manager", "public-projection"],
            "verified_obligations": ["private-manager", "public-projection"]}


def sc_integration_preparation_during_frozen_sweep(e):
    try:
        core = e.mod("integration_core")
    except FileNotFoundError:
        core = None
    items = {k: {"status": "done"} for k in ("final-gate", "merge-landing")}
    shared = e.tmp / "shared"; shared.mkdir(exist_ok=True)
    e.core.wj(shared/"final-pass.json", {"phase": "sweep", "tip": "b"*40})
    e.core.wj(shared/"live-windows.json", {"4": {"unit": "sweep-window.service"}})
    hold = b'{ "token": "foreign", "until": 9999999999 }\n'; (shared/"sweep-hold.json").write_bytes(hold)
    before = {path.name: path.read_bytes() for path in shared.iterdir()}
    blockers = core.preparation_admission(items, [producer()], census_known=True) if core else ["waiting-sweep-before-preparation"]
    check(not blockers, "ready isolated aggregate waited for the frozen sweep publication boundary")
    check(before == {path.name: path.read_bytes() for path in shared.iterdir()}, "preparation admission modified sweep windows or foreign hold")
    for field, value in (("source_dirty", True), ("producer_state", "unknown"), ("live_jobs", ["live-gate.service"]),
                         ("verified_source_sha", "b"*40), ("positive_characterization", False),
                         ("production_ready", False), ("census_known", False), ("verified_obligations", ["private-manager"])):
        bad = producer(); bad[field] = value
        check(core.preparation_admission(items, [bad], census_known=True), "partial or unverified producer started preparation")
    check(core.preparation_admission(items, [producer()], census_known=False), "unknown census launched preparation")
    items["merge-landing"]["status"] = "running"
    check(core.preparation_admission(items, [producer()], census_known=True), "preparation launched before final merge")


def sc_integration_publication_boundary_and_hold(e):
    core = e.mod("integration_core")
    args = {"census_known": True, "owner_unit": "integration.service", "expected_owner_unit": "integration.service",
            "owner_state": "active", "aggregate_sha": "a"*40, "aggregate_verified": True,
            "expected_tip": "b"*40, "observed_tip": "b"*40, "owner_pause": False, "stamp": 1000, "final_transition_closed": True}
    for final, windows in (({"phase": "sweep"}, {}), ({"phase": "fix"}, {"4": {"unit": "live"}}),
                           ({"phase": "fix"}, None), ({}, {})):
        check(core.publication_plan(final, windows, **args) == {"status": "waiting-boundary"}, "publication crossed frozen/unknown/live boundary")
    check(core.publication_plan({"phase": "fix"}, {}, **{**args, "census_known": False}) == {"status": "waiting-boundary"}, "unknown window census allowed publication")
    foreign = b'{ "until": 2000, "token": "foreign", "owner_unit": "other.service" }\n'
    check(core.publication_plan({"phase": "fix"}, {}, **args, current_hold_bytes=foreign) == {"status": "waiting-foreign-hold"}, "foreign hold overwritten")
    prior = b'{ "until": 900, "why": "expired previous hold" }\n'
    plan = core.publication_plan({"phase": "fix"}, {}, **args, current_hold_bytes=prior)
    check(plan["status"] == "ready" and plan["hold"]["until"] == 1300, "hold was not limited to five minutes at actual readiness")
    check(plan["receipt"]["prior_hold_bytes"].encode() == prior and plan["receipt"]["prior_hold_sha256"] == hashlib.sha256(prior).hexdigest(), "original hold bytes lost")
    renewed = core.publication_plan({"phase": "fix"}, {}, **{**args, "stamp": 1010},
                                    current_hold_bytes=json.dumps(plan["hold"]).encode(), prior_receipt=plan["receipt"])
    check(renewed["hold"]["token"] == plan["hold"]["token"] and renewed["receipt"] == plan["receipt"], "renewal lost original owned receipt")
    for key, value in (("observed_tip", "c"*40), ("aggregate_verified", False), ("aggregate_sha", "unknown"),
                       ("owner_unit", "foreign.service"), ("owner_state", "unknown"), ("owner_pause", True)):
        refuse(lambda: core.publication_plan({"phase": "fix"}, {}, **{**args, key: value}), "publication bypassed source/CAS/owner proof")
    refuse(lambda: core.publication_plan({"phase": "fix"}, {}, **args, current_hold_bytes=b'{'), "malformed hold treated as empty")


def sc_integration_union_and_startup_rollback(e):
    core = e.mod("integration_core")
    required = ["family-1", "family-2"]
    coverage = {rid: {"unit_specs": ["shared.test.ts"], "browser_specs": ["visibility.spec.ts"]} for rid in required}
    check(core.verify_union_coverage(required, coverage, ["shared.test.ts"], ["visibility.spec.ts"]), "complete shared union rejected")
    for bad in ({"family-1": coverage["family-1"]}, {**coverage, "family-2": {"unit_specs": ["omitted.test.ts"], "browser_specs": ["visibility.spec.ts"]}},
                {**coverage, "family-2": {"unit_specs": ["shared.test.ts"], "browser_specs": []}}):
        refuse(lambda: core.verify_union_coverage(required, bad, ["shared.test.ts"], ["visibility.spec.ts"]), "union dropped required family or critical selectors")
    check(core.startup_rollback_safe("inactive", []), "definite failed startup did not permit rollback")
    for state, jobs in (("active", []), ("unknown", []), ("inactive", None), ("inactive", ["gate.service"])):
        check(not core.startup_rollback_safe(state, jobs), "failed client response revoked live/unknown host ownership")


SCENARIOS = [sc_integration_preparation_during_frozen_sweep, sc_integration_publication_boundary_and_hold,
             sc_integration_union_and_startup_rollback]
