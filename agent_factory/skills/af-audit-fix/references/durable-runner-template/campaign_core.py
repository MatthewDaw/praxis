"""Campaign driver core (rows 125-127): the reusable rules of an unattended multi-item campaign that runs model turns
from a systemd timer -- e.g. a technical-debt cleanup that must finish and then resume a paused audit overnight.

A site writes a small driver around these pieces (its items, prompts and gates); see references/debt-campaign.md.
  render(template, values)                 prompts by ONE pass of plain {{KEY}} replacement; never str.format
  make_sig(area, files, check, message)    normalized failure signature: area | file names | check | message stem
  SignatureLedger(path)                    failures and fixes (jsonl); prior(area, scope) feeds the next prompt;
                                           is_regression(sig) = the signature matches one already fixed
  choose_model(turns, regression)          the escalation rule: the same signature twice on the default model since
                                           the last good turn -> the strong model; a regression -> the strong model
  should_park(turns)                       two strong-model failures since its last good turn -> park with the reason
  LessonsLedger(path)                      one line per root cause with evidence; relevant(tags) for a prompt;
                                           append(rows) deduplicated by normalized text
  compute_phase(statuses, phases)          the first phase that still has an unfinished item (explicit, idempotent)
  hand_off_held(heartbeat, note, ...)      another worker holds an item while its heartbeat is fresh and its note
                                           does not say STOPPED; a heartbeat older than our takeover is not a return
  classify_turn(turn_dir)                  ok | failed | blocked | infra (never reached the model) | limit
Throughput (row 128-130; a campaign stalled for an hour on a disk hold set far above the danger line, on a fixed
item->lane map, and on a fixed concurrency of 2 while memory sat at 10 GB):
  max_concurrent(mem_mb)                   turns allowed at this MemAvailable (CONCURRENCY tiers: 3 >= 10 GB, 2 >= 6.5 GB, else 1)
  may_start(mem_mb, running, young, n_new) projected-memory admission: a turn started this tick counts TURN_STACK_MB, a running
                                           turn younger than YOUNG_TURN_S counts YOUNG_TURN_MB (its stack is still coming up)
  pick_lane(reserved, holders, ...)        any free reserved lane, one item per lane, the item's last lane first; '' = none free
                                           (an item whose last result said needs_lane then WAITS instead of running without one)
  disk_hold(free_gb)                       None | 'hold' | 'floor' with DISK_HOLD_GB / DISK_FLOOR_GB (hold well above the floor,
                                           the floor well above where the host dies; never a hold that stalls a healthy host)
  media_dedupe.py (separate script)        hardlink byte-identical, never-written-in-place media objects across lane stacks
General cleanup phase with ratchet targets (row 131; a campaign that only consolidated named hotspots did nothing about the
repo-wide ratchet baselines -- complexity, oversized files/functions, clone families, dead code, type escapes):
  ratchet_targets(baseline, cuts)          aspirational targets from the campaign-start numbers (e.g. clones -50%, files over the
                                           size limit -40%, long functions -40%, complexity -30%, escapes to 0)
  ratchet_progress(baseline, now, targets) per metric: start, target, now, change, reached -- the owner report's cleanup table
  forbidden_paths(holders, out_of_scope)   [(prefix, holder)] a chunk must not touch: every unlanded work item's declared scope
                                           plus its branch's own files, other open/proposed chunks, out-of-scope trees (schema,
                                           migrations); shared ratchet/baseline files never count (they are regenerated on merge)
  blocked_by(path, forbidden)              the holder of a path, or None
  next_chunk_targets(ranked, forbidden, covered, skip, max_items, max_weight)
                                           the driver (never the turn) picks each chunk's targets, worst-ranked first, so no two
                                           chunks and no unlanded item share a path
  cleanup_pass(used, per_pass, passes, others_landed)
                                           (pass, may_open, why): pass 1 beside the other items on what they leave free, pass 2 only
                                           once they have all landed (the whole tree is free), then the budget is spent
  cleanup_close_reason(...)                why an idle cleanup item closes (target reached | budget | gains small or risky |
                                           no candidate | window spent) -- it CLOSES with the reason, never parks, so the final gate
                                           that depends on it can still run and the report says why a target was missed
  order_with_share(ready, running, is_cleanup)
                                           one guaranteed slot for cleanup beside the other items (else it starves until they thin out)
Throughput II (row 133; an unattended campaign ran busy all night and landed nothing: ready items queued behind a land order, every
chunk reverted because the BASE was red, items reported "progress" for 6 turns, and the doctor counted running turns as progress):
  order_ready_first(ready, is_ready)       a READY item's land turn goes first; there is no land order
  land_ultimatum(streak, after=2)          after N turns in a row without a landing the next turn lands what is green and defers the rest
  after_landing(follow_up, done, max)      ('continue', n) when a landing reports leftovers (the item continues from the landed tip)
                                           else ('done', n); a spent budget reports the leftover, it never holds the landing
  differing_tests(base, cand, known)       tests failing on the candidate that the BASE (and the known-red list) does not fail
  rerun_verdict(...)                       real | flaky | base-red | pending after ONE rerun on both trees (gate_compare.py is the CLI)
  revert_outcome(text, requeues, max)      'requeued' for a systemic cause (red base, launcher, lane) -- targets not skipped, no budget used
  progress_fingerprint(shas, metrics, states)  PROGRESS = landed shas, metrics, item reaching/leaving done/parked/ready; running turns are not
  stuck_for(fp, last_fp, since, now, limit)    (fingerprint, since, stuck): STUCK when nothing landed and no metric/state moved for `limit` s
Stdlib only; no project names, hosts or paths.

Hand-off chain (row 132; a parked area held the final gate forever, a parked hand-off item stopped the chain, and a resume that
moved two files never proved the pipeline ran on the merged tip):
  dep_settled(status, kind)                done, or a parked area/cleanup item (the final gate reports it and goes on)
  export_parked_followups(...)             durable required audit queue before closing parked families as deferred-to-audit
  rearm_due(parked_at, rearms)             a parked hand-off item re-arms on the strong model after 30 min / 1 h / 2 h / 4 h
  checkout_move(head, tip, dirty, ...)     ok | read-tree (checkout left stale by update-ref) | ff | refuse
  deps_source(want, candidates)            a tree installed from the SAME lockfile, else None (npm ci); never the pin's modules
  resume_checks(facts)                     the resume is done only when the pipeline really runs on the new tip
"""
from __future__ import annotations

import collections
import copy
import fcntl
import hashlib
import json
import os
import re
import time
import tempfile
from pathlib import Path

DEFAULT_MODEL, STRONG_MODEL = "sonnet", "opus"
SAME_SIG_TO_ESCALATE, STRONG_FAILS_TO_PARK = 2, 2
OK_STATUSES = {"landed", "ready", "progress", "pass", "passed", "done", "complete"}
PLACEHOLDER = re.compile(r"\{\{([A-Z0-9_]+)\}\}")


def render(template: str, values: dict) -> str:
    """{{KEY}} in the template -> str(values[KEY]) in one pass; values are never rescanned, so they may hold any braces."""
    missing = sorted({m for m in PLACEHOLDER.findall(template) if m not in values})
    if missing:
        raise ValueError(f"unfilled placeholders: {missing}")
    return PLACEHOLDER.sub(lambda m: str(values[m.group(1)]), template)


def normalize_stem(msg) -> str:
    t = str(msg or "").lower()
    t = re.sub(r"\x1b\[[0-9;]*m", "", t)
    t = re.sub(r"(/[\w.@+-]+)+/", "", t)
    t = re.sub(r"[0-9a-f]{7,40}", "#", t)
    t = re.sub(r"\d+(\.\d+)?", "#", t)
    t = re.sub(r"[\"'`].{0,80}?[\"'`]", "'…'", t)
    return re.sub(r"\s+", " ", t).strip(" .:;-")[:90]


def make_sig(area, files, check, message) -> str:
    names = sorted({Path(str(f)).name for f in (files or []) if f})[:3]
    return f"{area}|{','.join(names) or '-'}|{normalize_stem(check)[:40] or '-'}|{normalize_stem(message) or '-'}"


def _rows(path):
    try:
        return [json.loads(l) for l in Path(path).read_text().splitlines() if l.strip()]
    except (OSError, ValueError):
        return []


def _append(path, row):
    with Path(path).open("a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        f.write(json.dumps(row, separators=(",", ":"), default=str) + "\n")


class SignatureLedger:
    def __init__(self, path):
        self.path = Path(path)

    def failure(self, sig, area, model, attempt, files=(), tried=""):
        _append(self.path, {"ts": time.time(), "event": "failure", "sig": sig, "area": area, "model": model, "attempt": attempt,
                            "files": list(files), "tried": str(tried)[:600]})

    def fixed(self, sig, area, sha=None):
        _append(self.path, {"ts": time.time(), "event": "fixed", "sig": sig, "area": area, "sha": sha})

    def fixed_sigs(self):
        return {r["sig"] for r in _rows(self.path) if r.get("event") == "fixed"}

    def is_regression(self, sig):
        return sig in self.fixed_sigs()

    def prior(self, area, scope=(), limit=25):
        """Earlier failures on this area or on files under its scope, with what was tried (goes into the next prompt)."""
        out = []
        for r in _rows(self.path):
            if r.get("event") != "failure":
                continue
            touches = any(str(f).startswith(s) or s.startswith(str(f)) for f in r.get("files") or [] for s in scope)
            if r.get("area") == area or touches:
                out.append(r)
        return out[-limit:]


def _since_good(turns, model=None):
    good = max((i for i, t in enumerate(turns) if t.get("outcome") == "ok" and (model is None or t.get("model") == model)), default=-1)
    return turns[good + 1:]


def choose_model(turns, regression=None):
    """(model, reason) for the next turn of one item. turns: [{"model", "outcome": ok|failed|infra|..., "sig"}]."""
    if regression:
        return STRONG_MODEL, f"regression: {regression[:160]} matches an already-fixed failure"
    cnt = collections.Counter(t["sig"] for t in _since_good(turns) if t.get("outcome") == "failed" and t.get("sig") and t.get("model") == DEFAULT_MODEL)
    for sig, n in cnt.items():
        if n >= SAME_SIG_TO_ESCALATE:
            return STRONG_MODEL, f"same failure signature {n}x on {DEFAULT_MODEL}: {sig[:160]}"
    return DEFAULT_MODEL, ""


def should_park(turns):
    """None, or the park reason: the strong model failed STRONG_FAILS_TO_PARK times since its last good turn."""
    fails = [t for t in _since_good(turns, STRONG_MODEL) if t.get("model") == STRONG_MODEL and t.get("outcome") == "failed"]
    if len(fails) >= STRONG_FAILS_TO_PARK:
        return f"failed {len(fails)}x on {STRONG_MODEL}; signatures: {' | '.join(str(t.get('sig')) for t in fails[-2:])}"
    return None


class LessonsLedger:
    """Markdown ledger, one line per root cause: `- L<n> [tag,tag] text (evidence: path)`. [general] goes into every prompt."""

    def __init__(self, path):
        self.path = Path(path)

    def lines(self):
        try:
            return [l.rstrip() for l in self.path.read_text(errors="ignore").splitlines() if l.startswith("- L")]
        except OSError:
            return []

    def relevant(self, keywords=(), cap=140):
        keys = [k.lower() for k in keywords if k]
        gen, rel = [], []
        for l in self.lines():
            m = re.match(r"- L\d+ \[([^\]]*)\]", l)
            tags = [t.strip().lower() for t in (m.group(1).split(",") if m else [])]
            if "general" in tags:
                gen.append(l)
            elif any(k in l.lower() for k in keys):
                rel.append(l)
        return gen[:cap // 2] + rel[-(cap - min(len(gen), cap // 2)):] if len(gen) + len(rel) > cap else gen + rel

    def append(self, rows, source):
        def key(text):
            return normalize_stem(re.sub(r"\s*\(evidence:.*$", "", re.sub(r"^- L\d+ \[[^\]]*\]\s*", "", text)))
        lines = self.lines()
        seen = {key(l) for l in lines}
        nums = [int(m.group(1)) for l in lines for m in [re.match(r"- L(\d+)", l)] if m]
        nxt, add = (max(nums) + 1) if nums else 1, []
        for r in rows or []:
            r = {"text": r} if isinstance(r, str) else r
            text = str(r.get("text") or "").strip().replace("\n", " ")
            if not text or key(text) in seen:
                continue
            seen.add(key(text))
            add.append(f"- L{nxt:03d} [{','.join(map(str, r.get('tags') or [])) or 'general'}] {text} (evidence: {r.get('evidence') or source})")
            nxt += 1
        if add:
            with self.path.open("a") as f:
                fcntl.flock(f, fcntl.LOCK_EX)
                f.write("\n".join(add) + "\n")
        return len(add)


def compute_phase(statuses: dict, phases: list) -> str:
    """phases: [(phase, [item ids])] in order; returns the first phase with an item not 'done', else 'done'."""
    for phase, ids in phases:
        if any(statuses.get(i) != "done" for i in ids):
            return phase
    return "done"


def hand_off_held(heartbeat: Path, note: Path, fresh_s=1800, taken_over=None, now=None):
    """(held, why). Never run a second worker on an item another worker holds."""
    now = now or time.time()
    try:
        age = now - Path(heartbeat).stat().st_mtime
    except OSError:
        return False, "no heartbeat"
    try:
        stopped = bool(re.search(r"\bSTOPPED\b", Path(note).read_text(errors="ignore")))
    except OSError:
        stopped = False
    if stopped:
        return False, "note says STOPPED"
    if age >= fresh_s:
        return False, f"heartbeat {int(age // 60)} min old"
    if taken_over and now - age < taken_over:
        return False, "heartbeat older than our takeover"
    return True, f"heartbeat {int(age // 60)} min old"


def classify_turn(turn_dir) -> tuple:
    """(outcome, detail) for a finished turn dir holding events.jsonl (stream-json), stderr.log, done.json and maybe result.json."""
    td = Path(turn_dir)
    try:
        res = json.loads((td / "result.json").read_text())
    except (OSError, ValueError):
        res = None
    ev = (td / "events.jsonl").read_text(errors="ignore") if (td / "events.jsonl").exists() else ""
    err = (td / "stderr.log").read_text(errors="ignore") if (td / "stderr.log").exists() else ""
    if res is not None:
        st = str(res.get("status") or "").lower()
        return ("ok" if st in OK_STATUSES else "blocked" if st == "blocked" else "failed"), str(res.get("summary") or "")[:600]
    if re.search(r"usage limit|hit your (usage )?limit|limit reached|rate.?limit", ev[-4000:] + err[-3000:], re.I):
        return "limit", "model usage limit (not charged)"
    if '"type":"system"' not in ev.replace(" ", ""):
        return "infra", "turn never reached the model (not charged)"
    return "failed", "turn ended without writing result.json"


# ---- throughput: adaptive concurrency, lane pool, disk lines (rows 128-130) ---------------------------------------------------------
CONCURRENCY = [(12000, 4), (10000, 3), (6500, 2), (0, 1)]   # (MemAvailable MB at least, max concurrent turns); the 4th slot is row 138
# Row 138 recalibration for production-build lanes: a lane stack is ~1.0 GB (a dev server was 1.5-2 GB), a turn's own process 1.5 GB while a tsc runs
# (and a tsc slot guard caps those at 2): a started turn is budgeted 2500 MB, a young turn (stack still coming up) 1500 MB.
TURN_STACK_MB, YOUNG_TURN_MB, YOUNG_TURN_S = 2500, 1500, 900
DISK_HOLD_GB, DISK_FLOOR_GB = 22.0, 18.0              # measure the host drive (WSL: the Windows drive, not df inside WSL)


def max_concurrent(mem_mb, tiers=None):
    return next(n for floor, n in (tiers or CONCURRENCY) if mem_mb >= floor)


def may_start(mem_mb, running, young=0, n_new=0, tiers=None):
    """(allowed, projected_mb): may one more turn start when `running` turns run (`young` of them started < YOUNG_TURN_S ago)
    and n_new were already admitted this tick? Measured MemAvailable lags a turn's stack, hence the projection."""
    projected = mem_mb - YOUNG_TURN_MB * young - TURN_STACK_MB * n_new
    return running + n_new < max_concurrent(projected, tiers), projected


def pick_lane(reserved, holders, last=None, preferred=None, blocked=(), taken=()):
    """A free lane for one item: reserved for the campaign, not held by another running item (holders: lane -> items), not blocked by a
    conflict wire, not handed out earlier this tick. The item's last lane first (its stack may still serve its tree). '' = none."""
    order = [str(x) for x in (last, preferred) if x] + sorted(str(x) for x in reserved)
    for n in dict.fromkeys(order):
        if n in {str(x) for x in reserved} and n not in holders and n not in blocked and n not in taken:
            return n
    return ""


def disk_hold(free_gb, hold_gb=DISK_HOLD_GB, floor_gb=DISK_FLOOR_GB):
    """None (start work) | 'hold' (start nothing new, clean regenerable outputs, dedupe) | 'floor' (also alert the owner)."""
    if free_gb < floor_gb:
        return "floor"
    return "hold" if free_gb < hold_gb else None


# ---- general cleanup phase with ratchet targets (row 131) ---------------------------------------------------------------------------
CLEANUP_PASSES, CLEANUP_SMALL_GAIN = 2, 3
DEFAULT_CUTS = {"clones": 0.50, "files_over_limit": 0.40, "functions_over_limit": 0.40, "complexity": 0.30, "type_escapes": 1.0, "dead_code": 1.0}


def ratchet_targets(baseline: dict, cuts: dict = None) -> dict:
    """Aspirational targets: baseline * (1 - cut), floored. Owner rule: aspirations, not requirements -- safety beats size."""
    cuts = DEFAULT_CUTS if cuts is None else cuts
    return {k: int(baseline[k] * (1 - c)) for k, c in cuts.items() if isinstance(baseline.get(k), (int, float))}


def ratchet_progress(baseline: dict, now: dict, targets: dict) -> list:
    rows = []
    for k, tgt in targets.items():
        b, n = baseline.get(k), now.get(k)
        chg = round((n - b) / b * 100) if isinstance(b, (int, float)) and isinstance(n, (int, float)) and b else None
        rows.append({"metric": k, "start": b, "target": tgt, "now": n, "change_pct": chg, "reached": isinstance(n, (int, float)) and n <= tgt})
    return rows


def blocked_by(path, forbidden):
    p = str(path)
    return next((h for q, h in forbidden if p.startswith(q) or q.startswith(p)), None)


def forbidden_paths(holders: dict, out_of_scope=(), shared=()):
    """holders: holder name -> paths (declared scope + its branch's own changed files, or a chunk's targets + changed files).
    Shared ratchet files (baselines, the debt lint config) are never a reason to wait: they are regenerated on merge."""
    out = [(p, "out of scope") for p in out_of_scope]
    for h, paths in holders.items():
        out += [(p, h) for p in paths if p not in shared]
    return list(dict.fromkeys(out))


def next_chunk_targets(ranked, forbidden, covered=(), skip=(), max_items=3, max_weight=None):
    """ranked: [(path, weight)] worst first. Free, never covered, never skipped (a reverted chunk's targets are skipped for good)."""
    picked, w = [], 0
    for path, weight in ranked:
        if path in covered or path in skip or path in picked or blocked_by(path, forbidden):
            continue
        if picked and (len(picked) >= max_items or (max_weight is not None and w + weight > max_weight)):
            break
        picked.append(path)
        w += weight
    return picked


def cleanup_pass(used: int, per_pass: int, passes: int = CLEANUP_PASSES, others_landed: bool = False):
    if used < per_pass:
        return 1, True, ""
    if used < per_pass * passes:
        return 2, True, ""   # row 133: pass 2 never waits for the other items (cleanup sat idle 8 h); forbidden_paths keeps it off unlanded items' files
    return passes, False, f"budget used ({used} chunks over {passes} passes)"


def cleanup_close_reason(chunks: list, reached: bool, per_pass: int, passes: int = CLEANUP_PASSES, others_landed: bool = False,
                         window_spent: bool = False, no_candidate: str = "", small_gain: int = CLEANUP_SMALL_GAIN):
    """None (keep going) or why an idle cleanup item closes. chunks: [{"pass", "outcome": landed|reverted|abandoned|no-op, "gain"}]."""
    if chunks and reached:
        return "ratchet target reached"
    if window_spent:
        return "time window spent (so the rest of the campaign still finishes)"
    _, may, why = cleanup_pass(len(chunks), per_pass, passes, others_landed)
    if not may and "budget" in why:
        return why
    last = [c for c in chunks if c.get("pass") == passes][-2:]
    if len(last) == 2 and all(c.get("outcome") != "landed" or (c.get("gain") or 0) < small_gain for c in last):
        return "gains got small or risky (last two final-pass chunks)"
    if others_landed and no_candidate:
        return f"no candidate left: {no_candidate}"
    return None


def order_with_share(ready: list, running: list, is_cleanup) -> list:
    """Once another turn holds a slot and no cleanup turn runs, cleanup items go first (the caller admits ONE of them and lets the
    rest compete after the other items); otherwise the declared order (the critical-path items first)."""
    if running and not any(is_cleanup(x) for x in running):
        return [x for x in ready if is_cleanup(x)] + [x for x in ready if not is_cleanup(x)]
    return list(ready)


# ---- hand-off chain (row 132): final gate -> merge -> resume -> audit completion -> report, never a deadlock ----------------------
# A parked area held the final gate (and the land order, and cleanup pass 2) forever; a parked hand-off item stopped the whole chain;
# the resume was a model turn that moved two files and nothing checked the pipeline then ran on the merged tip; the landing checkout
# was left stale by update-ref, and every audit tree kept node_modules from the original pin although the merge changed the lockfile.
HANDOFF_REARM_S = (1800, 3600, 7200, 14400)


def dep_settled(status, kind) -> bool:
    """A dependency is satisfied when done; a parked work item (area or cleanup) is settled too: the final gate proceeds with what
    landed and reports what was parked."""
    return status == "done" or (status == "parked" and kind in ("area", "cleanup"))



def consolidation_obligations(rows):
    """Flatten independent obligations; duplicate or malformed identities never erase work."""
    out, seen = [], set()
    def visit(row, child=False):
        if not isinstance(row, dict):
            raise ValueError("obligation is not an object")
        iid = row.get("id")
        if not isinstance(iid, str) or not iid.strip() or iid != iid.strip() or any(c.isspace() for c in iid):
            raise ValueError("obligation has invalid id")
        if iid in seen:
            raise ValueError("duplicate obligation id: " + iid)
        seen.add(iid)
        if ("required" in row and type(row["required"]) is not bool) or (child and "required" not in row):
            raise ValueError("obligation has invalid required flag: " + iid)
        if not isinstance(row.get("status"), str) or not row["status"].strip():
            raise ValueError("obligation has invalid status: " + iid)
        out.append(row)
        if "supplementary_obligations" in row:
            children = row["supplementary_obligations"]
            if not isinstance(children, list):
                raise ValueError("supplementary_obligations is not a list: " + iid)
            for supplement in children:
                visit(supplement, True)
    for row in rows:
        visit(row)
    return out


def consolidation_rows(path) -> list[dict]:
    """Read the shared queue strictly. Corrupt or ambiguous state must never become an empty queue."""
    path = Path(path)
    try:
        lines = path.read_text().splitlines()
    except FileNotFoundError:
        return []
    rows, ids = [], set()
    for line in lines:
        if not line.strip():
            continue
        row = json.loads(line)
        if (not isinstance(row, dict) or not isinstance(row.get("id"), str) or not row["id"]
                or row["id"] in ids or not isinstance(row.get("key"), str) or not row["key"]
                or not isinstance(row.get("reason"), str) or not row["reason"]
                or not isinstance(row.get("cases"), list) or not isinstance(row.get("files"), list)
                or not all(isinstance(v, str) for v in row["cases"] + row["files"])
                or not isinstance(row.get("status"), str) or not row["status"]
                or ("required" in row and type(row["required"]) is not bool)):
            raise ValueError("malformed or duplicate consolidation queue row")
        ids.add(row["id"])
        rows.append(row)
    return rows


def export_parked_followups(item: dict, queue, *, live_jobs, source_dirty, census_known,
                            source_branch, source_sha, id_prefix="debt-audit") -> list[str]:
    """Durably transfer ALL unresolved families, then settle their campaign ownership.

    The driver holds its campaign-state lock and supplies an authoritative job census and a clean,
    retained source branch/tip. Unknown checks fail closed. Persist the returned item state only after
    this returns; a crash between queue replacement and that save safely retries the same IDs.
    Parking settles scheduling, never the promised centralization: required queue rows still block close.
    """
    if (item.get("status") != "parked" or item.get("kind") != "area" or census_known is not True
            or not isinstance(live_jobs, list) or live_jobs or source_dirty is not False
            or not isinstance(source_branch, str) or not source_branch
            or not isinstance(source_sha, str) or not re.fullmatch(r"[0-9a-fA-F]{40,64}", source_sha)):
        raise ValueError("deferral requires a parked area, known idle jobs and a clean retained branch/tip")
    area, chunks = item.get("id"), item.get("fu_chunks")
    if not isinstance(area, str) or not area or not isinstance(chunks, list):
        raise ValueError("unknown follow-up census")
    pending, seen = [], set()
    for chunk in chunks:
        if not isinstance(chunk, dict) or chunk.get("state") not in {
                "pending", "blocked", "abandoned", "active", "landed", "done", "deferred-to-audit"}:
            raise ValueError("unknown follow-up state")
        n = chunk.get("n")
        if type(n) is not int or n < 1 or n in seen:
            raise ValueError("unknown or duplicate follow-up identity")
        seen.add(n)
        if chunk["state"] in ("landed", "done"):
            continue
        if not isinstance(chunk.get("files"), list) or not chunk["files"] or not all(isinstance(f, str) and f for f in chunk["files"]):
            raise ValueError("unknown follow-up files")
        original = copy.deepcopy(chunk.get("original_family") if chunk["state"] == "deferred-to-audit" else chunk)
        if not isinstance(original, dict) or original.get("state") not in ("pending", "blocked", "abandoned", "active"):
            raise ValueError("missing original follow-up receipt")
        suffix = f"{area}-fu{n:02d}"
        row = {"id": f"{id_prefix}-{suffix}", "key": f"concept:{suffix}", "required": True,
               "source": "campaign-deferred", "status": "queued", "reason": str(item.get("parked_reason") or item.get("reason") or "parked campaign follow-up"),
               "cases": list(original.get("cases") or item.get("cases") or []), "files": list(original["files"]),
               "original_family": original, "source_branch": source_branch, "source_sha": source_sha,
               "source_turns": copy.deepcopy(item.get("turns") or []),
               "source_budgets": {k: copy.deepcopy(v) for k, v in item.items() if "budget" in k or "limit" in k},
               "created": time.time()}
        pending.append((chunk, row))
    queue = Path(queue)
    queue.parent.mkdir(parents=True, exist_ok=True)
    with (queue.parent / "hotspots.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        rows = consolidation_rows(queue)
        by_id = {r["id"]: r for r in rows}
        changed = False
        for chunk, row in pending:
            old = by_id.get(row["id"])
            if old is not None:
                # Never reset claimed/done work or silently collide with an unrelated family.
                for field in ("key", "required", "source", "files", "original_family", "source_branch", "source_sha"):
                    if old.get(field) != row[field]:
                        raise ValueError(f"consolidation identity collision: {row['id']} ({field})")
            else:
                rows.append(row)
                changed = True
        tmp = None
        if changed:
            try:
                with tempfile.NamedTemporaryFile(mode="w", dir=queue.parent, prefix=f".{queue.name}.", delete=False) as out:
                    tmp = Path(out.name)
                    out.write("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows))
                    out.flush()
                    os.fsync(out.fileno())
                os.replace(tmp, queue)
            finally:
                if tmp is not None:
                    tmp.unlink(missing_ok=True)
        if pending:
            # Also sync a crash retry's existing row before releasing source ownership.
            with queue.open("rb") as saved:
                os.fsync(saved.fileno())
            fd = os.open(queue.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        # No campaign state mutation before the queue and directory entry are durable.
        for chunk, row in pending:
            chunk.update(state="deferred-to-audit", prior_state=row["original_family"]["state"],
                         original_family=row["original_family"], audit_queue_id=row["id"])
        item["deferred_followups"] = sorted(set(item.get("deferred_followups") or []) | {row["id"] for _, row in pending})
        item["unresolved_followups"] = False
    return [row["id"] for _, row in pending]



def recovery_lane_handoff(reservations: dict, leases: dict, live_units, *, census_known) -> dict:
    """Partition campaign lanes/jobs from an authoritative live census before resume or idle reap.

    Recovery leases are shared/recovery-leases.json lane -> {unit,item,required_ids,job_prefix}.
    A live helper owns its lane and exact/prefixed host jobs; inactive helpers release only with
    no live owned gate. Unknown census/malformed leases refuse any destructive action.
    """
    if (census_known is not True or not isinstance(reservations, dict) or not isinstance(leases, dict)
            or not isinstance(live_units, list) or not all(isinstance(u, str) and u for u in live_units)):
        raise ValueError("unknown recovery job/reservation census")
    live, retained, owned = set(live_units), {}, set()
    for lane, lease in leases.items():
        if (lane not in reservations or not isinstance(lease, dict)
                or not all(isinstance(lease.get(k), str) and lease[k] for k in ("unit", "item", "job_prefix"))
                or not isinstance(lease.get("required_ids"), list) or not lease["required_ids"]
                or not all(isinstance(v, str) and v for v in lease["required_ids"])):
            raise ValueError("malformed or unreserved recovery lease")
        unit, prefix = lease["unit"], lease["job_prefix"]
        gates = {u for u in live if u == prefix or u.startswith(prefix + "-")}
        if unit in live:
            retained[lane] = reservations[lane]
            owned |= gates | {unit}
        elif gates:
            raise ValueError("inactive recovery helper still has live owned gates")
    return {"retained": retained, "release": {k: v for k, v in reservations.items() if k not in retained},
            "owned_units": sorted(owned), "orphan_units": sorted(live - owned)}


def final_continuation_allowed(root):
    """Required guard before final ready-items, lane selection and ordinary resume.
    A retired failing gate stays required/pending while normal repair owns lanes.
    Call under the same serialized campaign lock as drive_early_overlap.
    """
    import early_resources
    return not early_resources.continuation_hold(root)


def final_browser_lane_holders(root, state, exact_unit_state):
    """Merge these holders into BOTH driver admission and idle reaping.

    The registered frozen final-gate parent owns pending/active shard lanes;
    malformed or unknown ownership protects lanes and exposes diagnostics.
    Only an authoritative all-inactive census releases them.
    """
    import final_browser
    owned = final_browser.protected(root, state, exact_unit_state)
    import early_audit
    early = early_audit.protected(root)
    out = {lane: ["final-browser"] for lane in owned["protected"]}
    for lane in early["protected"]:
        out.setdefault(lane, []).append("early-audit")
    return out


def drive_early_overlap(root, state, *, serialized=False, dry=False):
    """Call inside the normal driver's existing campaign lock, never a new poller.
    The host records a diagnostic only when changed is true; no model retry.
    """
    if not serialized:
        raise ValueError("normal campaign serialization required")
    import early_audit
    result = early_audit.drive(root, dry=dry, campaign_locked=True)
    changed = result is not None and state.get("early_overlap") != result
    if changed:
        state["early_overlap"] = result
    return result, changed


def _resume_reservations_settled(f: dict) -> bool:
    reserved = f.get("reserved_lanes")
    if not reserved:
        return True
    try:
        handoff = recovery_lane_handoff(reserved, f.get("recovery_leases"), f.get("recovery_live_units"),
                                        census_known=f.get("recovery_census_known"))
        return not handoff["release"] and not handoff["orphan_units"]
    except ValueError:
        return False


def rearm_due(parked_at, rearms, t=None, backoff=HANDOFF_REARM_S) -> bool:
    """A parked HAND-OFF item (final gate, merge, resume, report) is re-armed on the strong model after a growing backoff, with a fresh
    turn budget and the parked reason in its prompt; it escalates (ALERT + doctor) when it parks. Areas stay parked and are reported."""
    return (t if t is not None else time.time()) >= float(parked_at or 0) + backoff[min(int(rearms or 0), len(backoff) - 1)]


def checkout_move(head, tip, dirty, index_tree=None, pre_tree=None, files_match_index=False) -> str:
    """How to bring a landing checkout to the merged tip: 'ok' | 'read-tree' (the branch was moved by update-ref under the checkout:
    index == the pre-merge tree and the files match it -> `git read-tree -m -u <pre> HEAD`, nothing local is lost) | 'ff' | 'refuse'."""
    if head == tip and not dirty:
        return "ok"
    if head == tip and index_tree and index_tree == pre_tree and files_match_index:
        return "read-tree"
    if not dirty and head != tip:
        return "ff"
    return "refuse"


def deps_source(want, candidates):
    """candidates: [(tree, installed lockfile blob or None)]: the first tree whose node_modules were installed from the lockfile blob
    `want` (stamp node_modules/.audit-deps-lock), else None -> npm ci. Never the pin's modules after a dependency change."""
    return next((tree for tree, have in candidates if want and have == want), None)


def resume_checks(f: dict) -> list:
    """[(check, ok)]: the resume is done only when every check holds (else it escalates after a while). f: pause_present,
    reserved_lanes, repair_timer_enabled, repair_timer_active, watcher_enabled, held_tips, landing_tip, final_phase, final_tip,
    recheck_running."""
    return [("pause lifted", not f.get("pause_present")),
            ("lane reservations released or verified recovery-owned", _resume_reservations_settled(f)),
            ("final browser lanes settled", not f.get("final_browser_protected") and not f.get("final_browser_errors")),
            ("early audit ownership known", not f.get("early_audit_errors")),
            ("repair timer enabled and active", bool(f.get("repair_timer_enabled") and f.get("repair_timer_active"))),
            ("AI watcher timer enabled", bool(f.get("watcher_enabled"))),
            ("held failures wait for a sweep on the new tip", all(t == f.get("landing_tip") for t in f.get("held_tips") or [])),
            ("the final pass sweeps the new tip", f.get("final_phase") == "done" or (f.get("final_tip") == f.get("landing_tip") and f.get("final_phase") in ("sweep", "fix"))),
            ("a recheck worker runs the sweep", f.get("final_phase") != "sweep" or bool(f.get("recheck_running")))]


# ---- throughput II (row 133): ready means land, compare to the base, progress means a landing ---------------------------------------
def order_with_share_ready_first(ready: list, running: list, is_cleanup, is_ready) -> list:
    """Ready items (a land turn: merge the newest main, re-gate the merged result, fast-forward) before everything else, then the cleanup share."""
    first = [x for x in ready if is_ready(x)]
    return first + order_with_share([x for x in ready if not is_ready(x)], running, is_cleanup)


order_ready_first = order_with_share_ready_first


def land_ultimatum(streak: int, after: int = 2) -> bool:
    return streak >= after


def after_landing(follow_up, followups_used: int, max_followups: int = 6):
    text = " ".join(map(str, follow_up)) if isinstance(follow_up, list) else str(follow_up or "")
    text = text.strip()
    if text and text.lower() not in ("none", "n/a", "-") and followups_used < max_followups:
        return "continue", followups_used + 1
    return "done", followups_used


BAD_TEST = {"failed", "timedout", "interrupted", "unexpected", "error"}


def differing_tests(base: dict, cand: dict, known: list | tuple = ()) -> list:
    """test id -> status maps. A candidate passes a gate when it introduces no NEW failure; a red or flaky base is never the candidate's fault."""
    return sorted(t for t, s in cand.items() if s in BAD_TEST and base.get(t) not in BAD_TEST and not any(k and k in t for k in known))


def rerun_verdict(cand_rerun_status, base_rerun_status):
    """After ONE rerun of a differing test on both trees: 'real' (fails on the candidate, passes on the base), 'flaky' (passes on the candidate),
    'base-red' (fails on both: record it as known-red), 'pending' (a rerun is missing)."""
    if cand_rerun_status is None:
        return "pending"
    if cand_rerun_status not in BAD_TEST:
        return "flaky"
    if base_rerun_status is None:
        return "pending"
    return "base-red" if base_rerun_status in BAD_TEST else "real"


SYSTEMIC_REVERT = re.compile(
    r"(?:unchanged[- ]base|pinned[- ]base|base)[^.;]{0,80}\b(?:fail(?:ed|s|ure)?|broken|unhealthy)\b"
    r"|(?:fail(?:ed|s)? (?:identically )?on|identical on|reproduce[sd]? on|persist\w* on)[^.;]{0,40}\bbase\b"
    r"|base[- ](?:proven|red)|already fails[^.;]{0,40}base|systemd|user scope bus|did not become healthy|dead-code (gate|guard)|jscpd|ENOENT|fixture preflight|lane \d+ readiness", re.I)
CANDIDATE_REGRESSION = re.compile(
    r"\b(?:[1-9]\d*|one|real|new|candidate[- ]only) (?:real )?regressions?\b"
    r"|\b(?:still differs|rerun still differ(?:s|ed)?|candidate[- ]only failure)\b"
    r"|\bbase(?: rerun)? (?:passed|passes|pass)[^.\n]{0,100}\bcandidate (?:failed|fails)\b"
    r"|\bcandidate (?:failed|fails)[^.\n]{0,100}\bbase(?: rerun)? (?:passed|passes|pass)\b", re.I)
NO_REGRESSIONS = re.compile(r"\b(?:no|zero|0) (?:new |real )?regressions?\b", re.I)


def revert_outcome(text: str, requeues: int = 0, max_requeues: int = 2, cause: str = None) -> str:
    """Retry ('requeued') only an infrastructure or base failure; a candidate regression is never retried (row 139). `text` is the FAILURE evidence only (summary, failures,
    FAILED gates): a passing gate's detail such as 'executed base' once re-armed an unrelated, proven regression. A 'no new regressions' receipt is not a finding.
    `cause` is the turn's own revert_cause when it states one."""
    text = NO_REGRESSIONS.sub("", text or "")
    if cause in ("candidate-regression", "no-safe-change") or CANDIDATE_REGRESSION.search(text):
        return "reverted"
    systemic = cause in ("infrastructure", "base-failure") or SYSTEMIC_REVERT.search(text)
    return "requeued" if systemic and requeues < max_requeues else "reverted"


def progress_fingerprint(landed_shas, metrics, states) -> str:
    """landed_shas: tips of the integration branches; metrics: any JSON-able ratchet numbers; states: {item: status}. Only done/parked/ready
    count as states -- pending/running flips every turn and is activity, not progress."""
    import hashlib
    keep = {k: v for k, v in sorted((states or {}).items()) if v in ("done", "parked", "ready", "held")}
    blob = json.dumps([sorted(landed_shas or []), metrics, keep], sort_keys=True, default=str)
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


def stuck_for(fp: str, last_fp, since: float, now: float, limit: float = 7200):
    """-> (fingerprint, since, stuck_seconds_or_None)."""
    if fp != last_fp:
        return fp, now, None
    idle = now - since
    return fp, since, (idle if idle > limit else None)


# ---- row 137 (2026-12-03): hard limit for big areas, follow-up chunks, base cache, risk tiers, production-build lanes ----
LAND_NOW_TURNS = 3
FU_MAX_FILES, FU_MAX_LINES, FU_CHUNK_WORK_TURNS = 12, 500, 2


def hard_limit(turns_used: int, after: int = LAND_NOW_TURNS) -> bool:
    """An area turn that has already used `after` turns without landing gets the 'land what passes now, queue the rest as follow-up chunks' prompt."""
    return turns_used >= after


def hard_limit_outcome(land_now_turn: bool, status: str) -> str:
    """After a result: 'split' when a turn that had the land-now prompt still did not land (the driver cuts the remaining scope into follow-up
    chunks itself), else 'normal'. A failed turn (gate refusal, crash, timeout) counts like progress here."""
    return "split" if land_now_turn and str(status).lower() in ("progress", "failed") else "normal"


def followup_chunks(rows: dict, group_of, max_files: int = FU_MAX_FILES, max_lines: int = FU_MAX_LINES) -> list:
    """Cut an unlanded diff ({file: changed lines}) into small chunks, scheduled and gated like cleanup chunks. group_of(file) names the feature
    directory files stay together in; docs/spec-only groups land alone and first; a group over the caps is cut file by file."""
    groups = {}
    for f in sorted(rows):
        groups.setdefault(group_of(f), []).append(f)
    docs_only = lambda fs: all(f.startswith(("docs/", "e2e/")) for f in fs)
    ordered = sorted(groups.values(), key=lambda fs: (not docs_only(fs), sum(rows[f] for f in fs)))
    chunks, cur, lines = [], [], 0
    for fs in ordered:
        for f in fs:
            if cur and (len(cur) >= max_files or lines + rows[f] > max_lines):
                chunks.append({"files": cur, "lines": lines}); cur, lines = [], 0
            cur.append(f); lines += rows[f]
        if docs_only(fs) or lines >= max_lines // 2:
            chunks.append({"files": cur, "lines": lines}); cur, lines = [], 0
    if cur:
        chunks.append({"files": cur, "lines": lines})
    return [{"n": i + 1, "state": "pending", "work_turns": 0, **c} for i, c in enumerate(chunks)]


def chunk_after_turn(work_turns: int, landed: bool, budget: int = FU_CHUNK_WORK_TURNS) -> str:
    """A follow-up chunk lands, continues, or is ABANDONED (reported, never held) after `budget` work turns."""
    return "landed" if landed else ("abandoned" if work_turns >= budget else "continue")


# ---- row 138 (2026-12-03): efficiency analysis, move-only tier, fail-fast gates, candidate preflight, turn cap, disjoint targets, 4 slots ----------
AREA_SOFT_CAP_S, AREA_HARD_CAP_S = 2700, 4200   # area / follow-up turns: land what passes by 45 min; the driver stops the unit at 70, refunds the attempt and splits
GATE_TIER_RANK = {"typecheck": 1, "unit": 2, "debt": 3, "lint": 3, "browser": 4}   # cheapest first (gate_order.py enforces it per tree content)
TIERS = ("static-only", "move-only", "browser")   # risk tiers a chunk can be landed under; only 'browser' runs the browser comparison
EFFICIENCY_FLAG_RULES = ("NONLANDING", "SLOW_LANDING", "LONG_TURN", "UNUSED_CAPACITY", "GATE_ORDER", "REPEATED_REVERT", "BASE_CACHE", "OVERLAP", "NO_LANDING",
                         "GATE_SETUP", "GATE_CWD", "REPLAY_SELECTION", "QUEUED_SCOPE", "ORPHAN_GATE", "DEADLOCK", "BROWSER_SERIAL")   # the last five are row 139


def turn_cap_action(age_s: float, soft: int = AREA_SOFT_CAP_S, hard: int = AREA_HARD_CAP_S, grace: int = 120) -> str:
    """What the driver does with a RUNNING area/follow-up turn of this age: 'ok' | 'soft' (the prompt already said land what passes) | 'kill' (stop the
    unit past the hard cap plus a grace for the wrapper's own timeout; the attempt is refunded and the unlanded scope split into follow-up chunks)."""
    return "kill" if age_s >= hard + grace else ("soft" if age_s >= soft else "ok")


def capped_turn_outcome(has_active_followup_chunk: bool, split_possible: bool) -> str:
    """After a capped turn: a follow-up chunk turn counts toward the chunk's budget ('chunk-budget'); otherwise split the area ('split') or, when there is
    nothing to split, retry with the smallest-slice prompt ('retry-small'). The attempt is refunded in every case."""
    return "chunk-budget" if has_active_followup_chunk else ("split" if split_possible else "retry-small")


def overlaps_path(a: str, b: str) -> bool:
    return a.startswith(b) or b.startswith(a)


def disjoint_clash(mine: dict, others: list):
    """Row 138 disjoint targets: no two concurrent chunks of ANY kind (area follow-up, cleanup of every item) may hold overlapping files.
    mine / each other: {id, files: [paths or directory prefixes], since: epoch the files were taken, running: bool}. A running holder always blocks; an idle
    holder (a chunk between its two turns) blocks only if it took its files EARLIER, so two idle holders never wait on each other. Returns the blocking holder or None."""
    for o in others:
        if o["id"] == mine["id"]:
            continue
        if not (o.get("running") or float(o.get("since") or 0) < float(mine.get("since") or 0)):
            continue
        if any(overlaps_path(p, q) for p in mine["files"] for q in o["files"]):
            return o
    return None


def preflight_verdict(unit_direct: int, unit_within_hops: int, spec_files: int, all_specs_known_red: bool = False) -> str:
    """Cheap, driver-side check of one cleanup target BEFORE a turn takes a slot: 'ok' (a unit test imports it), 'indirect' (a test reaches it only through an
    importer), 'base-red' (only safety-net specs cover it and each holds a known-red base test), 'needs-characterization' (nothing tests it: write the test first
    or skip it, never spend a full turn discovering that)."""
    if unit_direct:
        return "ok"
    if unit_within_hops:
        return "indirect"
    if spec_files:
        return "base-red" if all_specs_known_red else "ok"
    return "needs-characterization"


def preflight_order(verdicts: dict) -> list:
    """Candidate order: covered first, then indirect, then base-red, then untested (flagged 'needs characterization first')."""
    rank = {"ok": 0, "indirect": 1, "base-red": 2, "needs-characterization": 3}
    return sorted(verdicts, key=lambda c: (rank.get(verdicts[c], 3), c))


def gate_allowed(tier: str, rows: list) -> tuple:
    """Fail-fast gate order over the rows recorded for ONE tree content ({tier, rc, skipped}): (allowed, why). No gate once one failed; a tier only after every
    cheaper tier has a pass or a recorded skip. (gate_order.py is the runnable helper.)"""
    if tier not in GATE_TIER_RANK:
        return False, f"unknown tier {tier}"
    if any(r.get("rc") not in (0, None) and not r.get("skipped") for r in rows):
        return False, "a gate failed on this tree content: fix it first"
    for g in range(1, GATE_TIER_RANK[tier]):
        if not any(GATE_TIER_RANK.get(r["tier"]) == g and (r.get("rc") == 0 or r.get("skipped")) for r in rows):
            return False, f"a cheaper gate (rank {g}) has not passed yet"
    return True, ""


# ---- row 139 (2026-12-03): parallel-run lessons the doctor found, ported back ----------------------------------------------------------------
def overlap_scope(item: dict, branch_changed=(), declared_only: bool = False) -> list:
    """The files an item OWNS for overlap decisions. A split area owns only its ACTIVE follow-up chunk (plus the files its branch really edits); queued families are future
    work and must not make a disjoint active chunk wait (QUEUED_SCOPE). `item`: {kind, scope, fu_chunks (None = not split), fu_active: {files}}. A whole area owns its
    declared scope plus its branch's real edits."""
    if item.get("kind") == "area" and item.get("fu_chunks") is not None and not declared_only:
        active = [f for c in item["fu_chunks"] if c.get("state") == "active" for f in c.get("files", [])]
        active += (item.get("fu_active") or {}).get("files", [])
        return sorted(set(active + list(branch_changed)))
    scope = list(item.get("scope") or [])
    return scope if declared_only else scope + list(branch_changed)


def areas_overlap(a: dict, b: dict, changed_a=(), changed_b=(), is_ratchet=lambda p: False, b_declared_only: bool = False) -> bool:
    """Do two items touch the same paths? Two whole areas that both already have commits collide only on files they REALLY both changed (a broad declared prefix once held
    one back for hours behind an area editing a sibling directory); otherwise compare overlap scopes by path prefix. `changed_*`: each branch's own commits relative to the other."""
    if a.get("kind") == "area" and b.get("kind") == "area" and a.get("fu_chunks") is None and b.get("fu_chunks") is None and not b.get("mac_held") and not b_declared_only:
        ca = [p for p in changed_a if not is_ratchet(p)]
        cb = [p for p in changed_b if not is_ratchet(p)]
        if ca and cb:
            return bool(set(ca) & set(cb))
    sa = [p for p in overlap_scope(a, changed_a) if not is_ratchet(p)]
    sb = [p for p in overlap_scope(b, changed_b, b_declared_only) if not is_ratchet(p)]
    return any(p.startswith(q) or q.startswith(p) for p in sa for q in sb)


def capped_gate_recovery(item: dict, last_turn: dict, live_units: list, branch_tip) -> bool:
    """ORPHAN_GATE policy: a model turn that hit its cap while supervised host gates still run must NOT release the item's lane and files. True = convert the requeue into a
    gate wait that retains the original job receipts (an UNKNOWN verdict checkpoint: no gate is inferred passed, failure history is kept, the continuation verifies each receipt's
    source against the current candidate and latest main). Needs: item pending/ready, no gate wait yet, the last turn capped, no running turn, live registered jobs, a branch tip."""
    if item.get("status") not in ("pending", "ready") or item.get("gate_wait") or not item.get("turns"):
        return False
    if any(t.get("outcome") == "running" for t in item["turns"]):
        return False
    return bool(last_turn.get("capped") and live_units and branch_tip)



def normalize_wait(checkpoint: dict, registered_receipts: list, exact_unit_state: dict, *, job_prefix: str,
                   candidate_sha: str | None, source_dirty, previous_state=None) -> dict:
    """Normalize supervised helper checkpoints without changing source, budgets or gate verdicts.

    Drivers validate receipt paths/turn ownership and query exact unit identities before calling.
    State values are active/inactive/unknown; absent or ambiguous observations remain unknown.
    Only definite inactive ends a model wait. A return with errors/drift is never continuation admission.
    """
    if (not isinstance(checkpoint, dict) or not isinstance(registered_receipts, list)
            or not isinstance(exact_unit_state, dict) or not isinstance(job_prefix, str) or not job_prefix):
        raise ValueError("unknown helper checkpoint/receipt census")
    prefix = job_prefix.rstrip("-")
    owned = lambda unit: unit == prefix or unit.startswith(prefix + "-")
    registry, declarations, errors, drift = {}, {}, [], []
    for receipt in registered_receipts:
        if not isinstance(receipt, dict) or not isinstance(receipt.get("unit"), str) or not receipt["unit"]:
            raise ValueError("malformed registered job receipt")
        unit = receipt["unit"]
        if not owned(unit):
            raise ValueError("registered job receipt belongs to another owner")
        if unit in registry and registry[unit] != receipt:
            raise ValueError("ambiguous registered job identity")
        registry[unit] = receipt
    for key in ("wait_for_jobs", "live_job_units", "live_jobs"):
        values = checkpoint.get(key, [])
        if not isinstance(values, list):
            raise ValueError("malformed helper wait schema")
        for value in values:
            unit = value if isinstance(value, str) else value.get("unit") if isinstance(value, dict) else None
            if not isinstance(unit, str) or not unit:
                raise ValueError("malformed helper job identity")
            declarations.setdefault(unit, []).append(value)
    if source_dirty is not False:
        errors.append("source cleanliness unknown or dirty; ownership retained")
    wait, observed = [], {}
    for unit in sorted(set(registry) | set(declarations)):
        state = exact_unit_state.get(unit, "unknown")
        state = state if state in ("active", "inactive", "unknown") else "unknown"
        observed[unit] = state
        receipt = registry.get(unit)
        if not owned(unit) or receipt is None:
            errors.append(f"job lacks exact registered ownership: {unit}")
        expected = receipt.get("expected_candidate_sha") if receipt else None
        for value in declarations.get(unit, []):
            if isinstance(value, dict):
                claimed = value.get("expected_candidate_sha")
                if claimed and expected and claimed != expected:
                    errors.append(f"checkpoint/registered source identity differs: {unit}")
                expected = claimed or expected
                if receipt and value.get("turn_dir") and value["turn_dir"] != receipt.get("turn_dir"):
                    errors.append(f"checkpoint/registered turn identity differs: {unit}")
        if receipt and not expected:
            errors.append(f"job source identity unknown: {unit}")
        if expected and expected != candidate_sha:
            drift.append({"unit": unit, "expected": expected, "actual": candidate_sha, "ownership_retained": True})
        if state != "inactive":
            wait.append(unit)
    normalized = copy.deepcopy(checkpoint)
    normalized["wait_for_jobs"] = list(wait)
    state = {"wait_for_jobs": wait, "observed_jobs": observed, "source_drift": drift, "errors": errors,
             "family": checkpoint.get("current_family"), "status": checkpoint.get("status")}
    return {"checkpoint": normalized, "original_checkpoint": copy.deepcopy(checkpoint), "state": state,
            "changed": normalized != checkpoint, "wake_driver": state != previous_state,
            "may_continue": not wait and not drift and not errors, "ownership_retained": bool(wait or drift or errors),
            "pass_inferred": False, "queue_completed": False}


def normalize_wait_checkpoint(path, registered_receipts, exact_unit_state, **facts) -> dict:
    """Checkpoint ingestion seam: preserve exact original bytes by hash before canonical wait normalization.
    The caller owns its driver's normal serialization; this helper never launches models/jobs or changes queue state.
    """
    path = Path(path)
    with path.with_name(path.name + ".normalizer.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        before = path.read_bytes()
        result = normalize_wait(json.loads(before), registered_receipts, exact_unit_state, **facts)
        if not result["changed"]:
            return result
        history = path.parent / "normalizer-evidence"
        history.mkdir(exist_ok=True)
        evidence = history / ("checkpoint-" + hashlib.sha256(before).hexdigest() + ".json")
        if evidence.exists():
            if evidence.read_bytes() != before:
                raise ValueError("original checkpoint evidence mismatch")
        else:
            with evidence.open("xb") as saved:
                saved.write(before)
                saved.flush()
                os.fsync(saved.fileno())
        with evidence.open("rb") as saved:
            os.fsync(saved.fileno())
        def sync_directory(directory):
            fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        sync_directory(history)
        sync_directory(path.parent)
        tmp = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, prefix=".checkpoint-normalizer-", delete=False) as out:
                tmp = Path(out.name)
                json.dump(result["checkpoint"], out, sort_keys=True, indent=1)
                out.flush()
                os.fsync(out.fileno())
            if path.read_bytes() != before:
                raise ValueError("checkpoint changed during normalization; retry")
            os.replace(tmp, path)
            sync_directory(path.parent)
        finally:
            if tmp is not None:
                tmp.unlink(missing_ok=True)
        result["original_checkpoint_evidence"] = str(evidence)
        return result


def gate_wait_state(wait: dict, live_units: list, now: float) -> str:
    """'keep' while the registered jobs still run inside the wait's deadline (ownership retained, model not polling), else 'ready' (the jobs exited), or 'timeout' (the deadline
    passed with jobs live: a model may diagnose a lost receipt, still never marks a gate passed)."""
    if wait.get("ready") and not live_units:
        return "ready"
    if live_units and now < wait["deadline"]:
        return "keep"
    return "timeout" if live_units else "ready"
