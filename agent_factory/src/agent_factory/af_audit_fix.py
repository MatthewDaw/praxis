"""Runner-neutral audit ledger. Praxis owns state; JSON inputs/exports are artifacts.

Only one coordinator advances a run. Browser workers record distinct cases; the
coordinator waits for them to stop before freezing or advancing a phase.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import re
from datetime import datetime, timezone
from typing import Any
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import url2pathname

from hooks import _praxis
from agent_factory.ingestion_api import redact_secrets
from agent_factory.af_audit_queue import audit_queue

CATEGORY = "audit-fix"
TERMINAL = {"passed", "failed", "blocked"}
# How a frozen failure may settle besides a passing re-audit. cannot_reproduce counts as passed (a repair
# that cannot reproduce the failure on the current build closes it); owner_question ends the case as a
# concrete question for the owner and is reachable only through the convergence rule (the same failure twice).
# owner_accepted closes the case as passed-by-decision: the owner ruled that the audit's expectation does not apply
# (for example "reset links stay single-use; the two-tab step does not apply"); it carries the decision text and date
# and is listed separately from real passes.
RESOLUTIONS = {"cannot_reproduce", "owner_question", "owner_accepted"}
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
READINESS_STATES = {"ready", "missing"}
INIT_CHUNK = 100
_NOT_A_FAILURE = re.compile(r"refunded|usage limit|infrastructure|routed to a browser recheck|not charged", re.I)


def failure_signature(note: Any) -> str | None:
    """Stable signature of why a repair attempt failed: digits, hashes and attempt counters masked.

    None for a note that does not describe a failure (refunds, infrastructure, routing notes)."""
    text = str(note or "").strip()
    if not text or _NOT_A_FAILURE.search(text):
        return None
    text = re.sub(r"[0-9a-f]{7,40}|\d+", "#", text.lower())
    return re.sub(r"\s+", " ", text)[:140].strip() or None


def converged(failures: list) -> bool:
    """The convergence rule: some failure signature occurs at least twice."""
    sigs = [s for s in (failure_signature(f) for f in failures) if s]
    return len(sigs) != len(set(sigs))


def settlement(case: dict) -> str:
    """passed | cannot_reproduce | owner_question | owner_accepted | open for a frozen failure.

    A pass carries across deployments: the latest recorded re-audit attempt decides, on whatever build it ran.
    A failure recorded after a resolution clears that resolution (see _record_change)."""
    resolution = case.get("resolution") or {}
    if resolution.get("kind") in RESOLUTIONS:
        return resolution["kind"]
    attempts = case.get("reaudit_attempts") or ([case["reaudit"]] if case.get("reaudit") else [])
    return "passed" if attempts and attempts[-1].get("status") == "passed" else "open"


def require(condition: Any, message: str) -> None:
    if not condition:
        raise ValueError(message)


def nonempty(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def verify_artifact(artifact: dict) -> None:
    """Verify bytes on the browser host before accepting an evidence reference.

    HTTPS exports require their retained local evidence_path; arbitrary network
    fetching would leak credentials or reach internal services. No other scheme
    is silently trusted. A publisher may export the same bytes after recording.
    """
    uri = urlsplit(artifact["uri"])
    require(uri.scheme in {"file", "https"} and not uri.username and not uri.password,
            "evidence URI must use file or HTTPS without credentials")
    if uri.scheme == "file":
        require(uri.netloc in {"", "localhost"}, "remote file evidence is not supported")
        path = Path(url2pathname(uri.path))
    else:
        require(nonempty(artifact.get("evidence_path")), "HTTPS evidence requires retained local evidence_path")
        path = Path(artifact["evidence_path"])
    require(path.is_file(), "evidence file does not exist on the recording host")
    value = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            value.update(chunk)
    require(value.hexdigest() == artifact["sha256"], "evidence file SHA256 mismatch")


class Audit:
    def __init__(self, project: str, run: str, client: Any = _praxis):
        require(bool(re.fullmatch(r"[a-z0-9][a-z0-9-]{0,95}", project)), "invalid project slug")
        require(bool(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,95}", run)), "invalid run slug")
        self.project, self.run, self.client = project, run, client
        self.scope = {"space": project, "snapshot": f"audit-{run}"}

    def facts(self) -> list[dict]:
        return self.client.facts_by(category=CATEGORY, meta={"audit_run": self.run}, state="any", **self.scope)

    def one(self, key: str) -> dict:
        matches = [f for f in self.facts() if f["meta"].get("audit_key") == key]
        require(len(matches) == 1, f"expected exactly one {key} fact; found {len(matches)}")
        return matches[0]

    def create(self, key: str, data: dict) -> dict:
        old = [f for f in self.facts() if f["meta"].get("audit_key") == key]
        require(len(old) <= 1, f"duplicate {key}; reconcile in Praxis")
        if old:
            return old[0]
        meta = {"audit_run": self.run, "audit_key": key, **data}
        self.client._request("POST", "/insights", body={
            "insight": f"Audit {self.project}/{self.run}: {key}", "category": CATEGORY,
            "raw": True, "meta": meta,
        }, **self.scope)
        return self.one(key)

    def patch(self, fact: dict, data: dict) -> None:
        self.client.patch_meta(fact["id"], data, **self.scope)

    def init(self, inventory: dict, target: str, build: str, require_readiness: bool = False) -> dict:
        parsed = urlsplit(target)
        require(parsed.scheme in {"http", "https"} and parsed.netloc and not parsed.username and not parsed.password,
                "target must be an HTTP(S) URL without credentials")
        require(nonempty(build), "deployed build identity required")
        scenarios = inventory.get("scenarios")
        require(isinstance(scenarios, list) and bool(scenarios), "nonempty scenarios required")
        ids = [c.get("id") for c in scenarios]
        require(all(nonempty(x) for x in ids) and len(ids) == len(set(ids)), "unique nonempty case IDs required")
        self.client.ensure_space(self.project, name=self.project)
        run = self.create("run", {"phase": "audit", "target": target, "initial_build": build,
                                  "inventory_hash": digest(inventory), "inventory_ids": ids, "case_ids": ids,
                                  "readiness_required": bool(require_readiness)})
        meta = run["meta"]
        require(meta["inventory_hash"] == digest(inventory) and meta["target"] == target and meta["initial_build"] == build,
                "run already exists with different inventory, target, or build")
        # Retry after interrupted init creates only missing cases. One bulk write per chunk: POST /insights
        # is rate limited (30/min), so a 1,700-case inventory registered one case at a time took about an hour.
        existing = {f["meta"].get("audit_key") for f in self.facts()}
        missing = [c for c in scenarios if "case:" + c["id"] not in existing]
        for start in range(0, len(missing), INIT_CHUNK):
            items = [{"insight": f"Audit {self.project}/{self.run}: case:{c['id']}", "category": CATEGORY,
                      "meta": {"audit_run": self.run, "audit_key": "case:" + c["id"], "case_id": c["id"],
                               "scenario": c, "initial": {"status": "not_run"}}}
                     for c in missing[start:start + INIT_CHUNK]]
            self.client._request("POST", "/insights/batch", body={"insights": items, "raw": True}, **self.scope)
        return self.status()

    def reconcile(self, inventory: dict, links: dict) -> dict:
        """Attach partial evidence to the original inventory without changing verdicts."""
        fact = self.one("run")
        run = fact["meta"]
        require(run["phase"] == "audit", "reconcile before freezing the audit")
        require(run["inventory_hash"] == digest(inventory), "original inventory hash differs")
        ids = [case["id"] for case in inventory["scenarios"]]
        require(set(ids) <= set(run["case_ids"]), "original inventory cases missing")
        merged = {**run.get("coverage_links", {}), **links}
        for child, parent in merged.items():
            require(child in run["case_ids"] and child not in ids and parent in ids,
                    "coverage link requires an added case and an original inventory ID")
        self.patch(fact, {"inventory_ids": ids, "coverage_links": merged})
        return self.status()

    @staticmethod
    def execution_key(scenario: dict) -> tuple:
        fields = ("parent_id", "behavior_id", "role", "sport", "viewport")
        return tuple(re.sub(r"\s+", " ", str(scenario.get("required_" + field,
                     scenario.get(field, ""))).strip()).casefold() for field in fields)

    @staticmethod
    def inventory_roles(scenarios: list[dict]) -> set[str]:
        roles = set()
        for scenario in scenarios:
            for value in [scenario.get("required_role"), scenario.get("role"), *(scenario.get("roles") or [])]:
                if nonempty(value):
                    roles.add(value)
        return roles

    def record_readiness(self, readiness: dict) -> dict:
        """Phase 0 gate: the harness and reusable fixtures exist before discovery records a verdict.

        identities: role -> {"probe": "ok", "revision"} for every role the inventory names.
        fixture_bundles: area -> {"status": ready|missing, "provisioner", "probe", "revision", "notes"};
        a missing bundle names affected_case_ids and a reason and stays an explicit coverage gap.
        stacks: disposable local stack origins, one per lane. smoke: [{role, route, status: passed}] with
        at least one passed key-page visit per role."""
        fact = self.one("run")
        run = fact["meta"]
        require(run["phase"] == "audit", "readiness is recorded before the initial audit freezes")
        scenarios = [c["scenario"] for c in self._cases(run)]
        identities = readiness.get("identities")
        require(isinstance(identities, dict) and identities, "identities required: one probed identity per role")
        missing_roles = sorted(self.inventory_roles(scenarios) - set(identities))
        require(not missing_roles, "no seeded identity for roles: " + ", ".join(missing_roles))
        require(all(isinstance(v, dict) and v.get("probe") == "ok" for v in identities.values()),
                "every identity must pass its probe")
        bundles = readiness.get("fixture_bundles")
        require(isinstance(bundles, dict) and bundles, "fixture_bundles required: one owned bundle per feature area")
        gaps = {}
        for area, bundle in bundles.items():
            require(isinstance(bundle, dict) and bundle.get("status") in READINESS_STATES, f"bundle {area}: status ready or missing")
            if bundle["status"] == "ready":
                require(all(nonempty(bundle.get(k)) for k in ("provisioner", "probe", "revision", "notes")),
                        f"bundle {area}: idempotent provisioner, probe, revision and worker-readable notes required")
            else:
                require(nonempty(bundle.get("reason")) and isinstance(bundle.get("affected_case_ids"), list)
                        and bundle["affected_case_ids"] and set(bundle["affected_case_ids"]) <= set(run["case_ids"]),
                        f"missing bundle {area}: reason and affected_case_ids required")
                gaps[area] = sorted(bundle["affected_case_ids"])
        stacks = readiness.get("stacks")
        require(isinstance(stacks, list) and stacks and all(nonempty(x) for x in stacks), "disposable stack origins required")
        smoke = readiness.get("smoke")
        require(isinstance(smoke, list) and smoke, "per-role key-page smoke required")
        reached = {s.get("role") for s in smoke if isinstance(s, dict) and s.get("status") == "passed" and nonempty(s.get("route"))}
        unreached = sorted(set(identities) - reached)
        require(not unreached, "smoke did not reach a key page for roles: " + ", ".join(unreached))
        require(redact_secrets(json.dumps(readiness)) == json.dumps(readiness), "redact credentials from readiness")
        record = {**copy.deepcopy(readiness), "gaps": gaps, "recorded_at": datetime.now(timezone.utc).isoformat()}
        self.patch(fact, {"readiness": record, "readiness_history": run.get("readiness_history", []) + [record]})
        return {"ready": True, "gaps": gaps}

    def check(self, case_id: str) -> dict:
        """Call before browser execution; return prior evidence for covered cases."""
        return self.check_many([case_id])[0]

    def check_many(self, case_ids: list[str]) -> list[dict]:
        status = self.status()
        return [self._checked_case(status, case_id) for case_id in case_ids]

    @staticmethod
    def _checked_case(status: dict, case_id: str) -> dict:
        phase = status["phase"]
        require(phase in {"audit", "reaudit"}, "browser checks only run during audit phases")
        matches = [c for c in status["cases"] + status["regression_neighbors"] if c["case_id"] == case_id]
        require(len(matches) == 1, "case not found or ambiguous")
        case = matches[0]
        run = status["run_meta"]
        if phase == "reaudit":
            require(case_id in run["failed_ids"] or case in status["regression_neighbors"],
                    "re-audit limited to frozen failures and linked regression neighbors")
        result = case.get("initial" if phase == "audit" else "reaudit", {})
        build = run["initial_build"] if phase == "audit" else run["deployment"]["build"]
        reuse = result.get("build") == build and result.get("status") in {"passed", "failed"}
        linked = [c for c in status["cases"]
                  if status["coverage_links"].get(c["case_id"]) == case_id
                  and c["initial"].get("build") == build
                  and c["initial"]["status"] in {"passed", "failed"}]
        return {"case_id": case_id, "build": build, "reuse": reuse, "result": result,
                "linked_evidence": [{"case_id": c["case_id"], "scenario": c["scenario"],
                                     "result": c["initial"]} for c in linked]}

    def add_case(self, case: dict) -> dict:
        run = self.one("run")
        phase = run["meta"]["phase"]
        require(phase in {"audit", "reaudit"}, "inventory frozen outside audit phases")
        require(nonempty(case.get("id")), "case ID required")
        if phase == "reaudit":
            require(case.get("regression_for") in run["meta"]["failed_ids"], "regression neighbor must link a frozen failure")
            require(case["id"] not in run["meta"]["case_ids"], "neighbor cannot replace an original case")
            fact = self.create("neighbor:" + case["id"], {"case_id": case["id"], "scenario": case})
            require(fact["meta"]["scenario"] == case, "neighbor ID already used")
            return fact
        if run["meta"].get("inventory_ids"):
            original = run["meta"]["inventory_ids"]
            require(case["id"] not in original, "use existing original case ID")
            require(case.get("parent_id") in original or
                    (not case.get("parent_id") and nonempty(case.get("discovered_control"))),
                    "link an original scenario or describe the uncovered control")
            key = self.execution_key(case)
            require(all(key[1:]), "behavior_id, role, sport (or n/a), and viewport required")
            for existing in self._cases(run["meta"]):
                if existing["case_id"] != case["id"] and self.execution_key(existing["scenario"]) == key:
                    raise ValueError(f"duplicate behavior tuple; reuse {existing['case_id']}")
        fact = self.create("case:" + case["id"], {"case_id": case["id"], "scenario": case,
                                                   "initial": {"status": "not_run"}})
        require(fact["meta"]["scenario"] == case, "case ID already used by another scenario")
        ids = run["meta"]["case_ids"]
        if case["id"] not in ids:
            self.patch(run, {"case_ids": ids + [case["id"]]})
        return fact

    def validate_result(self, result: dict, build: str, target: str, scenario: dict) -> None:
        require(result.get("status") in TERMINAL, "status must be passed, failed, or blocked")
        require(result.get("build") == build, "deployed build drift; start a new audit run")
        for field in ("role", "route", "expected", "actual"):
            require(nonempty(result.get(field)), f"{field} required")
        route = urlsplit(result["route"])
        origin = urlsplit(target)
        require(not route.username and not route.password, "result route cannot contain credentials")
        if route.scheme or route.netloc:
            require((route.scheme, route.hostname, route.port or (443 if route.scheme == "https" else 80))
                    == (origin.scheme, origin.hostname, origin.port or (443 if origin.scheme == "https" else 80)),
                    "result route is outside the audited origin")
        else:
            require(result["route"].startswith("/") and not result["route"].startswith("//"), "result route must be an absolute path")
        for field in ("role", "sport", "viewport"):
            expected = scenario.get("required_" + field, scenario.get(field))
            if nonempty(expected):
                require(result.get(field) == expected, f"result {field} differs from required case tuple")
        allowed_roles = scenario.get("roles")
        if isinstance(allowed_roles, list) and allowed_roles:
            require(result["role"] in allowed_roles, "result role is outside scenario roles; expand role-specific cases first")
        require(isinstance(result.get("steps"), list) and bool(result["steps"])
                and all(nonempty(x) for x in result["steps"]), "concrete executed steps required")
        evidence = result.get("evidence")
        require(isinstance(evidence, list) and bool(evidence), "evidence references required")
        for artifact in evidence:
            require(isinstance(artifact, dict) and nonempty(artifact.get("uri"))
                    and bool(re.fullmatch(r"[a-f0-9]{64}", artifact.get("sha256", ""))),
                    "each evidence reference needs URI and SHA256")
            verify_artifact(artifact)
        if result["status"] == "blocked":
            require(nonempty(result.get("blocker")), "blocked requires explicit unmet prerequisite")
        else:
            require(nonempty(result.get("viewport")), "viewport required")
            require(isinstance(result.get("console"), list) and isinstance(result.get("network"), list),
                    "console and network observations required (empty arrays mean inspected and clean)")
        require(nonempty(result.get("cleanup")), "cleanup ledger reference or explicit no mutations required")

    def record(self, case_id: str, result: dict, *, receipt: bool = False) -> dict:
        results = self.record_batch([{"case_id": case_id, "result": result}])
        return results[0] if receipt else self.status()

    def record_batch(self, entries: list[dict]) -> list[dict]:
        require(isinstance(entries, list) and bool(entries), "nonempty verdict batch required")
        facts = self.facts()
        runs = [f["meta"] for f in facts if f["meta"]["audit_key"] == "run"]
        require(len(runs) == 1, "expected one audit run")
        run = runs[0]
        require(run["phase"] in {"audit", "reaudit"}, "case evidence only writable during audit or reaudit")
        require(not (run["phase"] == "audit" and run.get("readiness_required") and not run.get("readiness")),
                "Phase 0 readiness not recorded: run record-readiness before discovery verdicts")
        cases = {}
        for fact in facts:
            key = fact["meta"]["audit_key"]
            if key.startswith(("case:", "neighbor:")):
                cases.setdefault(key.split(":", 1)[1], []).append(fact)
        validated = []
        seen = set()
        for entry in entries:
            case_id, result = entry["case_id"], entry["result"]
            matches = cases.get(case_id, [])
            require(len(matches) == 1 and case_id not in seen, "case missing or duplicate in verdict batch")
            seen.add(case_id)
            fact = matches[0]
            validated.append((fact, *self._record_change(case_id, fact, result, run)))
        for fact, _, changes in validated:
            if changes:
                self.patch(fact, changes)
        return [receipt for _, receipt, _ in validated]

    def record_smoke(self, entries: list[dict]) -> list[dict]:
        """Record lighter coverage independently of full-audit verdicts."""
        require(isinstance(entries, list) and bool(entries), "nonempty smoke batch required")
        facts = {f["meta"]["audit_key"]: f for f in self.facts()}
        run = facts["run"]["meta"]
        require(run["phase"] == "audit", "smoke evidence requires an open initial audit")
        original = set(run.get("inventory_ids", []))
        results = {}
        for entry in entries:
            case_id, result = entry["case_id"], entry["result"]
            require(case_id in original and case_id not in results, "unexpected or duplicate original smoke case")
            case = facts["case:" + case_id]["meta"]
            require(case["initial"]["status"] not in ("passed", "failed"), "reuse the full verdict")
            self.validate_result(result, run["initial_build"], run["target"], case["scenario"])
            serialized = json.dumps(result)
            require(redact_secrets(serialized) == serialized, "redact smoke evidence")
            prior = facts.get("smoke:" + case_id, {}).get("meta")
            retry = run.get("smoke_retries", {}).get(case_id)
            can_retry = (prior and prior["result"]["status"] == "blocked"
                         and nonempty(retry) and retry != prior.get("retry"))
            require(prior is None or prior["result"] == result or can_retry, "smoke result already recorded")
            results[case_id] = result
        for case_id, result in results.items():
            key = "smoke:" + case_id
            data = {"result": result, "recorded_at": datetime.now(timezone.utc).isoformat()}
            retry = run.get("smoke_retries", {}).get(case_id)
            if key not in facts:
                meta = {"audit_run": self.run, "audit_key": key, "case_id": case_id, **data}
                self.client._request("POST", "/insights", body={
                    "insight": f"Audit {self.project}/{self.run}: {key}", "category": CATEGORY,
                    "raw": True, "meta": meta,
                }, **self.scope)
            else:
                prior = facts[key]["meta"]
                if prior["result"]["status"] == "blocked" and retry and retry != prior.get("retry"):
                    previous = {k: prior.get(k) for k in ("result", "recorded_at", "retry")}
                    self.patch(facts[key], {**data, "retry": retry,
                                           "prior_attempts": [*prior.get("prior_attempts", []), previous]})
        return [{"case_id": case_id, "status": result["status"]} for case_id, result in results.items()]

    def _record_change(self, case_id, fact, result, run):
        phase = run["phase"]
        slot = "initial" if phase == "audit" else "reaudit"
        if phase == "reaudit":
            require(case_id in run["failed_ids"] or fact["meta"]["audit_key"].startswith("neighbor:"),
                    "re-audit limited to frozen initial failures and linked regression neighbors")
        self.validate_result(result, run["initial_build"] if slot == "initial" else run["deployment"]["build"],
                             run["target"], fact["meta"]["scenario"])
        old = fact["meta"].get(slot, {})
        require(slot == "reaudit" or old.get("status", "not_run") == "not_run" or old.get("status") == "blocked" or old == result,
                "recorded result is immutable; use a new run for another execution")
        acknowledgment = {"case_id": case_id, "phase": phase, "status": result["status"], "build": result["build"]}
        if old == result:
            return acknowledgment, None
        if slot == "reaudit" and old.get("build") == result["build"] and old.get("status") in {"passed", "failed"}:
            require(nonempty(result.get("rerun_reason")), "same-build re-audit requires rerun_reason")
        # Credentials must remain in private fixture bundles, never the evidence ledger.
        require(redact_secrets(json.dumps(result)) == json.dumps(result), "redact credentials before recording evidence")
        changes = {slot: copy.deepcopy(result), slot + "_recorded_at": datetime.now(timezone.utc).isoformat()}
        if slot == "reaudit":
            changes["reaudit_attempts"] = fact["meta"].get("reaudit_attempts", []) + [copy.deepcopy(result)]
            if result["status"] == "failed" and fact["meta"].get("resolution"):
                # The failure reproduces after all: the resolution no longer holds.
                changes["resolution"] = None
                changes["resolution_history"] = fact["meta"].get("resolution_history", []) + [
                    {**fact["meta"]["resolution"], "voided_by": "failed re-audit", "voided_at": changes[slot + "_recorded_at"]}]
        return acknowledgment, changes

    def record_sweep(self, path: Path) -> dict:
        """Attach the browser's action evidence in one write. Verdicts remain explicit."""
        from time import time_ns
        recording = time_ns() // 1_000_000
        raw = path.read_bytes()
        report = json.loads(raw)
        runs = self.client.facts_by(category=CATEGORY, meta={"audit_run": self.run, "audit_key": "run"},
                                    state="any", **self.scope)
        require(len(runs) == 1, "expected one audit run")
        run = runs[0]["meta"]
        require(run["phase"] == "audit", "sweep checkpoints require an open initial audit")
        require(report.get("build") == run["initial_build"] and
                urlsplit(report.get("origin", ""))[:2] == urlsplit(run["target"])[:2], "sweep target or build differs")
        scope = {key: report.get(key) for key in ("role", "sport", "viewport", "fixtureState")}
        require(all(nonempty(v) for v in scope.values()), "explicit role, sport, viewport and fixtureState required")
        start, browser, elapsed = (report.get(k) for k in ("batchStartedAt", "browserStartedAt", "elapsedMs"))
        require(all(type(t) is int for t in (start, browser, elapsed)) and
                0 < start <= browser <= recording and elapsed >= 0, "invalid sweep timing")
        checks = []
        routes = []
        for visit in report["visits"]:
            route = visit["path"]
            require(nonempty(route) and route.startswith("/") and not route.startswith("//")
                    and not urlsplit(route).query, "use a local route without query parameters")
            routes.append(route)
            for action in visit["actions"]:
                if "caseId" not in action:
                    continue
                require(action["caseId"] in run["case_ids"], "unknown sweep case")
                keys = ("id", "action", "expected", "actual")
                require(all(nonempty(action.get(k)) for k in keys) and type(action.get("verified")) is bool,
                        "incomplete action evidence")
                entry = {k: action[k] for k in (*keys, "caseId", "verified")}
                roles = action.get("equivalentRoles", [])
                boundary = action.get("permissionBoundary", True)
                require(type(boundary) is bool and isinstance(roles, list) and all(nonempty(r) for r in roles),
                        "invalid profile scope")
                if roles:
                    require(action["verified"] and not boundary and nonempty(action.get("equivalenceBasis")),
                            "shared checks need verified behavior and an explicit equivalence basis")
                    entry.update(equivalentRoles=roles, equivalenceBasis=action["equivalenceBasis"])
                checks.append(dict(entry, route=route, permissionBoundary=boundary))
        remaining = report.get("remaining", {})
        checked_ids = {a["caseId"] for a in checks}
        require(checks and isinstance(remaining, dict) and set(remaining) <= checked_ids and
                all(isinstance(items, list) and all(nonempty(v) for v in items) for items in remaining.values()),
                "remaining steps must reference exercised scenarios")
        sha = hashlib.sha256(raw).hexdigest()
        key = "sweep:" + sha
        data = dict(scope=scope, checks=checks, remaining=remaining, routes=routes,
                    artifact={"uri": path.resolve().as_uri(), "sha256": sha},
                    started=start, browser_ms=elapsed, planning_ms=browser-start, recording_started=recording)
        require(redact_secrets(json.dumps(data)) == json.dumps(data), "redact sweep evidence")
        existing = self.client.facts_by(category=CATEGORY, meta={"audit_run": self.run, "audit_key": key},
                                        state="any", **self.scope)
        if existing:
            saved = existing[0]["meta"]
        else:
            self.client._request("POST", "/insights", body={
                "insight": f"Audit {self.project}/{self.run}: {key}", "category": CATEGORY, "raw": True,
                "meta": {"audit_run": self.run, "audit_key": key, **data},
            }, **self.scope)
            saved = data
        end = time_ns() // 1_000_000
        return dict(key=key, actions=len(checks), recording_ms=end-recording,
                    planning_ms=saved["planning_ms"], browser_ms=saved["browser_ms"],
                    end_to_end_ms=end-start)

    def resolve(self, case_id: str, resolution: dict) -> dict:
        """Settle a frozen failure without a passing re-audit, or reopen it after an owner answer.

        cannot_reproduce: {"attempt": what the repair tried on which build} -- counts as passed.
        owner_question: {"question", "failures": [attempt failure notes]} -- only when the same failure
        occurred twice (convergence rule); the run then ends partial with the question listed.
        owner_accepted: {"decision", "date": "YYYY-MM-DD"} -- the owner ruled the audit's expectation does not
        apply; closes the case as passed-by-decision, listed separately from real passes.
        reopen: {"owner_answer"} -- clears the resolution so the case is repaired under the answer."""
        fact = self.one("run")
        run = fact["meta"]
        require(run["phase"] in {"fix", "deploy", "reaudit"}, "resolutions apply after the initial audit freezes")
        require(case_id in run.get("failed_ids", []), "only a frozen failure can be resolved")
        case_fact = self.one("case:" + case_id)
        meta = case_fact["meta"]
        kind = resolution.get("kind")
        now = datetime.now(timezone.utc).isoformat()
        history = meta.get("resolution_history", [])
        if kind == "reopen":
            require(nonempty(resolution.get("owner_answer")), "reopen requires the owner's answer")
            require(meta.get("resolution"), "case has no resolution to reopen")
            change = {"resolution": None, "resolution_history": history + [
                {**meta["resolution"], "reopened_at": now, "owner_answer": resolution["owner_answer"]}]}
        else:
            require(kind in RESOLUTIONS, "kind must be cannot_reproduce, owner_question, owner_accepted or reopen")
            if kind == "owner_accepted":
                require(nonempty(resolution.get("decision")), "owner_accepted requires the owner's decision text")
                require(isinstance(resolution.get("date"), str) and DATE.match(resolution["date"]),
                        "owner_accepted requires the decision date (YYYY-MM-DD)")
            elif kind == "cannot_reproduce":
                require(nonempty(resolution.get("attempt")) and nonempty(resolution.get("build")),
                        "cannot_reproduce requires what was tried and the build it was tried on")
            else:
                require(nonempty(resolution.get("question")), "owner_question requires the exact question")
                failures = resolution.get("failures")
                require(isinstance(failures, list) and converged(failures),
                        "convergence rule: an owner question needs the same failure twice (failures list)")
            change = {"resolution": {**copy.deepcopy(resolution), "recorded_at": now}}
        require(redact_secrets(json.dumps(change, default=str)) == json.dumps(change, default=str), "redact resolution")
        self.patch(case_fact, change)
        return {"case_id": case_id, "settlement": settlement({**meta, **change})}

    def advance(self, gate: dict) -> dict:
        fact = self.one("run")
        run = fact["meta"]
        phase = run["phase"]
        cases = self._cases(run)
        require(gate.get("observed_build") == run.get("deployment", {}).get("build", run["initial_build"]),
                "deployment identity missing or changed")
        if phase == "audit":
            identity = run.get("identity_prerequisite", {})
            if identity.get("status") == "available":
                affected = set(identity.get("affected_original_ids", []))
                stale = [c["case_id"] for c in cases if c["case_id"] in affected
                         and c["initial"].get("status") == "blocked"
                         and not (c["initial"].get("prerequisite_revision") == (identity.get("revision") or "available")
                                  and isinstance(c["initial"].get("blocking_prerequisites"), list)
                                  and c["initial"]["blocking_prerequisites"]
                                  and all(nonempty(v) for v in c["initial"]["blocking_prerequisites"])
                                  and "browser-identity" not in c["initial"]["blocking_prerequisites"])]
                deferred = identity.get("external_deferred", {})
                groups = run.get("audit_prerequisites", {})
                for case in cases:
                    result = case["initial"]
                    saved = deferred.get(case["case_id"])
                    if saved and result.get("status") == "blocked" and saved.get("result_fingerprint") == digest(result):
                        dependencies = result.get("blocking_prerequisites", [])
                        observed = digest({dep: groups.get(dep, {}) for dep in dependencies})
                        if saved.get("dependency_fingerprint") != observed:
                            stale.append(case["case_id"])
                require(not stale, "reconsider previously blocked originals after prerequisite changes: " + ", ".join(stale))
            require(all(c["initial"]["status"] in TERMINAL for c in cases), "unexecuted cases remain")
            require(gate.get("discovery_reconciled") is True and nonempty(gate.get("discovery_evidence")),
                    "reconcile runtime controls against inventory before freezing")
            failed = sorted(c["case_id"] for c in cases if c["initial"]["status"] == "failed")
            frozen = [{"id": c["case_id"], "result": c["initial"]} for c in cases]
            self.patch(fact, {"phase": "fix", "failed_ids": failed, "initial_report_hash": digest(frozen),
                              "discovery_evidence": gate["discovery_evidence"], "frozen_at": datetime.now(timezone.utc).isoformat()})
        elif phase == "fix":
            fixes = gate.get("fixes", {})
            by_id = {c["case_id"]: c for c in cases}
            still_open = {i for i in run["failed_ids"] if settlement(by_id[i]) == "open"}
            require(set(fixes) == still_open, "fix evidence must cover every frozen failure that is still open")
            require(all(isinstance(v, dict) and nonempty(v.get("commit")) and nonempty(v.get("validation")) for v in fixes.values()),
                    "each fix needs commit and regression validation evidence")
            self.patch(fact, {"phase": "deploy", "fixes": fixes,
                              "fix_rounds": run.get("fix_rounds", []) + [sorted(fixes)]})
        elif phase == "deploy":
            deployment = gate.get("deployment", {})
            require(nonempty(deployment.get("build")) and nonempty(deployment.get("evidence"))
                    and deployment.get("healthy") is True and deployment.get("migrations_verified") is True,
                    "deployment needs exact build, health/migration verification, and evidence")
            require(deployment.get("target") == run["target"], "deployment target differs from audited environment")
            self.patch(fact, {"phase": "reaudit", "deployment": deployment})
        elif phase == "reaudit":
            if gate.get("retry_fixes") is True:
                require(any(c.get("reaudit", {}).get("status") == "failed" for c in cases)
                        or any(n["meta"].get("reaudit", {}).get("status") == "failed" for n in self.facts()
                               if n["meta"]["audit_key"].startswith("neighbor:")), "no failed re-audit to repair")
                self.patch(fact, {"phase": "fix", "deployment_history": run.get("deployment_history", []) + [run["deployment"]]})
                return self.status()
            blockers = self.completion_blockers(run, cases)
            require(not [b for b in blockers if b.startswith("adjacent")], "adjacent regression controls must pass current deployment: "
                    + "; ".join(b for b in blockers if b.startswith("adjacent")))
            require(not blockers, "failed cases must pass deployed re-audit, close as cannot_reproduce or end as an owner question: "
                    + "; ".join(blockers))
            open_work = gate.get("open_work")
            require(isinstance(open_work, list) and not open_work,
                    "completion guard: open_work must be an empty list (no live lease, gate check, held failure or sweep)")
            require(gate.get("cleanup_verified") is True and nonempty(gate.get("cleanup_evidence")), "verified cleanup required")
            by_id = {c["case_id"]: c for c in cases}
            questions = {i: by_id[i]["resolution"]["question"] for i in run["failed_ids"] if settlement(by_id[i]) == "owner_question"}
            closed = sorted(i for i in run["failed_ids"] if settlement(by_id[i]) == "cannot_reproduce")
            accepted = {i: {k: by_id[i]["resolution"][k] for k in ("decision", "date")}
                        for i in run["failed_ids"] if settlement(by_id[i]) == "owner_accepted"}
            partial = questions or any(c["initial"]["status"] == "blocked" for c in cases)
            self.patch(fact, {"phase": "partial" if partial else "complete", "cleanup_evidence": gate["cleanup_evidence"],
                              "owner_questions": questions, "closed_cannot_reproduce": closed,
                              "accepted_by_owner": accepted})
        else:
            raise ValueError(f"cannot advance phase {phase}")
        return self.status()

    def completion_blockers(self, run: dict, cases: list[dict], facts=None) -> list[str]:
        """Why the re-audit cannot close. A frozen failure settles by a pass (carried across deployments
        unless a later attempt failed), cannot_reproduce, or an owner question. A neighbor must pass the
        current deployment when the latest fix round touched the case it guards; otherwise its latest pass carries."""
        if run.get("phase") != "reaudit":
            return []
        facts = self.facts() if facts is None else facts
        by_id = {c["case_id"]: c for c in cases}
        out = [f"{i} is open" for i in run.get("failed_ids", []) if settlement(by_id[i]) == "open"]
        touched = set(run.get("fixes", {}))
        build = run["deployment"]["build"]
        for neighbor in (f["meta"] for f in facts if f["meta"]["audit_key"].startswith("neighbor:")):
            attempts = neighbor.get("reaudit_attempts") or ([neighbor["reaudit"]] if neighbor.get("reaudit") else [])
            last = attempts[-1] if attempts else {}
            if neighbor["scenario"].get("regression_for") in touched:
                ok = last.get("status") == "passed" and last.get("build") == build
            else:
                ok = last.get("status") == "passed"
            if not ok:
                out.append(f"adjacent {neighbor['case_id']} has no passing re-audit" + (" on the current deployment" if
                           neighbor["scenario"].get("regression_for") in touched else ""))
        return out

    def _cases(self, run: dict, facts=None) -> list[dict]:
        if facts is None:
            facts = self.facts()
        cases = [f["meta"] for f in facts if f["meta"]["audit_key"].startswith("case:")]
        require(len(cases) == len(run["case_ids"]) and {c["case_id"] for c in cases} == set(run["case_ids"]),
                "inventory import incomplete or inconsistent")
        return sorted(cases, key=lambda c: c["case_id"])

    def status(self) -> dict:
        facts = self.facts()
        runs = [f["meta"] for f in facts if f["meta"]["audit_key"] == "run"]
        require(len(runs) == 1, f"expected exactly one run fact; found {len(runs)}")
        run = runs[0]
        cases = self._cases(run, facts)
        counts = {s: sum(c["initial"]["status"] == s for c in cases) for s in ["not_run", *sorted(TERMINAL)]}
        original = set(run.get("inventory_ids", []))
        links = dict(run.get("coverage_links", {}))
        for case in cases:
            parent = case["scenario"].get("parent_id")
            if parent in original:
                links[case["case_id"]] = parent
        with_evidence = {links[c["case_id"]] for c in cases
                         if c["case_id"] in links and c["initial"]["status"] in {"passed", "failed"}}
        sweeps = [f["meta"] for f in facts if f["meta"]["audit_key"].startswith("sweep:")]
        with_evidence.update(check["caseId"] for sweep in sweeps for check in sweep["checks"])
        inventory_counts = dict.fromkeys(["untouched", "partial", "blocked", "passed", "failed"], 0)
        for case in cases:
            if case["case_id"] in original:
                state = case["initial"]["status"]
                if state == "not_run":
                    state = "partial" if case["case_id"] in with_evidence else "untouched"
                inventory_counts[state] += 1
        by_id = {c["case_id"]: c for c in cases}
        settlements = {i: settlement(by_id[i]) for i in run.get("failed_ids", []) if i in by_id}
        return {"project": self.project, "run": self.run, "phase": run["phase"], "counts": counts,
                "settlements": settlements,
                "owner_questions": {i: by_id[i]["resolution"]["question"] for i, s in settlements.items() if s == "owner_question"},
                "owner_accepted": {i: {k: by_id[i]["resolution"][k] for k in ("decision", "date")}
                                   for i, s in settlements.items() if s == "owner_accepted"},
                "completion_blockers": self.completion_blockers(run, cases, facts),
                "readiness": run.get("readiness"),
                "inventory_counts": inventory_counts, "added_cases": len(cases) - len(original) if original else None,
                "coverage_links": links,
                "sweeps": sweeps,
                "smoke": {f["meta"]["case_id"]: f["meta"] for f in facts
                          if f["meta"]["audit_key"].startswith("smoke:")},
                "full_coverage": counts["blocked"] == 0 and counts["not_run"] == 0,
                "failed_ids": run.get("failed_ids", []), "run_meta": run, "cases": cases,
                "regression_neighbors": [f["meta"] for f in facts if f["meta"]["audit_key"].startswith("neighbor:")]}

    def report(self) -> str:
        status = self.status()
        run = status["run_meta"]
        lines = [f"# Audit {self.project}/{self.run}", "", f"Phase: {status['phase']}",
                 f"Original inventory: {json.dumps(status['inventory_counts'], sort_keys=True) if run.get('inventory_ids') else 'awaiting reconciliation'}",
                 f"All cases: {json.dumps(status['counts'], sort_keys=True)}", "",
                 "Blocked cases are untested; they are never counted as passes.", "",
                 f"Target: {run['target']}", f"Initial build: {run['initial_build']}", ""]
        if status["owner_questions"]:
            lines.extend(["## Owner questions (same failure twice; the case ends here until the owner answers)", ""])
            lines.extend(f"- {i}: {q}" for i, q in sorted(status["owner_questions"].items()))
            lines.append("")
        closed = sorted(i for i, s in status["settlements"].items() if s == "cannot_reproduce")
        if closed:
            lines.extend(["## Closed: could not reproduce (counted as passed)", "", *[f"- {i}" for i in closed], ""])
        if status["owner_accepted"]:
            lines.extend(["## Passed by owner decision (the audit's expectation does not apply; not a tested pass)", ""])
            lines.extend(f"- {i} ({d['date']}): {d['decision']}" for i, d in sorted(status["owner_accepted"].items()))
            lines.append("")
        for item in [*status["cases"], *status["regression_neighbors"]]:
            lines.extend([f"## {item['case_id']}: {item['scenario'].get('title', '')}", ""])
            if item.get("resolution"):
                lines.extend([f"Resolution: {item['resolution']['kind']}", ""])
            if item["scenario"].get("regression_for"):
                lines.extend([f"Adjacent regression for: {item['scenario']['regression_for']}", ""])
            for slot, result in [("Initial", item.get("initial", {})),
                                 *[(f"Re-audit attempt {i + 1}", r) for i, r in enumerate(item.get("reaudit_attempts", []))]]:
                if not result:
                    continue
                lines.extend([f"### {slot}: {result.get('status', 'not_run')}", "",
                              f"Role: {result.get('role', 'not executed')} · Build: {result.get('build', 'unobserved')}",
                              f"Expected: {result.get('expected', item['scenario'].get('expected', ''))}",
                              f"Actual: {result.get('actual', 'Not executed')}", ""])
                if result.get("blocker"):
                    lines.extend([f"Blocker: {result['blocker']}", ""])
                lines.extend(f"- {step}" for step in result.get("steps", []))
                lines.append("")
                lines.extend(f"- Evidence: {a['uri']} (SHA256 {a['sha256']})" for a in result.get("evidence", []))
                lines.extend(["", f"Cleanup: {result.get('cleanup', 'not executed')}", ""])
        lines.extend(["## Deployment and cleanup", "", "```json",
                      json.dumps({"deployments": run.get("deployment_history", []) + ([run["deployment"]] if "deployment" in run else []),
                                  "cleanup_evidence": run.get("cleanup_evidence"), "fixes": run.get("fixes", {})}, indent=2),
                      "```", ""])
        return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True)
    parser.add_argument("--org", required=True, help="expected Praxis organization; mismatches fail closed")
    parser.add_argument("--run", required=True)
    sub = parser.add_subparsers(dest="command", required=True)
    init = sub.add_parser("init")
    init.add_argument("--input", required=True)
    init.add_argument("--target", required=True)
    init.add_argument("--build", required=True)
    init.add_argument("--require-readiness", action="store_true",
                      help="refuse discovery verdicts until record-readiness passes (Phase 0 gate)")
    add = sub.add_parser("add-case")
    add.add_argument("--input", required=True)
    reconcile = sub.add_parser("reconcile")
    reconcile.add_argument("--input", required=True, help="JSON object with original inventory and links")
    check = sub.add_parser("check")
    check.add_argument("--case", required=True, nargs="+", help="one or more case IDs sharing a single ledger read")
    record = sub.add_parser("record")
    record.add_argument("--receipt", action="store_true", help="return only the accepted case verdict")
    record.add_argument("--case", required=True)
    record.add_argument("--input", required=True)
    sub.add_parser("record-smoke").add_argument("--input", required=True)
    sub.add_parser("record-batch").add_argument("--input", required=True)
    sub.add_parser("record-sweep").add_argument("--input", required=True)
    sub.add_parser("record-readiness", help="Phase 0: identities, fixture bundles, stacks and per-role smoke").add_argument("--input", required=True)
    resolve = sub.add_parser("resolve", help="cannot_reproduce, owner_question (same failure twice), owner_accepted (owner ruled the expectation does not apply) or reopen")
    resolve.add_argument("--case", required=True)
    resolve.add_argument("--input", required=True)
    advance = sub.add_parser("advance")
    advance.add_argument("--input", required=True)
    sub.add_parser("status")
    sub.add_parser("report")
    sub.add_parser("queue", help="ordered initial audit batches, original coverage and throughput estimate")
    args = parser.parse_args(argv)
    try:
        _praxis.assert_org_matches(args.org)
        audit = Audit(args.project, args.run)
        data = None
        if hasattr(args, "input") and args.command != "record-sweep":
            with open(args.input, encoding="utf-8") as handle:
                data = json.load(handle)
        if args.command == "init":
            output = audit.init(data, args.target, args.build, require_readiness=args.require_readiness)
        elif args.command == "reconcile":
            output = audit.reconcile(data["inventory"], data["links"])
        elif args.command == "check":
            checks = audit.check_many(args.case)
            output = checks[0] if len(checks) == 1 else checks
        elif args.command == "record-smoke":
            output = audit.record_smoke(data)
        elif args.command == "record-batch":
            output = audit.record_batch(data)
        elif args.command == "record-sweep":
            output = audit.record_sweep(Path(args.input))
        elif args.command == "record":
            output = audit.record(args.case, data, receipt=args.receipt)
        elif args.command == "record-readiness":
            output = audit.record_readiness(data)
        elif args.command == "resolve":
            output = audit.resolve(args.case, data)
        elif args.command == "advance":
            output = audit.advance(data)
        elif args.command == "add-case":
            output = audit.add_case(data)
        elif args.command == "queue":
            output = audit_queue(audit.status())
        elif args.command == "report":
            print(audit.report())
            return 0
        else:
            output = audit.status()
        print(json.dumps(output, indent=2))
        return 0
    except (ValueError, OSError, _praxis.PraxisUnreachable) as exc:
        print(json.dumps({"error": str(exc)}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
