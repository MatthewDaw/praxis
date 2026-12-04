"""Replay scenarios for clean repair (cleaning as part of audit-and-fix) and the doctor every unattended run gets.
Each runs against fake_project.FakeProject (no real app, laptop, network or model); replay-test.py runs them after the kit's.
Rows: RT:sc_gate_clean_repair, RT:sc_hotspot_trigger, RT:sc_cleanup_lane, RT:sc_doctor_template (incident-ledger rows 134-136)."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def check(cond, msg):
    if not cond:
        raise AssertionError(msg)


def gate(e, fp, slot=1, **cfg):
    lg = e.mod("landing_gate")
    return lg, lg.Gate(fp.root, {**fp.gate_cfg, **cfg}, fp.pipeline_cfg, slot=slot)


def last(e, fp, case):
    return [r for r in e.core.rows(Path(fp.root) / "shared" / "decisions.jsonl") if r["case"] == case][-1]


def test_for(name, needle, src):
    return f'test("renders", "{src}", "export")\ntest("{name}", "{src}", "{needle}")\n'


def big(marker, n):
    return "".join(f"export const line{i} = {i} // {marker}\n" for i in range(n))


def reset_work(fp):
    fp.git("update-ref", "refs/heads/audit-fix-work", fp.git("rev-parse", "audit-fix-landing"))


# ---- the clean-repair gate ----------------------------------------------------------------------------------------
def sc_gate_clean_repair(e):
    """A duplicate-increasing patch is rejected by the debt ratchet; a consolidation patch over the size limit is allowed (its extra
    lines are deleted copies); the same patch without a true declaration is rejected on size; a false declaration is rejected."""
    fp = e.fake()
    (fp.root / "debt.json").write_text(json.dumps({"metrics": {"clones": "grep -rl DUP_BLOCK apps | wc -l"}}))
    _, g = gate(e, fp)
    fix = lambda n: {"apps/web/src/team.js": f"export const save = 'ok{n}'\n",
                     "apps/web/src/team.test.js": test_for(f"saves {n}", f"save = 'ok{n}'", "src/team.js")}
    # 1. a patch that adds a copy of an existing block: the clone metric rises 0 -> 1
    fp.candidate(e.core, "D1", {**fix(1), "apps/web/src/dup.js": "export const d = 1 // DUP_BLOCK\n"})
    g.land_one("D1")
    row = last(e, fp, "D1")
    check(row["decision"] in ("rejected", "rejected-exhausted") and any("debt ratchet increased" in r and "clones" in r for r in row["reasons"]),
          f"a duplicate-increasing patch must be rejected by the ratchet: {row}")
    reset_work(fp)
    # 2. the same fix without the duplicate lands (the base is measured once and cached per sha)
    fp.candidate(e.core, "D2", fix(2))
    check(g.land_one("D2") == "landed", f"clean patch lands: {last(e, fp, 'D2')}")
    check(list((fp.root / "gate-tmp").glob("base-*-debt-metrics.json")), "base metrics cached per sha")
    # 3. seed three copies of one block on the landing tip (120 lines each), then consolidate
    seed = fp.candidate(e.core, "SEED", {f"apps/web/src/copy{c}.js": big("DUP_BLOCK", 120) for c in "ABC"})
    fp.git("update-ref", "refs/heads/audit-fix-landing", seed)
    fp.git("update-ref", "refs/heads/audit-fix-work", seed)
    cons_files = {**fix(3), "apps/web/src/shared.js": big("SHARED", 60)}
    decl = {"concept": "one block", "shared_module": "apps/web/src/shared.js",
            "copies_removed": ["apps/web/src/copyA.js", "apps/web/src/copyB.js"], "callers_migrated": []}
    fp.candidate(e.core, "K0", cons_files, deletes=["apps/web/src/copyA.js", "apps/web/src/copyB.js"])
    g.land_one("K0")
    check(any("scope" in r and "consolidation" in r for r in last(e, fp, "K0")["reasons"]),
          f"over the size limit without a declaration is refused with the way out named: {last(e, fp, 'K0')['reasons']}")
    reset_work(fp)
    # a declaration naming a file that is not in the diff is false
    bad = {**decl, "copies_removed": ["apps/web/src/copyA.js", "apps/web/src/copyZ.js"]}
    fp.candidate(e.core, "K1", cons_files, deletes=["apps/web/src/copyA.js", "apps/web/src/copyB.js"], consolidation=bad)
    g.land_one("K1")
    check(any("declared files are not in the diff" in r for r in last(e, fp, "K1")["reasons"]), f"false declaration: {last(e, fp, 'K1')['reasons']}")
    reset_work(fp)
    fp.candidate(e.core, "K2", cons_files, deletes=["apps/web/src/copyA.js", "apps/web/src/copyB.js"], consolidation=decl)
    out = g.land_one("K2")
    row = last(e, fp, "K2")
    check(out == "landed" and row["changed_lines"] > 150, f"a consolidation over the plain limit lands: {out} {row}")
    try:
        fp.git("cat-file", "-e", "audit-fix-landing:apps/web/src/copyA.js")
        check(False, "the removed copy is still on the landing branch")
    except RuntimeError:
        pass
    # 4. the unit rules
    cr = e.mod("clean_repair")
    plain = cr.size_limit(150, 8, 40, 0, 2, None)
    check(plain["max_lines"] == 150 and not plain["reasons"], "plain limit unchanged")
    big_net = cr.size_limit(150, 8, 900, 10, 2, {"consolidation": decl})
    check(big_net["reasons"] and "scope" in big_net["reasons"][0], "net new logic is still bounded")
    net = cr.size_limit(150, 8, 400, 200, 2, {"consolidation": decl})
    check(any("net new lines" in r for r in net["reasons"]), f"added minus deleted above the plain limit is refused: {net}")


# ---- the hotspot trigger -------------------------------------------------------------------------------------------
def sc_hotspot_trigger(e):
    """Fixes, regressions and collisions are tracked per file and concept; a key over threshold pauses patching there and queues ONE
    consolidation item; the paused case is requeued uncharged; the item runs behind the safety net and settles the key."""
    cr = e.mod("clean_repair")
    from tempfile import mkdtemp
    sh = Path(mkdtemp(dir=e.tmp))
    hs = cr.Hotspots(sh)
    f = "apps/web/src/features/reg/register.tsx"
    check(not hs.record("fix", "A", [f]) and not hs.record("fix", "B", [f]), "two fixes do not pause")
    q = hs.record("fix", "C", [f])
    check(len(q) == 1 and q[0]["key"] == "file:" + f and hs.paused_for([f]), f"the third fix in a file pauses it and queues one item: {q}")
    check(not hs.record("fix", "D", [f]), "a paused key does not queue a second item")
    check(hs.paused_for(["apps/web/src/features/reg/other.tsx"]) is None, "another file of the concept is not paused by one file")
    r = cr.Hotspots(Path(mkdtemp(dir=e.tmp)))
    q = r.record("regression", "R1", ["apps/api/src/routes/teams.ts"])
    check(len(q) == 1 and "regression" in q[0]["reason"], f"one regression pauses a file: {q}")
    c = cr.Hotspots(Path(mkdtemp(dir=e.tmp)), {"fixes_per_file": 99, "fixes_per_concept": 99})
    c.record("fix", "X", ["apps/web/src/features/m/a.ts"])
    c.record("fix", "Y", ["apps/web/src/features/m/a.ts"])
    q = c.record("fix", "Z", ["apps/web/src/features/m/a.ts"])
    check(q and "collisions" in q[0]["reason"], f"two collisions pause a file: {q}")
    item = hs.claim()
    check(item and item["key"] == "file:" + f and hs.state()["keys"]["file:" + f]["state"] == "consolidating", "claim marks it consolidating")
    check(hs.paused_for([f], item=item["id"]) is None and hs.paused_for([f]), "the item itself passes its own pause")
    check(hs.settle(item["id"], "abc123") and hs.paused_for([f]) is None and hs.state()["keys"]["file:" + f]["fixes"] == 0,
          "settling clears the pause and restarts the counters")
    # through the gate: the trigger fires on landing, the paused case is refunded, the item lands behind the safety net
    fp = e.fake()
    fp.pipeline_cfg["clean"] = {"hotspots": {"fixes_per_concept": 3}}
    (fp.root / "pipeline.json").write_text(json.dumps(fp.pipeline_cfg))
    (fp.root / "debt.json").write_text("{}")
    _, g = gate(e, fp)
    new = lambda case, n: fp.candidate(e.core, case, {f"apps/web/src/features/reg/a{n}.js": f"export const a{n} = {n}\n",
                                                      f"apps/web/src/features/reg/a{n}.test.js": test_for(f"a{n}", f"a{n} = {n}", f"src/features/reg/a{n}.js")})
    for n in (1, 2, 3):
        new(f"H{n}", n)
        check(g.land_one(f"H{n}") == "landed", f"H{n}: {last(e, fp, f'H{n}')}")
    p = e.core.Pipeline(fp.root, fp.pipeline_cfg)
    check(p.hotspots().paused_keys() == ["concept:reg"], f"three fixes in one concept pause it: {p.hotspots().paused_keys()}")
    new("H4", 4)
    g.land_one("H4")
    row = last(e, fp, "H4")
    check(row["decision"] == "requeued" and any("hotspot-paused" in r for r in row["reasons"]) and p.lease("H4")["state"] == "new"
          and int(p.lease("H4").get("attempts") or 0) == 0, f"a patch into a paused hotspot is requeued uncharged: {row}")
    item = p.hotspots().claim()
    check(item and item["key"] == "concept:reg", f"the consolidation item was queued: {item}")
    # the item: safety net compares to the base by NEW failures only; this net fails on the candidate (shared.js exists), passes on the base
    sn = {"safety_net": {"cmd": "test ! -f apps/web/src/features/reg/shared.js"}}
    _, g2 = gate(e, fp, **sn)
    decl = {"concept": "registration outcome", "shared_module": "apps/web/src/features/reg/shared.js",
            "copies_removed": ["apps/web/src/features/reg/a1.js"], "callers_migrated": []}
    files = {"apps/web/src/features/reg/shared.js": "export const shared = 1\n",
             "apps/web/src/features/reg/shared.test.js": test_for("shared", "shared = 1", "src/features/reg/shared.js")}
    reset_work(fp)
    fp.candidate(e.core, "CONS", files, deletes=["apps/web/src/features/reg/a1.js", "apps/web/src/features/reg/a1.test.js"], consolidation=decl,
                 consolidation_item=item["id"])
    g2.land_one("CONS")
    row = last(e, fp, "CONS")
    check(row["decision"] in ("rejected", "rejected-exhausted") and any("safety net" in r for r in row["reasons"]),
          f"a NEW safety-net failure rejects the consolidation item: {row}")
    p.save_lease("CONS", {"state": "candidate", "attempts": 0})
    reset_work(fp)
    fp.candidate(e.core, "CONS2", files, deletes=["apps/web/src/features/reg/a1.js", "apps/web/src/features/reg/a1.test.js"], consolidation=decl,
                 consolidation_item=item["id"])
    _, g3 = gate(e, fp, safety_net={"cmd": "test -f apps/web/src/features/reg/shared.js"})
    check(g3.land_one("CONS2") == "landed", f"the item lands with a green safety net: {last(e, fp, 'CONS2')}")
    check(p.hotspots().paused_keys() == [], "the landed consolidation settled the hotspot")
    reset_work(fp)
    new("H4b", 4)
    check(g3.land_one("H4b") == "landed", "the paused case re-runs on top and lands")


# ---- the continuous cleanup lane -----------------------------------------------------------------------------------
def sc_cleanup_lane(e):
    """One low-priority worker, small chunks, risk-tiered gates, base results cached per sha, NEW failures only with known-red
    excluded, an area hard limit, and ratchets that only tighten; the final report fails on any regression since Phase 0."""
    cr, dg = e.mod("clean_repair"), e.mod("debt_guard")
    from tempfile import mkdtemp
    sh = Path(mkdtemp(dir=e.tmp))
    lane = cr.CleanupLane(sh, {"area_hard_limit": 4, "chunk_max_files": 2})
    ranked = {"dead-code": [("src/a.ts", 10), ("src/b.ts", 10), ("src/c.ts", 10)], "clones": [("src/x.ts", 50)]}
    check(lane.next_chunk(ranked, repair_busy=True) is None and lane.next_chunk(ranked, running=1) is None,
          "low priority: nothing starts while repairs need the slot or a cleanup worker already runs")
    ch = lane.next_chunk(ranked, forbidden=[("src/a.ts", "repair")], paused=["src/b"])
    check(ch and ch["area"] == "dead-code" and ch["targets"] == ["src/c.ts"], f"never a path a repair or a hotspot holds: {ch}")
    check(lane.classify(3, 3, False) == "T0-deletion" and lane.classify(1, 3, False) == "T1-mechanical"
          and lane.classify(0, 2, True) == "T2-behavioral", "risk tiers")
    # gates: a deletion needs no browser, a behavioral change does; the base is measured once per sha
    ran = {"n": 0}

    def base():
        ran["n"] += 1
        return {"t1": "passed", "t2": "failed", "t3": "passed"}
    runs = {"typecheck": {"cand": {"tc": "passed"}, "base": lambda: {"tc": "passed"}},
            "related": {"cand": {"t1": "passed", "t2": "failed", "t3": "passed"}, "base": base},
            "safety_net": {"cand": {"t1": "failed"}, "base": base}}
    out = lane.gate("T0-deletion", runs, "sha1")
    check(out["pass"] and "safety_net" in out["skipped"], f"a base-red test is not a new failure, and T0 skips the safety net: {out}")
    out2 = lane.gate("T0-deletion", runs, "sha1")
    check(ran["n"] == 1 and "related" in out2["cached"], f"base cached per sha: {ran} {out2}")
    runs["related"]["cand"] = {"t1": "passed", "t2": "failed", "t3": "failed"}
    out = lane.gate("T1-mechanical", {**runs, "debt": {"cand": {"d": "passed"}, "base": lambda: {"d": "passed"}}}, "sha1")
    check(not out["pass"] and out["new_failures"]["related"] == ["t3"], f"only the NEW failure counts: {out}")
    out = lane.gate("T0-deletion", {"typecheck": {"cand": {}, "base": lambda: {}}, "related": runs["related"]}, "sha2")
    check(not out["pass"], "an empty result never clears a gate")
    check(cr.new_failures({"a": "failed"}, {"a": "failed", "b": "failed"}, ["b"]) == [], "known-red excluded")
    # area hard limit and close reasons
    for i in range(4):
        lane.record(area="dead-code", outcome="landed", gain=5, targets=[f"src/{'abcd'[i]}.ts"])
    check(not lane.area_state("dead-code")["open"] and "hard limit" in lane.area_state("dead-code")["why"], "area hard limit closes the area")
    check(lane.next_chunk(ranked)["area"] == "clones", "the next open area is used")
    lane.record(area="clones", outcome="reverted")
    lane.record(area="clones", outcome="reverted")
    check(lane.area_state("clones")["open"], "two reverts do not close an area")
    lane.record(area="clones", outcome="reverted")
    check("reverted" in lane.area_state("clones")["why"], "three reverts close it: nothing safe left")
    # ratchets tighten and the close reports
    check(dg.tighten({"clones": 10}, {"clones": 7, "dead_code": 3}) == {"clones": 7, "dead_code": 3}
          and dg.tighten({"clones": 7}, {"clones": 9}) == {"clones": 7}, "ratchets only tighten")
    root = Path(mkdtemp(dir=e.tmp))
    (root / "debt.json").write_text(json.dumps({"metrics": {"clones": "echo 5"}}))
    snap = dg.cmd_init(root, root)
    check(snap["metrics"] == {"clones": 5} and dg.close_report(root)["ok"], "phase 0 baseline recorded; the close passes when nothing regressed")
    (root / "debt.json").write_text(json.dumps({"metrics": {"clones": "echo 6"}}))
    rep = dg.close_report(root)
    check(not rep["ok"] and "clones: 5 -> 6" in rep["regressions"][0], f"the close fails on a regression since Phase 0: {rep}")
    # the driver seam: a consolidation item comes first and ignores repair_busy; cleanup chunks wait for a free repair slot
    fp = e.fake()
    pl = e.core.Pipeline(fp.root)
    (fp.root / "shared").mkdir(exist_ok=True)
    (fp.root / "shared/cleanup-ranked.json").write_text(json.dumps(ranked))
    check(cr.plan(fp.root, repair_busy=True) is None, "no cleanup chunk while repairs need the slot")
    w = cr.plan(fp.root)
    check(w["kind"] == "cleanup" and "Risk tier" in w["prompt"] and "{" + "area}" not in w["prompt"], f"cleanup chunk prompt renders: {w and w['kind']}")
    for n in range(3):
        pl.hotspots().record("fix", f"Q{n}", ["apps/web/src/features/zz/a.ts"], None)
    w = cr.plan(fp.root, repair_busy=True)
    check(w and w["kind"] == "consolidation" and "SAFETY NET FIRST" in w["prompt"] and "CLEAN REPAIR" in w["prompt"],
          "a hotspot consolidation item runs before anything else, even while repairs are busy")
    check(dg.parse_number("noise\n{\"count\": 4}\n") == 4 and dg.parse_number("x\n 12 \n") == 12, "metric output parsing")


# ---- Phase 0: debt guards, safety net, lockfile -------------------------------------------------------------------
def sc_phase0_guards_and_safety_net(e):
    """Phase 0 baselines the debt ratchets (and freezes them for the close), generates the safety net from the passed audit scenarios
    (failed ones as fixme, existing specs never overwritten), and refuses a repo whose lockfile cannot install."""
    dg, sg = e.mod("debt_guard"), e.mod("safety_net_gen")
    from tempfile import mkdtemp
    root = Path(mkdtemp(dir=e.tmp))
    tree = root / "repo"
    tree.mkdir()
    (root / "debt.json").write_text(json.dumps({"metrics": {"clones": "echo 7", "type_escapes": "echo 3"}, "lockfile_cmd": "true"}))
    snap = dg.cmd_init(root, tree)
    check(snap["metrics"] == {"clones": 7, "type_escapes": 3} and (tree / "debt/baseline.json").exists()
          and (root / "shared/debt-phase0.json").exists(), "init writes the in-repo baseline and the frozen Phase 0 copy")
    check(dg.main(["check", "--root", str(root), "--tree", str(tree)]) == 0, "unchanged tree passes the ratchet")
    (root / "debt.json").write_text(json.dumps({"metrics": {"clones": "echo 8", "type_escapes": "echo 2"}, "lockfile_cmd": "false"}))
    check(dg.main(["check", "--root", str(root), "--tree", str(tree)]) == 1, "a metric above the baseline fails the check")
    ok, _ = dg.lockfile_sane(dg.config(root), tree)
    check(not ok, "a lockfile that cannot install fails the sanity check")
    check(dg.new_failure_lines(1, "ERR a 1\nERR b 2", 1, "ERR a 5\nERR c 9") == ["ERR c 9"], "check_cmd mode: only NEW failure lines count")
    # the close: blocked until a close report shows no regression since Phase 0, then reported before/after
    fp = e.fake()
    p = e.core.Pipeline(fp.root)
    check(p.debt_blockers() == [], "no Phase 0 debt baseline: the close is not gated on debt")
    e.core.wj(fp.root / "shared/debt-phase0.json", {"metrics": {"clones": 7}})
    check("no close report" in p.debt_blockers()[0], "a Phase 0 baseline without a close report blocks the close")
    e.core.wj(fp.root / "shared/debt-close.json", {"ok": False, "regressions": ["clones: 7 -> 8 (+1)"], "rows": []})
    check("regressed since Phase 0" in p.debt_blockers()[0] and any("debt ratchets" in b for b in p.completion_blockers()), "a regression blocks the close")
    e.core.wj(fp.root / "shared/debt-close.json", {"ok": True, "regressions": [], "rows": [{"metric": "clones", "before": 7, "after": 5, "delta": -2}]})
    check(p.debt_blockers() == [] and "| clones | 7 | 5 | -2 |" in p.final_summary_md(), "a clean close passes and the summary reports before and after")
    out = root / "e2e/safety-net"
    scen = [{"case_id": "REG-01", "area": "registration", "role": "member", "route": "/register", "verdict": "passed", "steps": ["open"], "expected": "ok"},
            {"case_id": "REG-02", "area": "registration", "role": "admin", "route": "/forms", "verdict": "failed", "steps": [], "expected": "x"}]
    first = sg.generate(scen, out, init=True)
    check(first["generated"] == 2 and first["passed_guards"] == 1 and (out / "support/fixtures.ts").exists(), f"specs and kit generated: {first}")
    texts = {p.name: p.read_text() for p in out.rglob("*.spec.ts")}
    check(any("test.fixme(" in t for t in texts.values()) and any(t.count("test(") and "test.fixme" not in t for t in texts.values()),
          "passed cases are guards, failed ones fixme")
    check(sg.generate(scen, out)["kept"] == 2, "a generated spec is owned as code: never overwritten")


# ---- the doctor ----------------------------------------------------------------------------------------------------
def sc_doctor_template(e):
    """The doctor template renders for any project and keeps what the owner asked for: three questions every run, a verdict by
    OUTCOMES, new waste found from first principles (known patterns only calibrate), the safety discipline, top tier, 20 min / 90 min /
    6 GB, a single-doctor lock; af-build, af-clean and af-audit-fix all point at it and install it by default."""
    dk = e.mod("doctor_kit")
    text = dk.render_prompt({"project": "acme storefront audit", "goal": "finish the audit"})
    check("{{" not in text and "MVPVU" not in text.upper() and "mvpvue" not in text, "no placeholder left, no project hard-wired")
    for q in ("## 1. Is it not running?", "## 2. Is it not running as fast as it normally does?", "## 3. Is there a clear source of waste?"):
        check(q in text, f"question missing: {q}")
    check("for every \"yes\" make the fix yourself, fully, in this run" in text, "builds the fix itself, fully")
    check("Judge by OUTCOMES (landed shas, metric deltas, items changing state), never by activity" in text, "outcome rule")
    check("OK only if work landed since the last run, throughput is normal, and you found no clear waste" in text, "what OK means")
    for must in ("Find NEW waste, not only the kinds already seen", "from first principles",
                 "per-turn and per-gate durations", "tokens and cost per landed change",
                 "skipped, cached, shared, batched, parallelized, made cheaper, or done once",
                 "are NOT the list to check; a run that only re-checks them has not answered this question",
                 "append it as a new example line to this list", "AND as a line in `shared/lessons.md`"):
        check(must in text, f"waste wording missing: {must}")
    for pattern in ("base-tree runs re-run for every chunk (cache per sha)", "Gates heavier than the risk", "Tiny chunks", "Serial ordering",
                    "perfection gates", "RAM-backed /tmp junk", "Dev servers where a built app would do", "Retry loops",
                    "Activity-based watchers", "Full node_modules copies", "duplicate media"):
        check(pattern.lower() in text.lower(), f"waste example missing: {pattern}")
    for must in ("STAGING copy", "verified BACKUP", "ATOMIC install", "UNDO", "MEASURE the speed difference", "full authority to edit pipeline code"):
        check(must in text, f"safety discipline missing: {must}")
    custom = dk.render_prompt({"project": "p", "extra_questions": "## 4. Extra\nAsk it.", "never_extra": "Never touch the billing service."})
    check("## 4. Extra" in custom and "Never touch the billing service." in custom, "per-project additions render")
    try:
        dk.render_prompt({}, template=HERE / "doctor.template.sh")   # {{...}} free script renders as itself; a bad key must raise
    except KeyError:
        pass
    script = (HERE / "doctor.template.sh").read_text()
    check('MODEL=${DOCTOR_MODEL:-opus}' in script and "flock -n 9" in script and "SKIPPED: another doctor" in script, "top tier, one doctor at a time")
    check("DOCTOR_TIMEOUT_S:-10500" in script and "doctor.lock" in script, "3 hours of runtime (the next run continues), one lock")
    svc = (HERE / "systemd/PREFIX-doctor.service").read_text()
    tmr = (HERE / "systemd/PREFIX-doctor.timer").read_text()
    check("MemoryMax=6G" in svc and "RuntimeMaxSec=95min" in svc and "OnUnitInactiveSec=20min" in tmr, "6 GB, 95 min unit cap, every 20 min after the last run ends")
    skills = HERE.parents[2]
    for name in ("af-audit-fix", "af-build", "af-clean"):
        md = skills / name / "SKILL.md"
        check(md.exists(), f"{md} missing")
        s = md.read_text()
        check("Doctor (required for every unattended run)" in s or "doctor-required.md" in s, f"{name}/SKILL.md must point at the doctor section")
    # row 140: Make it permanent
    check("## Make it permanent" in text and "Never push: your sandbox has no ssh keys" in text and "What counts as generic" in text and "no project paths, hostnames, names or secrets" in text
          and "FAILS on the old template" in text and "replay-test: PASS" in text and 'praxis: <the sha of your commit on doctor/ports' in text and "nothing generic" in text, "the Make-it-permanent step")
    check("praxis: MISSING" in script and "verdict=FIXED" in script and (HERE / "praxis-sync.template.sh").exists(), "doctor.sh flags a FIXED entry without a praxis line; the sync script ships")
    check((HERE / "systemd/PREFIX-praxis-sync.service").exists() and "OnUnitInactiveSec=30min" in (HERE / "systemd/PREFIX-praxis-sync.timer").read_text()
          and "InaccessiblePaths" not in "\n".join(l for l in (HERE / "systemd/PREFIX-praxis-sync.service").read_text().splitlines() if not l.startswith("#")), "sync unit: every 30 min, keeps ~/.ssh")
    shared = (skills / "af-audit-fix/references/doctor-required.md").read_text()
    check("## Make it permanent" in shared and "praxis-sync" in shared, "doctor-required.md documents Make it permanent and the sync unit")
    check("Doctor (required for every unattended run)" in shared and "install-units.sh" in shared and "NO_DOCTOR" in shared, "the shared doctor section")


def _sh(cmd, cwd=None, env=None):
    return subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True)


def sc_doctor_flags_missing_praxis_line(e):
    """Run the TEMPLATE doctor.sh end to end with a fake `claude`: a FIXED entry without a `praxis:` line gets `praxis: MISSING` appended, one with a line (a sha or
    `nothing generic`) does not, an OK entry needs none, and the rendered prompt the model receives contains the Make-it-permanent step."""
    import os, tempfile
    for case, entry, expect_missing in (("fixed-no-line", "FIXED\n    found: x\n    changed: y\n", True), ("fixed-sha", "FIXED\n    found: x\n    changed: y\n    praxis: abc1234\n", False),
                                        ("fixed-none", "FIXED\n    found: x\n    praxis: nothing generic\n", False), ("ok", "OK\n    found: on pace\n", False)):
        root = Path(tempfile.mkdtemp(prefix=f"dd-{case}-", dir=e.tmp))
        home = root / "home"
        (home / ".local/bin").mkdir(parents=True)
        (root / "shared").mkdir(); (root / "doctor").mkdir()
        (root / "doctor/doctor-prompt.md").write_text(e.mod("doctor_kit").render_prompt({"project": "acme"}))
        (home / ".local/bin/claude").write_text("#!/bin/bash\ncat >\"$FAKE_PROMPT\"\nrid=$(grep -o 'run id: dr-[0-9T]*' \"$FAKE_PROMPT\" | head -1 | cut -d' ' -f3)\n"
                                                  "printf '%s %s verdict=%b' \"$(date +%Y-%m-%dT%H:%M:%S%z)\" \"$rid\" \"$FAKE_ENTRY\" >>\"$DOCTOR_A/doctor/doctor.log\"\n")
        (home / ".local/bin/claude").chmod(0o755)
        env = {**{k: v for k, v in os.environ.items() if not k.startswith(("PRAXIS_", "DOCTOR_", "GIT_"))}, "HOME": str(home), "DOCTOR_A": str(root), "FAKE_ENTRY": entry, "FAKE_PROMPT": str(root / "fake-prompt.txt"), "DOCTOR_TIMEOUT_S": "60"}
        r = _sh(["bash", str(HERE / "doctor.template.sh")], env=env)
        log = (root / "doctor/doctor.log").read_text()
        check(("praxis: MISSING" in log) == expect_missing, f"{case}: praxis line handling wrong:\n{log}\n{r.stderr[-300:]}")
        check("## Make it permanent" in (root / "fake-prompt.txt").read_text(), f"{case}: the doctor was not given the Make-it-permanent step")


def sc_praxis_sync(e):
    """The sync script against a throwaway origin: nothing to push is a no-op; a passing port is pushed as a fast-forward and the live checkout fast-forwarded;
    a failing replay test, a rebase conflict and a dirty doctor worktree push nothing (the first two write a doctor trigger); local edits in the live checkout
    that clash with incoming files stop only that pull; the doctor sandbox's missing ~/.ssh is irrelevant because only this script pushes."""
    import os, tempfile
    root = Path(tempfile.mkdtemp(prefix="ps-", dir=e.tmp))
    g = lambda cwd, *a: _sh(["git", "-C", str(cwd), *a])
    check(g(root, "init", "-q", "--bare", "-b", "main", str(root / "origin.git")).returncode == 0, "bare origin")
    for name in ("seed", "server"):
        _sh(["git", "clone", "-q", str(root / "origin.git"), str(root / name)])
        for kv in (("user.email", "t@example.invalid"), ("user.name", "t")):
            g(root / name, "config", *kv)
    (root / "seed/a.txt").write_text("one\n"); (root / "seed/b.txt").write_text("b\n")
    g(root / "seed", "add", "."); g(root / "seed", "commit", "-qm", "base"); g(root / "seed", "push", "-q", "origin", "HEAD:refs/heads/main")
    g(root / "server", "pull", "-q", "origin", "main")
    _sh(["git", "clone", "-q", str(root / "origin.git"), str(root / "doc")])
    for kv in (("user.email", "t@example.invalid"), ("user.name", "t")):
        g(root / "doc", *("config", *kv))
    g(root / "doc", "checkout", "-q", "-b", "doctor/ports", "origin/main"); g(root / "doc", "branch", "-q", "--set-upstream-to=origin/main")
    run_dir = root / "run"; (run_dir / "shared").mkdir(parents=True); (run_dir / "doctor").mkdir()
    sync = run_dir / "doctor/praxis-sync.sh"
    sync.write_text((HERE / "praxis-sync.template.sh").read_text()); sync.chmod(0o755)
    def go(test="true", **kw):
        # the test may itself run inside a real sync service: never inherit its PRAXIS_*, DOCTOR_* or GIT_* settings
        clean = {k: v for k, v in os.environ.items() if not k.startswith(("PRAXIS_", "DOCTOR_", "GIT_"))}
        env = {**clean, "DOCTOR_A": str(run_dir), "PRAXIS_WORKTREE": str(root / "doc"), "PRAXIS_SERVER": str(root / "server"), "PRAXIS_TEST_CMD": test,
               "PRAXIS_SYNC_LOG": str(run_dir / "doctor/praxis-sync.log"), **kw}
        _sh(["bash", str(sync)], env=env)
        return (run_dir / "doctor/praxis-sync.log").read_text()
    trig = run_dir / "shared/doctor-trigger.json"
    origin_head = lambda: g(root / "origin.git", "rev-parse", "main").stdout.strip()
    # nothing to push
    check("nothing to push" in go(), "no commits is a no-op")
    # a failing replay test pushes nothing and writes a trigger
    (root / "doc/port.txt").write_text("port 1\n"); g(root / "doc", "add", "."); g(root / "doc", "commit", "-qm", "port 1")
    before = origin_head()
    out = go(test="echo 'replay-test: FAIL sc_x: boom'; exit 1")
    check("replay test FAILED" in out and origin_head() == before and trig.exists() and "replay test fails" in trig.read_text(), f"a failing test must block the push and write a trigger: {out}")
    trig.unlink()
    # a dirty worktree is skipped
    (root / "doc/port.txt").write_text("port 1 edited\n")
    check("uncommitted changes" in go() and origin_head() == before, "dirty worktree skipped")
    g(root / "doc", "checkout", "--", "port.txt")
    # a local edit in the live checkout that clashes with the incoming file stops the pull only
    (root / "server/port.txt").write_text("local edit\n")
    out = go()
    check("PUSHED" in out and origin_head() != before and g(root / "origin.git", "log", "--format=%s", "-1", "main").stdout.strip() == "port 1", f"a passing port is pushed: {out}")
    check("NOT updated" in out and (root / "server/port.txt").read_text() == "local edit\n", f"clashing local edit must be skipped and kept: {out}")
    (root / "server/port.txt").unlink()
    # unrelated local edits do not block the fast-forward
    (root / "server/b.txt").write_text("someone else's edit\n")
    (root / "seed").joinpath("c.txt").write_text("c\n"); g(root / "seed", "add", "."); g(root / "seed", "commit", "-qm", "upstream c"); g(root / "seed", "pull", "-q", "--rebase", "origin", "main"); g(root / "seed", "push", "-q", "origin", "HEAD:refs/heads/main")
    out = go()
    check("fast-forwarded" in out and (root / "server/c.txt").exists() and (root / "server/b.txt").read_text() == "someone else's edit\n", f"live checkout must fast-forward around unrelated edits: {out}")
    # rebase conflict: abort, nothing pushed, trigger written
    (root / "doc/a.txt").write_text("doctor version\n"); g(root / "doc", "commit", "-qam", "port 2 touches a.txt")
    (root / "seed/a.txt").write_text("upstream version\n"); g(root / "seed", "commit", "-qam", "upstream a"); g(root / "seed", "push", "-q", "origin", "HEAD:refs/heads/main")
    before = origin_head()
    out = go()
    check("CONFLICT" in out and origin_head() == before and trig.exists() and "conflicts" in trig.read_text()
          and g(root / "doc", "status", "--porcelain").stdout.strip() == "" and "rebase" not in g(root / "doc", "status").stdout.splitlines()[0], f"rebase conflict must abort, push nothing, write a trigger: {out}")
    # never overwrite a trigger already waiting
    trig.write_text('{"kind":"x","reason":"y"}')
    go()
    check(json.loads(trig.read_text())["kind"] == "x", "a pending trigger must not be clobbered")


SCENARIOS = [sc_gate_clean_repair, sc_hotspot_trigger, sc_cleanup_lane, sc_phase0_guards_and_safety_net, sc_doctor_template, sc_doctor_flags_missing_praxis_line, sc_praxis_sync]
