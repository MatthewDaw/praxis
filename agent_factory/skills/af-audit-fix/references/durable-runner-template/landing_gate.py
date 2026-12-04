#!/usr/bin/env python3
"""Landing gate: the ONLY path from a writer's candidate commit to the landing branch. Project-neutral; every
project fact (repo, branches, packages and their test/typecheck/boot commands, reviewer command, owner rules, slot
count, memory floors) comes from <root>/gate.json (see gate.example.json). Ported from the gate that landed ~380
repairs of a multi-day audit; each rule below names the incident it answers (../incident-ledger.md).

    landing_gate.py --root R land [--slot N] [--once CASE]   # one gate slot: drain due candidates, then exit
    landing_gate.py --root R foreign-landings --since REF    # landing commits that did not come through the gate

Order per candidate (cheap and decisive first):
 1 static     pipeline_core.gate_mechanical (scope, product + test, test-only needs a no_change_proof, weakening),
              forbidden paths, files the writer did not declare (row 69), removed assertion lines (owner-sanctioned
              ones excepted), deleted tests, additive-only migrations (row 67), and verify-first evidence: the
              writer's recheck_evidence must replay the handoff's role, viewport, steps and expected text, with the
              timing margin (Pipeline.verify_first, row 111)
 2 regression the product source reverted to the landing tip: an added/changed test FAILS on an assertion; with the
              change every added/changed test passes. Tests run in the OWNING package (row 72), JSON report only,
              no bail (row 73)
 3 typecheck, boot check and `related` tests per touched package; a failing test id counts only when it is not
              red on the landing tip too (baseline compare) and fails again on one flake rerun (rows 73, 87)
 4 reviewer   one round with the owner rules (rows 62, 76, 88); a fixable rejection gets ONE review-fix turn in place,
              then steps 1-3 again on the squashed commit, with no second review
 5 land       under shared/landing.lock: fast-forward, or replay a clean 3-way merge onto a tip another slot moved;
              otherwise hand back (nothing charged)
A test-only commit with a no_change_proof whose tests pass on the tip lands its tests and closes the case
(could not reproduce = passed) or, inside the convergence loop, routes it to a browser recheck (rows 55-57).
A check that produced no trustworthy report (rc 124/137/143, no report, runner exit with no failing test, no memory)
is infrastructure: parked with backoff, never charged (rows 75, 86). Every decision is a line in decisions.jsonl.
SIGTERM stops the slot BETWEEN cases, never during one (row 78).
"""
from __future__ import annotations

import argparse
import contextlib
import fcntl
import json
import os
import re
import shlex
import signal
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import pipeline_core as core  # noqa: E402
import clean_repair  # noqa: E402
import debt_guard  # noqa: E402
import sweep_gate  # noqa: E402

GATE_DEFAULTS = {
    "repo": "repo.git",                    # git repository (bare or not) holding both branches, relative to root
    "work_branch": "audit-fix-work",       # writers commit here (one commit per candidate, trailer Audit-Case: <case>)
    "landing_branch": "audit-fix-landing",  # only this gate moves it
    "worktrees": "gate-worktrees",          # one check worktree per slot, under root
    "packages": [],                         # [{"name", "path", "test", "related", "typecheck", "boot", "reporter"}]
    "env": {"CI": "1", "NO_COLOR": "1", "FORCE_COLOR": "0"},
    "check_prefix": [],                     # e.g. systemd-run --user --wait --pipe --collect -p MemoryMax=4G --
    "check_timeout_s": 1500,
    "infra_rc": [124, 137, 143],            # timeout, SIGKILL (OOM), SIGTERM
    "infra_re": r"ENOMEM|heap out of memory|JavaScript heap|Worker exited unexpectedly|SIGKILL|EMFILE|ENOSPC|"
                r"Failed to start (?:threads|forks) worker|Cannot find module '(?:vitest|vite|jest)[^']*'|spawn \S+ ENOENT",
    "max_infra_parks": 10,                  # then the attempt is charged so the queue still drains
    "max_conflict_requeues": 1,             # a conflict with the tip is requeued (refunded) this often
    "max_reviewer_defers": 3,
    "reviewer": {"cmd": [], "model": "sonnet", "timeout_s": 480, "output": "claude-json"},
    "review_fix": {"cmd": [], "timeout_s": 900},
    "review_rules": "prompts/review-rules.md",   # relative to this file's directory
    "review_fix_prompt": "prompts/review-fix.md",
    "owner_rules": "owner-rules.md",             # relative to root
    "slots": 2,
    "extra_slot_min_mem_mb": 9000,          # slot 2+ starts a case only with this much MemAvailable
    "stream_sweep_headroom_mb": 2000,     # additional host floor for opt-in frozen-sweep gate admission
    "check_mem_mb": 3000,                   # MemAvailable a check needs before it starts (bounded wait, then infra)
    "mem_wait_s": 600,
    "slot_yield_s": 45,                     # slot 2+ leaves new work to an idle slot 1 this long (or slot 1 starves)
    "shared_package_re": r"^packages/",     # library packages: never checked beside another slot's case
    "declared_files_only": True,
    # Clean repair: the debt ratchets and the safety net as gate steps (a step with no command is off). `debt` comes from
    # <root>/debt.json (debt_guard.py): metrics are compared to the landing tip's, or check_cmd's NEW failure lines are. The safety
    # net runs only for a consolidation item (a hotspot's work item) and compares to the base by new failures only.
    "debt": {"enabled": True, "skip_re": r"\.(test|spec)\.[cm]?[jt]sx?$|\.md$|/tests?/|/__tests__/"},
    "safety_net": {"cmd": "", "path": "."},
    "migrations": {"path_re": "", "sql_re": "", "test_re": r"migrat|schema"},
    "limit_re": r"usage limit|hit your limit|limit reached|rate.?limit|too many requests|\b429\b|\b529\b|quota",
    "loop_s": 6000,
    # American spelling (row 117): British words are rejected in added lines EXCEPT an exact quoted literal the landing
    # tip already stores (a quoted literal in a stored_files_re file, or a member of an existing enum/type union) and an
    # identifier that already exists on the tip. Set british_re to "" to switch the rule off.
    "spelling": {
        "british_re": r"\b(colour|behaviour|favour|honour|labour|neighbour|centre|metre|litre|theatre|defence|licence|catalogue|"
                      r"programme|grey|analyse|organis\w+|realis\w+|recognis\w+|customis\w+|normalis\w+|initialis\w+|"
                      r"minimis\w+|prioritis\w+|summaris\w+|authoris\w+|visualis\w+|cancelled|cancelling|travell\w+|"
                      r"modell\w+|enrol)\b",
        "stems": "colour|behaviour|favour|honour|labour|neighbour|centre|metre|litre|theatre|defence|licence|catalogue|"
                 "programme|grey|analys|organis|realis|recognis|customis|normalis|initialis|minimis|prioritis|summaris|"
                 "authoris|visualis|cancell|travell|modell|enrol",
        "stored_files_re": r"(^|/)(migrations?|drizzle)/.*\.sql$|(^|/)src/db/|(^|/)schema\.(prisma|ts|sql)$",
        "enum_re": r"\$type<|pgEnum\(|z\.enum\(|\benum\s+\w+|\btype\s+\w+\s*=",
        "grep_paths": [],                   # pathspecs to search on the tip ([] = the whole repo)
    },
}
ASSERT = re.compile(r"\b(expect|assert\w*|should|toBe\w*|toEqual|toHaveBeen\w*|toThrow\w*|toMatch\w*|toContain|toHave\w*)\b")
TITLE = re.compile(r"\b(?:it|test)\(\s*[\"'`]([^\"'`]+)|\bdef (test_\w+)")
SQL_DESTRUCTIVE = [(re.compile(p, re.I), why) for p, why in [
    (r"\bDROP\b", "DROP"), (r"\bRENAME\b", "RENAME"), (r"\bALTER\s+COLUMN\b", "ALTER COLUMN"),
    (r"\bSET\s+DATA\s+TYPE\b", "retypes a column"), (r"\bSET\s+NOT\s+NULL\b", "SET NOT NULL"),
    (r"\bDELETE\b", "DELETE (removes existing data)"), (r"\bUPDATE\b", "UPDATE (rewrites existing data)"),
    (r"\bTRUNCATE\b", "TRUNCATE")]]
GATE_TRAILER = "Gate: landing_gate"
IDENT = re.compile(r"[A-Za-z_$][\w$]*")
SPELL_HOW = ("British is OK only as the exact quoted literal of a value the landing tip stores (status === \"cancelled\") or "
             "in an existing identifier (cancelledAt); display text, test titles, comments and new identifiers must be American.")


# ---- American spelling with stored values (incident-ledger row 117) ------------------------------------------------------
# A rule that rejected every "cancelled" made a case loop for hours: the database stores 'cancelled', so a test or handler
# that compares against the stored value cannot spell it any other way. The owner rule is American spelling in replies, code
# and UI, with stored values mapped for display; the allow-list comes from the landing tip, never from the candidate.
def brit_word(token: str, rx: re.Pattern) -> str | None:
    """The British word in a bare word or in one part of a camelCase / snake_case identifier, or None."""
    m = rx.search(" ".join(re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+", token)))
    return m.group(0) if m else None


def american(word: str) -> str:
    lw = word.lower()
    if lw == "enrol":
        return "enroll"
    for a, b in (("cancell", "cancel"), ("travell", "travel"), ("modell", "model"), ("catalogue", "catalog"),
                 ("programme", "program"), ("defence", "defense"), ("licence", "license"), ("grey", "gray"),
                 ("analyse", "analyze"), ("centre", "center"), ("metre", "meter"), ("litre", "liter"), ("theatre", "theater")):
        if a in lw:
            return lw.replace(a, b, 1)
    if lw.endswith("our"):
        return lw[:-3] + "or"
    return re.sub(r"^(organ|real|recogn|custom|normal|initial|minim|priorit|summar|author|visual)is", r"\1iz", lw)


def spelling_allow_from_grep(out: str, tip: str, cfg: dict) -> dict:
    """Parse `git grep -i -E <stems> <tip>` into {"values": stored literals, "idents": existing compound identifiers}."""
    rx, stored, enum = re.compile(cfg["british_re"], re.I), re.compile(cfg["stored_files_re"]), re.compile(cfg["enum_re"])
    values, idents = set(), set()
    for line in out.splitlines():
        line = line[len(tip) + 1:] if line.startswith(tip + ":") else line
        path, _, text = line.partition(":")
        lit = r"(')([a-z0-9_.:/-]+)'" if path.endswith(".sql") else r"(['\"`])([a-z0-9_.:/-]+)\1"   # SQL "x" is a column
        for m in re.finditer(lit, text):
            if brit_word(m.group(2), rx) and (stored.search(path) or enum.search(text) or re.search(r"\|\s*$", text[:m.start()])
                                              or re.match(r"\s*\|", text[m.end():])):
                values.add(m.group(2))
        for t in IDENT.findall(text):
            w = brit_word(t, rx)
            if w and t.lower() != w.lower():
                idents.add(t)
    return {"values": values, "idents": idents}


def split_line(path: str, body: str) -> tuple[str, list[str], str]:
    """(code with literals blanked, [literal contents], comment) of one added line: a small lexer over quotes and comments."""
    sql = path.endswith(".sql")
    starts = ("--", "/*") if sql else ("#",) if path.endswith((".py", ".sh", ".yml", ".yaml", ".toml")) else ("//", "/*")
    if not sql and re.match(r"\s*\*", body):
        return "", [], body
    code, lits, i, n = [], [], 0, len(body)
    while i < n:
        c = body[i]
        if c in "'\"`":
            j = i + 1
            while j < n and body[j] != c:
                j += 2 if body[j] == "\\" else 1
            lits.append(body[i + 1:min(j, n)])
            code.append(" ")
            i = j + 1
            continue
        if any(body.startswith(s, i) for s in starts):
            return "".join(code), lits, body[i:]
        code.append(c)
        i += 1
    return "".join(code), lits, ""


def spelling_reasons(path: str, body: str, allow: dict, rx: re.Pattern) -> list[str]:
    """Rejection reasons for the British spellings in one added line; each names the word, where it is, the American
    form and how to comply, so a writer can fix it in one try."""
    values, idents = allow.get("values", set()), allow.get("idents", set())
    code, lits, comment = split_line(path, body)
    jsx = path.endswith((".tsx", ".jsx"))
    out = []

    def scan(text: str, where: str) -> None:
        for t in IDENT.findall(text):
            w = brit_word(t, rx)
            if not w or t in idents:
                continue
            bare = t.lower() == w.lower()
            kind = ("a comment" if where == "comment" else
                    "UI copy or a non-stored string"
                    if where == "string" and bare else
                    "JSX text or a new identifier" if where == "code" and jsx and bare else "a new identifier")
            a = american(w)
            fix = t.replace(w, a[:1].upper() + a[1:] if w[:1].isupper() else a, 1)
            out.append(f"spelling: '{w}' in {kind} -> write '{fix}'. {SPELL_HOW} Line: {path}: {body.strip()[:80]}")
    for s in lits:
        if s not in values:
            scan(re.sub(r"(['\"])([^'\"]*)\1", lambda x: " " if x.group(2) in values else x.group(0), s), "string")
    scan(code, "code")
    scan(comment, "comment")
    return out


class Infra(Exception):
    """The check produced no trustworthy measurement. Never charged to the candidate; it is gated again later."""


def mem_available_mb() -> int:
    """Host MemAvailable. AUDIT_MEM_AVAILABLE_MB overrides it (tests, and hosts without /proc)."""
    if os.environ.get("AUDIT_MEM_AVAILABLE_MB"):
        return int(os.environ["AUDIT_MEM_AVAILABLE_MB"])
    try:
        for line in open("/proc/meminfo"):
            if line.startswith("MemAvailable"):
                return int(line.split()[1]) // 1024
    except OSError:
        pass
    return 10 ** 6


def sql_destructive(sql: str) -> list[str]:
    """Reasons an added migration is not additive (comments, string literals and FK ON DELETE/UPDATE actions ignored)."""
    body = re.sub(r"--[^\n]*|/\*.*?\*/", " ", sql, flags=re.S)
    body = re.sub(r"'(?:[^']|'')*'", "''", body)
    body = re.sub(r"\bON\s+(DELETE|UPDATE)\b", "ON _FK_", body, flags=re.I)
    out = [why for rx, why in SQL_DESTRUCTIVE if rx.search(body)]
    created = {m.group(1).strip('"').split(".")[-1].lower()
               for m in re.finditer(r"\bCREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?([\w.\"]+)", body, re.I)}
    for stmt in re.split(r";", body):
        st = " ".join(stmt.split())
        m = re.match(r"ALTER\s+TABLE\s+(?:ONLY\s+)?(?:IF\s+EXISTS\s+)?([\w.\"]+)\s+(.*)", st, re.I)
        if m and m.group(1).strip('"').split(".")[-1].lower() not in created:
            for col in re.finditer(r"ADD\s+COLUMN\s+(?:IF\s+NOT\s+EXISTS\s+)?([\w\"]+)([^,]*)", m.group(2), re.I):
                if re.search(r"\bNOT\s+NULL\b", col.group(2), re.I) and not re.search(r"\bDEFAULT\b", col.group(2), re.I):
                    out.append(f"adds NOT NULL column {col.group(1)} to an existing table without a DEFAULT")
            if not re.match(r"ADD\b", m.group(2), re.I):
                out.append(f"alters an existing table beyond ADD: {st[:60]}")
    return sorted(set(out))


class Gate:
    def __init__(self, root, config: dict | None = None, pipeline_config: dict | None = None, slot: int = 1):
        self.root = Path(root).resolve()
        self.p = core.Pipeline(self.root, pipeline_config)
        self.cfg = core.merge(GATE_DEFAULTS, core.rj(self.root / "gate.json", {}) if config is None else config)
        self.slot = slot
        self.sh = self.p.sh
        self.repo = (self.root / self.cfg["repo"]).resolve()
        self.wt = self.root / self.cfg["worktrees"] / f"slot-{slot}"
        self.tmp = self.root / "gate-tmp"
        self.slots_dir = self.sh / "gate-slots"
        self.stop = False
        self.base = None
        self.t0 = {}

    # ---- plumbing ---------------------------------------------------------------------------------
    def git(self, *args, cwd=None, check=False, **kw) -> subprocess.CompletedProcess:
        r = subprocess.run(["git", "-C", str(cwd or self.repo), "-c", "user.name=audit-gate", "-c",
                            "user.email=audit-gate@localhost", *args], capture_output=True, text=True, **kw)
        if check and r.returncode:
            raise RuntimeError(f"git {' '.join(args[:3])}: {r.stderr[-300:]}")
        return r

    def rev(self, ref: str) -> str:
        return self.git("rev-parse", "--verify", "-q", ref + "^{commit}").stdout.strip()

    @contextlib.contextmanager
    def lock(self, name: str, block: bool = True):
        self.sh.mkdir(parents=True, exist_ok=True)
        with open(self.sh / name, "a") as handle:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | (0 if block else fcntl.LOCK_NB))
            except BlockingIOError:
                yield False
                return
            try:
                yield True
            finally:
                fcntl.flock(handle, fcntl.LOCK_UN)

    def log(self, msg: str) -> None:
        line = f"{time.strftime('%Y-%m-%dT%H:%M:%S%z')} [gate slot {self.slot}] {msg}"
        print(line, flush=True)
        with (self.sh / "gate.log").open("a") as handle:
            handle.write(line + "\n")

    def package_of(self, path: str) -> dict | None:
        hits = [p for p in self.cfg["packages"] if path == p["path"] or path.startswith(p["path"].rstrip("/") + "/")]
        return max(hits, key=lambda p: len(p["path"])) if hits else None

    def is_test(self, path: str) -> bool:
        return bool(re.search(self.p.cfg["gate"]["test_re"], path))

    def limit_until(self) -> float:
        return float(core.rj(self.sh / "model-limit.json", {}).get("until") or 0)

    def note_limit(self, src: str, text: str) -> None:
        until = max(self.limit_until(), core.now() + 1800)
        core.wj(self.sh / "model-limit.json", {"until": until, "src": src, "text": str(text)[:200]})

    # ---- commit facts -----------------------------------------------------------------------------
    def commit_files(self, sha: str) -> list[tuple[str, str]]:
        out = self.git("show", "--format=", "--name-status", "--no-renames", sha).stdout.splitlines()
        return [(line.split("\t")[0][:1], line.split("\t")[-1]) for line in out if "\t" in line]

    def changed_lines(self, sha: str) -> int:
        total = 0
        for line in self.git("show", "--format=", "--numstat", sha).stdout.splitlines():
            a, b = (line.split("\t") + ["0", "0"])[:2]
            total += (int(a) if a.isdigit() else 0) + (int(b) if b.isdigit() else 0)
        return total

    def patch(self, sha: str, ctx: int = 0) -> str:
        return self.git("show", "--format=", "--no-renames", f"-U{ctx}", sha).stdout

    @staticmethod
    def patch_lines(patch: str):
        """(file, '+'|'-', line text, new line number or None) for every added or removed line of a -U0 patch."""
        cur, nxt = None, 0
        for line in patch.splitlines():
            if line.startswith("+++ "):
                cur = line[6:] if line.startswith("+++ b/") else None
            elif line.startswith("--- "):
                continue
            elif line.startswith("@@"):
                m = re.match(r"@@ -\S+ \+(\d+)", line)
                nxt = int(m.group(1)) if m else 0
            elif cur and line[:1] == "+":
                yield cur, "+", line[1:], nxt
                nxt += 1
            elif cur and line[:1] == "-":
                yield cur, "-", line[1:], None

    def find_commit(self, case: str) -> str:
        return self.git("log", self.cfg["work_branch"], "-1", "--format=%H", "--fixed-strings",
                        f"--grep=Audit-Case: {case}").stdout.strip()

    # ---- 1. static --------------------------------------------------------------------------------
    def spelling_allow(self) -> dict:
        """Stored British values and existing British-spelled identifiers on the landing tip (cached per tip)."""
        cfg, tip = self.cfg["spelling"], self.rev(self.cfg["landing_branch"])
        if not tip:
            return {"values": set(), "idents": set()}
        if getattr(self, "_spell_tip", None) != tip:
            r = self.git("grep", "-I", "-i", "-E", cfg["stems"], tip, "--", *(cfg.get("grep_paths") or []))
            self._spell_tip = tip
            self._spell_allow = spelling_allow_from_grep(r.stdout if r.returncode in (0, 1) else "", tip, cfg)
        return self._spell_allow

    def spelling(self, lines) -> list[str]:
        cfg = self.cfg["spelling"]
        if not cfg.get("british_re"):
            return []
        rx, pre = re.compile(cfg["british_re"], re.I), re.compile(cfg["stems"], re.I)
        hits = [(f, t) for f, sign, t, _ in lines if sign == "+" and pre.search(t)]
        allow = self.spelling_allow() if hits else {}
        return [r for f, t in hits for r in spelling_reasons(f, t, allow, rx)]

    def static_reasons(self, case: str, cand: dict, hand: dict, sha: str, facts: dict) -> list[str]:
        files = self.commit_files(sha)
        paths = [f for _, f in files]
        facts.update(files=paths, changed_lines=self.changed_lines(sha))
        if not files:
            return ["empty commit"]
        patch = self.patch(sha)
        lines = list(self.patch_lines(patch))
        added, deleted = clean_repair.numstat(self.git("show", "--format=", "--numstat", sha).stdout.splitlines())
        facts.update(added_lines=added, deleted_lines=deleted)
        reasons = self.p.gate_mechanical(paths, [t for _, s, t, _ in lines if s == "+"], cand, facts["changed_lines"], added, deleted)
        reasons += self.clean_repair_reasons(case, cand, sha, files, facts)
        sanctioned = [(str(x.get("file")), str(x.get("match"))) for x in hand.get("owner_outdated_assertions") or []
                      if isinstance(x, dict) and x.get("match")]
        gone = [f for st, f in files if st == "D"]
        for f, sign, text, _ in lines:
            if sign == "-" and self.is_test(f) and ASSERT.search(text):
                if clean_repair.removed_with_copy(f, cand, gone):
                    continue   # the test of a copy this consolidation removed leaves with it
                if any(f == sf and m in text for sf, m in sanctioned):
                    facts.setdefault("owner_sanctioned_assertion_updates", []).append(f"{f}: {text.strip()[:90]}")
                else:
                    reasons.append(f"test weakening: assertion line removed in {f}: {text.strip()[:90]}")
        if any(st == "D" and self.is_test(f) and not clean_repair.removed_with_copy(f, cand, gone) for st, f in files):
            reasons.append("test weakening: a test file was deleted")
        reasons += self.spelling(lines)
        facts["added_test_titles"] = [m.group(1) or m.group(2) for f, s, t, _ in lines if s == "+" and self.is_test(f)
                                      for m in [TITLE.search(t)] if m]
        declared = set(cand.get("changed_files") or cand.get("files") or [])
        if self.cfg["declared_files_only"] and declared:
            review_fixed = bool((cand.get("review_fix") or {}).get("squash"))
            foreign = [f for f in paths if f not in declared and not (review_fixed and self.is_test(f))]
            if foreign:
                reasons.append("files the writer did not declare in result.json changed_files (another case's work "
                               "swept into this commit?): " + ", ".join(foreign[:5]))
        reasons += self.migration_reasons(files, sha, cand, hand)
        product = [f for f in paths if not self.is_test(f)]
        if product and self.p.cfg.get("verify_first_always", True):
            why = self.p.verify_first({"recheck_evidence": cand.get("recheck_evidence")}, cand.get("turn_dir") or self.root, hand)
            if why:
                reasons.append("verify-first: " + why)
        return sorted(set(reasons))

    # ---- clean repair: hotspot pause, consolidation declaration ----------------------------------
    def clean_repair_reasons(self, case: str, cand: dict, sha: str, files, facts: dict) -> list[str]:
        paths = [f for _, f in files]
        item = cand.get("consolidation_item")
        out = clean_repair.consolidation_reasons(
            cand, paths, [f for st, f in files if st == "D"], lambda f: self.git("cat-file", "-e", f"{sha}:{f}").returncode == 0)
        facts["consolidation"] = clean_repair.declared_consolidation(cand)
        facts["consolidation_item"] = item
        if item and not facts["consolidation"]:
            out.append("consolidation item: the result must declare `consolidation` (concept, copies removed or callers migrated)")
        hit = self.p.hotspots().paused_for(paths, (self.p.lease(case) or {}).get("concept"), item=item)
        if hit:
            out.insert(0, f"hotspot-paused: {hit['key']} is paused for consolidation ({hit['item']}); no patch lands there until it settles")
        return out

    def migration_reasons(self, files, sha, cand, hand) -> list[str]:
        mc = self.cfg["migrations"]
        if not mc.get("path_re"):
            return []
        migr = [(st, f) for st, f in files if re.search(mc["path_re"], f)]
        if not migr:
            return []
        out = []
        if not (cand.get("needs_migration") or hand.get("needs_migration")):
            out.append(f"scope: touches a migration ({migr[0][1]}) but the writer did not declare needs_migration")
        if not any(self.is_test(f) and st != "D" and re.search(mc["test_re"], f, re.I) for st, f in files):
            out.append("migration: no migration/schema test accompanies it")
        for st, f in migr:
            if mc.get("sql_re") and re.search(mc["sql_re"], f):
                if st != "A":
                    out.append(f"migration: {f} edits or deletes an existing migration (add a new one)")
                    continue
                out += [f"migration not additive: {f}: {w}" for w in sql_destructive(self.git("show", f"{sha}:{f}").stdout)]
        return out

    # ---- running checks ---------------------------------------------------------------------------
    def wait_mem(self, need_mb: int) -> bool:
        t = core.now()
        def enough():
            reserve = self.p.warming_recheck_reserve_mb()
            return reserve is not None and mem_available_mb() >= need_mb + reserve
        while not enough() and core.now() - t < self.cfg["mem_wait_s"]:
            time.sleep(5)
        return enough()

    def run_check(self, pkg: dict, cmd: str, timeout: int | None = None) -> tuple[int, str]:
        """One check in its owning package directory (row 72). rc 124 on timeout; raises Infra when the host never had
        the memory for it."""
        if not self.wait_mem(int(self.cfg["check_mem_mb"])):
            raise Infra(f"host MemAvailable {mem_available_mb()} MB stayed below {self.cfg['check_mem_mb']} MB")
        env = {**os.environ, **{k: str(v) for k, v in self.cfg["env"].items()}, "AUDIT_GATE_SLOT": str(self.slot)}
        timeout = timeout or int(self.cfg["check_timeout_s"])
        proc = subprocess.Popen([*self.cfg["check_prefix"], "bash", "-c", cmd], cwd=str(self.wt / pkg["path"]), env=env,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True)
        try:
            out, _ = proc.communicate(timeout=timeout)
            return proc.returncode, re.sub(r"\x1b\[[0-9;]*m", "", out or "")[-200000:]
        except subprocess.TimeoutExpired:
            with contextlib.suppress(OSError):
                os.killpg(proc.pid, signal.SIGKILL)
            proc.communicate()
            return 124, "timeout"

    def repo_path(self, name: str, pkg: dict) -> str:
        name = str(name or "")
        if os.path.isabs(name):
            real, wt = os.path.realpath(name), os.path.realpath(self.wt)
            return os.path.relpath(real, wt) if real.startswith(wt + os.sep) else name
        return os.path.normpath(os.path.join(pkg["path"], name))

    def parse_report(self, data: dict, pkg: dict) -> dict:
        """{"tests": {id: {status, file, line, msg}}, "file_errors": {file: msg}}; id = '<repo path> > <full name>'.
        Reads the jest/vitest JSON reporter shape or the template's native shape {"tests": [...], "file_errors": {}}."""
        res = {"tests": {}, "file_errors": {}}
        infra = re.compile(self.cfg["infra_re"], re.I)
        if "testResults" in data:
            for t in data.get("testResults") or []:
                f = self.repo_path(t.get("name") or t.get("testFilePath"), pkg)
                results = t.get("assertionResults") or []
                for a in results:
                    msgs = [m for m in a.get("failureMessages") or [] if m]   # vitest writes [null] for a bare error
                    res["tests"][f"{f} > {a.get('fullName') or a.get('title')}"] = {
                        "status": a.get("status"), "file": f, "line": (a.get("location") or {}).get("line"),
                        "msg": str(msgs[0] if msgs else "")[:1500]}
                if t.get("status") == "failed" and not any(a.get("status") == "failed" for a in results):
                    msg = str(t.get("message") or "suite failed without a failed test")[:600]
                    if infra.search(msg):
                        raise Infra(f"{f}: {msg[:200]}")
                    res["file_errors"][f] = msg
            return res
        for t in data.get("tests") or []:
            f = self.repo_path(t.get("file"), pkg)
            res["tests"][f"{f} > {t.get('name')}"] = {"status": t.get("status"), "file": f, "line": t.get("line"),
                                                     "msg": str(t.get("message") or "")[:1500]}
        for f, msg in (data.get("file_errors") or {}).items():
            if infra.search(str(msg)):
                raise Infra(f"{f}: {str(msg)[:200]}")
            res["file_errors"][self.repo_path(f, pkg)] = str(msg)[:600]
        return res

    def run_tests(self, pkg: dict, files: list[str], related: bool = False) -> dict:
        """The package's tests through a JSON report, never console text, never with bail (row 73). files are repo paths.
        Raises Infra when no trustworthy report came back (row 86)."""
        template = pkg.get("related" if related else "test")
        if not template:
            raise Infra(f"package {pkg['name']} has no {'related' if related else 'test'} command configured")
        if not files:
            return {"tests": {}, "file_errors": {}}
        self.tmp.mkdir(parents=True, exist_ok=True)
        report = self.tmp / f"report-{os.getpid()}-{int(core.now() * 1000)}.json"
        rel = [os.path.relpath(f, pkg["path"]) for f in files]
        cmd = template.replace("{report}", shlex.quote(str(report))).replace("{files}", " ".join(shlex.quote(x) for x in rel))
        rc, text = self.run_check(pkg, cmd)
        try:
            if rc in self.cfg["infra_rc"]:
                raise Infra(f"test run did not finish (rc {rc}): {text[-200:]}")
            try:
                data = json.loads(report.read_text())
            except (OSError, ValueError):
                raise Infra(f"no JSON report written (rc {rc}): {text[-300:]}")
            res = self.parse_report(data, pkg)
            seen = {v["file"] for v in res["tests"].values()} | set(res["file_errors"])
            if not related:
                for f in files:
                    if f not in seen:   # a requested file the runner does not collect is the test's problem, not infra
                        res["file_errors"][f] = "not collected by the package's test runner (outside its include patterns)"
            failed = any(v["status"] == "failed" for v in res["tests"].values()) or res["file_errors"]
            if rc and not failed:
                raise Infra(f"runner exited {rc} with no failed test in its report: {text[-300:]}")
            return res
        finally:
            report.unlink(missing_ok=True)

    @staticmethod
    def failed_ids(res: dict) -> set:
        return {k for k, v in res["tests"].items() if v["status"] == "failed"}

    @staticmethod
    def changed_tests(res: dict, test_files: list[str], added: dict, titles: list[str]) -> list[str]:
        """Tests the commit added or edited: their block (start line to the next test's start) has an added line, or
        their title was added."""
        ids = set()
        for f in test_files:
            starts = sorted((v["line"] or 0, k) for k, v in res["tests"].items() if v["file"] == f)
            lines = added.get(f, set())
            for i, (start, k) in enumerate(starts):
                end = starts[i + 1][0] if i + 1 < len(starts) else 10 ** 9
                if start and any(start <= x < end for x in lines):
                    ids.add(k)
                if any(t and t[:60] in k for t in titles):
                    ids.add(k)
        return sorted(ids)

    # ---- the slot's check worktree ----------------------------------------------------------------
    def prep(self) -> str:
        tip = self.rev(self.cfg["landing_branch"])
        if not tip:
            raise RuntimeError(f"landing branch {self.cfg['landing_branch']} does not exist")
        if not (self.wt / ".git").exists():
            self.wt.parent.mkdir(parents=True, exist_ok=True)
            self.git("worktree", "prune")
            self.git("worktree", "add", "-q", "--detach", str(self.wt), tip, check=True)
        self.clean(tip)
        self.base = tip
        return tip

    def clean(self, ref: str | None = None) -> None:
        self.git("cherry-pick", "--abort", cwd=self.wt)
        self.git("reset", "--hard", "-q", ref or self.base or "HEAD", cwd=self.wt)
        self.git("clean", "-fdq", cwd=self.wt)

    def apply(self, sha: str) -> bool:
        for extra in ([], ["-Xpatience"]):
            if self.git("cherry-pick", "-n", *extra, sha, cwd=self.wt).returncode == 0:
                return True
            self.clean()
        return False

    def set_files(self, files: list[tuple[str, str]], ref: str) -> None:
        """Put `files` at their state in `ref` in the check worktree (deleted where ref lacks them)."""
        for _, f in files:
            if self.git("cat-file", "-e", f"{ref}:{f}").returncode == 0:
                self.git("checkout", "-q", ref, "--", f, cwd=self.wt)
            else:
                self.git("rm", "-f", "-q", "--ignore-unmatch", f, cwd=self.wt)
                (self.wt / f).unlink(missing_ok=True)

    # ---- 2-3. regression proof, typecheck, boot, related tests with baseline -----------------------
    def dynamic(self, sha: str, facts: dict) -> tuple[list[str], str]:
        """(reasons, status) with status ok | conflict | infra."""
        try:
            return self._dynamic(sha, facts)
        except Infra as exc:
            return [f"infrastructure: {exc}"[:400]], "infra"

    def _dynamic(self, sha: str, facts: dict) -> tuple[list[str], str]:
        self.prep()
        if not self.apply(sha):
            return ["merge conflict with the landing tip after one retry"], "conflict"
        files = self.commit_files(sha)
        tests = [f for st, f in files if self.is_test(f) and st != "D"]
        src = [(st, f) for st, f in files if not self.is_test(f)]
        main = self.package_of(tests[0]) if tests else None
        if not main:
            return ["regression: no added or changed test in a configured package"], "ok"
        mine = [f for f in tests if self.package_of(f) is main]
        added = {}
        for f, sign, _, n in self.patch_lines(self.patch(sha)):
            if sign == "+":
                added.setdefault(f, set()).add(n)
        self.set_files(src, self.base)          # product source as on the landing tip, the new tests kept
        try:
            before = self.run_tests(main, mine)
        finally:
            self.set_files(src, sha)
        changed = self.changed_tests(before, mine, added, facts.get("added_test_titles") or [])
        fail_before = [k for k in changed if before["tests"][k]["status"] == "failed"]
        load_errors = {f: m for f, m in before["file_errors"].items() if f in mine}
        facts["changed_tests"] = changed
        facts["before_fix"] = {"failed": fail_before, "load_errors": {f: m[:200] for f, m in load_errors.items()}}
        if load_errors and not changed:
            new_modules = [Path(f).stem for st, f in src if st == "A"]
            if all(any(m and m in msg for m in new_modules) for msg in load_errors.values()):
                fail_before = ["(test imports a module the change adds)"]
            else:
                return ["regression: the test file does not load without the change (not an assertion failure, so it "
                        "proves nothing): " + next(iter(load_errors.values()))[:200]], "ok"
        if not changed and not fail_before:
            return ["regression: no added or changed test could be identified in the test report"], "ok"
        if not fail_before:
            return ["regression: none of the added/changed tests fails without the change, so none reproduces the "
                    "failure: " + "; ".join(k.split(" > ", 1)[-1][:70] for k in changed[:4])], "ok"
        after = self.run_tests(main, mine)
        bad = [k for k in changed if after["tests"].get(k, {}).get("status") != "passed"]
        facts["after_fix"] = {"failed": bad, "load_errors": sorted(after["file_errors"])}
        if bad or any(f in mine for f in after["file_errors"]):
            return ["regression: with the change these added/changed tests still do not pass: "
                    + "; ".join(k.split(" > ", 1)[-1][:80] for k in bad[:4])], "ok"
        reasons = []
        touched = {id(p): p for p in [self.package_of(f) for _, f in files] if p} | {id(main): main}
        for pkg in sorted(touched.values(), key=lambda p: p["path"]):
            for kind in ("typecheck", "boot"):
                if not pkg.get(kind):
                    continue
                rc, out = self.run_check(pkg, pkg[kind])
                if rc in self.cfg["infra_rc"]:
                    raise Infra(f"{kind} of {pkg['name']} did not finish (rc {rc})")
                facts.setdefault(kind, {})[pkg["name"]] = "passed" if rc == 0 else f"FAILED (exit {rc})"
                if rc:
                    reasons.append(f"{kind} failed in {pkg['name']}: {out[-300:].strip()}")
            if not pkg.get("related"):
                continue
            changed_here = [f for _, f in files if self.package_of(f) is pkg and (self.wt / f).exists()]
            full = self.run_tests(pkg, changed_here, related=True)
            new, new_err = sorted(self.failed_ids(full)), sorted(full["file_errors"])
            pre, flaky = [], []
            if new or new_err:
                red = sorted({full["tests"][k]["file"] for k in new} | set(new_err))
                again = self.run_tests(pkg, [f for f in red if (self.wt / f).exists()])   # one flake rerun (row 87)
                flaky = [k for k in new if again["tests"].get(k, {}).get("status") == "passed"]
                new = [k for k in new if k not in flaky]
                new_err = [f for f in new_err if f in again["file_errors"]]
                self.set_files(files, self.base)   # the same files on the landing tip: the baseline (row 73)
                try:
                    tip = self.run_tests(pkg, [f for f in red if (self.wt / f).exists()])
                finally:
                    self.set_files(files, sha)
                pre = [k for k in new if tip["tests"].get(k, {}).get("status") == "failed"] + \
                      [f for f in new_err if f in tip["file_errors"]]
                new = [k for k in new if k not in pre]
                new_err = [f for f in new_err if f not in pre]
            facts.setdefault("preexisting_failures", {})[pkg["name"]] = len(pre)
            facts.setdefault("flaky", {})[pkg["name"]] = flaky[:10]
            facts.setdefault("package_tests", {})[pkg["name"]] = (
                f"{len(full['tests'])} tests in the files related to this change: {len(pre)} pre-existing failure(s) red on "
                f"the landing tip too, {len(flaky)} flaky, {len(new) + len(new_err)} NEW")
            if new or new_err:
                reasons.append(f"package tests: {len(new) + len(new_err)} test(s) in {pkg['name']} fail with this change "
                               "and pass on the landing tip: " + "; ".join([k[:120] for k in new[:4]] + new_err[:2]))
        if not reasons:
            reasons += self.debt_reasons(sha, files, facts)
        if not reasons and facts.get("consolidation_item") and self.cfg["safety_net"].get("cmd"):
            reasons += self.safety_net_reasons(sha, files, facts)
        return reasons, "ok"

    # ---- clean repair gate steps: debt ratchets, safety net ---------------------------------------
    def compare_run(self, cmd: str, path: str, files, sha: str, key: str) -> tuple[int, str, int, str]:
        """cmd on the candidate; when it fails, also on the base (the same files at the landing tip), the base result cached per
        base sha in gate-tmp so the unchanged base is measured once however many candidates compare against it."""
        pkg = {"path": path}
        rc, out = self.run_check(pkg, cmd)
        if rc in self.cfg["infra_rc"]:
            raise Infra(f"{key} did not finish (rc {rc})")
        if rc == 0:
            return rc, out, 0, ""
        cache = self.tmp / f"base-{self.base[:12]}-{key}.json"
        hit = core.rj(cache, None)
        if hit is None:
            self.set_files(files, self.base)
            try:
                brc, bout = self.run_check(pkg, cmd)
            finally:
                self.set_files(files, sha)
            if brc in self.cfg["infra_rc"]:
                raise Infra(f"{key} on the base did not finish (rc {brc})")
            hit = {"rc": brc, "out": bout[-20000:]}
            self.tmp.mkdir(parents=True, exist_ok=True)
            core.wj(cache, hit)
        return rc, out, int(hit["rc"]), str(hit["out"])

    def debt_reasons(self, sha: str, files, facts: dict) -> list[str]:
        """The debt ratchets: any metric worse than the landing tip's rejects the repair (no new duplication, complexity, file or
        function length, type escapes, dead code, restricted imports). Pure test/doc changes skip it."""
        dc = self.cfg["debt"]
        if not dc.get("enabled"):
            return []
        cfg = debt_guard.config(self.root)
        if not (cfg.get("check_cmd") or cfg.get("metrics")):
            return []
        skip = re.compile(dc["skip_re"])
        if all(skip.search(f) for _, f in files):
            facts["debt"] = "skipped (tests/docs only)"
            return []
        if cfg.get("check_cmd"):
            rc, out, brc, bout = self.compare_run(cfg["check_cmd"], cfg["path"], files, sha, "debt-check")
            fresh = debt_guard.new_failure_lines(brc, bout, rc, out)
            facts["debt"] = "passed" if not fresh else "FAILED"
            return [f"debt ratchet: {l[:200]}" for l in fresh[:3]] if fresh else []
        cache = self.tmp / f"base-{self.base[:12]}-debt-metrics.json"
        base = core.rj(cache, None)
        if base is None:
            self.set_files(files, self.base)
            try:
                base = debt_guard.measure(cfg, self.wt, self.cfg["check_prefix"])
            finally:
                self.set_files(files, sha)
            self.tmp.mkdir(parents=True, exist_ok=True)
            core.wj(cache, base)
        cand = debt_guard.measure(cfg, self.wt, self.cfg["check_prefix"])
        bad = debt_guard.regressions(base, cand, cfg.get("slack"))
        facts["debt"] = {"base": base, "candidate": cand}
        return [f"debt ratchet increased (no new duplication or debt; consolidate instead): {b}" for b in bad]

    def safety_net_reasons(self, sha: str, files, facts: dict) -> list[str]:
        sn = self.cfg["safety_net"]
        rc, out, brc, bout = self.compare_run(sn["cmd"], sn.get("path", "."), files, sha, "safety-net")
        fresh = debt_guard.new_failure_lines(brc, bout, rc, out)
        facts["safety_net"] = "passed" if not fresh else "FAILED"
        return [f"safety net: {l[:200]}" for l in fresh[:3]]

    # ---- 4. reviewer and review-fix ---------------------------------------------------------------
    def owner_rules(self) -> str:
        path = self.root / self.cfg["owner_rules"]
        return path.read_text().strip() if path.exists() else "(no owner rules recorded yet)"

    def review_prompt(self, cand: dict, hand: dict, facts: dict, patch: str) -> str:
        rules = (HERE / self.cfg["review_rules"]).read_text().replace("{owner_rules}", self.owner_rules())
        res = (hand.get("case") or {}).get("result") or {}
        evidence = {k: res.get(k) for k in ("route", "role", "viewport", "steps", "expected", "actual")}
        scope = {k: cand.get(k) for k in ("covers", "split_off") if cand.get(k)}
        keys = ("files", "changed_lines", "changed_tests", "before_fix", "after_fix", "typecheck", "boot",
                "package_tests", "preexisting_failures", "owner_sanctioned_assertion_updates")
        out = [rules, "", "FAILURE EVIDENCE (from the audit):", json.dumps(evidence, indent=1)[:5000]]
        if hand.get("owner_outdated_assertions"):
            out += ["", "OWNER-SANCTIONED TEST UPDATE (not weakening): " + json.dumps(hand["owner_outdated_assertions"])[:800]]
        if scope:
            out += ["", "SCOPE DECLARED BY THE REPAIR: " + json.dumps(scope)[:3000]]
        out += ["", "WRITER'S RECHECK EVIDENCE (checked mechanically against the handoff): "
                + json.dumps(cand.get("recheck_evidence"))[:3000],
                "", "GATE FACTS (all mechanical checks PASSED; red tests that are red on the landing tip too are excluded, "
                "so do not reject for them): " + json.dumps({k: facts.get(k) for k in keys})[:8000],
                "", "DIFF:", patch[:60000]]
        return "\n".join(out)

    def run_model(self, kind: str, cmd: list, prompt: str, timeout: int, cwd=None, env=None) -> tuple[str | None, str | None]:
        """(text, error). error starts with 'usage limit' when the model is rate limited (never charged)."""
        cmd = [str(x).replace("{model}", str(self.cfg["reviewer"].get("model"))) for x in cmd]
        try:
            r = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=timeout, cwd=cwd,
                               env={**os.environ, **(env or {})})
        except subprocess.TimeoutExpired:
            return None, f"{kind} timed out"
        except OSError as exc:
            return None, f"{kind} could not start: {exc}"
        tail = (r.stdout or "")[-600:] + (r.stderr or "")[-600:]
        text = r.stdout
        if self.cfg["reviewer"].get("output") == "claude-json" and kind == "reviewer":
            try:
                outer = json.loads(r.stdout)
                text = str(outer.get("result") or "")
                if outer.get("is_error"):
                    tail = text
                    text = ""
            except ValueError:
                text = ""
        if not text.strip() and re.search(self.cfg["limit_re"], tail, re.I):
            self.note_limit(kind, tail)
            return None, f"usage limit: {tail.strip()[-160:]}"
        if r.returncode and not text.strip():
            return None, f"{kind} failed (rc {r.returncode}): {tail.strip()[-200:]}"
        return text, None

    def review(self, cand: dict, hand: dict, facts: dict, patch: str) -> tuple[dict | None, str | None]:
        rc = self.cfg["reviewer"]
        if not rc.get("cmd"):
            return None, "no reviewer command configured (gate.json reviewer.cmd)"
        text, err = self.run_model("reviewer", rc["cmd"], self.review_prompt(cand, hand, facts, patch), int(rc["timeout_s"]))
        if err:
            return None, err
        try:
            verdict = json.loads(text[text.index("{"): text.rindex("}") + 1])
        except ValueError:
            return None, f"reviewer returned no parseable verdict: {text[-200:]}"
        if not isinstance(verdict, dict) or verdict.get("verdict") not in ("approve", "reject"):
            return None, "reviewer verdict malformed"
        return verdict, None

    @staticmethod
    def review_reasons(verdict: dict) -> list[str]:
        if verdict.get("verdict") == "approve":
            return []
        return [f"reviewer: {r}" for r in verdict.get("reasons") or []][:6] or ["reviewer rejected without a reason"]

    def review_fix(self, case: str, cand: dict, hand: dict, sha: str, reasons: list[str]):
        """ONE review-fix turn in place (row 76): a fresh worktree at the rejected commit, only its files and test files
        may change; the fix is squashed onto the original. Returns ("regate", squash_sha), ("parked", why) or reasons."""
        rf = self.cfg["review_fix"]
        files = [f for st, f in self.commit_files(sha) if st != "D"]
        turn = self.tmp / "review-fix" / f"{case}-{int(core.now())}"
        wt = turn / "tree"
        turn.mkdir(parents=True, exist_ok=True)
        self.git("worktree", "add", "-q", "--detach", str(wt), sha, check=True)
        try:
            res = (hand.get("case") or {}).get("result") or {}
            prompt = ((HERE / self.cfg["review_fix_prompt"]).read_text()
                      .replace("{worktree}", str(wt)).replace("{turn}", str(turn)).replace("{files}", ", ".join(files))
                      .replace("{reasons}", "".join(f"- {r.removeprefix('reviewer: ')}\n" for r in reasons))
                      .replace("{owner_rules}", self.owner_rules())
                      .replace("{evidence}", json.dumps({k: res.get(k) for k in ("route", "role", "viewport", "steps", "expected", "actual")}, indent=1)[:5000])
                      .replace("{diff}", self.patch(sha, 3)[:50000]))
            text, err = self.run_model("review-fix", rf["cmd"], prompt, int(rf["timeout_s"]), cwd=str(wt),
                                       env={"AUDIT_TURN_DIR": str(turn), "AUDIT_WT": str(wt), "AUDIT_CASE": case})
            if err and err.startswith("usage limit"):
                return "parked", err
            changed = [line[3:] for line in self.git("status", "--porcelain", "--untracked-files=all", cwd=wt).stdout.splitlines()]
            outside = [f for f in changed if f not in files and not self.is_test(f)]
            why = ([f"review fix: {err}"] if err else []) + (["review fix: the turn changed no file"] if not changed else []) + \
                  ([f"review fix: edited files outside the rejected diff: {', '.join(outside[:4])}"] if outside else [])
            if why:
                return why
            self.git("add", "-A", "--", *changed, cwd=wt)
            if self.git("commit", "-q", "--no-verify", "-m", f"review fix {case}", cwd=wt).returncode:
                return ["review fix: commit failed"]
            fix = self.git("rev-parse", "HEAD", cwd=wt).stdout.strip()
            tree = self.git("rev-parse", f"{fix}^{{tree}}").stdout.strip()
            msg = self.git("log", "-1", "--format=%B", sha).stdout
            squash = self.git("commit-tree", tree, "-p", f"{sha}^", "-m", msg).stdout.strip()
            self.git("update-ref", f"refs/audit-kept/{case}-rf-{squash[:12]}", squash)
            return "regate", {"fix_sha": fix, "squash": squash, "files": changed}
        finally:
            self.git("worktree", "remove", "--force", str(wt))

    # ---- 5. land ---------------------------------------------------------------------------------------
    def publish(self) -> str | None:
        """The landing commit made in the slot worktree onto the landing branch, under shared/landing.lock: a fast-forward
        when the tip has not moved, else a clean 3-way replay onto the moved tip (another slot landed). None = hand back."""
        head = self.git("rev-parse", "HEAD", cwd=self.wt).stdout.strip()
        branch = self.cfg["landing_branch"]
        with self.lock("landing.lock"):
            real = self.rev(branch)
            new = head
            if real != self.base:
                mt = self.git("merge-tree", "--write-tree", f"--merge-base={self.base}", real, head)
                if mt.returncode or not mt.stdout.split():
                    self.log(f"publish: the tested change does not apply cleanly onto the moved tip {real[:12]}")
                    return None
                msg = self.git("log", "-1", "--format=%B", head).stdout.rstrip() + \
                    f"\nGate-Slot: {self.slot} (checked on {self.base[:12]}, replayed onto {real[:12]})"
                new = self.git("commit-tree", mt.stdout.split()[0], "-p", real, "-m", msg).stdout.strip()
            if not new or self.git("update-ref", f"refs/heads/{branch}", new, real).returncode:
                return None
            return new

    def foreign_landings(self, since: str) -> list[str]:
        """Commits on the landing branch since `since` that did not come through this gate (a hand merge, row 70)."""
        out = self.git("log", "--format=%H%x00%B%x01", f"{since}..{self.cfg['landing_branch']}").stdout
        return [c.split("\0")[0].strip() for c in out.split("\x01") if c.strip() and GATE_TRAILER not in c]

    # ---- one candidate ------------------------------------------------------------------------------
    def decide(self, case: str, decision: str, reasons: list[str], cand: dict, facts: dict, tip: str | None = None) -> str:
        self.p.decide(case, decision, reasons=[str(r)[:400] for r in reasons[:12]], work_commit=cand.get("sha"), tip=tip,
                      slot=self.slot, gate_s=round(core.now() - self.t0.get(case, core.now())), files=facts.get("files"),
                      changed_lines=facts.get("changed_lines"), review=facts.get("review"),
                      checks={k: facts.get(k) for k in ("changed_tests", "before_fix", "after_fix", "typecheck", "boot",
                                                        "package_tests", "preexisting_failures", "flaky")})
        self.log(f"{case}: {decision} {reasons[:2]}")
        return decision

    def archive(self, case: str) -> None:
        src = self.p.candidates / f"{case}.json"
        if src.exists():
            (self.p.candidates / "decided").mkdir(exist_ok=True)
            src.replace(self.p.candidates / "decided" / f"{case}-{int(core.now())}.json")

    def park(self, case: str, cand: dict, why: str, charge_after: int | None = None) -> str | None:
        """Infrastructure: gate it again later with backoff, never charged (row 75)."""
        n = int(cand.get("infra") or 0) + 1
        if charge_after and n >= charge_after:
            return None
        cand.update(infra=n, next_gate_at=core.now() + min(1800, 120 * 2 ** min(n, 4)), last_infra=why[:300])
        core.wj(self.p.candidates / f"{case}.json", cand)
        self.decide(case, "infra-parked", [why, "not charged"], cand, {})
        if n in (3, 6):
            with (self.sh / "ALERT").open("a") as handle:
                handle.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S%z')} wire=gate could not measure {case} {n} times "
                             f"(infrastructure, not charged): {why[:160]}\n")
        return "infra-parked"

    def stream_sweep_admission(self, case):
        import early_audit
        if early_audit.work_hold(self.root):
            return False, "pending final browser owns repair stack", {}
        return sweep_gate.admission(self.p, case, mem_mb=mem_available_mb(), gate_mb=self.cfg["check_mem_mb"],
                                    headroom_mb=self.cfg["stream_sweep_headroom_mb"], landing_tree=self.wt)

    def land_one(self, case: str) -> str:
        allowed, why, sweep_admission = self.stream_sweep_admission(case)
        if not allowed:
            return "pause-held" if self.p.pause_file.exists() else "sweep-held"
        if sweep_admission:
            core.append_jsonl(self.sh / "stream-sweep-gate-admissions.jsonl",
                              {"ts": core.now(), "case": case, "slot": self.slot, **sweep_admission})
        self.t0.setdefault(case, core.now())
        cand = core.rj(self.p.candidates / f"{case}.json", None)
        if not isinstance(cand, dict):
            return "gone"
        hand = self.p.handoff(case)
        rf = cand.get("review_fix") or {}
        sha = rf.get("squash") or cand.get("sha") or self.find_commit(case)
        if not sha or not self.rev(sha):
            self.archive(case)
            lease = self.p.lease(case)
            lease.update(state="new", last_note="candidate commit not found; fresh repair")
            self.p.save_lease(case, lease)
            return self.decide(case, "requeued", ["candidate commit not found on the work branch"], cand, {})
        cand["sha"] = sha
        facts: dict = {"stream_sweep_admission": sweep_admission} if sweep_admission else {}
        reasons = self.static_reasons(case, cand, hand, sha, facts)
        status = "ok"
        if reasons and reasons[0].startswith("hotspot-paused"):
            # not the writer's fault: wait for the consolidation item, then re-run on top of it (attempt not charged)
            self.clean()
            self.archive(case)
            lease = self.p.lease(case)
            lease.update(state="new", paused_for=reasons[0][:200], next_run_after_hotspot=True,
                         last_note="paused for a hotspot consolidation; re-run on top of it (attempt refunded)")
            self.p.save_lease(case, lease)
            return self.decide(case, "requeued", reasons[:1] + ["attempt not charged"], cand, facts)
        product = [f for f in facts.get("files") or [] if not self.is_test(f)]
        if not reasons and not product:
            return self.no_change(case, cand, hand, sha, facts)
        if not reasons:
            reasons, status = self.dynamic(sha, facts)
        if status == "infra":
            if self.park(case, cand, reasons[0], int(self.cfg["max_infra_parks"])):
                self.clean()
                return "infra-parked"
            reasons = [f"the gate could not measure this change {self.cfg['max_infra_parks']} times ({reasons[0][:160]}); "
                       "attempt charged so the queue drains"]
        if not reasons and status == "ok":
            if rf.get("squash"):
                facts["review"] = {"verdict": "skipped", "why": "review-fixed: the mechanical gates re-ran; one review round"}
            else:
                if self.limit_until() > core.now():
                    cand["next_gate_at"] = self.limit_until()
                    core.wj(self.p.candidates / f"{case}.json", cand)
                    self.clean()
                    return self.decide(case, "deferred", ["model usage-limit backoff: reviewer waits, nothing charged"], cand, facts)
                verdict, err = self.review(cand, hand, facts, self.patch(sha, 3))
                facts["review"] = verdict
                if err and err.startswith("usage limit"):
                    cand["next_gate_at"] = max(self.limit_until(), core.now() + 300)
                    core.wj(self.p.candidates / f"{case}.json", cand)
                    self.clean()
                    return self.decide(case, "deferred", [err, "nothing charged"], cand, facts)
                if err:
                    cand["defers"] = int(cand.get("defers") or 0) + 1
                    if cand["defers"] < int(self.cfg["max_reviewer_defers"]):
                        cand["next_gate_at"] = core.now() + 120
                        core.wj(self.p.candidates / f"{case}.json", cand)
                        self.clean()
                        return self.decide(case, "deferred", [err], cand, facts)
                    reasons = [f"reviewer unavailable after {cand['defers']} tries: {err}"]
                else:
                    reasons = self.review_reasons(verdict)
                    fixable = verdict.get("fixable") is True or self.p.lease(case).get("converge")
                    if reasons and fixable and self.cfg["review_fix"].get("cmd") and not rf:
                        self.clean()
                        self.decide(case, "review-fix-started", reasons, cand, facts)
                        out = self.review_fix(case, cand, hand, sha, reasons)
                        if isinstance(out, tuple) and out[0] == "regate":
                            cand["review_fix"] = out[1]
                            core.wj(self.p.candidates / f"{case}.json", cand)
                            return self.land_one(case)
                        if isinstance(out, tuple):
                            cand["next_gate_at"] = max(self.limit_until(), core.now() + 300)
                            core.wj(self.p.candidates / f"{case}.json", cand)
                            return self.decide(case, "deferred", [out[1], "review fix waits; nothing charged"], cand, facts)
                        reasons = out + reasons
        if not reasons and status == "ok":
            return self.land(case, cand, hand, sha, facts)
        self.clean()
        self.git("update-ref", f"refs/audit-kept/{case}-{sha[:12]}", sha)
        lease = self.p.lease(case)
        if status == "conflict" and int(lease.get("requeues") or 0) < int(self.cfg["max_conflict_requeues"]):
            self.archive(case)
            lease.update(state="new", requeues=int(lease.get("requeues") or 0) + 1,
                         last_note="conflict with the landing tip; fresh repair on the updated branch (attempt refunded)")
            self.p.save_lease(case, lease)
            return self.decide(case, "requeued", reasons + ["attempt not charged"], cand, facts)
        hand.setdefault("rejections", []).append({"ts": core.now(), "reasons": reasons[:8], "work_commit": sha})
        core.wj(self.p.handoffs / f"{case}.json", hand)
        self.archive(case)
        state = self.p.charge(case, "rejected: " + "; ".join(reasons)[:300])
        return self.decide(case, "rejected-exhausted" if state == "failing" else "rejected", reasons, cand, facts)

    def commit_landing(self, case: str, sha: str, extra: str) -> str | None:
        msg = f"land audit-fix/{case}\n\nWork-Commit: {sha}\nAudit-Case: {case}\n{extra}\n{GATE_TRAILER}"
        if self.git("commit", "-q", "--no-verify", "--allow-empty", "-m", msg, cwd=self.wt).returncode:
            return None
        return self.publish()

    def land(self, case: str, cand: dict, hand: dict, sha: str, facts: dict) -> str:
        rf = cand.get("review_fix") or {}
        tip = self.commit_landing(case, sha, "Gate-Checks: static+regression+typecheck+boot+related+review"
                                  + (f"\nReview-Fix-Commit: {rf['fix_sha']}" if rf.get("fix_sha") else ""))
        if not tip:
            self.clean()
            cand["next_gate_at"] = core.now()
            core.wj(self.p.candidates / f"{case}.json", cand)
            return self.decide(case, "handed-back", ["the tested change does not apply onto the moved landing tip; "
                                                     "gated again, nothing charged"], cand, facts)
        self.archive(case)
        lease = self.p.lease(case)
        lease.update(state="landed", landed=core.now(), landing_tip=tip, landed_files=facts.get("files") or [])
        self.p.save_lease(case, lease)
        self.track_hotspots(case, cand, lease, facts, tip)
        entry = {"state": "landed", "landed_ts": core.now(), "landing_tip": tip, "work_commit": sha,
                 "landed_files": facts.get("files") or []}
        if hand.get("parent"):
            entry.update(state="covered-by-parent", parent=hand["parent"])
        self.p.set_recheck(case, **entry)
        notes = ["all gates passed"] + (["after one review-fix pass"] if rf else []) + \
            ([f"pre-existing red tests excluded: {facts['preexisting_failures']}"] if any((facts.get("preexisting_failures") or {}).values()) else [])
        return self.decide(case, "landed-after-review-fix" if rf else "landed", notes, cand, facts, tip)

    def track_hotspots(self, case: str, cand: dict, lease: dict, facts: dict, tip: str) -> None:
        """A landed fix counts against its files and concept; a landed consolidation item settles its key. Crossing a threshold
        pauses the key and queues a consolidation item (clean_repair.Hotspots)."""
        hs = self.p.hotspots()
        if cand.get("consolidation_item"):
            hs.settle(cand["consolidation_item"], tip, [x for x in cand.get("left_duplicated") or []])
            self.log(f"{case}: consolidation item {cand['consolidation_item']} landed; hotspot settled")
            return
        for item in hs.record("fix", case, facts.get("files") or [], lease.get("concept")):
            self.log(f"{case}: HOTSPOT {item['key']} paused, consolidation item {item['id']} queued: {item['reason']}")

    def no_change(self, case: str, cand: dict, hand: dict, sha: str, facts: dict) -> str:
        """A test-only commit with a no_change_proof: its tests must pass on the landing tip (else the defect reproduces).
        Then the tests land and the case closes as passed, or inside the loop goes to a browser recheck (rows 55-57)."""
        try:
            self.prep()
            if not self.apply(sha):
                raise Infra("test-only commit conflicts with the landing tip")
            tests = [f for st, f in self.commit_files(sha) if self.is_test(f) and st != "D"]
            pkg = self.package_of(tests[0]) if tests else None
            if not pkg:
                reasons = ["test-only change with no test in a configured package"]
            else:
                mine = [f for f in tests if self.package_of(f) is pkg]
                res = self.run_tests(pkg, mine)
                added = {}
                for f, sign, _, n in self.patch_lines(self.patch(sha)):
                    if sign == "+":
                        added.setdefault(f, set()).add(n)
                changed = self.changed_tests(res, mine, added, facts.get("added_test_titles") or [])
                facts["changed_tests"] = changed
                red = [k for k in changed if res["tests"][k]["status"] == "failed"] + [f for f in res["file_errors"] if f in mine]
                reasons = [] if not red else \
                    ["no product change, and the commit's test fails on the landing tip: the defect reproduces but was "
                     "not fixed: " + "; ".join(k.split(" > ", 1)[-1][:80] for k in red[:3])]
                if not reasons and pkg.get("typecheck"):
                    rc, out = self.run_check(pkg, pkg["typecheck"])
                    if rc in self.cfg["infra_rc"]:
                        raise Infra(f"typecheck did not finish (rc {rc})")
                    reasons = [f"typecheck failed in {pkg['name']}: {out[-200:]}"] if rc else []
        except Infra as exc:
            self.clean()
            return self.park(case, cand, f"infrastructure: {exc}") or "infra-parked"
        if reasons:
            self.clean()
            self.archive(case)
            self.p.charge(case, "rejected: " + reasons[0])
            return self.decide(case, "rejected", reasons, cand, facts)
        tip = self.commit_landing(case, sha, "Gate-Checks: test-only, no product change; tests and typecheck pass on the tip")
        if not tip:
            self.clean()
            return self.decide(case, "handed-back", ["test-only commit did not apply onto the moved tip"], cand, facts)
        self.archive(case)
        lease = self.p.lease(case)
        in_loop = lease.get("converge") or lease.get("final_pass") or lease.get("owner_hands_on")
        why = f"no product change; its tests pass on the landing tip {tip[:12]}"
        # Row 120: passing tests on the tip are not a browser replay; only verbatim-replay evidence closes the case as passed
        replayed = self.p.verify_first({"recheck_evidence": cand.get("recheck_evidence")}, cand.get("turn_dir") or self.p.root,
                                       self.p.handoff(case)) is None
        if in_loop or self.p.cfg["cannot_reproduce"] == "recheck" or not replayed:
            self.p.route_no_change(case, why + ("" if replayed else "; no verbatim-replay evidence, so a browser recheck decides"))
            return self.decide(case, "recheck-without-change", [why], cand, facts, tip)
        self.p.close_cannot_reproduce(case, why, replay_verified=True)
        return self.decide(case, "landed-no-change", [why, "closed as passed: could not reproduce, with verbatim-replay evidence"], cand, facts, tip)

    # ---- slots --------------------------------------------------------------------------------------------
    def cand_packages(self, cand: dict) -> list[str]:
        return sorted({p["path"] for p in (self.package_of(f) for f in cand.get("changed_files") or cand.get("files") or []) if p})

    def is_migration(self, cand: dict) -> bool:
        rx = self.cfg["migrations"].get("path_re")
        return bool(cand.get("needs_migration") or (rx and any(re.search(rx, f) for f in cand.get("changed_files") or [])))

    def slot_record(self, n: int) -> dict | None:
        rec = core.rj(self.slots_dir / f"{n}.json", None)
        if not isinstance(rec, dict):
            return None
        try:
            os.kill(int(rec.get("pid") or 0), 0)
        except (OSError, ValueError):
            return None
        return rec

    def write_slot(self, case: str | None, packages: list[str]) -> None:
        prev = core.rj(self.slots_dir / f"{self.slot}.json", {})
        idle_since = prev.get("idle_since") if case is None and prev.get("case") is None and prev.get("pid") == os.getpid() else core.now()
        core.wj(self.slots_dir / f"{self.slot}.json", {"pid": os.getpid(), "slot": self.slot, "case": case,
                                                         "packages": packages, "ts": core.now(), "idle_since": idle_since})

    def conflicts(self, a: list[str], b: list[str]) -> bool:
        """Two cases run side by side only with known, disjoint, non-shared packages."""
        shared = re.compile(self.cfg["shared_package_re"])
        return not a or not b or bool(set(a) & set(b)) or any(shared.search(x) for x in a + b)

    def claim(self) -> str | None:
        """The next due candidate this slot may take, recorded in gate-slots/<slot>.json under gate-claim.lock."""
        with self.lock("gate-claim.lock"):
            others = [r for n in range(1, int(self.cfg["slots"]) + 1) if n != self.slot for r in [self.slot_record(n)] if r]
            if self.slot > 1:
                reserve = self.p.warming_recheck_reserve_mb()
                if reserve is None or mem_available_mb() < int(self.cfg["extra_slot_min_mem_mb"]) + reserve:
                    return None
                one = self.slot_record(1)
                if one and one.get("case") is None and core.now() - float(one.get("idle_since") or 0) < self.cfg["slot_yield_s"]:
                    return None   # an idle slot 1 takes new work first (slot 1 once starved 35 min behind slot 2)
            for path in sorted(self.p.candidates.glob("*.json"), key=lambda q: q.stat().st_mtime):
                if not self.stream_sweep_admission(path.stem)[0]:
                    continue
                cand = core.rj(path, {})
                if float(cand.get("next_gate_at") or 0) > core.now():
                    continue
                pk = self.cand_packages(cand)
                busy = [o for o in others if o.get("case")]
                if any(o["case"] == path.stem or self.conflicts(o.get("packages") or [], pk) for o in busy):
                    continue
                if self.slot > 1 and (self.is_migration(cand) or not pk
                                      or any(re.search(self.cfg["shared_package_re"], x) for x in pk)):
                    continue   # migrations and shared/unknown packages: slot 1 only
                self.write_slot(path.stem, pk)
                return path.stem
        return None

    def run_slot(self, once: str | None = None) -> int:
        """Drain due candidates on this slot; SIGTERM ends the loop between cases, never inside one (row 78)."""
        def on_term(*_):
            self.stop = True
        signal.signal(signal.SIGTERM, on_term)
        handled = 0
        with self.lock(f"gate-slot-{self.slot}.lock", block=False) as ok:
            if not ok:
                return 0
            self.write_slot(None, [])
            t0 = core.now()
            try:
                while not self.stop and core.now() - t0 < self.cfg["loop_s"]:
                    if (self.sh / "disk-paused").exists() or self.p.pause_file.exists():
                        break
                    case = once if once and handled == 0 else (None if once else self.claim())
                    if not case:
                        break
                    if not self.stream_sweep_admission(case)[0]:
                        break
                    if once:
                        self.write_slot(case, [])
                    try:
                        self.land_one(case)
                    except Exception as exc:  # a gate bug is never the candidate's fault
                        self.clean()
                        cand = core.rj(self.p.candidates / f"{case}.json", None)
                        if isinstance(cand, dict):
                            self.park(case, cand, f"gate raised {type(exc).__name__}: {exc}")
                    finally:
                        handled += 1
                        self.write_slot(None, [])
                        self.t0.pop(case, None)
            finally:
                (self.slots_dir / f"{self.slot}.json").unlink(missing_ok=True)
        return handled


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", default=os.environ.get("AUDIT_RUNNER_ROOT", str(HERE.parent)))
    sub = ap.add_subparsers(dest="cmd", required=True)
    land = sub.add_parser("land")
    land.add_argument("--slot", type=int, default=1)
    land.add_argument("--once")
    kick = sub.add_parser("kick", help="launch the normal supervised gate only for individually admitted due candidates")
    kick.add_argument("--slot", type=int, default=1)
    kick.add_argument("--unit", required=True)
    fl = sub.add_parser("foreign-landings")
    fl.add_argument("--since", required=True)
    rp = sub.add_parser("review-prompt")
    rp.add_argument("case")
    args = ap.parse_args(argv)
    if args.cmd == "land":
        print(f"handled {Gate(args.root, slot=args.slot).run_slot(args.once)} candidate(s)")
    elif args.cmd == "kick":
        import gate_launcher
        print(json.dumps(gate_launcher.launch_due(Gate(args.root, slot=args.slot), args.unit)))
    elif args.cmd == "foreign-landings":
        bad = Gate(args.root).foreign_landings(args.since)
        print("\n".join(bad) or "every landing commit came through the gate")
        return 1 if bad else 0
    else:
        g = Gate(args.root)
        print(g.review_prompt(core.rj(g.p.candidates / f"{args.case}.json", {}), g.p.handoff(args.case), {}, ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
