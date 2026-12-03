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
Stdlib only; no project names, hosts or paths."""
from __future__ import annotations

import collections
import fcntl
import json
import re
import time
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
CONCURRENCY = [(10000, 3), (6500, 2), (0, 1)]          # (MemAvailable MB at least, max concurrent turns)
TURN_STACK_MB, YOUNG_TURN_MB, YOUNG_TURN_S = 3500, 2000, 900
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

