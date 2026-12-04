"""A ready inactive retained helper can safely reacquire a lane after resume (177)."""
from __future__ import annotations

import copy
from unittest.mock import patch


def check(condition, message):
    if not condition: raise AssertionError(message)


def inputs():
    old = {"unit": "producer.service", "item": "area", "required_ids": ["family-1"], "job_prefix": "producer-job-", "budgets": {"spent": 2}}
    facts = {"producer_ready": True, "source_sha": "a"*40, "verified_source_sha": "a"*40, "source_dirty": False,
             "required_ids_verified": ["family-1"], "retained_owner": old["unit"], "producer_census_known": True,
             "producer_state": "inactive", "producer_jobs": [], "windows": {"5": ["other-live-case"]},
             "window_census_known": True, "audit_worker_state": "inactive", "audit_supervisor_state": "inactive", "stack_state": "inactive"}
    return old, facts


def sc_ready_lane_reacquires_missing_reservation_after_resume(e):
    old, facts = inputs()
    reservations = {"lanes": {"3": {"owner": "recovery helper", "recovery_unit": "other-live.service"}}}
    before = copy.deepcopy(reservations)
    try:
        handoff = e.mod("lane_handoff")
    except FileNotFoundError:
        handoff = None
    plan = None
    if handoff:
        with handoff.ready_transfer(e.tmp, "2", old, reservations, lambda: facts, new_unit="integrator.service") as plan:
            check(not (e.tmp/"worktree").exists(), "source created before ownership transfer")
    else:
        # The previous handoff permanently rejects a retained lane removed by resume.
        try: e.mod("campaign_core").recovery_lane_handoff({}, {"2": old}, [], census_known=True)
        except ValueError: pass
    check(plan is not None, "ready inactive retained lane could not reacquire its missing reservation after resume")
    check(plan["reservation_was_missing"] and plan["prior_reservation"] is None, "missing reservation history was materialized")
    check(plan["lease"]["unit"] == "integrator.service" and plan["lease"]["producer_unit"] == old["unit"]
          and plan["lease"]["budgets"] == old["budgets"], "transfer lost source ownership/budget history")
    check(plan["reservations"]["lanes"]["3"] == before["lanes"]["3"] and reservations == before, "unrelated live owner or original registry changed")


def sc_ready_lane_handoff_busy_unknown_and_foreign_owners(e):
    h = e.mod("lane_handoff"); old, facts = inputs(); reservations = {"lanes": {}}
    for key, value in (("audit_worker_state", "active"), ("audit_worker_state", "unknown"),
                       ("audit_supervisor_state", "active"), ("stack_state", "unknown"),
                       ("windows", {"2": ["live-case"]}), ("window_census_known", False),
                       ("producer_state", "unknown"), ("producer_jobs", ["owned-live-gate.service"])):
        bad = {**facts, key: value}
        try:
            with h.ready_transfer(e.tmp, "2", old, reservations, lambda: bad, new_unit="integrator.service"):
                raise AssertionError("busy/unknown lane transferred")
        except h.LaneHandoffWaiting as exc:
            check(exc.exit_code == 75 and not reservations["lanes"], "busy retry mutated registry or became permanent launch failure")
    for bad, registry in (({**facts, "producer_ready": False}, reservations), ({**facts, "source_dirty": True}, reservations),
                          ({**facts, "retained_owner": "foreign.service"}, reservations),
                          (facts, {"lanes": {"2": {"recovery_unit": "foreign.service"}}})):
        try:
            with h.ready_transfer(e.tmp, "2", old, registry, lambda: bad, new_unit="integrator.service"):
                raise AssertionError("unready/crashed/foreign helper transferred")
        except h.LaneHandoffWaiting:
            raise AssertionError("invalid source/owner incorrectly became retryable")
        except ValueError:
            pass
    observed = []
    with h.idle_lane_lock(e.tmp, "2"):
        try:
            with h.ready_transfer(e.tmp, "2", old, reservations, lambda: observed.append(True) or facts, new_unit="integrator.service"):
                raise AssertionError("real conflicting lane lock ignored")
        except h.LaneHandoffWaiting:
            pass
    check(not observed, "source/registry observation occurred before actual lane ownership lock")


def sc_recheck_window_obeys_recovery_transfer_lane_lock(e):
    rr = e.mod("recheck_runner"); fp = e.fake()
    r = rr.Runner(fp.root, {"lanes": [2], "extra_lanes": [], "stop_stacks_after": False, "batch": {"min": 1, "max": 1}},
                  {**fp.pipeline_cfg, "window": {"min": 1, "max": 1}})
    # Use the real canonical lock directly so this is an old-code behavior test too.
    import fcntl
    with (r.sh/"recheck-2.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with patch.object(r, "run_window", return_value={"verdicts": {}, "stalled": {}}) as window:
            result = r.run_windows(fp.pin, ["A", "B"], [2])
            check(not window.called, "audit window started after recovery owned the selected real lane lock")
    check(set(result["stalled"]) == {"A", "B"} and not result["verdicts"], "busy lane lost unstarted cases or inferred verdicts")


SCENARIOS = [sc_ready_lane_reacquires_missing_reservation_after_resume, sc_ready_lane_handoff_busy_unknown_and_foreign_owners,
             sc_recheck_window_obeys_recovery_transfer_lane_lock]
