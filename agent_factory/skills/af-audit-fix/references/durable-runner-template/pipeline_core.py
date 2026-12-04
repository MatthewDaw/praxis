#!/usr/bin/env python3
"""Decision rules of the repair -> landing gate -> verification -> final pass -> close pipeline.

Stdlib only. Every rule here was earned on a real multi-day audit (see ../repair-loop.md,
../review-and-verification.md and ../final-pass-and-close.md for the why). The drivers (repair queue,
landing gate, recheck runner, watchdog) call these functions; they never re-implement a rule.

State lives under <root>/shared as small JSON files, so a crash or restart resumes exactly:
  leases/<case>.json       repair lease: state, attempts, flags (converge, owner_hands_on, final_pass, ...)
  handoffs/<case>.json     the failing case for a writer: case result, notes, owner decisions
  candidates/<case>.json   a writer's finished change waiting at the landing gate
  recheck-state.json       {"cases": {case: {"state": ...}}} browser verification state
  final-pass.json          the final pass in rounds (mode, round, phase, tip, passed, stalls, ...)
  held.json                final-pass failures held until the current sweep ends
  decisions.jsonl          one line per gate/routing decision (landed, rejected, closed-cannot-reproduce, ...)
  needs-design.jsonl       owner questions: only explicit product-choice claims (question + recommendation)
  handson-queue.jsonl      cases escalated to a hands-on repair (two test-only failures, the same failure twice,
                           a decision asked for without a change)
  owner-list.jsonl         the owner-facing list of cases that need a person
  tracked-cases.json       {"cases": [...]} every case the run promised to settle (a regression lease joins it)
  handson-heartbeat/<case> touched by whoever repairs a hands-on case (a coordinator, or the driver of an automatic
                           hands-on turn while that turn runs)
  lane-reservations.json   {"lanes": {"<n>": {"owner", "purpose", "since"}}}: a reserved lane belongs to its owner; no pipeline
                           path starts, stops, restarts, rebuilds or re-provisions it (lane_reservation, row 124)
  stack-hold.json          {"until"}: automatic writers wait (a hands-on repair owns the verification stack)
  sweep-hold.json          {"until", "why"}: the next sweep waits (e.g. a shared root-cause fix is landing)
  run-complete.json        written only by complete_check() when completion_blockers() is empty

Configuration: <root>/pipeline.json (see pipeline.example.json); every key has a default here.
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import sys
import subprocess
import time
import uuid
from pathlib import Path
import sweep_boundary

sys.path.insert(0, str(Path(__file__).resolve().parent))
import clean_repair  # noqa: E402
import campaign_core  # noqa: E402

DEFAULTS = {
    "run": "audit-run",
    "unit_prefix": "audit-run",
    "max_attempts": 2,                 # ordinary repair attempts per case before it is failing
    "final_pass_attempts": 2,          # attempts for a failure the final pass found
    "cannot_reproduce": "close",       # "close": a no-change claim WITH verbatim-replay evidence closes as passed; "recheck": always browser-recheck first
    # Verification guard (incident-ledger rows 120-121): the done pass reopens every unsettled case into the next sweep;
    # a case reopened `reopen_max` times goes hands-on; past `give_up_after` the guard only reports it (ALERT).
    "guard": {"reopen_max": 2, "give_up_after": 4},
    "writers": {"max": 6, "floor_mb": 3500, "per_writer_mb": 1500, "starts_per_wake": 2},
    "hands_on_stale_s": 1800,
    # Automatic hands-on turn (incident-ledger row 116): no coordinator heartbeat `after_s` after a case went hands-on
    # -> the driver dispatches one dedicated hands-on writer turn; at most `turns` per fix phase; without a coordinator a
    # case never holds the fix phase past `cap_s` (no turn starts that could end later: `turn_s` is a turn's worst case).
    "hands_on_auto": {"after_s": 300, "turns": 2, "cap_s": 3600, "turn_s": 1320, "coordinator_slack_s": 120},
    "stall_skip_s": 360,               # a sweep check with no progress this long is skipped for this sweep
    "window": {"min": 6, "max": 20},
    "neighbors_per_unit": 1,
    "stream_sweep_failures": False,    # opt in: prepare repairs during a frozen sweep; separate gate opt-in requires pinned proof
    "speed_targets": {},               # {route regex: seconds}: the owner's per-page content-ready targets ({} = none)
    "verify_timing": {"margin": 0.75, "loads": 3},   # a verify-first timing passes at <= margin * target over >= loads
    # Clean repair (clean_repair.py): consolidation credit for the size limit, the hotspot trigger's thresholds.
    "clean": {"consolidation": {"bonus_cap": 600, "max_files_cap": 25}, "hotspots": {}, "cleanup": {}},
    "gate": {"max_files": 8, "max_lines": 150, "max_packages": 2,
             "source_re": r"^(apps|packages)/[^/]+/(src|tests)/",
             "forbidden_re": r"(^|/)(package\.json|package-lock\.json|pnpm-lock\.yaml|yarn\.lock|tsconfig[^/]*\.json|vite\.config\.[cm]?[jt]s|vitest\.config\.[cm]?[jt]s|playwright\.config\.[cm]?[jt]s|\.github/|Dockerfile)",
             "test_re": r"\.(test|spec)\.[cm]?[jt]sx?$|/tests?/|/__tests__/"},
}

ACTIVE = ("new", "retry", "running", "candidate", "prepared")
SETTLED_OK = ("passed", "closed", "needs-design")
CNR = "closed-cannot-reproduce"
_NOT_A_FAILURE = re.compile(r"refunded|usage limit|infrastructure|not charged|hands-on|released to the pipeline|"
                            r"routed to a browser recheck|triage sweep|owner decision", re.I)
WEAKENING = re.compile(r"\.(skip|only|todo)\(|\bx(it|describe)\(|@ts-(ignore|expect-error|nocheck)|eslint-disable|istanbul ignore|c8 ignore|"
                       r"toBeTruthy\(\)|toBeDefined\(\)|expect\(true\)|expect\.anything\(\)|\.not\.toThrow\(\)")


def now() -> float:
    return time.time()


def rj(path: Path, default):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return default


def wj(path: Path, value) -> None:
    """Atomic JSON write: a reader never sees half a file."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(value, indent=1, sort_keys=True))
    tmp.replace(path)


def append_jsonl(path: Path, row: dict) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as handle:
        handle.write(json.dumps(row, sort_keys=True) + "\n")


def rows(path: Path) -> list[dict]:
    try:
        return [json.loads(line) for line in Path(path).read_text().splitlines() if line.strip()]
    except OSError:
        return []


def failure_sig(note) -> str | None:
    """Why an attempt failed, with numbers, hashes and attempt counters masked; None when the note is not a failure."""
    text = str(note or "").strip()
    if not text or _NOT_A_FAILURE.search(text):
        return None
    text = re.sub(r"^final pass failure \(repair attempt \d+ of \d+\):\s*", "", text, flags=re.I)
    text = re.sub(r"[0-9a-f]{7,40}|\d+", "#", text.lower())
    return re.sub(r"\s+", " ", text)[:140].strip() or None


# A writer that ran out of time or gave up is a spent attempt, never "could not reproduce" (incident-ledger row 120).
GAVE_UP = re.compile(r"not repaired|\bincomplete\b|budget (?:ran out|was exhausted|exhausted|used up)|(?:time|turn|minute) budget|"
                     r"ran out of (?:time|budget|the)|out of (?:the )?(?:\d+-minute )?(?:time|budget)|within the (?:\d+-minute |turn |time )?budget|"
                     r"gave up|giving up|\bblocked\b|timed out|could not (?:finish|complete)|did not (?:finish|complete)|not (?:yet )?verified|"
                     r"stopped (?:before|without)", re.I)
GAVE_UP_NOTE = "writer gave up or ran out of time (not a could-not-reproduce); retried"


def gave_up(text) -> bool:
    return bool(GAVE_UP.search(str(text or "")))


def split_root(case: str) -> str | None:
    return case.split("--s")[0] if "--s" in case else None


def _norm(text) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip().lower()


TIMING_CLAUSE = re.compile(r"(\d+(?:\.\d+)?)\s*(ms|s|secs?|seconds?)\b", re.I)


# ---- lane reservations (row 124) --------------------------------------------------------------------
# shared/lane-reservations.json {"lanes": {"<n>": {"owner", "purpose", "since"}}} hands a lane's stack to other work (a refactor
# agent, say) during a deliberate pause. While a lane is reserved NO pipeline path starts, stops, restarts, enables, kills,
# rebuilds or re-provisions it or its units. Every lane-touching path asks the helpers below (lane-stack.sh asks through this
# file's `lane-reserved` command); read-only queries (is-active, show, health, status, origin) still work. Release = remove
# the lane's entry; the very next pass handles it normally again.
RESERVATIONS_FILE = "lane-reservations.json"
SYSTEMCTL_MUTATING = {"start", "stop", "restart", "try-restart", "reload-or-restart", "enable", "disable", "kill",
                      "reset-failed", "mask", "unmask"}
LANE_UNIT = re.compile(r"-(?:lane|sup|recheck)@(\d+)\.(?:service|timer)$")


def lane_reservation(root, lane) -> dict | None:
    """The reservation entry of `lane` ({} for an entry with no fields: it still reserves), or None. An unreadable file reserves nothing."""
    lanes = rj(Path(root) / "shared" / RESERVATIONS_FILE, {}).get("lanes")
    if not isinstance(lanes, dict) or str(lane) not in lanes:
        return None
    return lanes[str(lane)] if isinstance(lanes[str(lane)], dict) else {}


def reserved_systemctl(root, args) -> tuple[str, dict] | None:
    """(lane, entry) when this `systemctl --user <args>` call would change a unit of a reserved lane, else None."""
    words = [str(a) for a in args if not str(a).startswith("-")]
    if not words or words[0] not in SYSTEMCTL_MUTATING:
        return None
    for unit in words[1:]:
        m = LANE_UNIT.search(unit)
        if m and (entry := lane_reservation(root, m.group(1))) is not None:
            return m.group(1), entry
    return None


def recheck_steps(hand: dict) -> dict:
    """What verify-first must replay verbatim: the role, viewport, route, expected text and steps of the handoff's
    latest failing result, with model-selection ("model: ...") lines dropped."""
    res = ((hand or {}).get("case") or {}).get("result") or {}
    steps = res.get("steps") or []
    if isinstance(steps, str):
        steps = [x for x in re.split(r"\s*\d+\.\s+", steps) if x.strip()]
    steps = [str(x).strip() for x in steps if str(x).strip() and not str(x).strip().lower().startswith("model:")]
    return {"role": res.get("role"), "viewport": res.get("viewport"), "route": res.get("route"),
            "expected": res.get("expected"), "steps": steps}


# Every prompt file and the placeholders its renderer fills. Prompts carry literal JSON examples ({"verdict": ...}), so they are
# NEVER rendered with str.format: a stray brace there made every writer die in 0.4 s with KeyError(' status') (incident 118).
# Drivers render a prompt with render_prompt(), which fills only the declared {name} placeholders and leaves every other brace alone.
PROMPT_FIELDS = {
    "checker-rules.md": {"speed_targets"},
    "checker-turn.md": {"tip", "origin", "case", "role", "viewport", "route", "steps", "expected", "verdict_file", "progress_file",
                        "checker_rules"},
    "handson-turn.md": {"case", "fail_sigs", "last_failure", "wip_refs", "recheck"},
    "review-fix.md": {"worktree", "turn", "files", "owner_rules", "reasons", "evidence", "diff"},
    "review-rules.md": {"owner_rules", "clean_rules"},
    "worker-rules.md": {"wt", "branch", "budget", "handoff", "owner_rules", "origin", "turn", "max_files", "max_lines", "max_packages",
                        "clean_rules"},
    # Clean repair (clean_repair.py): the shared rules block, the hotspot consolidation turn and the continuous cleanup lane's chunk turn.
    "clean-repair-rules.md": set(),
    "consolidation-turn.md": {"reason", "wt", "branch", "budget", "turn", "key", "files", "owner_rules", "clean_rules", "safety_net"},
    "cleanup-chunk.md": {"area", "targets", "wt", "branch", "budget", "turn", "tier", "max_lines", "tier_rules"},
}


def render_prompt(name: str, fields: dict) -> str:
    """prompts/<name> with its declared placeholders filled from fields (missing ones become ""); other braces stay literal."""
    declared = PROMPT_FIELDS[name]
    extra = set(fields) - declared
    if extra:
        raise KeyError(f"{name}: undeclared prompt fields {sorted(extra)}")
    text = (Path(__file__).resolve().parent / "prompts" / name).read_text()
    if "clean_rules" in declared and "clean_rules" not in fields:   # one shared block, never copied into a prompt
        fields = {**fields, "clean_rules": clean_rules()}
    return re.sub(r"\{(" + "|".join(sorted(declared)) + r")\}", lambda m: str(fields.get(m.group(1), "")), text)


def clean_rules() -> str:
    """The shared clean-repair rules block (prompts/clean-repair-rules.md), pasted into writer, reviewer, consolidation prompts."""
    return (Path(__file__).resolve().parent / "prompts" / "clean-repair-rules.md").read_text().strip()


def checker_rules(speed_targets: dict | None = None) -> str:
    """The checker (audit/recheck turn) rules from prompts/checker-rules.md, with the operator's per-page speed targets."""
    text = (Path(__file__).resolve().parent / "prompts" / "checker-rules.md").read_text()
    targets = "; ".join(f"pages matching `{k}` pass at {float(v):g} s or less" for k, v in (speed_targets or {}).items())
    return text.replace("{speed_targets}", targets + "." if targets else
                        "none configured: judge every page against the scenario's own budget.")


def product_choice(claim) -> dict | None:
    """An explicit product-choice claim, the only thing that becomes an owner question:
    {"question": "...", "recommendation": "...", "options"?: [...]} with a question AND a recommendation."""
    if isinstance(claim, dict) and str(claim.get("question") or "").strip() and str(claim.get("recommendation") or "").strip():
        return {k: claim[k] for k in ("question", "recommendation", "options") if k in claim}
    return None


def merge(base: dict, extra: dict) -> dict:
    out = dict(base)
    for key, value in (extra or {}).items():
        out[key] = merge(out[key], value) if isinstance(value, dict) and isinstance(out.get(key), dict) else value
    return out


class Pipeline:
    def __init__(self, root, config: dict | None = None):
        self.root = Path(root)
        self.sh = self.root / "shared"
        self.cfg = merge(DEFAULTS, rj(self.root / "pipeline.json", {}) if config is None else config)
        self.leases = self.sh / "leases"
        self.handoffs = self.sh / "handoffs"
        self.candidates = self.sh / "candidates"
        self.recheck_file = self.sh / "recheck-state.json"
        self.final_file = self.sh / "final-pass.json"
        self.held_file = self.sh / "held.json"
        self.decisions = self.sh / "decisions.jsonl"
        self.needs_design = self.sh / "needs-design.jsonl"
        self.owner_list = self.sh / "owner-list.jsonl"
        self.converge_log = self.sh / "convergence-log.jsonl"
        self.handson_queue = self.sh / "handson-queue.jsonl"
        self.heartbeats = self.sh / "handson-heartbeat"
        self.stack_hold = self.sh / "stack-hold.json"
        self.sweep_hold = self.sh / "sweep-hold.json"
        self.recheck_warmup = self.sh / "recheck-warmup.json"
        self.tracked = self.sh / "tracked-cases.json"
        self.complete_file = self.sh / "run-complete.json"
        self.blockers_file = self.sh / "completion-blockers.json"
        self.pause_file = self.sh / "deliberate-pause.json"   # row 123: an owner's deliberate pause (see paused())
        self.reverify_file = self.sh / "reverify-held.json"   # row 132: foreign code landed under held failures (see reverify_stale_held())

    def lane_reserved(self, lane) -> dict | None:
        """The reservation entry of a lane another party owns (see lane_reservation), or None."""
        return lane_reservation(self.root, lane)

    def paused(self) -> dict | None:
        """The owner's deliberate pause (shared/deliberate-pause.json {"since", "why", "by", "resume"}), or None. While it exists and no
        sweep runs: no held failure is released, no writer starts, the fix phase starts no sweep, the guard reopens nothing,
        the run never completes, and the watchdog and overseer read it as deliberate, not a stall. A running sweep finishes
        (every check gets its verdict); its failures stay held. Resume = move the file away (row 123)."""
        return rj(self.pause_file, None) if self.pause_file.exists() else None

    # ---- small state accessors -------------------------------------------------------------------
    def lease(self, case: str) -> dict:
        return rj(self.leases / f"{case}.json", {})

    def save_lease(self, case: str, lease: dict) -> None:
        wj(self.leases / f"{case}.json", lease)

    def all_leases(self) -> dict:
        return {p.stem: rj(p, {}) for p in sorted(self.leases.glob("*.json"))}

    def handoff(self, case: str) -> dict:
        return rj(self.handoffs / f"{case}.json", {})

    def recheck(self) -> dict:
        return rj(self.recheck_file, {"cases": {}})

    def set_recheck(self, case: str, **fields) -> None:
        self.sh.mkdir(parents=True, exist_ok=True)
        with (self.sh / "recheck-state.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            st = self.recheck()
            st["cases"].setdefault(case, {}).update(fields)
            wj(self.recheck_file, st)

    def final(self) -> dict:
        return rj(self.final_file, {})

    def decide(self, case: str, decision: str, **fields) -> None:
        append_jsonl(self.decisions, {"ts": now(), "case": case, "decision": decision, **fields})

    # ---- attempts and convergence ----------------------------------------------------------------
    def attempt_cap(self, lease: dict) -> int:
        """Converge and hands-on cases have no cap: they stop only by the convergence rule (the same failure twice)."""
        if lease.get("owner_hands_on") or lease.get("converge"):
            return 10 ** 6
        if lease.get("final_pass"):
            return int(self.cfg["final_pass_attempts"])
        return int(self.cfg["max_attempts"])

    def converge_gate(self, case: str) -> str | None:
        """Call before every new writer attempt on a converge lease. Records why the previous attempt failed and stops
        blind repetition. Two test-only failures, or the same failure twice, go to a HANDS-ON repair (a person or the
        coordinator takes the case; shared/handson-queue.jsonl), not to the owner. Only an explicit product-choice claim
        (question + recommendation, see product_choice) becomes an owner question. Returns why it stopped, or None."""
        lease = self.lease(case)
        if not lease.get("converge") or not lease.get("attempts"):
            return None
        if int(lease.get("test_only_failures") or 0) >= 2:
            return self.escalate_hands_on(case, "two test-only failures: the writers keep avoiding the product change")
        sig = failure_sig(lease.get("last_note"))
        if not sig:
            return None
        seen = lease.setdefault("fail_sigs", [])
        if sig not in seen:
            seen.append(sig)
            self.save_lease(case, lease)
            return None
        append_jsonl(self.converge_log, {"ts": now(), "case": case, "event": "convergence-stop", "sig": sig})
        choice = product_choice(lease.get("product_choice"))
        if not choice:
            return self.escalate_hands_on(case, f"the same failure twice: {str(lease.get('last_note'))[:200]}")
        res = (self.handoff(case).get("case") or {}).get("result") or {}
        question = (f"{case} failed twice for the same reason after {lease.get('attempts')} repair attempts: "
                    f"{str(lease.get('last_note'))[:260]}. Product choice for {res.get('route') or 'the reported page'} as "
                    f"{res.get('role') or 'the audited role'}: {choice['question']} Recommendation: {choice['recommendation']}")
        return self.ask_owner(case, question, "the same failure twice, with a product-choice claim")

    def ask_owner(self, case: str, question: str, why: str) -> str:
        lease = self.lease(case)
        lease.update(state="needs-design", converge_stopped=now(), question=question)
        self.save_lease(case, lease)
        append_jsonl(self.needs_design, {"ts": now(), "case": case, "kind": "product-choice", "question": question})
        append_jsonl(self.owner_list, {"ts": now(), "case": case, "why": why, "question": question})
        return question

    def escalate_hands_on(self, case: str, why: str) -> str:
        """Hand the case to a hands-on repair: no automatic writer dispatches it while its heartbeat is fresh; with no
        heartbeat for hands_on_stale_s it returns to the pipeline as a converge lease (release_stale_hands_on)."""
        lease = self.lease(case)
        since, turns, retries = self.handson_clock(lease, now())
        lease.update(owner_hands_on=True, converge=True, state="new", hands_on_since=now(), escalated=why[:300],
                     escalations=int(lease.get("escalations") or 0) + 1, handson_failure=str(lease.get("last_note") or "")[:400],
                     last_note=f"hands-on: {why}"[:200], handson_clock_since=since, auto_handson_turns=turns,
                     auto_handson_stale_retries=retries, auto_handson_active=False)
        self.save_lease(case, lease)
        res = (self.handoff(case).get("case") or {}).get("result") or {}
        # A hands-on handoff note for whoever takes the case, never an owner question (those need a product-choice claim).
        detail = (f"hands-on handoff: {why[:300]}. Failure signatures: {' | '.join(str(x)[:120] for x in (lease.get('fail_sigs') or [])[-2:])}. "
                  f"Replay the recheck verbatim: {res.get('route') or 'the reported page'} as {res.get('role') or 'the audited role'} "
                  f"({res.get('viewport') or 'recorded viewport'}), expected: {str(res.get('expected') or 'see the handoff')[:200]}. Find the "
                  f"product defect instead of repeating the prior approach; an automatic hands-on turn starts if no coordinator "
                  f"heartbeat appears within {self.cfg['hands_on_auto']['after_s'] // 60} min.")
        append_jsonl(self.handson_queue, {"ts": now(), "case": case, "why": why[:600], "detail": detail[:900]})
        append_jsonl(self.converge_log, {"ts": now(), "case": case, "event": "escalated-hands-on", "why": why[:200]})
        return f"hands-on: {why}"

    def charge(self, case: str, note: str) -> str:
        """A failed attempt: count it, keep the reason, and settle the lease if its cap is reached."""
        lease = self.lease(case)
        lease["attempts"] = int(lease.get("attempts") or 0) + 1
        if re.search(r"test-only", str(note), re.I):
            lease["test_only_failures"] = int(lease.get("test_only_failures") or 0) + 1
        lease["last_note"] = note
        lease["state"] = "failing" if lease["attempts"] >= self.attempt_cap(lease) else "retry"
        self.save_lease(case, lease)
        return lease["state"]

    # ---- writer results: verify first, cannot reproduce, no-change claims -----------------------
    def speed_target(self, route) -> float | None:
        """The owner's per-page target in seconds for a route (the longest matching speed_targets key), or None."""
        hits = [(len(k), float(v)) for k, v in (self.cfg.get("speed_targets") or {}).items() if re.search(k, str(route or ""))]
        return max(hits)[1] if hits else None

    def verify_first(self, result: dict, turn_dir, hand: dict | None = None) -> str | None:
        """The writer replayed the RECHECK'S OWN steps verbatim in a real browser on its patched build and they passed:
        the handoff's role and viewport, every step (model lines dropped), judged against its whole expected text, with
        an existing evidence file; a timing clause passes only at verify_timing.margin of the target over
        verify_timing.loads loads (the recheck stack is loaded). None when satisfied, else the reason."""
        ev = (result or {}).get("recheck_evidence")
        if not isinstance(ev, dict):
            return "no recheck_evidence (run the case's own recheck steps on the patched build in a browser first)"
        if ev.get("passed") is not True:
            return "recheck_evidence does not say passed: the case's own steps still fail on the patched build"
        if not [s for s in ev.get("steps") or [] if str(s).strip()]:
            return "recheck_evidence lists no steps"
        files = [Path(str(f)) for f in ev.get("evidence") or []]
        if not any((f if f.is_absolute() else Path(turn_dir) / f).exists() for f in files):
            return "recheck_evidence names no existing evidence file"
        want = recheck_steps(hand)
        for key in ("role", "viewport"):
            if want[key] and _norm(ev.get(key)) != _norm(want[key]):
                return f"recheck_evidence {key} {ev.get(key)!r} is not the recheck's {key} {want[key]!r}"
        done = [_norm(x.get("step") if isinstance(x, dict) else x) for x in ev.get("steps") or []]
        missing = [x for x in want["steps"] if not any(_norm(x) in d for d in done)]
        if missing:
            return "recheck_evidence does not replay the recheck's steps verbatim; missing: " + "; ".join(missing)[:240]
        if want["expected"] and _norm(want["expected"])[:80] not in _norm(ev.get("expected")):
            return "recheck_evidence does not judge against the recheck's expected text (copy it verbatim)"
        clause = TIMING_CLAUSE.search(str(want["expected"] or ""))
        if clause:
            target = self.speed_target(want["route"])
            if target is None:
                target = float(clause.group(1)) / (1000 if clause.group(2).lower() == "ms" else 1)
            vt = self.cfg["verify_timing"]
            limit = round(target * float(vt["margin"]), 3)
            loads = [float(x) for x in ev.get("load_times_s") or []]
            if len(loads) < int(vt["loads"]) or max(loads) > limit:
                return (f"timing clause: load_times_s {loads} must hold at least {vt['loads']} loads each at or under "
                        f"{limit:g} s ({float(vt['margin']):.0%} of the {target:g} s target; the recheck stack is loaded)")
        return None

    def on_writer_result(self, case: str, result: dict, turn_dir) -> str:
        """Route a finished writer turn. Returns the route taken:
        candidate | cannot-reproduce-closed | routed-to-recheck | not-submitted."""
        lease = self.lease(case)
        changed = [f for f in result.get("changed_files") or [] if not re.search(self.cfg["gate"]["test_re"], f)]
        no_change = not changed
        if no_change and result.get("needs_design"):
            choice = product_choice(result["needs_design"])
            if not choice:   # a decision asked for without a change and without a recommendation: a person looks first
                self.escalate_hands_on(case, "the writer asked for a decision without a change: "
                                       + str(result["needs_design"])[:240])
                return "hands-on"
            lease.update(product_choice=choice)
            self.save_lease(case, lease)
            self.ask_owner(case, f"{choice['question']} Recommendation: {choice['recommendation']}", "product-choice claim")
            return "needs-design"
        if no_change:
            summary = str(result.get("summary") or "")
            if gave_up(summary):
                # Ran out of time or gave up: a spent attempt with a CONSTANT note, so two give-ups are "the same failure
                # twice" for converge_gate (hands-on), never a pass (row 120)
                lease.update(gave_up_summary=summary[:400])
                self.save_lease(case, lease)
                self.charge(case, GAVE_UP_NOTE)
                return "not-submitted"
            in_loop = lease.get("converge") or lease.get("final_pass") or lease.get("owner_hands_on")
            replayed = self.verify_first(result, turn_dir, self.handoff(case)) is None
            if self.cfg["cannot_reproduce"] == "close" and replayed and not in_loop and not lease.get("no_change_routed"):
                self.close_cannot_reproduce(case, summary or "writer could not reproduce", replay_verified=True)
                return "cannot-reproduce-closed"
            self.route_no_change(case, summary or "no product change")
            return "routed-to-recheck"
        if lease.get("converge") or lease.get("final_pass") or self.cfg.get("verify_first_always", True):
            why = self.verify_first(result, turn_dir, self.handoff(case))
            if why:
                self.charge(case, "verify-first: " + why)
                return "not-submitted"
        lease["state"] = "candidate"
        self.save_lease(case, lease)
        # everything the landing gate re-checks travels with the candidate (landing_gate.py)
        wj(self.candidates / f"{case}.json", {"case": case, "ts": now(), "files": result.get("changed_files"),
                                              "changed_files": result.get("changed_files"), "sha": result.get("commit"),
                                              "no_change_proof": result.get("no_change_proof"),
                                              "recheck_evidence": result.get("recheck_evidence"), "turn_dir": str(turn_dir),
                                              **{k: result[k] for k in ("covers", "split_off", "needs_migration") if result.get(k)}})
        return "candidate"

    def on_writer_crash(self, case: str, exc: BaseException, model_started: bool, t: float | None = None) -> str:
        """The writer driver raised. Before the model turn started (building the prompt, taking the tree) it is infrastructure: the
        attempt is refunded, the retry backs off 2..30 min, the note is not a failure signature (so it never drives a convergence
        stop) and shared/ALERT names it on the 1st and 3rd crash. After the turn started it is an attempt used. Returns
        "refunded" | "charged". Drivers call it from their except block and print the full traceback (incident 118)."""
        t = t or now()
        lease = self.lease(case)
        why = f"{type(exc).__name__}: {exc}"
        if model_started:
            lease.update(state="retry", next_at=t + 120, last_note=f"writer crashed: {why}"[:200])
            self.save_lease(case, lease)
            return "charged"
        n = int(lease.get("crash_refunds") or 0) + 1
        lease.update(state="retry", attempts=max(0, int(lease.get("attempts") or 0) - 1), crash_refunds=n,
                     next_at=t + min(1800, 120 * 2 ** min(n, 4)),
                     last_note=f"infrastructure (writer crashed before the model turn; attempt refunded): {why}"[:200])
        self.save_lease(case, lease)
        if n in (1, 3):
            with (self.sh / "ALERT").open("a") as f:
                f.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S%z')} wire=writer crashed before the model turn on {case} "
                        f"({n}x, not charged): {why[:160]}\n")
        return "refunded"

    def close_cannot_reproduce(self, case: str, why: str, replay_verified: bool = False) -> None:
        """Could not reproduce = passed, no attempt charged, ONLY for an explicit no-change claim backed by verbatim-replay
        evidence (replay_verified: verify_first passed on the writer's result). Without it the case goes to a browser
        recheck on the tip instead (route_no_change): no path closes a case blind (row 120)."""
        if not replay_verified:
            return self.route_no_change(case, f"could-not-reproduce without verbatim-replay evidence: {why}"[:300])
        lease = self.lease(case)
        lease.update(state="landed", closed_cannot_reproduce=now(), last_note=f"closed: could not reproduce ({why})"[:200])
        self.save_lease(case, lease)
        self.set_recheck(case, state=CNR, closed_ts=now(), reason=str(why)[:300], replay_verified=now())
        self.decide(case, CNR, reasons=[str(why)[:300]])

    def route_no_change(self, case: str, why: str) -> None:
        """A no-change claim inside the loop goes straight to a browser recheck on the current tip (the next sweep),
        never reject-and-requeue: pass -> closed as passed; fail -> requeued with "the failure reproduces"."""
        lease = self.lease(case)
        lease.update(state="landed", landed=now(), no_change_routed=True,
                     no_change_routes=int(lease.get("no_change_routes") or 0) + 1,
                     last_note=f"routed to a browser recheck on the tip (no change: {why})"[:200])
        self.save_lease(case, lease)
        self.set_recheck(case, state="landed", landed_ts=now(), kind="no-change", note=str(why)[:300])
        self.decide(case, "recheck-without-change", reasons=[str(why)[:300]])

    # ---- the landing gate's mechanical rules -----------------------------------------------------
    def gate_mechanical(self, files: list[str], added_lines: list[str], result: dict, changed_lines: int,
                        added: int | None = None, deleted: int = 0) -> list[str]:
        """Reasons the gate rejects before the reviewer model reads the diff. Empty list = go on to the reviewer.
        With added/deleted line counts the size limit is the CLEAN-REPAIR one: a repair that declares a true consolidation may
        exceed it by the lines it deletes (clean_repair.size_limit); without them the plain limit applies."""
        g = self.cfg["gate"]
        reasons = []
        product = [f for f in files if not re.search(g["test_re"], f)]
        tests = [f for f in files if re.search(g["test_re"], f)]
        if not product and not (result or {}).get("no_change_proof"):
            reasons.append("test-only change without a no_change_proof: a test cannot repair a product failure")
        if product and not tests:
            reasons.append("product change without an added or updated regression test")
        if added is None:
            if len(files) > g["max_files"] or changed_lines > g["max_lines"]:
                reasons.append(f"scope: {len(files)} files / {changed_lines} lines (limit {g['max_files']} / {g['max_lines']})")
        else:
            reasons += clean_repair.size_limit(g["max_lines"], g["max_files"], added, deleted, len(files), result,
                                               self.cfg["clean"]["consolidation"])["reasons"]
        bad = [f for f in files if re.search(g["forbidden_re"], f) or not re.search(g["source_re"], f)]
        if bad:
            reasons.append("scope: files outside the repairable source tree: " + ", ".join(bad[:5]))
        packages = {"/".join(f.split("/")[:2]) for f in files}
        if len(packages) > g["max_packages"]:
            reasons.append(f"scope: {len(packages)} packages (limit {g['max_packages']})")
        weak = [line for line in added_lines if WEAKENING.search(line)]
        if weak:
            reasons.append("test weakening: " + weak[0][:120])
        return reasons

    # ---- hotspots (clean repair, clean_repair.Hotspots) --------------------------------------------
    def hotspots(self) -> "clean_repair.Hotspots":
        return clean_repair.Hotspots(self.sh, self.cfg["clean"].get("hotspots"))

    def note_regression(self, case: str) -> list[dict]:
        """A case that passed (or a sweep neighbor) fails now: count a regression against the files and concept of the fixes that
        landed in its unit. May pause a hotspot and queue a consolidation item (returned)."""
        lease = self.lease(case)
        files = lease.get("landed_files") or self.recheck()["cases"].get(case, {}).get("landed_files") or []
        if not files:
            return []
        return self.hotspots().record("regression", case, files, lease.get("concept"))

    # ---- hands-on repairs -------------------------------------------------------------------------
    def heartbeat_age(self, case: str, t: float | None = None, lease: dict | None = None) -> float:
        """Seconds since the hands-on heartbeat or since the lease went hands-on, whichever is later (a heartbeat left over
        from an earlier hands-on cycle must not make a fresh escalation look stale at once)."""
        t = t or now()
        lease = self.lease(case) if lease is None else lease
        try:
            last = (self.heartbeats / case).stat().st_mtime
        except OSError:
            last = 0.0
        return t - max(last, float(lease.get("hands_on_since") or 0))

    # ---- automatic hands-on turns (incident-ledger row 116) ----------------------------------------
    # A case escalated hands-on with nobody to take it used to cycle: no heartbeat -> released as a converge case after
    # hands_on_stale_s -> the writer fails the same way -> hands-on again (one case held a fix phase for 2.5 h). Now the
    # driver dispatches one dedicated hands-on turn (prompts/handson-turn.md) that keeps the heartbeat itself; a stale
    # release after such a turn retries hands-on once, then parks the case for the next sweep's browser recheck.
    def coordinator_age(self, case: str, lease: dict, t: float | None = None) -> float | None:
        """Seconds since a COORDINATOR heartbeat, or None when none was written since the case went hands-on. The
        automatic turn writes the same file: nothing during one, or up to its end (auto_hb_end), counts."""
        t = t or now()
        if lease.get("auto_handson_active"):
            return None
        try:
            m = (self.heartbeats / case).stat().st_mtime
        except OSError:
            return None
        slack = self.cfg["hands_on_auto"]["coordinator_slack_s"]
        if m <= max(float(lease.get("hands_on_since") or 0) - slack, float(lease.get("auto_hb_end") or 0)):
            return None
        return max(0.0, t - m)

    def handson_clock(self, lease: dict, t: float) -> tuple[float, int, int]:
        """(clock start, automatic turns, stale retries). The clock restarts once per fix phase (final-pass.json
        fix_started_ts), so a case that comes back hands-on within the same fix phase keeps its spent time and turns."""
        fs = float(self.final().get("fix_started_ts") or 0)
        s = float(lease.get("handson_clock_since") or 0)
        if not s or s < fs or t - s > 4 * self.cfg["hands_on_auto"]["cap_s"]:
            return t, 0, 0
        return s, int(lease.get("auto_handson_turns") or 0), int(lease.get("auto_handson_stale_retries") or 0)

    def handson_decision(self, case: str, lease: dict | None = None, t: float | None = None) -> tuple[str, str]:
        """("none"|"coordinator"|"busy"|"wait"|"dispatch"|"park", why) for one lease. Read-only.
        coordinator: a fresh coordinator heartbeat -> its case; never dispatched or parked. busy: an automatic turn runs,
        or the case is at the gate / landed. dispatch: no coordinator heartbeat `after_s` after the case went hands-on, or
        the retry turn is due. park: the turns are spent, or no turn can still end within `cap_s` of the clock start."""
        t = t or now()
        lease = self.lease(case) if lease is None else lease
        auto = self.cfg["hands_on_auto"]
        if not lease.get("owner_hands_on"):
            return "none", ""
        ca = self.coordinator_age(case, lease, t)
        if ca is not None and ca < self.cfg["hands_on_stale_s"]:
            return "coordinator", f"coordinator heartbeat {int(ca // 60)} min old"
        if lease.get("auto_handson_active") or lease.get("state") not in ("new", "retry"):
            return "busy", f"state {lease.get('state')}"
        since, turns, _ = self.handson_clock(lease, t)
        if turns >= auto["turns"]:
            return "park", f"{turns} automatic hands-on turns did not land it"
        if t - since + auto["turn_s"] > auto["cap_s"]:
            return "park", f"hands-on {int((t - since) // 60)} min without a coordinator; no turn can end within the {auto['cap_s'] // 60}-min cap"
        if turns == 0:
            waited = t - max(float(lease.get("hands_on_since") or since), float(lease.get("auto_hb_end") or 0))
            if waited < auto["after_s"]:
                return "wait", f"waiting for a coordinator heartbeat ({int(waited)} s of {auto['after_s']} s)"
            return "dispatch", f"no coordinator heartbeat {int(waited // 60)} min after the case went hands-on"
        return "dispatch", f"automatic hands-on retry (turn {turns + 1} of {auto['turns']})"

    def handson_tick(self, t: float | None = None, alive: set | frozenset = frozenset()) -> dict:
        """One pass over hands-on leases: park every case due for it (the cap holds whatever blocks writers), and return
        the cases due for an automatic hands-on turn. The repair driver calls it every wake, then for each case in
        "dispatch" (after its own memory/slot/hold checks): start_auto_handson -> run the turn with prompts/handson-turn.md
        while touching the heartbeat -> on_writer_result -> auto_handson_turn_end. `alive`: cases with a live worker."""
        t = t or now()
        out = {"dispatch": [], "parked": [], "decisions": {}}
        for case, lease in self.all_leases().items():
            if not lease.get("owner_hands_on") or case in alive:
                continue
            act, why = self.handson_decision(case, lease, t)
            out["decisions"][case] = [act, why]
            if act == "park":
                self.park_hands_on(case, why)
                out["parked"].append(case)
            elif act == "dispatch":
                out["dispatch"].append(case)
        return out

    def start_auto_handson(self, case: str, why: str = "", t: float | None = None) -> dict:
        """Mark the lease as running an automatic hands-on turn (state running; the turn's driver keeps the heartbeat)."""
        t = t or now()
        lease = self.lease(case)
        since, turns, retries = self.handson_clock(lease, t)
        lease.update(handson_clock_since=since, auto_handson_turns=turns + 1, auto_handson_stale_retries=retries,
                     auto_handson_active=True, auto_handson_started=t, state="running", started=t)
        self.save_lease(case, lease)
        append_jsonl(self.converge_log, {"ts": t, "case": case, "event": "auto-hands-on-dispatch", "turn": turns + 1, "why": why[:200]})
        return lease

    def auto_handson_turn_end(self, case: str, t: float | None = None) -> dict:
        """Call when an automatic hands-on turn ends (any outcome, after on_writer_result). Its heartbeats stop counting;
        a turn that handed the case back (candidate, routed to a recheck, closed) ends the hands-on state. The clock and
        turn count stay for this fix phase."""
        t = t or now()
        lease = self.lease(case)
        if not lease.get("auto_handson_active"):
            return lease
        lease.update(auto_handson_active=False, auto_hb_end=t)
        if lease.get("state") == "running":
            lease.update(state="retry", next_at=t + 60)   # the turn died before a result: the next decision retries or parks
        if lease.get("state") not in ("new", "retry"):
            lease["owner_hands_on"] = False
            append_jsonl(self.converge_log, {"ts": t, "case": case, "event": "auto-hands-on-handed-back", "state": lease.get("state")})
        self.save_lease(case, lease)
        return lease

    def park_hands_on(self, case: str, why: str) -> None:
        """No coordinator, the automatic turns spent or the cap reached: the case leaves the fix phase and goes to the
        next sweep's browser recheck on the tip (pass closes it; fail requeues it as a converge case, fresh clock)."""
        t = now()
        lease = self.lease(case)
        lease.update(state="landed", owner_hands_on=False, auto_handson_active=False, converge=True, handson_parked=t,
                     handson_parks=int(lease.get("handson_parks") or 0) + 1,
                     last_note=f"hands-on parked ({why}); the next sweep's browser recheck decides it"[:200])
        self.save_lease(case, lease)
        self.set_recheck(case, state="landed", kind="handson-parked", landed_ts=t, note=why[:300])
        self.decide(case, "recheck-without-change", route="handson-parked", reasons=[why[:300]])
        append_jsonl(self.handson_queue, {"ts": t, "case": case, "why": "hands-on parked: no coordinator; automatic turns spent or cap reached", "detail": why[:900]})
        append_jsonl(self.converge_log, {"ts": t, "case": case, "event": "hands-on-parked", "why": why[:200]})

    def handson_prompt(self, case: str, wip_refs: list[str] | None = None) -> str:
        """prompts/handson-turn.md for an automatic hands-on turn (appended to the worker rules): both failure
        signatures, the last failure, the case's unverified WIP refs and the recheck to replay verbatim."""
        lease = self.lease(case)
        fields = {"case": case, "fail_sigs": " | ".join(str(x) for x in (lease.get("fail_sigs") or [])[-2:]) or "(not recorded)",
                  "last_failure": str(lease.get("handson_failure") or lease.get("last_note") or "")[:400],
                  "wip_refs": " ".join(wip_refs or []) or "(none)", "recheck": json.dumps(recheck_steps(self.handoff(case)))[:3000]}
        text = (Path(__file__).resolve().parent / "prompts" / "handson-turn.md").read_text()
        return re.sub(r"\{(" + "|".join(fields) + r")\}", lambda m: fields[m.group(1)], text)

    def retry_hands_on(self, case: str, lease: dict, why: str, t: float) -> None:
        """A stale heartbeat after an automatic turn (the turn died): hands-on again, not a plain converge case."""
        lease.update(owner_hands_on=True, hands_on_since=t, auto_handson_active=False, auto_hb_end=t, state="new",
                     auto_handson_stale_retries=int(lease.get("auto_handson_stale_retries") or 0) + 1,
                     last_note=f"hands-on {why}; automatic hands-on turn retried"[:200])
        self.save_lease(case, lease)
        append_jsonl(self.converge_log, {"ts": t, "case": case, "event": "auto-hands-on-stale-retry", "why": why[:200]})

    def stack_held(self, t: float | None = None) -> bool:
        hold = rj(self.stack_hold, {})
        return bool(hold) and float(hold.get("until") or 0) > (t or now())

    def release_stale_hands_on(self, t: float | None = None, ages: dict | None = None, dry: bool = False) -> dict:
        """Watchdog wire hands-on-stale: a hands-on lease waiting in new/retry whose heartbeat is older than the limit
        goes to the pipeline as a converge lease (verify-first writer, no cap; action "released"). After an automatic
        hands-on turn (it keeps the heartbeat, so stale means it died) the case is retried hands-on once
        ("retry-hands-on"), then parked ("parked"). With no fresh heartbeat left, the stack hold is released too.
        ages={case: seconds} simulates heartbeat ages."""
        t = t or now()
        limit = self.cfg["hands_on_stale_s"]
        released, fresh = [], []
        for case, lease in self.all_leases().items():
            if not lease.get("owner_hands_on"):
                continue
            age = (ages or {}).get(case, self.heartbeat_age(case, t, lease))
            if age < limit:
                fresh.append(case)
                continue
            running_auto = lease.get("auto_handson_active") and lease.get("state") == "running"
            if lease.get("state") not in ("new", "retry") and not running_auto:
                continue
            _, turns, retries = self.handson_clock(lease, t)
            action = ("retry-hands-on" if retries < 1 else "parked") if (turns or lease.get("auto_handson_active")) else "released"
            released.append({"case": case, "age_min": round(age / 60, 1), "action": action})
            if dry:
                continue
            why = f"heartbeat {int(age // 60)} min old"
            if action == "retry-hands-on":
                self.retry_hands_on(case, lease, why + " after an automatic hands-on turn", t)
            elif action == "parked":
                self.park_hands_on(case, why + " after the automatic hands-on retry")
            else:
                lease.update(owner_hands_on=False, converge=True, hands_on_released=t, pre_release_note=lease.get("last_note"),
                             last_note=f"hands-on heartbeat {int(age // 60)} min old; released to the pipeline")
                self.save_lease(case, lease)
                append_jsonl(self.converge_log, {"ts": t, "case": case, "event": "hands-on-released"})
        hold_release = self.stack_hold.exists() and not fresh
        if hold_release and not dry:
            self.stack_hold.replace(self.sh / f"stack-hold.released-{int(t)}.json")
        return {"released": released, "fresh": fresh, "stack_hold_released": hold_release}

    def stream_sweep_failures_on(self) -> bool:
        fr = self.final()
        return bool(self.cfg["stream_sweep_failures"] and fr.get("mode") == "rounds"
                    and fr.get("phase") == "sweep" and not self.paused())

    def warming_recheck_reserve_mb(self, t: float | None = None) -> int | None:
        """Projected extra-stack memory until readiness/stop, bounded by the recorded warmup window.
        None means an unreadable census: admission must fail closed rather than assume no reservation.
        """
        if not self.recheck_warmup.exists():
            return 0
        try:
            data = json.loads(self.recheck_warmup.read_text())
            if not isinstance(data, dict):
                raise ValueError("invalid recheck warmup census")
            reserve = 0
            for lane, row in data.items():
                if (not isinstance(row, dict) or type(row.get("mb")) is not int or row["mb"] < 0
                        or not isinstance(row.get("started"), (int, float))
                        or not isinstance(row.get("until"), (int, float)) or row["until"] < row["started"]):
                    raise ValueError("invalid recheck warmup reservation")
                if row["started"] <= (now() if t is None else t) < row["until"]:
                    reserve += row["mb"]
            return reserve
        except (OSError, ValueError, TypeError):
            return None

    def mark_recheck_warmup(self, lane, mb=0, timeout_s=900) -> None:
        """The runner reserves before launching an extra stack; clear only after health or successful stop."""
        self.sh.mkdir(parents=True, exist_ok=True)
        with (self.sh / "recheck-admission.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if self.warming_recheck_reserve_mb() is None:
                raise ValueError("unknown recheck warmup census")
            data = rj(self.recheck_warmup, {})
            if mb:
                data[str(lane)] = {"started": now(), "until": now() + timeout_s, "mb": int(mb)}
            else:
                data.pop(str(lane), None)
            wj(self.recheck_warmup, data)

    def writer_preparation_context(self) -> dict | None:
        """Host validates source ownership; opt-in does not release stack/gate holds."""
        import early_audit
        if not early_audit.work_hold(self.root):
            return None
        control = rj(self.sh / "writer-preparation-control.json", {})
        if control.get("enabled") is not True:
            return None
        try:
            data = early_audit.validate(self.root, early_audit.read(self.sh / "early-audit-overlap.json"), source=True)
            if data.get("phase") == "active" and data.get("sha") == control.get("sha"):
                return data
        except (ValueError, OSError, KeyError, TypeError):
            pass
        return None

    def source_preparation_allowed(self, case: str) -> bool:
        import writer_preparation
        return (not self.lease(case).get("owner_hands_on")
                and writer_preparation.eligible(self.handoff(case), self.writer_preparation_context()))

    def record_writer_preparation(self, case, turn, ref, files, source_sha, started, stamp, total_s):
        """Call only after the host archived claimed edits at an immutable owned ref."""
        import writer_preparation
        if not self.source_preparation_allowed(case):
            raise ValueError("source-only preparation lacks validated frozen evidence")
        updated = writer_preparation.complete(self.lease(case), turn, ref, files, source_sha, started, stamp, total_s)
        wj(Path(turn) / "preparation.json", updated["preparation"])
        self.save_lease(case, updated)
        return updated

    def start_prepared_continuation(self, case, total_s):
        import early_audit, writer_preparation
        lease = self.lease(case)
        if early_audit.work_hold(self.root) or not writer_preparation.continuation(lease, total_s):
            raise ValueError("prepared continuation requires released stack and same attempt/time budget")
        lease["state"] = "running"
        lease["preparation"]["phase"] = "verifying"
        self.save_lease(case, lease)
        return lease

    # ---- writer count by memory ------------------------------------------------------------------
    def writers_allowed(self, mem_available_mb: int, running: int, sweep_running: bool = False) -> int:
        """New writers per wake, reserving warming extra stacks before each writer's projected share.
        A configured streaming sweep permits preparation; stack/owner/disk pauses still hold it."""
        import early_audit
        preparation = early_audit.work_hold(self.root)
        if preparation and self.writer_preparation_context() is None:
            return 0
        w = self.cfg["writers"]
        sweep_running = sweep_running or self.final().get("phase") == "sweep"
        reserve = self.warming_recheck_reserve_mb()
        if reserve is None or (sweep_running and not self.stream_sweep_failures_on()) or self.stack_held() or self.paused() or (self.sh / "repair-paused").exists() or (self.sh / "disk-paused").exists():
            return 0
        floor = max(4500, w["floor_mb"]) if preparation else w["floor_mb"]
        room = max(0, (mem_available_mb - reserve - floor) // w["per_writer_mb"])
        limit = min(2, w["max"]) if preparation else w["max"]
        return int(max(0, min(limit - running, w["starts_per_wake"], room)))

    # ---- triage: re-check old failures on the current tip before repairing them -----------------
    def triage(self, cases: list[str]) -> list[str]:
        """Queued cases that never had a repair land are sent to the next sweep as a browser check on the tip first;
        many already pass (fixed by a shared change). pass -> closed as passed; fail -> requeued with fresh evidence."""
        out = []
        for case in cases:
            lease = self.lease(case)
            if lease.get("state") not in ("new", "retry") or lease.get("owner_hands_on"):
                continue
            lease.update(state="landed", triage=True, pre_triage_state=lease.get("state"),
                         last_note="triage sweep: checked on the current tip before any repair")
            self.save_lease(case, lease)
            self.set_recheck(case, state="landed", kind="triage", landed_ts=now())
            out.append(case)
        return out

    # ---- final pass in rounds --------------------------------------------------------------------
    def case_status(self, case: str, fr: dict, cs: dict, lease: dict, held: dict) -> str:
        """passed | closed | failing | unverifiable | needs-design (settled) | held | repairing | open."""
        if case in fr.get('publication_deferred',{}):
            if case in held:return 'held'
            if lease.get('state') in ACTIVE or (self.candidates/f'{case}.json').exists():return 'repairing'
            return 'open'
        if case in (fr.get("passed") or {}):
            return "passed"
        if cs.get("state") == CNR:
            return "closed"
        if case in (fr.get("unverifiable") or {}):
            return "unverifiable"
        if lease.get("state") == "needs-design":
            return "needs-design"
        if lease.get("state") == "failing" or cs.get("state") == "failed-after-repair":
            return "failing"
        if case in held:
            return "held"
        if lease.get("state") in ACTIVE or (self.candidates / f"{case}.json").exists():
            return "repairing"
        return "open"

    def universe(self, fr: dict) -> list[str]:
        originals = list(fr.get("originals") or [])
        seen = set(originals)
        return originals + sorted(({c for c,l in self.all_leases().items() if l.get('final_pass')} | set(fr.get('publication_deferred',{})))-seen)

    def start_final_pass(self, originals: list[str]) -> dict:
        fr = {"mode": "rounds", "round": 0, "phase": "fix", "originals": sorted(originals), "passed": {}, "cases": {},
              "stalls": {}, "unverifiable": {}, "rounds": [], "started_ts": now()}
        wj(self.final_file, fr)
        return fr

    def start_sweep(self, tip: str, touched_units: dict, original_verdicts: dict) -> dict:
        """Freeze `tip` for a sweep over ONLY the cases still needing verification, plus one neighbor per unit touched by
        a repair that landed since the previous sweep froze. touched_units: {unit: [passed-originally sub-checks]}.
        No case left -> phase done."""
        fr, st, held, leases = self.final(), self.recheck(), rj(self.held_file, {}), self.all_leases()
        cases = [c for c in self.universe(fr)
                 if self.case_status(c, fr, st["cases"].get(c, {}), leases.get(c, {}), held) == "open"]
        if not cases:
            if any(l.get('state') in ACTIVE for l in leases.values()) or any(self.candidates.glob('*.json')):
                return fr  # scheduling overlap never settles pending repair work
            fr.update(phase="done", done_ts=now())
            wj(self.final_file, fr)
            return fr
        import post_publication_sweep, prepublication_audit
        overlap = (post_publication_sweep.ready(self.root, fr) or prepublication_audit.ready(self.root, fr)) if self.cfg['stream_sweep_failures'] else None
        if overlap:
            tip = overlap['sweep_sha']
            fr['scheduling_overlap'] = overlap
            if overlap.get('kind')=='unpublished-frozen-first-sweep':
                fr['unpublished_audit']=dict(overlap);fr['unpublished_passes']={};fr['unpublished_failures']={}
        exclude = set(cases) | set(fr.get("passed") or {})
        neighbors = []
        for unit in sorted(touched_units):
            pool = [s for s in touched_units[unit] if original_verdicts.get(s) == "passed" and s not in exclude and s not in neighbors]
            neighbors += pool[: self.cfg["neighbors_per_unit"]]
        fr.update(phase="sweep", round=int(fr.get("round") or 0) + 1, tip=tip, frozen_ts=now(),
                  run=f"final-{tip[:12]}-{uuid.uuid4().hex[:12]}", run_cases=cases,
                  run_neighbors=neighbors, progress={})
        wj(self.final_file, fr)
        return fr

    def record_verdict(self, case: str, verdict: str, tip: str, result: dict | None = None) -> None:
        """One sweep verdict. A pass is carried to every later build; a failure on a later build supersedes an older pass.
        result: the failing check's result (role, viewport, route, steps, expected), the next writer's handoff."""
        fr = self.final()
        fr.setdefault("cases", {})[case] = {"verdict": verdict, "build": tip, "run": fr.get("run"), "round": fr.get("round"), "ts": now()}
        fr.setdefault("progress", {})[case] = now()
        import prepublication_audit
        if prepublication_audit.pending(fr):
            if verdict=="passed":fr.setdefault("unpublished_passes",{})[case]=dict(fr["cases"][case])
            elif verdict=="failed":fr.setdefault("unpublished_failures",{})[case]={"note":f"candidate sweep {fr.get('round')} failed", "result":result, "verdict":dict(fr["cases"][case])}
            if verdict in ("passed","failed"):self._unstall(fr,case)
            else:self.note_stall(fr,case,f"{verdict} verdict")
            wj(self.final_file,fr);return
        if verdict == "passed":
            fr.get("publication_deferred", {}).pop(case, None)
            fr.setdefault("passed", {})[case] = {"build": tip, "round": fr.get("round")}
            self._unstall(fr, case)
            wj(self.final_file, fr)
            cs = self.recheck()["cases"].get(case, {})
            rv = self.lease(case).get("reverify") or {}
            if rv.get("tip") == tip and int(self.lease(case).get("attempts") or 0) == int(rv.get("attempts") or 0):
                # row 132: a failure held across a foreign merge passes on the new tip with no writer turn since: fixed by that code
                self.set_recheck(case, closed_as="fixed-by-merge")
                cs = self.recheck()["cases"].get(case, {})
            if cs.get("state") in ("landed", "rechecking"):
                no_change = cs.get("kind") in ("no-change", "triage") or cs.get("reopened_from") == CNR
                self.set_recheck(case, state="repaired" if not no_change else CNR,
                                 recheck_verdict=f"passed in final-pass sweep {fr.get('round')}", recheck_tip=tip,
                                 **({"browser_verified": f"passed in final-pass sweep {fr.get('round')} on {tip[:12]}"} if no_change else {}))
                if no_change:
                    lease = self.lease(case)
                    lease.update(state="landed", closed_cannot_reproduce=now())
                    self.save_lease(case, lease)
                    self.decide(case, CNR, reasons=["passed its browser check on the tip without a change"])
            return
        if verdict == "failed":
            old = fr.get("passed", {}).pop(case, None)   # a later failure supersedes a carried pass
            if old:
                fr.setdefault("superseded_passes", {})[case] = old   # row 132: kept, so the requeue knows it is a regression
            self._unstall(fr, case)
            wj(self.final_file, fr)
            self.final_failed(case, f"final-pass sweep {fr.get('round')} on {tip[:12]} failed", result)
            fr = self.final()
            fr["cases"][case]["handled_ts"] = now()
            wj(self.final_file, fr)
            return
        self.note_stall(fr, case, f"{verdict} verdict")
        wj(self.final_file, fr)

    def note_stall(self, fr: dict, case: str, why: str) -> None:
        """Not verified in this sweep (stalled or blocked). The second sweep without a verdict settles it unverifiable,
        except for converge and hands-on cases, which are simply rerun in the next sweep."""
        stalls = fr.setdefault("stalls", {}).setdefault(case, [])
        if any(s.get("round") == fr.get("round") for s in stalls):
            return
        stalls.append({"round": fr.get("round"), "why": str(why)[:200], "ts": now()})
        lease = self.lease(case)
        if len({s.get("round") for s in stalls}) >= 2 and not (lease.get("converge") or lease.get("owner_hands_on")):
            fr.setdefault("unverifiable", {})[case] = {"why": "; ".join(s["why"] for s in stalls)[:600], "ts": now()}

    @staticmethod
    def _unstall(fr: dict, case: str) -> None:
        stalls = (fr.get("stalls") or {}).get(case)
        if stalls:
            stalls[:] = [s for s in stalls if s.get("round") != fr.get("round")]

    def skip_stalled(self, open_checks: dict, t: float | None = None) -> list[str]:
        """open_checks: {case: last progress ts}. A check with no progress for stall_skip_s is skipped for this sweep
        (the caller stops its turn), counted as a stall, and rerun in the next sweep. Stalls never count as failures."""
        t = t or now()
        fr = self.final()
        skipped = [c for c, ts in open_checks.items() if t - ts >= self.cfg["stall_skip_s"]]
        for case in skipped:
            self.note_stall(fr, case, f"no progress for {int((t - open_checks[case]) // 60)} min")
        if skipped:
            wj(self.final_file, fr)
        return skipped

    def sweep_left(self, fr: dict | None = None) -> list[str]:
        fr = self.final() if fr is None else fr
        if fr.get("phase") != "sweep":
            return []
        out = []
        for case in list(fr.get("run_cases") or []) + list(fr.get("run_neighbors") or []):
            entry = (fr.get("cases") or {}).get(case) or {}
            if entry.get("build") == fr.get("tip") and entry.get("verdict") in ("passed", "failed"):
                continue
            if any(s.get("round") == fr.get("round") for s in (fr.get("stalls") or {}).get(case, [])):
                continue
            out.append(case)
        return out

    def final_failed(self, case: str, note: str, result: dict | None = None) -> str:
        """A sweep failure is held unless configured streaming permits preparation on the frozen tip.
        Owner pauses always hold it. Attempts remain intact; sweep_gate.py separately admits only proven independently pinned failures."""
        fr = self.final()
        import prepublication_audit
        if prepublication_audit.pending(fr):return "unpublished-candidate-held"
        if self.recheck()["cases"].get(case, {}).get("landed_ts", 0) > float(fr.get("frozen_ts") or float("inf")):
            return "awaiting-next-sweep"
        if fr.get("phase") == "sweep" and not self.stream_sweep_failures_on():
            held = rj(self.held_file, {})
            held[case] = {"note": note, "ts": now(), "tip": fr.get("tip"), **({"result": result} if result else {})}
            wj(self.held_file, held)
            return "held"
        if self.stream_sweep_failures_on():
            held = rj(self.held_file, {})
            if case in held:
                held.pop(case)
                wj(self.held_file, held)
        return self._requeue_final(case, note, result)

    def in_pipeline(self, case: str) -> str | None:
        """Why a failing case is already being repaired, or None (queue it). A case with NO lease is never in the
        pipeline, whatever recheck-state says: a missing lease is fresh, not state `new` (incident 112)."""
        if not (self.leases / f"{case}.json").exists():
            return None
        state = self.lease(case).get("state")
        return f"lease {state}" if state in ACTIVE else None

    def _requeue_final(self, case: str, note: str, result: dict | None = None) -> str:
        busy = self.in_pipeline(case)
        if busy:
            self.decide(case, "already-in-pipeline", reasons=[str(note)[:300], busy])
            return "already-in-pipeline"
        fresh = not (self.leases / f"{case}.json").exists()
        lease = self.lease(case)
        if fresh:
            # a failing check with no lease (a sweep neighbor): a suspected regression of its unit's landed repairs.
            # Converge rules (no cap, verify first, the same failure twice -> hands-on); the run cannot close over it.
            lease.update(regression=True, converge=True, attempts=0, regression_ts=now())
            self.save_lease(case, lease)
            self.note_regression(case)
            tracked = rj(self.tracked, {})
            tracked["cases"] = sorted(set(tracked.get("cases") or []) | {case})
            wj(self.tracked, tracked)
            self.decide(case, "regression-lease", reasons=[str(note)[:300]])
        lease["final_pass"] = True
        prior = (self.final().get("superseded_passes") or {}).get(case) or (
            "passed a recheck" if str(self.recheck()["cases"].get(case, {}).get("recheck_verdict") or "").startswith("passed") else None)
        if prior and not fresh and not lease.get("regression") and int(lease.get("attempts") or 0) < self.attempt_cap(lease):
            # row 132: passed once, fails now -> never just re-fixed: hands-on (strong model) with its history
            lease.update(regression=True, regression_ts=now(), regression_prior=str(prior)[:200])
            self.save_lease(case, lease)
            self.note_regression(case)
            self.escalate_hands_on(case, f"REGRESSION: it passed before ({str(prior)[:120]}) and fails now; find the change that broke it "
                                         "(git log / bisect over what landed since that pass) and fix the shared cause")
            lease = self.lease(case)
        reproduces = lease.pop("no_change_routed", None) or lease.get("triage")
        lease.pop("triage", None)
        attempts = int(lease.get("attempts") or 0)
        if attempts >= self.attempt_cap(lease):
            lease["state"] = "failing"
            self.set_recheck(case, state="failed-after-repair", note=note)
        else:
            lease.update(state="new", last_note=note)
            self.set_recheck(case, state="requeued", note=note, reopened_from=None)   # a repair follows: a later pass is "repaired"
        self.save_lease(case, lease)
        hand = self.handoff(case)
        fr = self.final()
        if fr.get("run"):
            hand.update(final_pass=True, build=fr.get("tip"), run=fr["run"])
        if result:
            hand.setdefault("original_failure", hand.get("case"))
            hand["case"] = {"case_id": case, "result": {**result, **({"status": "failed"} if fr.get("run") else {})}}
        hand["note"] = note + (" THE FAILURE REPRODUCES ON THE TIP: a product change is required." if reproduces else "") + (
            " SUSPECTED REGRESSION: this check passed before; find which landed repair in its unit broke it." if fresh else "")
        wj(self.handoffs / f"{case}.json", hand)
        return lease["state"]

    def end_sweep(self) -> dict:
        """Every sweep check has a verdict or a skip: release ALL held failures at once (writers fix them in parallel)."""
        fr = self.final()
        import prepublication_audit
        held = {} if self.paused() or prepublication_audit.pending(fr) else rj(self.held_file, {})   # a deliberate pause keeps every failure held
        if held:
            wj(self.held_file, {})
        fr.update(phase="fix", fix_started_ts=now())
        ids = list(fr.get("run_cases") or []) + list(fr.get("run_neighbors") or [])
        fr.setdefault("rounds", []).append({"round": fr.get("round"), "tip": fr.get("tip"), "frozen_ts": fr.get("frozen_ts"), "checks": len(ids),
                                            "released": len(held), "ended": now()})
        wj(self.final_file, fr)
        for case, entry in sorted(held.items()):
            self._requeue_final(case, entry["note"], entry.get("result"))
        return fr

    def fix_wait(self) -> str | None:
        """Why the fix phase cannot hand over to the next sweep yet (None = it can)."""
        import prepublication_audit
        if prepublication_audit.pending(self.final()):return 'candidate audit awaits exact genuine publication'
        if sweep_boundary.held(self.root):return 'owner publication boundary; all unchecked IDs required next sweep'
        pause = self.paused()
        if pause:
            return f"deliberate pause: {pause.get('why') or 'owner pause'}"
        hold = rj(self.sweep_hold, {})
        if float(hold.get("until") or 0) > now():
            return f"sweep hold: {hold.get('why') or 'waiting'}"
        if rj(self.held_file, {}):
            return "held sweep failures not released yet"
        busy = [c for c, l in self.all_leases().items() if l.get("state") in ACTIVE and not l.get("owner_hands_on")]
        import post_publication_sweep
        overlap = (post_publication_sweep.ready(self.root, self.final()) or prepublication_audit.ready(self.root,self.final())) if self.cfg['stream_sweep_failures'] else None
        if busy and not overlap:
            return f"repairs in flight: {', '.join(busy[:6])}"
        if any(self.candidates.glob("*.json")) and not overlap:
            return "candidates at the gate"
        return None

    def reverify_stale_held(self, tip: str) -> list[str]:
        """Row 132: failures held across code the pipeline did not land (shared/reverify-held.json, written by whoever merged
        it -- e.g. a debt campaign resuming a paused audit) are re-verified by the next sweep on `tip` before any writer
        touches them: they leave the hold as 'landed, awaiting the sweep' (attempts kept). A pass there closes the case as
        fixed-by-merge; a failure is held on the new tip and released at that sweep's end. Never under a deliberate pause;
        without the marker a held failure on an older tip (a repair landed mid-sweep) is released as before. The marker is
        moved to shared/reverify-held.done-<ts>.json, never deleted."""
        if self.paused() or not self.reverify_file.exists():
            return []
        held = rj(self.held_file, {})
        stale = [c for c, h in held.items() if h.get("tip") and h["tip"] != tip]
        for case in stale:
            entry = held.pop(case)
            lease = self.lease(case)
            if lease.get("state") not in ACTIVE:
                lease.update(state="landed", final_pass=True, reverify={"held_tip": entry.get("tip"), "tip": tip, "ts": now(),
                                                                        "attempts": int(lease.get("attempts") or 0)})
                self.save_lease(case, lease)
            self.set_recheck(case, state="landed", reverify={"held_tip": entry.get("tip"), "tip": tip, "ts": now()})
            self.decide(case, "reverify", reasons=[f"held on {str(entry.get('tip'))[:12]}; re-verified on {tip[:12]} before any writer"])
        wj(self.held_file, held)
        marker = rj(self.reverify_file, {}) or {}
        marker.update(consumed_ts=now(), consumed_tip=tip, cases=stale)
        wj(self.reverify_file, marker)
        self.reverify_file.replace(self.sh / f"reverify-held.done-{int(now())}.json")
        return stale

    def rounds_advance(self, tip: str, touched_units: dict | None = None, original_verdicts: dict | None = None) -> dict:
        """sweep -> (all checks accounted) -> fix -> (drained) -> next sweep over open cases only -> ... -> done."""
        fr = self.final()
        import prepublication_audit
        if prepublication_audit.pending(fr):
            receipt=prepublication_audit.accepted(self.root,fr)
            if receipt:
                prepublication_audit.promote(fr,receipt);wj(self.final_file,fr)
                for case,entry in fr.get('unpublished_passes',{}).items():
                    if case in fr.get('passed',{}):self.record_verdict(case,'passed',fr['tip'])
                for case,entry in fr.get('unpublished_failures',{}).items():
                    if fr.get('cases',{}).get(case)==entry.get('verdict'):self.record_verdict(case,'failed',fr['tip'],entry.get('result'))
                fr=self.final()
        if fr.get("mode") != "rounds" or fr.get("phase") == "done":
            return fr
        if fr.get("phase") == "sweep" and not self.sweep_left(fr):
            fr = self.end_sweep()
        if fr.get("phase") == "fix" and not prepublication_audit.pending(fr):
            self.reverify_stale_held(tip)   # row 132: before any held failure goes to a writer
        held = rj(self.held_file, {})
        if fr.get("phase") == "fix" and held and not self.paused() and not prepublication_audit.pending(fr):
            # failures kept held by a deliberate pause (row 123) are released once it is lifted
            wj(self.held_file, {})
            for case, entry in sorted(held.items()):
                self._requeue_final(case, entry["note"], entry.get("result"))
        if fr.get("phase") == "fix" and self.fix_wait() is None:
            fr = self.start_sweep(tip, touched_units or {}, original_verdicts or {})
        return fr

    def rejudge_speed_pass(self, case: str, loads_s: list[float], tip: str | None = None, route: str | None = None) -> str | None:
        """A speed failure judged against a generic budget, re-judged from its existing measurements against the owner's
        per-page target (speed_targets): when EVERY load is within it, close the case as passed on that build (carried
        like any final-pass pass; held failure dropped, lease landed). Returns the reason, or None when not re-judged
        (no target for the route, no loads, or a load over the target)."""
        route = route or ((self.handoff(case).get("case") or {}).get("result") or {}).get("route")
        target = self.speed_target(route)
        loads = [float(x) for x in loads_s or []]
        if target is None or not loads or max(loads) > target:
            return None
        reason = f"every load ({', '.join(f'{x:g}' for x in loads)} s) within the owner's {target:g} s target for {route}"
        fr = self.final()
        tip = tip or fr.get("tip")
        fr.setdefault("passed", {})[case] = {"build": tip, "round": fr.get("round"), "rejudged": reason}
        fr.setdefault("cases", {})[case] = {"verdict": "passed", "build": tip, "round": fr.get("round"), "ts": now(),
                                            "rejudged": reason}
        self._unstall(fr, case)
        wj(self.final_file, fr)
        held = rj(self.held_file, {})
        if held.pop(case, None) is not None:
            wj(self.held_file, held)
        self.set_recheck(case, state="repaired", recheck_tip=tip, recheck_verdict="passed (re-judged): " + reason,
                         rejudged={"loads_s": loads, "target_s": target, "ts": now()})
        if (self.leases / f"{case}.json").exists():
            lease = self.lease(case)
            lease.update(state="landed", last_note=f"closed as passed: {reason}"[:200])
            self.save_lease(case, lease)
        self.decide(case, "rejudged-speed-pass", reasons=[reason])
        return reason

    def checker_rules(self) -> str:
        return checker_rules(self.cfg.get("speed_targets"))

    # ---- completion ---------------------------------------------------------------------------------
    # Verification guard (incident-ledger rows 120-121). A case is settled ONLY by a browser pass (a final-pass sweep or a
    # normal recheck; a split-off part through a parent pass on a build frozen after the part's fix landed), an owner
    # decision (needs-design, owner_accepted), or an explicit no-change claim with verbatim-replay evidence. Everything
    # else is unclean; the done pass reopens it into the next sweep instead of closing over it.
    def pass_build_ts(self, case: str, fr: dict, st: dict) -> float:
        """When the build case last passed on in the browser was frozen (0 = never passed)."""
        p = (fr.get("passed") or {}).get(case)
        if p:
            r = next((x for x in fr.get("rounds") or [] if x.get("round") == p.get("round") and p.get("round") is not None), None)
            return float((r or {}).get("frozen_ts") or (fr.get("frozen_ts") if p.get("round") == fr.get("round") else 0) or p.get("ts") or 1)
        cs = st["cases"].get(case, {})
        if str(cs.get("recheck_verdict") or "").startswith("passed"):
            return float(cs.get("recheck_started") or cs.get("rechecked_ts") or 1)
        return 0.0

    def browser_verified(self, case: str, fr: dict, st: dict) -> str | None:
        cs = st["cases"].get(case, {})
        if case in (fr.get("passed") or {}):
            return "passed in a final-pass sweep"
        if cs.get("replay_verified") or cs.get("browser_verified"):
            return "verbatim-replay or browser evidence"
        if cs.get("owner_accepted") or cs.get("state") == "owner_accepted":
            return "owner decision"
        if cs.get("state") == CNR:
            return None
        root = cs.get("parent") or split_root(case)
        if cs.get("state") == "covered-by-parent":
            t = self.pass_build_ts(root, fr, st) if root else 0
            return f"parent {root} passed on a build containing its fix" if t and t >= float(cs.get("landed_ts") or 0) else None
        if cs.get("state") == "repaired" and str(cs.get("recheck_verdict") or "").startswith("passed"):
            return "browser recheck passed"
        return None

    def unclean_reason(self, case: str, fr: dict, st: dict, leases: dict, held: dict) -> str | None:
        """None when the case is settled (or live: the live/gate/held blockers report it), else why the run may not close."""
        cs, lease = st["cases"].get(case, {}), leases.get(case, {})
        if case in fr.get('publication_deferred',{}):return 'owner publication boundary: required next sweep'
        state, lst = cs.get("state"), lease.get("state")
        if lst in ACTIVE or case in held or (self.candidates / f"{case}.json").exists():
            return None
        if lst == "needs-design" or case in (fr.get("passed") or {}):
            return None
        if case in (fr.get("unverifiable") or {}) or state in ("unverifiable", "recheck-inconclusive"):
            return "unverifiable"
        if state == "failed-after-repair":
            return "still failing"
        if lst in ("failing", "exhausted", "unrepaired"):
            return "exhausted"
        if state in ("landed", "rechecking", "requeued"):
            return "awaiting the next sweep"
        if state is None:
            return "landed without a browser check" if lst == "landed" else None
        if self.browser_verified(case, fr, st):
            return None
        if state == CNR:
            return "closed as could-not-reproduce without browser or replay evidence"
        if state == "covered-by-parent":
            return "covered by a parent that has not passed since its fix landed"
        return "repaired but not browser-verified"

    def unclean_cases(self) -> dict:
        fr, st, leases, held = self.final(), self.recheck(), self.all_leases(), rj(self.held_file, {})
        out = {}
        for case in sorted(set(st["cases"]) | set(leases) | set(fr.get('publication_deferred',{}))):
            why = self.unclean_reason(case, fr, st, leases, held)
            if why:
                out[case] = why
        return out

    def reopen_unclean(self) -> dict:
        """Done pass with unclean cases: each goes back to 'landed, awaiting the next sweep' (lease final_pass + converge:
        no cap, verify first, the same failure twice -> hands-on) and the pass returns to its fix phase, so the next sweep
        starts by itself. A case already reopened guard.reopen_max times goes hands-on; past guard.give_up_after the guard
        only reports it (ALERT). Returns {case: why}."""
        fr = self.final()
        if fr.get("mode") != "rounds" or fr.get("phase") != "done" or self.paused():
            return {}
        bad = self.unclean_cases()
        g, acted, stuck = self.cfg["guard"], [], []
        for case, why in bad.items():
            cs = self.recheck()["cases"].get(case, {})
            n = int(cs.get("guard_reopens") or 0)
            if n >= int(g["give_up_after"]):
                stuck.append(case)
                continue
            history = list(cs.get("pre_guard_reopen") or []) + [{"ts": now(), "why": why, "state": cs.get("state")}]
            lease = self.lease(case)
            lease.update(final_pass=True, converge=True)
            self.save_lease(case, lease)
            if n >= int(g["reopen_max"]):
                self.set_recheck(case, state="requeued", guard_reopens=n + 1, pre_guard_reopen=history)
                self.escalate_hands_on(case, f"verification guard: {why} after {n} reopens")
            else:
                self.set_recheck(case, state="landed", kind="guard-reopen", landed_ts=now(), guard_reopens=n + 1,
                                 reopened_from=cs.get("state"), pre_guard_reopen=history)
                lease = self.lease(case)
                lease.update(state="landed", landed=now(), last_note=f"verification guard: {why}; awaiting the next sweep"[:200])
                self.save_lease(case, lease)
            acted.append(case)
        if stuck:
            with (self.sh / "ALERT").open("a") as f:
                f.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S%z')} wire=verification-guard {len(stuck)} case(s) still unclean after "
                        f"{g['give_up_after']} reopens: {', '.join(stuck[:10])}\n")
        if acted:
            tracked = rj(self.tracked, {})
            tracked["cases"] = sorted(set(tracked.get("cases") or []) | set(acted))
            wj(self.tracked, tracked)
            fr = self.final()
            for case in acted:
                (fr.get("unverifiable") or {}).pop(case, None)
            fr.setdefault("reopened", []).append({"ts": now(), "why": "verification guard", "cases": acted})
            fr.update(phase="fix", fix_started_ts=now())
            wj(self.final_file, fr)
            self.decide("-", "verification-guard-reopen", reasons=[f"{len(acted)} unclean case(s) back into the pass"], cases=acted)
        return bad

    def completion_blockers(self) -> list[str]:
        """Why the run may NOT close. Empty = the final pass is done, nothing is live, at the gate, held or awaiting a
        recheck, every tracked case is passed, closed WITH evidence or an owner question, and no case at all is unclean."""
        fr, st, leases, held = self.final(), self.recheck(), self.all_leases(), rj(self.held_file, {})
        out = []
        import prepublication_audit
        if prepublication_audit.pending(fr):out.append("candidate audit awaits exact genuine publication")
        if self.paused():
            out.append(f"deliberate pause: {self.paused().get('why') or 'owner pause'}")
        if fr.get("phase") != "done":
            out.append(f"final pass phase is {fr.get('phase')}")
        live = sorted(c for c, l in leases.items() if l.get("state") in ACTIVE)
        if live:
            out.append(f"live leases: {', '.join(live[:8])}")
        cands = sorted(p.stem for p in self.candidates.glob("*.json"))
        if cands:
            out.append(f"candidates at the gate: {', '.join(cands[:8])}")
        if held:
            out.append(f"held final-pass failures: {', '.join(sorted(held)[:8])}")
        if any(v.get("state") in ("landed", "rechecking") for v in st["cases"].values()):
            out.append("landed repairs await a browser recheck")
        for case in rj(self.tracked, {}).get("cases") or []:
            status = self.case_status(case, fr, st["cases"].get(case, {}), leases.get(case, {}), held)
            if status == "closed" and not self.browser_verified(case, fr, st):
                status = "closed without browser or replay evidence"
            if status not in SETTLED_OK and st["cases"].get(case, {}).get("state") == "covered-by-parent" and self.browser_verified(case, fr, st):
                status = "passed"
            if status not in SETTLED_OK:
                out.append(f"{case} is {status}")
        groups: dict[str, list[str]] = {}
        for case, why in self.unclean_cases().items():
            groups.setdefault(why, []).append(case)
        out += [f"{why} ({len(v)}): {', '.join(v[:8])}" for why, v in sorted(groups.items())]
        out += self.debt_blockers()
        out += self.consolidation_blockers()
        return out

    def consolidation_blockers(self) -> list[str]:
        """Required handoffs close only with real landed work and retained evidence on the current landing tip."""
        queue = self.sh / "consolidation-queue.jsonl"
        settings = self.cfg["clean"]["consolidation"]
        census_path = Path(settings.get("campaign_state", "debt-campaign/state.json"))
        census_path = census_path if census_path.is_absolute() else self.root / census_path
        expected = set()
        try:
            if census_path.exists() or "campaign_state" in settings:
                census = json.loads(census_path.read_text())
                if not isinstance(census, dict) or not isinstance(census.get("items"), dict):
                    raise ValueError("invalid campaign items")
                for item in census["items"].values():
                    if not isinstance(item, dict):
                        raise ValueError("invalid campaign item")
                    ids = item.get("deferred_followups", [])
                    if not isinstance(ids, list) or not all(isinstance(i, str) and i for i in ids):
                        raise ValueError("invalid deferred follow-up census")
                    expected.update(ids)
        except (OSError, ValueError, TypeError) as exc:
            return [f"consolidation campaign census unreadable or malformed: {exc}"]
        if not queue.exists():
            return [f"required consolidation {i}: missing queue row" for i in sorted(expected)]
        try:
            with (self.sh / "hotspots.lock").open("a") as lock:
                fcntl.flock(lock, fcntl.LOCK_SH)
                rows = campaign_core.consolidation_obligations(campaign_core.consolidation_rows(queue))
        except (OSError, ValueError) as exc:
            return [f"consolidation queue unreadable or malformed: {exc}"]
        out = [f"required consolidation {i}: missing queue row" for i in sorted(expected - {r["id"] for r in rows})]
        required = [r for r in rows if r.get("required", True) or r["id"] in expected]
        if not required:
            return out
        gate_path = self.root / "gate.json"
        try:
            gate = json.loads(gate_path.read_text()) if gate_path.exists() else {}
            if not isinstance(gate, dict):
                raise ValueError("gate.json is not an object")
            cfg = {**gate, **self.cfg["clean"]["consolidation"]}
            repo = Path(cfg.get("repo", "repo.git"))
            repo = repo if repo.is_absolute() else self.root / repo
            ref = cfg.get("landing_branch", "audit-fix-landing")
            if not isinstance(ref, str) or not ref:
                raise ValueError("missing landing branch")
        except (OSError, ValueError, TypeError) as exc:
            return [f"required consolidation landing configuration invalid: {exc}"]
        for row in required:
            why = []
            if row.get("repair_transition"):
                # The retained original failed row never takes an ordinary done shortcut.
                # Re-read the complete sealed corrected-source proof, including queue links.
                try:
                    import final_repair as repair
                    repair_cfg = repair.configuration(self.root)
                    if ((self.root / repair_cfg["repo_dir"]).resolve() != repo.resolve()
                            or repair_cfg["target_branch"] != ref):
                        raise ValueError("repair completion target configuration differs")
                    if repair.retained_obligation_closed(self.root, row):
                        continue
                except Exception:
                    pass
                out.append(f"required consolidation {row['id']}: retained failed final replacement is not proven")
                continue
            if row["id"] in expected and row.get("required") is False:
                why.append("required campaign handoff was downgraded to optional")
            if row.get("status") != "done":
                why.append(f"status {row.get('status')}")
            sha = row.get("landed_sha")
            if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-fA-F]{40,64}", sha):
                why.append("missing landed_sha")
            else:
                try:
                    proc = subprocess.run(["git", "-C", str(repo), "merge-base", "--is-ancestor", sha, ref],
                                          capture_output=True, timeout=15)
                    if proc.returncode != 0:
                        why.append("landed_sha is not on the current landing branch")
                except (OSError, subprocess.TimeoutExpired):
                    why.append("cannot verify landed_sha ancestry")
            evidence = row.get("evidence")
            paths = [evidence] if isinstance(evidence, str) else evidence
            if not isinstance(paths, list) or not paths:
                why.append("missing readable evidence")
            else:
                try:
                    for value in paths:
                        if not isinstance(value, str) or not value:
                            raise ValueError("invalid evidence path")
                        path = Path(value)
                        path = path if path.is_absolute() else self.root / path
                        if not path.is_file() or not path.read_bytes():
                            raise ValueError("empty evidence")
                except (OSError, ValueError):
                    why.append("missing readable evidence")
            if why:
                out.append(f"required consolidation {row['id']}: " + "; ".join(why))
        return out

    def debt_blockers(self) -> list[str]:
        """Clean repair: when Phase 0 baselined the debt ratchets (shared/debt-phase0.json) the run closes only on a close report
        (`debt_guard.py close`, shared/debt-close.json) that shows no metric worse than at Phase 0."""
        if not (self.sh / "debt-phase0.json").exists():
            return []
        rep = rj(self.sh / "debt-close.json", None)
        if not rep:
            return ["debt ratchets: no close report yet (run `debt_guard.py close --root <root>`); the close needs them not to have regressed since Phase 0"]
        if not rep.get("ok"):
            return ["debt ratchets regressed since Phase 0: " + "; ".join((rep.get("regressions") or [rep.get("reason") or "unknown"])[:6])]
        return []

    def complete_check(self, stop_hook=None) -> bool:
        """Write run-complete.json and stop the repair timer ONLY when completion_blockers() is empty. A done pass that is
        blocked by unclean cases reopens them (reopen_unclean) instead of idling."""
        blockers = self.completion_blockers()
        wj(self.blockers_file, {"ts": now(), "blockers": blockers})
        if blockers:
            if self.final().get("phase") == "done":
                self.reopen_unclean()
            return False
        wj(self.complete_file, {"ts": now(), "run": self.cfg["run"]})
        (self.sh / "FINAL-SUMMARY.md").write_text(self.final_summary_md())
        if stop_hook:
            stop_hook()
        return True

    def refresh_repair_fixtures(self, run=None) -> str | None:
        """Writer drivers call this before every writer or hands-on turn. The repair (verification) stack is reused for
        hours, so a fixture-kit change never reached it (row 122): `<repair_stack.cmd> fixtures <lane>` re-provisions it in
        place when its fixture fingerprint changed (lane-stack.sh; a no-op otherwise). Returns the failure, or None."""
        rs = self.cfg.get("repair_stack") or {}
        if not rs.get("cmd") or rs.get("lane") is None:
            return None
        if self.lane_reserved(rs["lane"]) is not None:
            return None   # a reserved lane is not re-provisioned (row 124)
        import subprocess
        r = (run or subprocess.run)([*rs["cmd"], "fixtures", str(rs["lane"])], capture_output=True, text=True, cwd=self.root)
        if r.returncode:
            why = f"repair stack fixture refresh failed: {(r.stdout + r.stderr)[-200:]}"
            with (self.sh / "ALERT").open("a") as f:
                f.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S%z')} wire=repair-stack {why}\n")
            return why
        return None

    # ---- owner-facing reporting -------------------------------------------------------------------
    def counts(self) -> dict:
        fr, st, leases, held = self.final(), self.recheck(), self.all_leases(), rj(self.held_file, {})
        out: dict[str, int] = {}
        for case in sorted(set(leases) | set(st["cases"])):
            status = self.case_status(case, fr, st["cases"].get(case, {}), leases.get(case, {}), held)
            out[status] = out.get(status, 0) + 1
        return out

    def status_lines(self) -> list[str]:
        fr, c = self.final(), self.counts()
        lines = ["cases: " + ", ".join(f"{k} {v}" for k, v in sorted(c.items()))]
        if self.paused():
            lines.append(f"DELIBERATE PAUSE since {time.strftime('%m-%d %H:%M', time.localtime(float(self.paused().get('since') or 0)))}: "
                         f"{self.paused().get('why')}; resume: {self.paused().get('resume') or 'move shared/deliberate-pause.json away'}")
        if fr.get("mode") == "rounds":
            left = len(self.sweep_left(fr))
            total = len(fr.get("run_cases") or []) + len(fr.get("run_neighbors") or [])
            lines.append(f"FINAL PASS round {fr.get('round')}: {fr.get('phase')} phase, {total - left} of {total} checks done this sweep, "
                         f"passes carried {len(fr.get('passed') or {})}, held {len(rj(self.held_file, {}))}")
        owner = [r for r in rows(self.owner_list)]
        if owner:
            lines.append(f"OWNER LIST: {len(owner)} question(s); newest: {owner[-1]['case']}: {str(owner[-1].get('question'))[:160]}")
        blockers = rj(self.blockers_file, {}).get("blockers")
        if blockers:
            lines.append(f"completion blocked by: {'; '.join(blockers[:4])}")
        if self.complete_file.exists():
            lines.append("RUN COMPLETE (run-complete.json)")
        return lines

    def final_summary_md(self) -> str:
        fr, st, leases, held = self.final(), self.recheck(), self.all_leases(), rj(self.held_file, {})
        groups: dict[str, list[str]] = {}
        for case in sorted(set(leases) | set(st["cases"]) | set(fr.get("passed") or {})):
            groups.setdefault(self.case_status(case, fr, st["cases"].get(case, {}), leases.get(case, {}), held), []).append(case)
        title = {"passed": "Passed (build it last passed on)", "closed": "Closed: could not reproduce (browser pass or verbatim-replay evidence)",
                 "needs-design": "Owner questions", "failing": "Still failing after their attempts",
                 "unverifiable": "Unverifiable (no verdict in two sweeps)"}
        out = [f"# {self.cfg['run']}: final summary", "", "## Final pass in rounds", ""]
        for r in fr.get("rounds") or []:
            out.append(f"- round {r.get('round')} on {str(r.get('tip'))[:12]}: {r.get('checks')} checks, released {r.get('released')} failures")
        questions = {r["case"]: r.get("question") for r in rows(self.owner_list)}
        for key in ("passed", "closed", "needs-design", "failing", "unverifiable"):
            cases = groups.get(key) or []
            out += ["", f"## {title[key]} ({len(cases)})", ""]
            for case in cases:
                extra = (fr.get("passed") or {}).get(case, {}).get("build") if key == "passed" else questions.get(case) if key == "needs-design" else None
                out.append(f"- {case}" + (f": {str(extra)[:300]}" if extra else ""))
        other = {k: v for k, v in groups.items() if k not in title}
        if other:
            out += ["", "## Not settled (should be empty at completion)", ""] + [f"- {k}: {', '.join(v)}" for k, v in sorted(other.items())]
        unclean = self.unclean_cases()
        counts: dict[str, int] = {}
        for why in unclean.values():
            counts[why] = counts.get(why, 0) + 1
        out += ["", "## Verification guard (must be empty at completion)", ""] + (
            [f"- {why}: {n}" for why, n in sorted(counts.items())] or ["- none: every case passed in the browser, is an owner decision, "
                                                                        "or closed with browser or replay evidence"])
        dc = rj(self.sh / "debt-close.json", None)
        if dc and dc.get("rows"):
            out += ["", "## Debt metrics (Phase 0 vs close; lower is better)", "", "| metric | before | after | change |", "|---|---|---|---|"]
            out += [f"| {r['metric']} | {r['before']} | {r['after']} | {r['delta'] if r['delta'] is not None else 'n/a'} |" for r in dc["rows"]]
            hs = self.hotspots().report()
            out += ["", f"Hotspots still paused for consolidation: {', '.join(hs['paused']) or 'none'}."]
        out += ["", "## How to review", "", "Every decision is a line in shared/decisions.jsonl; every pipeline change is an ops-notes line with its undo."]
        return "\n".join(out) + "\n"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", default=os.environ.get("AUDIT_RUNNER_ROOT", str(Path(__file__).resolve().parent.parent)))
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    sub.add_parser("blockers")
    sub.add_parser("complete-check")
    sub.add_parser("unclean", help="every case the verification guard would reopen, with why (read-only)")
    rel = sub.add_parser("release-hands-on")
    rel.add_argument("--dry-run", action="store_true")
    sub.add_parser("handson-plan", help="what the driver would do with each hands-on lease now (read-only)")
    rej = sub.add_parser("rejudge-speed", help="close a speed failure whose every measured load is within the page's target")
    rej.add_argument("case")
    rej.add_argument("--loads", type=float, nargs="+", required=True, help="measured content-ready loads, seconds")
    rej.add_argument("--tip")
    sub.add_parser("checker-rules")
    lr = sub.add_parser("lane-reserved", help="exit 0 and print the entry when the lane is reserved, 1 otherwise (read-only)")
    lr.add_argument("lane")
    args = parser.parse_args(argv)
    p = Pipeline(args.root)
    if args.cmd == "lane-reserved":
        entry = p.lane_reserved(args.lane)
        if entry is not None:
            print(json.dumps(entry))
        return 0 if entry is not None else 1
    if args.cmd == "rejudge-speed":
        why = p.rejudge_speed_pass(args.case, args.loads, args.tip)
        print(f"closed as passed: {why}" if why else "not re-judged (no target for the route, or a load over it)")
    elif args.cmd == "checker-rules":
        print(p.checker_rules())
    elif args.cmd == "handson-plan":
        for case, lease in p.all_leases().items():
            if lease.get("owner_hands_on"):
                print(case, *p.handson_decision(case, lease), sep="\t")
    elif args.cmd == "status":
        print("\n".join(p.status_lines()))
    elif args.cmd == "blockers":
        print(json.dumps(p.completion_blockers(), indent=1))
    elif args.cmd == "unclean":
        print(json.dumps(p.unclean_cases(), indent=1))
    elif args.cmd == "complete-check":
        print("complete" if p.complete_check() else "blocked: " + "; ".join(p.completion_blockers()))
    else:
        print(json.dumps(p.release_stale_hands_on(dry=args.dry_run), indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
