#!/usr/bin/env python3
"""Clean repair: cleaning happens INSIDE audit-and-fix, so no big refactor pass is ever needed afterwards.

Pure, testable decision code (stdlib only). Three pieces, all wired in by landing_gate.py / pipeline_core.py:

1. SIZE WITH CONSOLIDATION CREDIT (`size_limit`, `consolidation_reasons`). The patch-size limit is for NEW logic. A repair that
   declares `consolidation` (shared module, copies removed, callers migrated) may exceed the limit by the lines it DELETES
   (capped), because those lines are the copies it removed; the declaration is verified against the diff.
2. HOTSPOT TRIGGER (`Hotspots`). Fixes, regressions and fix collisions are counted per file and per concept. A key that crosses
   a threshold (default 3 fixes in a file or 6 in a concept, 1 regression in a file or 2 in a concept, 2 collisions in a file) is PAUSED: no further patch lands
   there, and a consolidation work item is queued (prompts/consolidation-turn.md). The item runs behind the safety net and
   settles the key; paused cases are re-run on top of it, refunded.
3. CONTINUOUS CLEANUP LANE (`CleanupLane`). One low-priority worker takes small cleanup chunks (dead code, clones, structure,
   conventions) with risk-tiered gates, base results cached per sha, comparison by NEW failures only (known-red base tests
   excluded), land-when-ready, and an area hard limit. Targets come from the debt metrics' ranked lists; ratchets tighten.

State lives under <root>/shared/: hotspots.json, consolidation-queue.jsonl, cleanup-ledger.jsonl, cleanup-base/<sha>.json."""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import time
from pathlib import Path

DEFAULTS = {
    "consolidation": {"bonus_cap": 600, "max_files_cap": 25},
    "hotspots": {
        "fixes_per_file": 3, "fixes_per_concept": 6, "regressions_per_file": 1, "regressions_per_concept": 2,
        "collisions_per_file": 2, "collisions_per_concept": 4, "collision_window_h": 48,
        # a concept is the feature directory a file lives in; override with concept_re (first group) or a writer-declared concept
        "concept_re": r"^(?:apps|packages)/[^/]+/src/(?:features/|routes/|modules/|pages/|screens/)?([^/.]+)",
        "ignore_re": r"\.(test|spec)\.[cm]?[jt]sx?$|/tests?/|/__tests__/",
    },
    "cleanup": {
        "areas": ["dead-code", "clones", "structure", "conventions"],
        "chunk_max_lines": 400, "chunk_max_files": 12,
        "area_hard_limit": 12,           # chunks per area for the whole run; then the area closes with its reason
        "max_concurrent": 1,             # low priority: one worker, and only when no repair needs the slot
        "small_gain": 3, "revert_close": 3,
        "tiers": {
            "T0-deletion": {"gates": ["typecheck", "related"], "browser": False,
                            "when": "pure deletion of code proven unreferenced (tool + typecheck), no behavior path touched"},
            "T1-mechanical": {"gates": ["typecheck", "related", "debt"], "browser": False,
                              "when": "exact clone collapse, pure file or function split, rename with every reference migrated"},
            "T2-behavioral": {"gates": ["typecheck", "related", "debt", "safety_net"], "browser": True,
                              "when": "centralization that changes a code path (shared hook, handler, form runtime)"},
        },
    },
}


def merge(base: dict, extra: dict | None) -> dict:
    out = dict(base)
    for k, v in (extra or {}).items():
        out[k] = merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def now() -> float:
    return time.time()


def _rj(path: Path, default):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return default


def _wj(path: Path, value) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(value, indent=1, sort_keys=True))
    os.replace(tmp, path)


def _append(path: Path, row: dict) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        f.write(json.dumps(row, separators=(",", ":")) + "\n")


# ---- 1. size with consolidation credit -------------------------------------------------------------------------------
def numstat(lines) -> tuple[int, int]:
    """(added, deleted) from `git show --numstat` output lines."""
    a = d = 0
    for line in lines:
        x, y = (line.split("\t") + ["0", "0"])[:2]
        a += int(x) if x.isdigit() else 0
        d += int(y) if y.isdigit() else 0
    return a, d


def declared_consolidation(result: dict | None) -> dict | None:
    c = (result or {}).get("consolidation")
    if not isinstance(c, dict):
        return None
    copies, callers = c.get("copies_removed") or [], c.get("callers_migrated") or []
    if str(c.get("concept") or "").strip() and (copies or callers):
        return {"concept": str(c["concept"]).strip(), "shared_module": str(c.get("shared_module") or "").strip(),
                "copies_removed": [str(x) for x in copies], "callers_migrated": [str(x) for x in callers]}
    return None


def removed_with_copy(test_path: str, result: dict | None, deleted_files) -> bool:
    """A deleted test file that exercised a copy this consolidation removed (same directory, same stem: a1.test.ts for a1.ts) is the
    copy's own test going away with it, not test weakening. The shared module's tests carry the behavior from then on."""
    c = declared_consolidation(result)
    if not c or test_path not in set(deleted_files):
        return False
    d, name = os.path.split(test_path)
    stem = re.sub(r"\.(test|spec)\.[cm]?[jt]sx?$", "", name)
    return any(os.path.dirname(x) == d and re.sub(r"\.[cm]?[jt]sx?$", "", os.path.basename(x)) == stem for x in c["copies_removed"])


def consolidation_reasons(result: dict | None, changed_files: list[str], deleted_files: list[str], repo_has) -> list[str]:
    """Reject a consolidation declaration the diff does not bear out. repo_has(path) -> bool: the shared module exists after the change."""
    c = declared_consolidation(result)
    if c is None:
        return ["consolidation: a declaration needs a concept and at least one copy removed or caller migrated"] \
            if (result or {}).get("consolidation") else []
    out = []
    missing = [f for f in c["callers_migrated"] + c["copies_removed"] if f not in changed_files]
    if missing:
        out.append("consolidation: declared files are not in the diff: " + ", ".join(missing[:4]))
    if c["shared_module"] and not repo_has(c["shared_module"]):
        out.append(f"consolidation: shared module {c['shared_module']} does not exist after the change")
    return out


def size_limit(max_lines: int, max_files: int, added: int, deleted: int, nfiles: int, result: dict | None,
               cfg: dict | None = None) -> dict:
    """The effective limits. Without a (true) consolidation declaration they are the plain ones. With one, the line limit grows by
    min(deleted lines, bonus_cap) and the file limit by the migrated callers and removed copies (capped); the patch must still add
    no more than max_lines of NET new logic (added - deleted)."""
    cc = merge(DEFAULTS["consolidation"], cfg)
    c = declared_consolidation(result)
    lines, files = max_lines, max_files
    if c:
        lines = max_lines + min(deleted, int(cc["bonus_cap"]))
        files = min(int(cc["max_files_cap"]), max_files + len(c["callers_migrated"]) + len(c["copies_removed"]))
    over = []
    size = added + deleted
    if size > lines or nfiles > files:
        over.append(f"scope: {nfiles} files / {size} lines (limit {files} / {lines}"
                    + (", consolidation credit applied" if c else "; lines that come from deleted copies and migrated callers "
                       "do not count when the repair declares a consolidation") + ")")
    if c and added - deleted > max_lines:
        over.append(f"scope: consolidation adds {added - deleted} net new lines (limit {max_lines}); the extra size must be deleted copies")
    return {"max_lines": lines, "max_files": files, "consolidation": c, "reasons": over}


PLURAL = {"fix": "fixes", "regression": "regressions", "collision": "collisions"}


# ---- 2. hotspot trigger -----------------------------------------------------------------------------------------------
class Hotspots:
    """Per file and per concept counters of fixes, regressions and fix collisions; a key over threshold is paused and gets ONE
    queued consolidation item. Keys are 'file:<path>' and 'concept:<name>'."""

    def __init__(self, shared: Path, cfg: dict | None = None):
        self.sh = Path(shared)
        self.cfg = merge(DEFAULTS["hotspots"], cfg)
        self.file = self.sh / "hotspots.json"
        self.queue = self.sh / "consolidation-queue.jsonl"
        self.lock = self.sh / "hotspots.lock"

    # -- state
    def state(self) -> dict:
        return _rj(self.file, {"keys": {}, "recent": {}})

    def concept_of(self, path: str) -> str | None:
        m = re.search(self.cfg["concept_re"], path)
        return m.group(1) if m else None

    def keys_for(self, files, concept=None) -> list[str]:
        ign = re.compile(self.cfg["ignore_re"])
        files = [f for f in files if not ign.search(f)]
        keys = [f"file:{f}" for f in files]
        concepts = {c for c in ([concept] if concept else []) + [self.concept_of(f) for f in files] if c}
        return keys + [f"concept:{c}" for c in sorted(concepts)]

    def _limit(self, key: str, kind: str) -> int:
        return int(self.cfg[f"{kind}_per_{'concept' if key.startswith('concept:') else 'file'}"])

    def record(self, kind: str, case: str, files, concept: str | None = None, t: float | None = None) -> list[dict]:
        """kind: fix | regression | collision. Returns the items queued by this call (usually none).
        A landed fix also records a COLLISION on every file another case fixed within collision_window_h."""
        assert kind in ("fix", "regression", "collision"), kind
        t = t or now()
        self.sh.mkdir(parents=True, exist_ok=True)
        queued = []
        with open(self.lock, "a") as lk:
            fcntl.flock(lk, fcntl.LOCK_EX)
            st = self.state()
            keys = self.keys_for(files, concept)
            window = float(self.cfg["collision_window_h"]) * 3600
            collided = set()
            if kind == "fix":   # another case fixed this file recently: the two fixes collide (the next one may undo the first)
                for k in keys:
                    if k.startswith("file:"):
                        recent = st["recent"].setdefault(k, {})
                        if any(o != case and t - ts <= window for o, ts in recent.items()):
                            collided.add(k)
                        recent[case] = t
            for k in keys:
                row = st["keys"].setdefault(k, {"fixes": 0, "regressions": 0, "collisions": 0, "cases": [], "state": "ok"})
                col = PLURAL[kind]
                row[col] = int(row.get(col) or 0) + 1
                if k in collided:
                    row["collisions"] = int(row.get("collisions") or 0) + 1
                if case not in row["cases"]:
                    row["cases"].append(case)
                if row["state"] == "ok":
                    why = self._crossed(k, row)
                    if why:
                        item = {"id": "cons-" + hashlib.sha1(f"{k}{t}".encode()).hexdigest()[:10], "key": k, "reason": why,
                                "cases": list(row["cases"]), "files": self._files_of(k, st), "created": t, "status": "queued"}
                        row.update(state="paused", item=item["id"], since=t)
                        _append(self.queue, item)
                        queued.append(item)
            _wj(self.file, st)
        return queued

    def _crossed(self, key: str, row: dict) -> str:
        if int(row.get("regressions") or 0) >= self._limit(key, "regressions"):
            return f"{row['regressions']} regression(s) in {key} after fixes ({', '.join(row['cases'][:4])})"
        if int(row.get("fixes") or 0) >= self._limit(key, "fixes"):
            return f"{row['fixes']} fixes landed in {key} ({', '.join(row['cases'][:4])})"
        if int(row.get("collisions") or 0) >= self._limit(key, "collisions"):
            return f"{row['collisions']} fix collisions in {key}"
        return ""

    def _files_of(self, key: str, st: dict) -> list[str]:
        if key.startswith("file:"):
            return [key[5:]]
        name = key[8:]
        return sorted(k[5:] for k in st["keys"] if k.startswith("file:") and self.concept_of(k[5:]) == name)[:40]

    # -- reads
    def paused_for(self, files, concept=None, item: str | None = None) -> dict | None:
        """The paused or consolidating key a change to these files runs into, or None. The consolidation item itself passes."""
        st = self.state()
        for k in self.keys_for(files, concept):
            row = st["keys"].get(k) or {}
            if row.get("state") in ("paused", "consolidating") and row.get("item") != item:
                return {"key": k, "item": row.get("item"), "state": row["state"], "since": row.get("since")}
        return None

    def claim(self, t: float | None = None) -> dict | None:
        """The next queued consolidation item, marked running (consolidating) for its key."""
        with open(self.lock, "a") as lk:
            fcntl.flock(lk, fcntl.LOCK_EX)
            rows = [json.loads(l) for l in self.queue.read_text().splitlines() if l.strip()] if self.queue.exists() else []
            for r in rows:
                if r.get("status") == "queued":
                    r["status"], r["claimed"] = "running", t or now()
                    self.queue.write_text("".join(json.dumps(x, separators=(",", ":")) + "\n" for x in rows))
                    st = self.state()
                    st["keys"].setdefault(r["key"], {}).update(state="consolidating", item=r["id"])
                    _wj(self.file, st)
                    return r
        return None

    def settle(self, item_id: str, sha: str, left_duplicated=(), evidence=None) -> bool:
        """The item landed (safety net green): the key is OK again, its counters restart, the paused cases may be re-run."""
        with open(self.lock, "a") as lk:
            fcntl.flock(lk, fcntl.LOCK_EX)
            st = self.state()
            hit = False
            for k, row in st["keys"].items():
                if row.get("item") == item_id:
                    st["keys"][k] = {"fixes": 0, "regressions": 0, "collisions": 0, "cases": [], "state": "ok",
                                     "settled": {"item": item_id, "sha": sha, "at": now(), "left_duplicated": list(left_duplicated)}}
                    st["recent"].pop(k, None)
                    hit = True
            _wj(self.file, st)
            if self.queue.exists():
                rows = [json.loads(l) for l in self.queue.read_text().splitlines() if l.strip()]
                for r in rows:
                    if r["id"] == item_id:
                        r.update(status="done", sha=sha, landed_sha=sha, finished=now())
                        if evidence is not None:
                            r["evidence"] = evidence
                self.queue.write_text("".join(json.dumps(x, separators=(",", ":")) + "\n" for x in rows))
            return hit

    def paused_keys(self) -> list[str]:
        return sorted(k for k, r in self.state()["keys"].items() if r.get("state") in ("paused", "consolidating"))

    def report(self) -> dict:
        st = self.state()
        return {"paused": self.paused_keys(), "keys": len(st["keys"]),
                "worst": sorted(((k, r.get("fixes", 0), r.get("regressions", 0)) for k, r in st["keys"].items()),
                                key=lambda x: (-x[2], -x[1]))[:10]}


# ---- 3. continuous cleanup lane ---------------------------------------------------------------------------------------
BAD = {"failed", "timedout", "interrupted", "unexpected", "error"}


class BaseCache:
    """Base-tree test results cached per commit sha: the unchanged base is measured ONCE, however many chunks compare against it."""

    def __init__(self, shared: Path):
        self.dir = Path(shared) / "cleanup-base"

    def get(self, sha: str, gate: str) -> dict | None:
        return _rj(self.dir / f"{sha}-{gate}.json", None)

    def put(self, sha: str, gate: str, results: dict) -> None:
        _wj(self.dir / f"{sha}-{gate}.json", results)

    def get_or_run(self, sha: str, gate: str, run) -> tuple[dict, bool]:
        hit = self.get(sha, gate)
        if hit is not None:
            return hit, True
        res = run()
        self.put(sha, gate, res)
        return res, False


def new_failures(base: dict, cand: dict, known_red=()) -> list[str]:
    """Tests failing on the candidate that do not fail on the base and are not known-red. Compares by NEW failures only: a red or
    flaky base never blocks a chunk. A candidate result with no executed tests at all is an error, not a pass (empty comparison)."""
    out = []
    for tid, status in sorted(cand.items()):
        if status in BAD and base.get(tid) not in BAD and not any(k and k in tid for k in known_red):
            out.append(tid)
    return out


class CleanupLane:
    def __init__(self, shared: Path, cfg: dict | None = None):
        self.sh = Path(shared)
        self.cfg = merge(DEFAULTS["cleanup"], cfg)
        self.ledger = self.sh / "cleanup-ledger.jsonl"
        self.cache = BaseCache(self.sh)

    def tier_gates(self, tier: str) -> list[str]:
        return list(self.cfg["tiers"][tier]["gates"])

    def tier_rules(self) -> str:
        return "; ".join(f"{name}: gates {'+'.join(t['gates'])}{' + browser' if t['browser'] else ''} (for {t['when']})"
                         for name, t in self.cfg["tiers"].items())

    def classify(self, files_deleted: int, files_changed: int, behavioral: bool) -> str:
        """Lowest tier that is safe: a pure deletion with no behavior path is T0; mechanical edits T1; anything else T2."""
        if behavioral:
            return "T2-behavioral"
        return "T0-deletion" if files_changed and files_deleted >= files_changed else "T1-mechanical"

    def chunks(self, area: str | None = None) -> list[dict]:
        rows = [json.loads(l) for l in self.ledger.read_text().splitlines() if l.strip()] if self.ledger.exists() else []
        return [r for r in rows if area is None or r.get("area") == area]

    def record(self, **row) -> None:
        _append(self.ledger, {"ts": now(), **row})

    def area_state(self, area: str) -> dict:
        ch = self.chunks(area)
        last = ch[-int(self.cfg["revert_close"]):]
        landed = [c for c in ch if c.get("outcome") == "landed"]
        if len(ch) >= int(self.cfg["area_hard_limit"]):
            return {"open": False, "why": f"area hard limit: {len(ch)} chunks"}
        if len(last) == int(self.cfg["revert_close"]) and all(c.get("outcome") in ("reverted", "abandoned") for c in last):
            return {"open": False, "why": f"last {len(last)} chunks reverted: nothing safe left here"}
        small = [c for c in landed[-2:]]
        if len(small) == 2 and all((c.get("gain") or 0) < int(self.cfg["small_gain"]) for c in small):
            return {"open": False, "why": "gains got small (last two landed chunks)"}
        return {"open": True, "why": ""}

    def next_chunk(self, ranked: dict, forbidden=(), skip=(), repair_busy: bool = False, running: int = 0, paused=()) -> dict | None:
        """The next small chunk, or None. ranked: area -> [(path, weight)] worst first (from the debt metrics' tooling).
        One worker (max_concurrent) and only while repairs leave a slot (low priority); never a path a repair or a hotspot item holds."""
        if running >= int(self.cfg["max_concurrent"]) or repair_busy:
            return None
        for area in self.cfg["areas"]:
            if not self.area_state(area)["open"]:
                continue
            blocked = list(forbidden) + [(p, "hotspot") for p in paused]
            picked, weight = [], 0
            covered = {t for c in self.chunks(area) if c.get("outcome") == "landed" for t in c.get("targets") or []}
            for path, w in ranked.get(area) or []:
                if path in covered or path in skip or any(path.startswith(q) or q.startswith(path) for q, _ in blocked):
                    continue
                if picked and (len(picked) >= int(self.cfg["chunk_max_files"]) or weight + w > int(self.cfg["chunk_max_lines"])):
                    break
                picked.append(path)
                weight += w
            if picked:
                return {"area": area, "targets": picked, "max_lines": int(self.cfg["chunk_max_lines"])}
        return None

    def gate(self, tier: str, runs: dict, base_sha: str, known_red=()) -> dict:
        """Evaluate a chunk. runs: gate name -> {"cand": results, "base": callable -> results} (base measured at most once per sha).
        Returns {"pass": bool, "new_failures": {gate: [...]}, "cached": [...], "skipped": [...]}. Gates the tier does not need are skipped."""
        need = self.tier_gates(tier)
        out = {"pass": True, "new_failures": {}, "cached": [], "skipped": [g for g in runs if g not in need]}
        for g in need:
            if g not in runs:
                out["pass"] = False
                out["new_failures"][g] = ["(gate required by the tier was not run)"]
                continue
            cand = runs[g]["cand"]
            if not cand:
                out["pass"] = False
                out["new_failures"][g] = ["(no tests executed: an empty result never clears a gate)"]
                continue
            base, hit = self.cache.get_or_run(base_sha, g, runs[g]["base"])
            if hit:
                out["cached"].append(g)
            nf = new_failures(base, cand, known_red)
            if nf:
                out["pass"] = False
                out["new_failures"][g] = nf[:20]
        return out


# ---- the driver seam: what the low-priority worker should do next ---------------------------------------------------
def plan(root, repair_busy: bool = False, running: int = 0, budget_min: int = 40, wt: str = "<worktree>", branch: str = "<branch>") -> dict | None:
    """The next unit of clean work, as a ready-to-launch turn, or None. Consolidation items come FIRST (they must run before more
    patches land in their hotspot; they ignore repair_busy); then one cleanup chunk, only while repairs leave a slot. The project's
    driver launches the prompt as a bounded turn (systemd-run, MemoryMax) and records the outcome with CleanupLane.record /
    Hotspots.settle. ranked targets are read from <root>/shared/cleanup-ranked.json: {area: [[path, weight], ...]} worst first."""
    import pipeline_core as core
    root = Path(root)
    p = core.Pipeline(root)
    cfg = p.cfg["clean"]
    hs = Hotspots(p.sh, cfg.get("hotspots"))
    item = hs.claim()
    if item:
        owner = (root / "owner-rules.md").read_text().strip() if (root / "owner-rules.md").exists() else "(none)"
        sn = _rj(root / "gate.json", {}).get("safety_net", {}).get("cmd") or "the project's safety-net command (gate.json safety_net.cmd)"
        return {"kind": "consolidation", "id": item["id"], "key": item["key"], "files": item["files"],
                "prompt": core.render_prompt("consolidation-turn.md", {
                    "reason": item["reason"], "wt": wt, "branch": branch, "budget": str(budget_min), "turn": "<turn dir>",
                    "key": item["key"], "files": ", ".join(item["files"][:40]), "owner_rules": owner, "safety_net": sn})}
    lane = CleanupLane(p.sh, cfg.get("cleanup"))
    ranked = {a: [tuple(x) for x in v] for a, v in _rj(p.sh / "cleanup-ranked.json", {}).items()}
    forbidden = [(f, "open repair") for f in _rj(p.sh / "cleanup-forbidden.json", [])]
    chunk = lane.next_chunk(ranked, forbidden, skip=_rj(p.sh / "cleanup-skip.json", []), repair_busy=repair_busy, running=running,
                            paused=[k.split(":", 1)[1] for k in hs.paused_keys()])
    if not chunk:
        return None
    tier = "T1-mechanical" if chunk["area"] in ("clones", "structure") else "T0-deletion" if chunk["area"] == "dead-code" else "T2-behavioral"
    return {"kind": "cleanup", "area": chunk["area"], "targets": chunk["targets"], "tier": tier,
            "prompt": core.render_prompt("cleanup-chunk.md", {
                "area": chunk["area"], "targets": ", ".join(chunk["targets"]), "wt": wt, "branch": branch, "budget": str(budget_min),
                "turn": "<turn dir>", "tier": tier, "max_lines": str(chunk["max_lines"]), "tier_rules": lane.tier_rules()})}


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="clean repair driver seam")
    ap.add_argument("cmd", choices=["plan", "hotspots"])
    ap.add_argument("--root", required=True)
    ap.add_argument("--repair-busy", action="store_true", help="repairs need the slot: only consolidation items may start")
    ap.add_argument("--running", type=int, default=0, help="cleanup workers already running")
    a = ap.parse_args(argv)
    if a.cmd == "hotspots":
        import pipeline_core as core
        print(json.dumps(core.Pipeline(a.root).hotspots().report(), indent=1))
        return 0
    out = plan(a.root, a.repair_busy, a.running)
    print(json.dumps(out, indent=1) if out else "null")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

