"""Safe recovery-lane reacquisition after resume removed a ready producer reservation.

Pure facts plus the actual audit lane lock; callers validate retained receipts,
read fresh facts under this lock, then transfer registries under their normal
campaign/queue locks. Busy or unknown ownership is a retryable wait, never an
instruction to relaunch a model or overwrite another lane owner.
"""
from __future__ import annotations

import contextlib
import copy
import fcntl
import re
from pathlib import Path


class LaneHandoffWaiting(ValueError):
    exit_code = 75


@contextlib.contextmanager
def idle_lane_lock(root, lane):
    if not isinstance(lane, str) or not re.fullmatch(r"0|[1-9][0-9]*", lane):
        raise ValueError("invalid lane identity")
    path = Path(root)/"shared"/("recheck-"+lane+".lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise LaneHandoffWaiting("audit already owns selected recovery lane") from exc
        yield


def transfer_lane_ready(lane, old, reservations, facts, *, new_unit):
    """Plan an exact ownership transfer; never mutate the input registry or queue.

    Verified source/readiness/required-ID facts come from a retained receipt
    validator, not the helper's own status text. An absent reservation needs
    stronger idle-stack proof, not a permanent refusal or guessed ownership.
    """
    if (not isinstance(old, dict) or not isinstance(old.get("unit"), str) or not old["unit"].endswith(".service")
            or not isinstance(old.get("item"), str) or not old["item"] or not isinstance(old.get("required_ids"), list)
            or not old["required_ids"] or any(not isinstance(x, str) or not x for x in old["required_ids"])
            or len(old["required_ids"]) != len(set(old["required_ids"]))
            or not isinstance(new_unit, str) or not new_unit.endswith(".service") or new_unit == old["unit"]):
        raise ValueError("retained producer/new owner identity malformed")
    if not isinstance(reservations, dict) or not isinstance(reservations.get("lanes"), dict) or not isinstance(facts, dict):
        raise ValueError("lane reservation/proof malformed")
    if (facts.get("producer_ready") is not True or facts.get("source_dirty") is not False
            or not isinstance(facts.get("source_sha"), str) or not re.fullmatch(r"[a-f0-9]{40}", facts["source_sha"])
            or facts.get("verified_source_sha") != facts["source_sha"]
            or facts.get("required_ids_verified") != old["required_ids"] or facts.get("retained_owner") != old["unit"]):
        raise ValueError("retained source/readiness/required ownership proof differs")
    if not isinstance(lane, str) or not re.fullmatch(r"0|[1-9][0-9]*", lane):
        raise ValueError("invalid lane identity")
    row = reservations["lanes"].get(lane)
    if lane in reservations["lanes"] and row is None:
        raise ValueError("lane reservation malformed")
    if row is not None:
        if not isinstance(row, dict): raise ValueError("lane reservation malformed")
        owner = row.get("recovery_unit")
        if owner is not None and owner != old["unit"]: raise ValueError("foreign recovery reservation")
        if owner is None and row.get("owner") not in ("debt", "debt agents", "debt-campaign", "campaign"):
            raise ValueError("unowned recovery reservation")
    if (facts.get("producer_census_known") is not True or facts.get("producer_state") != "inactive"
            or facts.get("producer_jobs") != []):
        raise LaneHandoffWaiting("producer or owned gate census live/unknown")
    windows = facts.get("windows")
    if facts.get("window_census_known") is not True or not isinstance(windows, dict) or windows.get(lane):
        raise LaneHandoffWaiting("selected audit window live/unknown")
    if facts.get("audit_worker_state") != "inactive" or facts.get("audit_supervisor_state") != "inactive":
        raise LaneHandoffWaiting("selected audit worker/supervisor live/unknown")
    if row is None and facts.get("stack_state") != "inactive":
        raise LaneHandoffWaiting("unreserved selected lane stack live/unknown")
    updated = copy.deepcopy(reservations)
    updated["lanes"][lane] = {**(row or {}), "owner": "recovery helper", "recovery_unit": new_unit,
                              "item": old["item"], "required_ids": list(old["required_ids"])}
    return {"lane": lane, "reservation_was_missing": row is None, "prior_reservation": copy.deepcopy(row),
            "lease": {**copy.deepcopy(old), "unit": new_unit, "producer_unit": old["unit"]}, "reservations": updated}


@contextlib.contextmanager
def ready_transfer(root, lane, old, reservations, observe, *, new_unit):
    """Observe and prepare while the same lane lock used by audit windows is held."""
    with idle_lane_lock(root, lane):
        yield transfer_lane_ready(lane, old, reservations, observe(), new_unit=new_unit)
