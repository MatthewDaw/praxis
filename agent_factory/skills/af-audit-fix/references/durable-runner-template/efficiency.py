#!/usr/bin/env python3
"""Driver command `efficiency` (row 138): where did a campaign's wall-clock go, and which of it was waste. Template copy of a debt campaign's
debt-campaign/efficiency.py (ported back by the doctor, rows 138-139); the driver wires it as `python3 campaign.py efficiency [--window 6h --window 24h] [--json|--flags-only]` by calling
`efficiency.run(<driver module>, windows, as_json, flags_only)`. The driver module must expose: load_state(), C (campaign dir), LOG (campaign log path),
SH (shared dir), CONCURRENCY, RESERVED_LANES, lane_holders(st). Optional, for QUEUED_SCOPE and ORPHAN_GATE (skipped when absent): overlaps(a, b),
overlap_scope(it, other=None), scope_of(it, other=None), changed_files(branch, other=None), is_ratchet_file(path), capped_gate_jobs(it, turn); the planning-tick log
line QUEUED_SCOPE reads is `plan: <item> waits: files overlap with <holder>` (override with K.PLAN_WAIT_RE). State layout it reads: state["items"][id] with kind, turns[] (n, started, ended, outcome,
result_status, summary, gates, fu_chunk, chunk, dir), chunks[] / fu_chunks[] / open_chunk, plus cleanup-ledger.jsonl, capacity.jsonl (one row per
driver tick: ts, mem, running, ready, waiting), engine/events.jsonl and each turn dir's gate-timings.jsonl (gate_order.py). A turn whose result_status contains
"waiting" (model released while supervised gates run) is a continuation, not a non-landing turn.
(2026-12-03, owner: "make sure the watch dog picks up on ideas like that so that next time I ask there won't be any obvious ways to speed it up").

The doctor reads this every run. Two layers:
  gather(K)    reads the live data (state.json turns and chunks, cleanup-ledger.jsonl, campaign.log, capacity.jsonl, turn-dir gate
               timings, shared/engine/events.jsonl) into plain dicts;
  analyze(...) is pure: per item and per chunk kind it reports turns, minutes, outcome mix, minutes per landing, revert reasons, gate
               ordering, idle capacity, overlap, base-cache hit rate and tokens, and derives FLAG lines, each with a fix category.

FLAG rules (add a rule here whenever the owner or coordinator finds an obvious speed-up this report did not name; that is a doctor failure):
  POST_NATIVE_POSITIVE_VETO normal positive outputs blocked only by global events -> positive-evidence-precedence
  NONLANDING        a kind with >= 3 turns, >= 50% of them not landing                      -> selection | gate | scope
  SLOW_LANDING      minutes per landing > 2x the median kind                                -> scope | gate
  LONG_TURN         average turn > 45 min                                                   -> turn-cap | split
  UNUSED_CAPACITY   slots allowed by memory exceed slots used while work waits               -> concurrency
  GATE_ORDER        an expensive gate ran before a cheap gate that then failed/never ran    -> gate-order
  REPEATED_REVERT   the same revert reason (or cause class) repeats                         -> selection | prompt | infrastructure
  BASE_CACHE        base-cache hit rate < 30% with >= 5 gates                                -> cache
  OVERLAP           concurrent chunks held overlapping files / turns waited on overlap       -> disjoint-targets
  NO_LANDING        work ran for >= 90 min in the window and nothing landed                  -> any (find the cause)
  GATE_SETUP        a gate wrapper failed before any compiler or test ran                    -> infrastructure | command-validation
  GATE_CWD          npm gate ran above its package.json, before execution                  -> command-cwd
  REPLAY_SELECTION  a paired replay omitted required differing test identities               -> selection-preflight
  QUEUED_SCOPE      an overlap wait comes only from future follow-up anchors                 -> active-scope
  ORPHAN_GATE       a capped model released an item while its host gates still run            -> retain-job-ownership
  BROWSER_SERIAL    collected large final suite uses one worker without disjoint shards     -> disjoint-final-lanes
  WORKER_MEMORY_CAP declared cold setup at its finite worker cap with host headroom -> worker-resource-budget
  DEADLOCK          fresh idle planner blocked by parked unresolved dependencies              -> durable-audit-handoff
Each FLAG line: `FLAG <RULE> [<window>] <subject>: <numbers> -> fix: <category>`."""
import collections, json, os, re, statistics, subprocess, sys, time
from pathlib import Path

GATE_TIERS = (("typecheck", re.compile(r"type-?check|\btsc\b", re.I)),
              ("unit", re.compile(r"unit|vitest|jest|related test", re.I)),
              ("debt", re.compile(r"check:debt|debt|lint|ratchet|knip|dead-code|duplicat|overlap", re.I)),
              ("browser", re.compile(r"browser|playwright|e2e|safety.?net|flow spec|lane", re.I)))
TIER_RANK = {"typecheck": 1, "unit": 2, "debt": 3, "lint": 3, "browser": 4}
CAUSES = (("base-red", re.compile(r"base[^.;]{0,80}\b(?:fail|red|broken|unhealthy)|fail(?:ed|s)? (?:identically )?on[^.;]{0,40}\bbase\b|known[- ]red|sentinel", re.I)),
          ("infrastructure", re.compile(r"systemd-run|scope bus|ENOENT|did not become healthy|lane \d+ readiness|memory wire|OOM|timed out|killed", re.I)),
          ("wrong-target", re.compile(r"already follows|zero (?:production )?violations|no safe work|nothing safe|no unit test|no safety-net", re.I)),
          ("lint-limit", re.compile(r"complexity|max-lines|over 15|limit 15", re.I)),
          ("candidate-regression", re.compile(r"candidate[- ]only|new .{0,30}failure|regression|failed on candidate|candidate failed|expected .{0,40}received", re.I)))


def gate_tier(name):
    for tier, rx in GATE_TIERS:
        if rx.search(str(name or "")):
            return tier
    return "debt"


def cause_of(reason):
    for c, rx in CAUSES:
        if rx.search(str(reason or "")):
            return c
    return "other"


def stem(msg):
    s = re.sub(r"[0-9a-f]{7,40}", "#", str(msg).lower())
    s = re.sub(r"\d+", "#", s)
    s = re.sub(r"[^a-z# ]+", " ", s)
    return " ".join(s.split()[:14])


def chunk_kind(item_id, kind, turn):
    if kind == "cleanup":
        return item_id.replace("cleanup-", "")
    if kind == "area":
        return "follow-up" if turn.get("fu_chunk") else "area"
    return kind


def landed(turn):
    return str(turn.get("result_status") or "").lower() == "landed"


def minutes(turn, now):
    return max(0.0, (float(turn.get("ended") or now) - float(turn.get("started") or now)) / 60.0)


def outcome_of(turn):
    if turn.get("outcome") == "running":
        return "running"
    if "waiting" in str(turn.get("result_status") or "").lower():
        return "waiting"   # the model was released while supervised gates run (a continuation follows): neither a landing nor waste
    if landed(turn):
        return "landed"
    rs = str(turn.get("result_status") or "").lower()
    if turn.get("outcome") == "infra":
        return "infra"
    if rs in ("reverted", "skipped"):
        return "reverted"
    if rs == "exhausted":
        return "no-op"
    if turn.get("outcome") in ("failed", "blocked"):
        return "failed"
    return "progress"   # progress / ready: committed work that did not itself land


# ---- gather -------------------------------------------------------------------------------------------------------------------
LOG_TS = re.compile(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[-+]\d{4}) (.*)$")


def parse_ts(s):
    return time.mktime(time.strptime(s[:19], "%Y-%m-%dT%H:%M:%S")) if s else 0.0


def log_lines(path, since):
    out = []
    try:
        with open(path, errors="ignore") as f:
            for line in f:
                m = LOG_TS.match(line.rstrip("\n"))
                if not m:
                    continue
                t = parse_ts(m.group(1))
                if t >= since:
                    out.append((t, m.group(2)))
    except OSError:
        pass
    return out


def read_jsonl(path):
    rows = []
    try:
        with open(path, errors="ignore") as f:
            for line in f:
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    pass
    except OSError:
        pass
    return rows


SETUP_ERROR = re.compile(r"^campaign\.py gate(?: (?:run|begin|end|skip|status))?: error: .+$|^gate: DEBT_TURN_DIR is not set[^\n]*$", re.M)


def setup_errors(tdir, since):
    """Bounded reads of gate diagnostics; never expose raw commands or env dumps.

    One matching log is one failed invocation, even with repeated diagnostics.
    The mtime excludes old failures inside turns continuing into a new window.
    """
    found = []
    for p in sorted(Path(tdir).glob('*.log')):
        try:
            stamp = p.stat().st_mtime
            if stamp < since:
                continue
            with p.open(errors='replace') as f:
                head = f.read(16384)
            if SETUP_ERROR.search(head):
                found.append({'log': str(p), 'ts': stamp})
        except OSError:
            continue
    return found


def cwd_errors(tdir, since):
    """An npm missing-manifest failure is setup waste, not a compiler failure."""
    found = []
    for p in sorted(Path(tdir).glob('*.log')):
        try:
            stamp = p.stat().st_mtime
            if stamp < since:
                continue
            with p.open(errors='replace') as f:
                head = f.read(16384)
            if re.search(r"^npm (?:error|ERR!) .*Could not read package\.json:.*ENOENT", head, re.M) or re.search(r"^gate: npm project cwd has no package\.json:", head, re.M):
                found.append({'log': str(p), 'ts': stamp})
        except OSError:
            continue
    return found


def replay_errors(tdir, since):
    """Comparison receipts are small; raw Playwright reports are never scanned.

    Older receipts lack rerun_coverage_errors: resolved replay cases together
    with pending cases prove the supplied paired run was incomplete.
    """
    found = []
    paths = set(Path(tdir).glob('*.json'))
    for p in sorted(paths):
        try:
            stat = p.stat()
            if stat.st_mtime < since or stat.st_size > 262144:
                continue
            d = json.loads(p.read_text())
            if not isinstance(d, dict):
                continue
            missing = d.get('rerun_coverage_errors')
            if missing is None and any(d.get(k) for k in ('flaky_cleared', 'base_red', 'real_regressions')):
                missing = d.get('needs_rerun')
            if isinstance(missing, list) and missing:
                found.append({'report': str(p), 'ts': stat.st_mtime, 'ids': missing})
        except (OSError, ValueError):
            continue
    return found


PLAN_WAIT_RE = re.compile(r"plan: (\S+) waits: files overlap with (?:running |holding |Mac-held )?(\S+)")


def queued_scope_waits(K, st, logs):
    """Waits at the latest planning tick that exist only because of FUTURE follow-up anchors (current ownership, not historical queue shapes)."""
    need = ("overlaps", "overlap_scope", "is_ratchet_file")
    if not all(hasattr(K, n) for n in need):
        return []
    rx = getattr(K, "PLAN_WAIT_RE", PLAN_WAIT_RE)
    out = []
    recent = max((t for t, msg in logs if msg.startswith("plan:")), default=0)
    for stamp, msg in logs:
        m = rx.search(msg)
        if not m or stamp < recent - 900:
            continue
        a, b = (st["items"].get(i) for i in m.groups())
        if not a or not b or b.get("mac_held") or not K.overlaps(a, b):
            continue
        fa, fb = K.overlap_scope(a, other=b.get("branch")), K.overlap_scope(b, other=a.get("branch"))
        if not any((p.startswith(q) or q.startswith(p)) for p in fa for q in fb if not K.is_ratchet_file(p) and not K.is_ratchet_file(q)):
            out.append({"item": a["id"], "holder": b["id"], "ts": stamp})
    return out


def orphan_gates(K, st):
    """Items requeued after a capped model turn while that turn's supervised host jobs still run (nothing owns them)."""
    if not hasattr(K, "capped_gate_jobs"):
        return []
    out = []
    for it in st["items"].values():
        if it.get("status") in ("pending", "ready") and not it.get("gate_wait") and it.get("turns"):
            last = it["turns"][-1]
            if last.get("capped") and not any(t.get("outcome") == "running" for t in it["turns"]):
                units = K.capped_gate_jobs(it, last)
                if units:
                    out.append({"item": it["id"], "turn": last["n"], "units": units})
    return out


def managed_worker_ooms(K,stamp):
    import worker_memory
    return worker_memory.archived_ooms(K.A,stamp)


def managed_worker_memory(K, stamp):
    import worker_memory
    try:
        import early_audit
        root=Path(getattr(K,'A',K.SH.parent));cfg=early_audit.config(root)
        d=json.loads((K.SH/'early-audit-overlap.json').read_text())
        if d.get('phase')!='active' or d.get('audit_unit')!=cfg['audit_unit']:return []
        early_audit.validate(root,d,source=False)
        host=os.environ.get('AUDIT_HOST_MANAGER','')
        manager=('--machine='+host,) if host else ()
        return worker_memory.collect(root,dict(unit=cfg['audit_unit'],sha=d['sha'],started=d['activated_ts']),stamp,manager)
    except (OSError,ValueError,TypeError,KeyError,subprocess.SubprocessError):return []


def gather(K, since):
    st = K.load_state()
    turns, chunks = [], []
    for it in st["items"].values():
        for t in it.get("turns") or []:
            if float(t.get("ended") or time.time()) >= since:
                tt = dict(t)
                tt.update(item=it["id"], item_kind=it["kind"])
                tdir = Path(t.get("dir") or "")
                tt["timings"] = read_jsonl(tdir / "gate-timings.jsonl") if t.get("dir") else []
                tt["setup_errors"] = setup_errors(tdir, since) if t.get("dir") else []
                tt["cwd_errors"] = cwd_errors(tdir, since) if t.get("dir") else []
                tt["replay_errors"] = replay_errors(tdir, since) if t.get("dir") else []
                turns.append(tt)
        for c in (it.get("chunks") or []):
            chunks.append({**{k: c.get(k) for k in ("n", "opened", "closed", "outcome", "targets", "tier", "reason", "kind")}, "item": it["id"], "ckind": it["id"].replace("cleanup-", "")})
        for c in (it.get("fu_chunks") or []):
            chunks.append({"n": c.get("n"), "opened": None, "closed": None, "outcome": c.get("state"), "targets": c.get("files"), "item": it["id"], "ckind": "follow-up", "reason": c.get("why")})
        oc = it.get("open_chunk")
        if oc:
            chunks.append({"n": oc.get("n"), "opened": oc.get("opened"), "closed": None, "outcome": "open", "targets": oc.get("targets"), "item": it["id"], "ckind": it["id"].replace("cleanup-", "")})
    ledger = [r for r in read_jsonl(K.C / "cleanup-ledger.jsonl") if float(r.get("ts") or 0) >= since]
    logs = log_lines(K.LOG, since - 600)
    capacity = [r for r in read_jsonl(K.C / "capacity.jsonl") if float(r.get("ts") or 0) >= since]
    engine = [r for r in read_jsonl(K.SH / "engine/events.jsonl") if float(r.get("ts") or 0) >= since]
    queued_scope, orphan = queued_scope_waits(K, st, logs), orphan_gates(K, st)
    import writer_preparation,native_positive
    return {"configured_slot_binding": __import__("spare_audit").collect(K.A,since,time.time()) + __import__("spare_audit").fixture_events(K.A,since,time.time()),"heavy_check_pressure": __import__("heavy_check_pressure").collect(Path(os.environ.get("AUDIT_WATCHDOG_LOG",str(K.SH / "watchdog.log"))),since,time.time()),"readiness_divergence": __import__("joint_integration").readiness_divergence(K.A, since, time.time()),"settled_lane_holds": __import__("settled_lane").collect(K.A, since, time.time()),"post_native_positive_vetoes": native_positive.collect(K.A),"worker_ooms":managed_worker_ooms(K,time.time()),"writer_preparation_waits": writer_preparation.waits(K.A, since, time.time()), "worker_memory": managed_worker_memory(K,time.time()), "browser_serial": browser_serial(st, since, time.time()), "campaign_deadlocks": campaign_deadlock(st, time.time()), "orphan_gates": orphan, "queued_scope_waits": queued_scope, "turns": turns, "chunks": chunks, "ledger": ledger, "logs": logs, "capacity": capacity, "engine": engine,
            "conc": list(K.CONCURRENCY), "state_conc": st.get("concurrency"), "lanes": {"reserved": list(K.RESERVED_LANES), "held": sorted(K.lane_holders(st))}}


# ---- analyze ------------------------------------------------------------------------------------------------------------------
def browser_serial(st, since, stamp):
    """A real collected final census with one worker and no disjoint owned driver.
    Reports numbers from collection and existing runner receipts, not guessed savings.
    """
    it=st.get('items',{}).get('final-gate',{}); found=[]
    for turn in reversed(it.get('turns',[])):
        td=Path(turn.get('dir','')); p=td/'browser-list.json'
        if not p.is_file(): continue
        try:
            if p.stat().st_mtime < since: continue
            data=json.loads(p.read_text())
            import final_browser
            ids=final_browser.census(data, data.get('config',{}).get('rootDir'))
            workers=int(data.get('config',{}).get('workers',0))
            plans=[json.loads(q.read_text()) for q in td.glob('*/plan.json')]
            if any(len(plan.get('lanes',{}))>1 for plan in plans): return []
            if workers!=1 or len(ids)<500: return []
            receipts=read_jsonl(td/'gate-timings.jsonl')
            seconds=sum(float(r.get('seconds') or 0) for r in receipts if r.get('tier')=='browser' and not r.get('inherited_from'))
            return [dict(item='final-gate',ts=stamp,cases=len(ids),positive=sum(v=='passed' for v in ids.values()),files=len({t.split('::')[0] for t in ids}),workers=workers,observed_browser_seconds=round(seconds,1),list=str(p))]
        except (OSError,ValueError,TypeError,KeyError): continue
    return found


def campaign_deadlock(st, stamp, freshness=900):
    """A fresh empty planner plus unfinished dependency ownership is deadlock."""
    cap = st.get("concurrency") or {}
    if (not st.get("last_tick") or not 0 <= stamp - float(st["last_tick"]) <= freshness
            or cap.get("ready") != 0 or cap.get("running") != 0
            or (st.get("holds") or {}).get("reasons")):
        return []
    items = st.get("items") or {}
    if any(it.get("gate_wait") or it.get("mac_held") or
           any(t.get("outcome") == "running" for t in it.get("turns", [])) for it in items.values()):
        return []
    rows = []
    for iid, it in items.items():
        if it.get("status") != "pending":
            continue
        blockers = [dep for dep in it.get("deps", []) if dep in items and
                    items[dep].get("status") == "parked" and items[dep].get("unresolved_followups")]
        if blockers:
            rows.append(dict(item=iid, blockers=blockers, ts=st["last_tick"]))
    return rows


def cap_for(conc, mem):
    return next(n for floor, n in conc if mem >= floor)


def analyze(d, window_s, now):
    since = now - window_s
    turns = [t for t in d["turns"] if float(t.get("ended") or now) >= since]
    rep = {"window_h": window_s / 3600.0, "by_item": {}, "by_kind": {}, "flags": [], "notes": []}
    wl = f"{window_s / 3600:g}h"
    flags = rep["flags"]
    rep['heavy_check_pressure']=[r for r in d.get('heavy_check_pressure',[]) if since<=r['ts']<=now]
    if rep['heavy_check_pressure']:
        flags.append(f"FLAG HEAVY_CHECK_PRESSURE [{wl}] repair workers: {len(rep['heavy_check_pressure'])} actual Node memory-guard kills -> fix: shared-heavy-admission (one kernel-owned compiler/unit slot, bounded fail-closed host floor; preserve executed failures and budgets)")
    rep['readiness_divergence']=[r for r in d.get('readiness_divergence',[]) if since<=float(r.get('ts') or 0)<=now]
    for row in rep['readiness_divergence']:
        flags.append(f"FLAG READINESS_DIVERGENCE [{wl}] area {row['area']} source {row['source_sha'][:12]}: authoritative source-ready proof rejected by another readiness predicate -> fix: authoritative-readiness (one exact machine proof at controller and locked lease transfer; retain failures and refuse dirty/live/drifted/missing obligations)")
    rep['configured_slot_binding']=[r for r in d.get('configured_slot_binding',[]) if since<=r.get('ts',0)<=now]
    for row in rep['configured_slot_binding']:
        flags.append(f"FLAG CONFIGURED_SLOT_BINDING [{wl}] lane {row['lane']}: declared owned audit slot refused by retained coordinator/fixture binding -> fix: configured-lane-binding (retain source/tool error/assignment/config proofs; four actual auditors and normal memory/owner/port floors remain mandatory)")
    rep['post_native_positive_vetoes']=[r for r in d.get('post_native_positive_vetoes',[]) if since<=float(r.get('ts') or 0)<=now]
    for row in rep['post_native_positive_vetoes']:
        flags.append(f"FLAG POST_NATIVE_POSITIVE_VETO [{wl}] source {row['source_sha'][:12]}: {row['native_positive_cases']} actual native positive cases vetoed after {row['observed_network_events']} observed global network events -> fix: positive-evidence-precedence (retain reports/events/failed gate; normal positive payload assertions stay positive; quiet proof remains mandatory for failed-assertion attribution and case-specific target-latency review)")
    rep['settled_lane_holds'] = [r for r in d.get('settled_lane_holds',[]) if r.get('verified') is True and since<=r.get('observed_ts',0)<=now]
    for row in rep['settled_lane_holds']:
        flags.append(f"FLAG SETTLED_LANE_HOLD [{wl}] {row['unit']}: complete native shard {row['cases']} identities retained its reservation {row['held_seconds']}s before sealed independent handoff -> fix: settled-shard-release (source/report/producer/model/stack proof and normal locks, preserve live peer collectors and every required final/failure obligation)")
    rep['writer_preparation_waits'] = d.get('writer_preparation_waits', [])
    for row in rep['writer_preparation_waits']:
        flags.append(f"FLAG WRITER_PREPARATION_HOLD [{wl}] case {row['case']}: source-bound accepted failure held {row['waited_s']}s behind occupied verification lane -> fix: source-only-preparation (reserve model/warming memory; retain unverified owned WIP; same attempt/time budget; browser and landing gates remain mandatory)")
    import worker_memory
    rep['worker_ooms']=worker_memory.ooms(d.get('worker_ooms',[]),since,now)
    for row in rep['worker_ooms']:
        flags.append(f"FLAG BROWSER_WORKER_OOM [{wl}] {row['unit']}: exact-source native browser child OOM-killed (observed peak {row.get('memory_peak_mb')}MiB); original failed checkpoint retained -> fix: owned-missing-only-browser-recovery (sealed job/journal/source proof, new registered output, bounded self cap and smaller native batches; unchanged host floor, no foreign action or final closure)")
    rep['dependency_copies']=worker_memory.dependency_copies(d.get('worker_memory',[]),since,now)
    for row in rep['dependency_copies']:
        flags.append(f"FLAG DEPENDENCY_COPY [{wl}] {row['unit']}: full installed dependency copy in source-bound cold setup after {row['elapsed_s']}s -> fix: sparse-hardlinked-preparation (exact installed-lock provenance, sparse project checkout and same-filesystem hardlinks; archive partial setup, no full-copy fallback)")
    rep['worker_memory_caps']=worker_memory.capped(d.get('worker_memory',[]),since,now)
    for row in rep['worker_memory_caps']:
        flags.append(f"FLAG WORKER_MEMORY_CAP [{wl}] {row['unit']}: {row['task']} at {row['memory_current']//2**20}/{row['memory_max']//2**20}MiB after {row['elapsed_s']}s with {row['host_mb']}MiB host available -> fix: worker-resource-budget (preserve source/window/locks and admission floor; bounded owned-unit resource correction, no restart)")
    rep["browser_serial"] = d.get("browser_serial", [])
    for row in rep["browser_serial"]:
        flags.append(f"FLAG BROWSER_SERIAL [{wl}] final-gate: {row['cases']} collected cases/{row['positive']} positive in {row['files']} files, {row['workers']} worker, {row['observed_browser_seconds']}s recorded browser work -> fix: disjoint-final-lanes (same frozen source, independent fixtures, exact union; cheap tiers first)")
    rep["campaign_deadlocks"] = d.get("campaign_deadlocks", [])
    for row in rep["campaign_deadlocks"]:
        flags.append(f"FLAG DEADLOCK [{wl}] item {row['item']}: empty fresh planner while parked unresolved dependencies {', '.join(row['blockers'])} hold required phases -> fix: durable-audit-handoff (export retained families as required audit consolidation; preserve source, receipts and strict completion)")
    setup = {(t['item'], t['n'], e['log']) for t in turns for e in t.get('setup_errors', []) if float(e.get('ts') or 0) >= since}
    rep['gate_setup'] = {'failed_invocations': len(setup), 'turns': sorted({f'{item}#{n}' for item, n, _ in setup})}
    if setup:
        flags.append(f"FLAG GATE_SETUP [{wl}] campaign: {len(setup)} gate wrapper invocation(s) failed before execution in {', '.join(rep['gate_setup']['turns'])} -> fix: infrastructure|command-validation")
    cwd = {(t['item'], t['n'], e['log']) for t in turns for e in t.get('cwd_errors', []) if float(e.get('ts') or 0) >= since}
    rep['gate_cwd'] = {'failed_invocations': len(cwd), 'turns': sorted({f'{item}#{n}' for item, n, _ in cwd})}
    if cwd:
        flags.append(f"FLAG GATE_CWD [{wl}] campaign: {len(cwd)} npm gate invocation(s) ran without package.json in {', '.join(rep['gate_cwd']['turns'])} -> fix: command-cwd (resolve project directory before gate execution)")
    replay = {(t['item'], t['n'], tid) for t in turns for r in t.get('replay_errors', []) if float(r.get('ts') or 0) >= since for tid in r['ids']}
    rep['replay_selection'] = {'missing_identities': len(replay), 'turns': sorted({f'{item}#{n}' for item, n, _ in replay})}
    if replay:
        flags.append(f"FLAG REPLAY_SELECTION [{wl}] campaign: paired reruns omitted {len(replay)} required identities in {', '.join(rep['replay_selection']['turns'])} -> fix: selection-preflight (generated identity selectors and validate --list before browser execution)")

    def bucket():
        return {"turns": 0, "minutes": 0.0, "mix": collections.Counter(), "landed": 0, "reasons": []}

    by_item, by_kind = collections.defaultdict(bucket), collections.defaultdict(bucket)
    for t in turns:
        oc = outcome_of(t)
        for tbl, key in ((by_item, t["item"]), (by_kind, chunk_kind(t["item"], t["item_kind"], t))):
            b = tbl[key]
            b["turns"] += 1
            b["minutes"] += minutes(t, now)
            b["mix"][oc] += 1
            b["landed"] += oc == "landed"
    # A failed attempt appears in BOTH the chunk ledger and its turn. Count
    # canonical chunk outcomes once; retain independent attempts with identical
    # wording and failures that have no chunk ledger entry.
    recorded_chunks = set()
    recorded_turns = set()
    for r in d["ledger"]:
        if float(r.get("ts") or 0) < since:
            continue
        if r.get("outcome") in ("reverted", "abandoned") and r.get("reason"):
            chunk_id = (str(r["item"]).split("/")[0], r.get("n"))
            if chunk_id[1] is not None:
                if chunk_id in recorded_chunks:
                    continue
                recorded_chunks.add(chunk_id)
                candidates = [t for t in turns if (t['item'], t.get('chunk')) == chunk_id
                              and outcome_of(t) in ('failed', 'reverted')
                              and stem(t.get('summary')) == stem(r['reason'])
                              and float(t.get('ended') or now) <= float(r['ts']) + 5]
                if candidates:
                    closing = max(candidates, key=lambda t: (float(t.get('ended') or now), t['n']))
                    recorded_turns.add((closing['item'], closing['n']))
            k = str(r["item"]).split("/")[0].replace("cleanup-", "")
            by_kind[k]["reasons"].append(r["reason"])
            by_item[str(r["item"]).split("/")[0]]["reasons"].append(r["reason"])
    for t in turns:
        if outcome_of(t) in ("failed", "reverted") and t.get("summary"):
            if (t["item"], t["n"]) in recorded_turns:
                continue
            by_item[t["item"]]["reasons"].append(t["summary"])
            by_kind[chunk_kind(t["item"], t["item_kind"], t)]["reasons"].append(t["summary"])
    for tbl, name in ((by_item, "by_item"), (by_kind, "by_kind")):
        for key, b in sorted(tbl.items()):
            n = b["turns"] - b["mix"]["waiting"]   # a turn that only handed its gates to the driver is a continuation, not a non-landing turn
            non = n - b["landed"] - b["mix"]["running"]
            causes = collections.Counter(cause_of(r) for r in b["reasons"])
            stems = collections.Counter(stem(r) for r in b["reasons"])
            rep[name][key] = {"turns": n, "minutes": round(b["minutes"]), "avg_min": round(b["minutes"] / n, 1) if n else 0,
                              "mix": dict(b["mix"]), "landed": b["landed"], "min_per_landing": round(b["minutes"] / b["landed"], 1) if b["landed"] else None,
                              "nonlanding_pct": round(100 * non / max(1, n - b["mix"]["running"])) if n else 0,
                              "revert_or_fail_rate_pct": round(100 * (b["mix"]["reverted"] + b["mix"]["failed"]) / max(1, n)) if n else 0,
                              "top_reasons": [(c, k) for c, k in causes.most_common(3)], "top_stems": [(s, k) for s, k in stems.most_common(2) if k >= 2]}
    # --- flags: per kind and per item
    for tbl_name, tbl in (("kind", rep["by_kind"]), ("item", rep["by_item"])):
        for key, r in tbl.items():
            if tbl_name == "item" and key.startswith("cleanup-"):
                continue   # a cleanup item IS its chunk kind: flagged once, at kind level
            if r["turns"] - r["mix"].get("waiting", 0) >= 3 and r["nonlanding_pct"] >= 50 and r["minutes"] >= 20:
                flags.append(f"FLAG NONLANDING [{wl}] {tbl_name} {key}: {r['nonlanding_pct']}% of {r['turns']} turns did not land ({r['minutes']} min, mix {r['mix']}) "
                             f"-> fix: selection|gate|scope (top causes {r['top_reasons'] or 'none recorded'})")
            if r["turns"] >= 2 and r["avg_min"] > 45:
                flags.append(f"FLAG LONG_TURN [{wl}] {tbl_name} {key}: average turn {r['avg_min']} min over {r['turns']} turns (cap 45) -> fix: turn-cap|split")
            for c, k in r["top_reasons"]:
                if k >= 3:
                    flags.append(f"FLAG REPEATED_REVERT [{wl}] {tbl_name} {key}: cause class '{c}' x{k} -> fix: {'selection' if c in ('wrong-target',) else 'infrastructure' if c in ('infrastructure', 'base-red') else 'prompt'}")
            for s, k in r["top_stems"]:
                flags.append(f"FLAG REPEATED_REVERT [{wl}] {tbl_name} {key}: identical reason x{k}: '{s}' -> fix: selection|prompt")
    per_landing = {k: r["min_per_landing"] for k, r in rep["by_kind"].items() if r["min_per_landing"]}
    if len(per_landing) >= 2:
        med = statistics.median(per_landing.values())
        for k, v in per_landing.items():
            if v > 2 * med:
                flags.append(f"FLAG SLOW_LANDING [{wl}] kind {k}: {v} min per landing vs median {med:g} (>2x) -> fix: scope|gate")
    tot_min = sum(r["minutes"] for r in rep["by_kind"].values())
    tot_land = sum(r["landed"] for r in rep["by_kind"].values())
    rep["total"] = {"turns": len(turns), "minutes": tot_min, "landed": tot_land, "min_per_landing": round(tot_min / tot_land, 1) if tot_land else None}
    if tot_land == 0 and tot_min >= 90:
        flags.append(f"FLAG NO_LANDING [{wl}] campaign: {tot_min} turn minutes in the window, nothing landed -> fix: find the cause (see per-item reasons)")
    # --- gates: order and time to first failure
    gate_rows, order_bad = [], []
    for t in turns:
        gl = [g for g in (t.get("gates") or []) if isinstance(g, dict)]
        tm = t.get("timings") or []
        if tm:
            secs = collections.defaultdict(float)
            fail_at, run0 = None, min(float(x["start"]) for x in tm)
            for x in tm:
                secs[x["tier"]] += float(x.get("seconds") or 0)
                if x.get("rc") not in (0, None) and fail_at is None:
                    fail_at = float(x["start"]) + float(x.get("seconds") or 0) - run0
            total = sum(secs.values())
            gate_rows.append({"turn": f"{t['item']}#{t['n']}", "first_fail_s": round(fail_at) if fail_at is not None else None, "total_s": round(total), "by_tier": {k: round(v) for k, v in secs.items()}})
            # expensive tier started before a cheaper tier and the cheaper one failed afterwards
            for i, x in enumerate(sorted(tm, key=lambda x: x["start"])):
                for y in sorted(tm, key=lambda x: x["start"])[i + 1:]:
                    if TIER_RANK.get(x["tier"], 3) > TIER_RANK.get(y["tier"], 3) and y.get("rc") not in (0, None):
                        order_bad.append(f"{t['item']}#{t['n']}: {x['tier']} ({round(x['seconds'])}s) ran before {y['tier']} which failed")
        elif gl and outcome_of(t) in ("failed", "reverted", "progress"):
            seq = [(gate_tier(g.get("name")), str(g.get("result", "")).lower()) for g in gl]
            for i, (tier, res) in enumerate(seq):
                late = [(t2, r2) for t2, r2 in seq[i + 1:] if TIER_RANK.get(t2, 3) < TIER_RANK.get(tier, 3) and r2 in ("fail", "failed", "skip", "")]
                if tier == "browser" and late:
                    order_bad.append(f"{t['item']}#{t['n']}: browser gate listed before {late[0][0]} ({late[0][1] or 'not run'})")
                    break
    rep["gates"] = {"rows": gate_rows[-8:], "timed_turns": len(gate_rows), "order_violations": order_bad[:8]}
    if order_bad:
        flags.append(f"FLAG GATE_ORDER [{wl}] {len(order_bad)} turn(s) ran an expensive gate before a cheap one that failed or never ran (e.g. {order_bad[0]}) -> fix: gate-order (campaign.py gate)")
    if turns and not gate_rows:
        rep["notes"].append("no turn in this window has gate timings yet (campaign.py gate begin/end, adopted 2026-12-03); GATE_ORDER used the order of result.json gates")
    # --- idle capacity: slots allowed by memory vs slots used, minute by minute, while work waited
    mem_pts = sorted((t, int(m.group(1))) for t, msg in d["logs"] for m in [re.search(r"MemAvailable (\d+) MB", msg)] if m)
    for r in d["capacity"]:
        mem_pts.append((float(r["ts"]), int(r["mem"])))
    mem_pts.sort()
    wait_ts = sorted(t for t, msg in d["logs"] if re.search(r" waits(?: |:)|waits:|waits for", msg) and "turns running" not in msg)
    wait_ts += [float(r["ts"]) for r in d["capacity"] if r.get("waiting")]
    wait_ts.sort()
    idle_wait = idle_total = 0
    used_sum = allowed_sum = n_min = 0
    if mem_pts:
        import bisect
        pts_t = [p[0] for p in mem_pts]
        for k in range(int(since // 60), int(now // 60)):
            tm = k * 60 + 30
            i = bisect.bisect_right(pts_t, tm) - 1
            if i < 0 or tm - pts_t[i] > 900:   # no memory sample within 15 min: unknown
                continue
            allowed = cap_for(d["conc"], mem_pts[i][1])
            used = sum(1 for t in turns if float(t.get("started") or 0) <= tm <= float(t.get("ended") or now))
            n_min += 1
            used_sum += used
            allowed_sum += allowed
            if used < allowed:
                idle_total += 1
                j = bisect.bisect_left(wait_ts, tm - 600)
                if j < len(wait_ts) and wait_ts[j] <= tm + 600:
                    idle_wait += 1
    rep["capacity"] = {"minutes_sampled": n_min, "avg_used": round(used_sum / n_min, 2) if n_min else None, "avg_allowed_by_memory": round(allowed_sum / n_min, 2) if n_min else None,
                       "idle_minutes": idle_total, "idle_while_work_waited": idle_wait, "lanes": d.get("lanes"), "now": d.get("state_conc")}
    if n_min >= 30 and idle_wait >= max(20, 0.2 * n_min):
        flags.append(f"FLAG UNUSED_CAPACITY [{wl}] {idle_wait} of {n_min} sampled minutes had fewer turns running ({rep['capacity']['avg_used']} avg) than memory allowed "
                     f"({rep['capacity']['avg_allowed_by_memory']} avg) while work waited -> fix: concurrency (cap table, per-stack estimate, or the rule that held work back)")
    # --- overlap: chunks that were open at the same time and held the same files; turns that waited on overlap
    ov = []
    ch = [c for c in d["chunks"] if c.get("opened") and c.get("targets")]
    for i, a in enumerate(ch):
        for b in ch[i + 1:]:
            if a["item"] == b["item"]:
                continue
            a0, a1 = float(a["opened"]), float(a.get("closed") or now)
            b0, b1 = float(b["opened"]), float(b.get("closed") or now)
            if min(a1, b1) <= max(a0, b0) or min(a1, b1) < since:
                continue
            fa, fb = [str(x) for x in a["targets"]], [str(x) for x in b["targets"]]
            hit = [p for p in fa for q in fb if p.startswith(q) or q.startswith(p)]
            if hit:
                ov.append(f"{a['item']} c{a['n']} and {b['item']} c{b['n']} both held {hit[0]}")
    pairs = collections.Counter()
    for _, msg in d["logs"]:
        m = re.search(r"plan: (\S+) waits: files overlap with (?:running |holding |Mac-held )?(\S+)", msg)
        if m:
            pairs[f"{m.group(1)} behind {m.group(2)}"] += 1
    waits = sum(pairs.values()) or sum(1 for _, msg in d["logs"] if "files overlap with" in msg)
    rep["overlap"] = {"concurrent_chunks_sharing_files": ov[:8], "turns_waited_on_overlap": waits, "top_waits": pairs.most_common(3)}
    if ov:
        flags.append(f"FLAG OVERLAP [{wl}] {len(ov)} concurrent chunk pair(s) held overlapping files (e.g. {ov[0]}) -> fix: disjoint-targets")
    if waits >= 10:
        flags.append(f"FLAG OVERLAP [{wl}] {waits} planning ticks held ready work back on file overlap (most: {rep['overlap']['top_waits']}) -> fix: disjoint-targets (choose targets that do not collide, or narrow the holder's scope)")
    queued = d.get("queued_scope_waits") or []
    rep["overlap"]["queued_scope_waits"] = queued
    if queued:
        names = sorted({r["item"] + " behind " + r["holder"] for r in queued})
        flags.append(f"FLAG QUEUED_SCOPE [{wl}] campaign: disjoint active chunks blocked by queued follow-up anchors ({', '.join(names)}) -> fix: active-scope (protect active anchors and actual edits; retain queued families)")
    orphan = d.get("orphan_gates") or []
    rep["orphan_gates"] = orphan
    if orphan:
        names = sorted({r["item"] + "#" + str(r["turn"]) for r in orphan})
        flags.append(f"FLAG ORPHAN_GATE [{wl}] campaign: capped model released ownership with live supervised gates ({', '.join(names)}) -> fix: retain-job-ownership (wait for original jobs; validate receipts before continuation)")
    # --- base cache hit rate
    hits = miss = gates = 0
    moved = 0
    for _, msg in d["logs"]:
        m = re.search(r"hit (\d+) miss (\d+) of (\d+) spec file", msg)
        if m:
            hits += int(m.group(1)); miss += int(m.group(2)); gates += 1
        if "base-cache: debt/main moved" in msg:
            moved += 1
    rate = hits / (hits + miss) if hits + miss else None
    rep["base_cache"] = {"gates": gates, "hit_files": hits, "miss_files": miss, "hit_rate_pct": round(100 * rate) if rate is not None else None, "debt_main_moves": moved}
    if gates >= 5 and rate is not None and rate < 0.30:
        flags.append(f"FLAG BASE_CACHE [{wl}] hit rate {round(100 * rate)}% over {gates} gates ({hits} hit / {miss} miss; debt/main moved {moved}x, each move voids the exact-sha keys) -> fix: cache "
                     f"(key on per-file content fingerprint instead of main sha, or run one shared base run per main sha for the union of spec files)")
    # --- tokens by role per landed change
    role_of = {"area": "campaign-area", "follow-up": "campaign-area", "dead-code": "campaign-cleanup", "clones": "campaign-cleanup", "structure": "campaign-cleanup", "conventions": "campaign-cleanup"}
    landings = collections.Counter()
    for k, r in rep["by_kind"].items():
        landings[role_of.get(k, "campaign-gate")] += r["landed"]
    tok = collections.defaultdict(lambda: [0, 0, 0, 0])
    for e in d["engine"]:
        u = e.get("usage") or {}
        a = tok[e.get("role") or "?"]
        a[0] += int(u.get("input_tokens") or 0) - int(u.get("cached_input_tokens") or 0)
        a[1] += int(u.get("cached_input_tokens") or 0)
        a[2] += int(u.get("output_tokens") or 0)
        a[3] += 1
    rep["tokens"] = {role: {"calls": a[3], "fresh_input": a[0], "cached_input": a[1], "output": a[2], "landed": landings.get(role, 0),
                            "fresh_plus_output_per_landing": round((a[0] + a[2]) / landings[role]) if landings.get(role) else None} for role, a in sorted(tok.items())}
    return rep


def render(rep):
    L = [f"== efficiency, last {rep['window_h']:g} h: {rep['total']['turns']} turns, {round(rep['total']['minutes'])} min, {rep['total']['landed']} landed"
         f" ({rep['total']['min_per_landing']} min per landing) =="]
    for title, tbl in (("per item", rep["by_item"]), ("per chunk kind", rep["by_kind"])):
        L.append(f"-- {title} --")
        L.append(f"{'':26}{'turns':>6}{'min':>6}{'avg':>6}{'landed':>7}{'min/land':>9}{'nonland%':>9}  outcome mix | top causes")
        for k, r in tbl.items():
            L.append(f"{k:26}{r['turns']:>6}{r['minutes']:>6}{r['avg_min']:>6}{r['landed']:>7}{str(r['min_per_landing']):>9}{r['nonlanding_pct']:>8}%  {r['mix']} | {r['top_reasons']}")
    g = rep["gates"]
    L.append(f"-- gates: {g['timed_turns']} turn(s) with timings; order violations {len(g['order_violations'])} --")
    for r in g["rows"]:
        L.append(f"   {r['turn']}: first failure at {r['first_fail_s']}s of {r['total_s']}s gate time {r['by_tier']}")
    for v in g["order_violations"][:4]:
        L.append(f"   ORDER {v}")
    c = rep["capacity"]
    L.append(f"-- capacity: avg {c['avg_used']} turns running vs {c['avg_allowed_by_memory']} allowed by memory over {c['minutes_sampled']} sampled min; {c['idle_while_work_waited']} idle min with work waiting; lanes {c['lanes']}; now {c['now']} --")
    o = rep["overlap"]
    L.append(f"-- overlap: {len(o['concurrent_chunks_sharing_files'])} concurrent chunk pair(s) sharing files; {o['turns_waited_on_overlap']} ticks held on overlap {o.get('top_waits') or ''} --")
    b = rep["base_cache"]
    L.append(f"-- base cache: {b['gates']} gates, hit rate {b['hit_rate_pct']}% ({b['hit_files']} hit / {b['miss_files']} miss files), debt/main moved {b['debt_main_moves']}x --")
    L.append("-- tokens by role (fresh = input minus cached) --")
    for role, t in rep["tokens"].items():
        L.append(f"   {role}: {t['calls']} calls, fresh in {t['fresh_input']:,}, cached {t['cached_input']:,}, out {t['output']:,}, landed {t['landed']}, fresh+out per landing {t['fresh_plus_output_per_landing']}")
    for n in rep["notes"]:
        L.append(f"note: {n}")
    L.extend(rep["flags"] or [f"(no flags in the {rep['window_h']:g} h window)"])
    return "\n".join(L)


def parse_window(s):
    m = re.fullmatch(r"(\d+(?:\.\d+)?)([hm]?)", str(s))
    if not m:
        raise ValueError(f"window {s!r}: use 6h, 24h or 90m")
    return float(m.group(1)) * (60 if m.group(2) == "m" else 3600)


def run(K, windows=("6h", "24h"), as_json=False, flags_only=False):
    now = time.time()
    reps = []
    for w in windows:
        secs = parse_window(w)
        reps.append(analyze(gather(K, now - secs), secs, now))
    if as_json:
        print(json.dumps(reps, indent=1, default=list))
    elif flags_only:
        for r in reps:
            for f in r["flags"]:
                print(f)
    else:
        for r in reps:
            print(render(r))
            print()
    try:
        flat = [f for r in reps for f in r["flags"]]
        (K.C / "efficiency-last.json").write_text(json.dumps({"ts": now, "flags": flat}, indent=1))
    except OSError:
        pass
    return 0
