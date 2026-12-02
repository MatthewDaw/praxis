"""A fake project for testing the runner's reusable pieces with no real app, laptop, network or model.

FakeProject(tmp) builds a runner root with:
  repo/                 a git repo with two packages (apps/web, apps/api); landing and work branches
  stub-bin/stubtest.py  a test runner writing the template's native JSON report. A test line in a *.test.js file
                        reads  test("name", "src/file.js", "needle")  and passes when the source file contains the
                        needle; "FLAKY" fails on its first run only. A source file containing OOM_ME makes the run exit
                        137 (infrastructure), NO_REPORT makes it exit 1 without a report
  stub-bin/stubcheck.py typecheck/boot: fails when a source file contains its marker (TYPE_ERROR / BOOT_FAIL)
  stub-bin/stubmodel.py the reviewer (pops verdicts from stub-state/reviewer-queue.json, default approve, logs every
                        prompt) and the review-fix turn (applies stub-state/fix-queue.json edits in its worktree)
  stub-bin/stubcheck_cases.py  the browser checker: writes verdicts/<case>.json from stub-state/checker.json
                        ({case: "passed"|"failed"|"blocked"|"stall"}), touching progress/<case> while it works
  gate.json, pipeline.json, recheck.json    configs pointing at the stubs
Every command logs its working directory and argv to stub-state/calls.jsonl.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

STUBTEST = r'''
import json, os, re, sys, time
args = sys.argv[1:]
state = os.environ["STUB_STATE"]
i = args.index("--report"); report = args[i + 1]; files = args[:i] + args[i + 2:]
related = "--related" in files
files = [f for f in files if f != "--related"]
open(os.path.join(state, "calls.jsonl"), "a").write(json.dumps({"tool": "test", "cwd": os.getcwd(), "argv": sys.argv[1:]}) + "\n")
src_text = ""
for d, _, names in os.walk("src"):
    for n in names:
        if not n.endswith(".test.js"):
            src_text += open(os.path.join(d, n)).read()
if "OOM_ME" in src_text:
    sys.exit(137)
if "NO_REPORT" in src_text:
    sys.exit(1)
if related:
    files = sorted(os.path.join(d, n) for d, _, ns in os.walk("src") for n in ns if n.endswith(".test.js"))
tests = []
for f in files:
    if not os.path.exists(f):
        continue
    for n, line in enumerate(open(f), 1):
        m = re.match(r'\s*test\("([^"]+)",\s*"([^"]+)",\s*"([^"]*)"\)', line)
        if not m:
            continue
        name, src, needle = m.groups()
        if needle == "FLAKY":
            mark = os.path.join(state, "flaky-" + re.sub(r"\W", "_", f + name))
            ok = os.path.exists(mark)
            open(mark, "w").close()
        else:
            try:
                ok = needle in open(src).read()
            except OSError:
                ok = False
        tests.append({"file": os.path.normpath(f), "name": name, "line": n, "status": "passed" if ok else "failed",
                      "message": "" if ok else f"expected {needle!r} in {src}"})
json.dump({"tests": tests}, open(report, "w"))
time.sleep(float(os.environ.get("STUB_TEST_SLEEP", "0")))
sys.exit(1 if any(t["status"] == "failed" for t in tests) else 0)
'''

STUBCHECK = r'''
import json, os, sys
state = os.environ["STUB_STATE"]; marker = sys.argv[1]
open(os.path.join(state, "calls.jsonl"), "a").write(json.dumps({"tool": "check", "cwd": os.getcwd(), "argv": sys.argv[1:]}) + "\n")
for d, _, names in os.walk("src"):
    for n in names:
        if marker in open(os.path.join(d, n)).read():
            print(f"{os.path.join(d, n)}: {marker}"); sys.exit(2)
'''

STUBMODEL = r'''
import json, os, sys
state = os.environ["STUB_STATE"]; kind = sys.argv[1]
prompt = sys.stdin.read()
open(os.path.join(state, f"{kind}-prompts.jsonl"), "a").write(json.dumps({"cwd": os.getcwd(), "prompt": prompt}) + "\n")
def pop(name, default):
    p = os.path.join(state, name)
    q = json.load(open(p)) if os.path.exists(p) else []
    if not q:
        return default
    item = q.pop(0); json.dump(q, open(p, "w")); return item
if kind == "reviewer":
    v = pop("reviewer-queue.json", {"verdict": "approve", "fixable": False, "reasons": []})
    if v == "LIMIT":
        print("You have hit your usage limit"); sys.exit(1)
    print(json.dumps({"type": "result", "result": json.dumps(v)}))
else:
    for edit in pop("fix-queue.json", []):
        with open(edit["path"], "a") as f:
            f.write(edit["append"])
    print("fixed")
'''

STUBCHECK_CASES = r'''
import json, os, sys, time
state = os.environ["STUB_STATE"]
checks = json.load(open(os.environ["AUDIT_CHECKS_FILE"]))
plan = json.load(open(os.path.join(state, "checker.json"))) if os.path.exists(os.path.join(state, "checker.json")) else {}
out, prog = os.environ["AUDIT_VERDICTS_DIR"], os.environ["AUDIT_PROGRESS_DIR"]
open(os.path.join(state, "calls.jsonl"), "a").write(json.dumps({"tool": "checker", "lane": os.environ.get("AUDIT_LANE"),
    "tip": os.environ.get("AUDIT_TIP"), "cases": [c["case"] for c in checks]}) + "\n")
for c in checks:
    v = plan.get(c["case"], "passed")
    open(os.path.join(state, "checked.jsonl"), "a").write(json.dumps({"case": c["case"], "lane": os.environ.get("AUDIT_LANE"),
        "prompt_has_rules": "Settled-page rule" in c.get("prompt", "")}) + "\n")
    if v == "stall":
        continue
    open(os.path.join(prog, c["case"]), "w").close()
    res = {"role": c.get("role"), "route": c.get("route"), "viewport": c.get("viewport"), "steps": c.get("steps"),
           "expected": c.get("expected"), "actual": "as expected" if v == "passed" else "still broken", "status": v}
    json.dump({"verdict": v, "result": res}, open(os.path.join(out, c["case"] + ".json"), "w"))
if plan.get("__break_stack__"):
    open(os.path.join(state, "stack-broken-" + os.environ["AUDIT_LANE"]), "w").close()
'''

STACK_HOOKS = r'''
stack_app_start() {
  (sleep 600 >/dev/null 2>&1 & echo $! >> "$LANE_DIR/state/pids")
  git -C "$LANE_DIR/target" rev-parse HEAD > "$LANE_DIR/served"
  echo "$PORT_WEB" > "$LANE_DIR/port"
}
stack_health() {
  [ -f "$STUB_STATE/stack-broken-$LANE" ] && return 1
  [ "$(cat "$LANE_DIR/served" 2>/dev/null)" = "$TIP" ] && kill -0 "$(head -1 "$LANE_DIR/state/pids")" 2>/dev/null
}
stack_teardown() { rm -f "$LANE_DIR/served"; }
'''


def sh(*cmd, cwd=None) -> str:
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(f"{' '.join(map(str, cmd))}: {r.stderr[-400:]}")
    return r.stdout.strip()


class FakeProject:
    WEB = {"apps/web/src/team.js": "export const save = 'broken'\n",
           "apps/web/src/team.test.js": 'test("renders", "src/team.js", "export")\n'
                                        'test("old red on the tip", "src/gone.js", "x")\n'}
    API = {"apps/api/src/route.js": "export const route = 'v1'\n",
           "apps/api/src/route.test.js": 'test("route exists", "src/route.js", "route")\n'}

    def __init__(self, tmp, bindir):
        self.root = Path(tmp).resolve()
        self.bindir = Path(bindir).resolve()
        self.repo = self.root / "repo"
        self.state = self.root / "stub-state"
        self.stub = self.root / "stub-bin"
        for d in (self.repo, self.state, self.stub, self.root / "shared"):
            d.mkdir(parents=True, exist_ok=True)
        for name, text in (("stubtest.py", STUBTEST), ("stubcheck.py", STUBCHECK), ("stubmodel.py", STUBMODEL),
                           ("stubcheck_cases.py", STUBCHECK_CASES)):
            (self.stub / name).write_text(text)
        os.environ["STUB_STATE"] = str(self.state)
        os.environ["AUDIT_MEM_AVAILABLE_MB"] = os.environ.get("AUDIT_MEM_AVAILABLE_MB", "20000")
        sh("git", "init", "-q", "-b", "main", str(self.repo))
        for k, v in (("user.name", "fake"), ("user.email", "fake@localhost"), ("commit.gpgsign", "false")):
            sh("git", "-C", str(self.repo), "config", k, v)
        self.write({**self.WEB, **self.API})
        sh("git", "-C", str(self.repo), "add", "-A")
        sh("git", "-C", str(self.repo), "commit", "-q", "-m", "pin")
        sh("git", "-C", str(self.repo), "branch", "audit-fix-landing")
        sh("git", "-C", str(self.repo), "branch", "audit-fix-work")
        self.pin = sh("git", "-C", str(self.repo), "rev-parse", "HEAD")
        py = sys.executable
        test = f"{py} {self.stub}/stubtest.py --report {{report}} {{files}}"
        pkg = lambda name, path: {"name": name, "path": path, "test": test, "related": test + " --related",
                                  "typecheck": f"{py} {self.stub}/stubcheck.py TYPE_ERROR",
                                  "boot": f"{py} {self.stub}/stubcheck.py BOOT_FAIL"}
        self.gate_cfg = {"repo": "repo", "packages": [pkg("web", "apps/web"), pkg("api", "apps/api")],
                         "reviewer": {"cmd": [py, str(self.stub / "stubmodel.py"), "reviewer"], "output": "claude-json",
                                      "timeout_s": 60},
                         "review_fix": {"cmd": [py, str(self.stub / "stubmodel.py"), "fix"], "timeout_s": 60},
                         "check_mem_mb": 0, "extra_slot_min_mem_mb": 0, "mem_wait_s": 1, "slot_yield_s": 0,
                         "migrations": {"path_re": r"/migrations/", "sql_re": r"\.sql$", "test_re": "migrat"}}
        self.pipeline_cfg = {"gate": {"source_re": r"^apps/[^/]+/src/", "max_packages": 2}}
        (self.root / "gate.json").write_text(json.dumps(self.gate_cfg))
        (self.root / "pipeline.json").write_text(json.dumps(self.pipeline_cfg))
        (self.root / "owner-rules.md").write_text("- 2026-01-01 Example: last-write-wins on save.\n")

    def recheck_setup(self, lanes=(1, 2), **extra) -> dict:
        """Lane stacks through lane-stack.sh with stub hooks, the stub checker, units and original verdicts."""
        (self.root / "stack-hooks.sh").write_text(STACK_HOOKS)
        os.environ.update(STACK_HOOKS=str(self.root / "stack-hooks.sh"), STACK_REPO=str(self.repo),
                          AUDIT_RUNNER_ROOT=str(self.root), STACK_START_TIMEOUT="20")
        (self.root / "units.json").write_text(json.dumps({"U1": ["A", "N1", "N2"], "U2": ["B", "N3"], "U3": ["O2", "N1"]}))
        (self.root / "original-verdicts.json").write_text(json.dumps({"N1": "passed", "N2": "passed", "N3": "passed",
                                                                      "A": "failed", "B": "failed", "O2": "failed"}))
        cfg = {"lanes": list(lanes), "stack_cmd": ["bash", str(self.bindir / "lane-stack.sh")],
               "checker_cmd": [sys.executable, str(self.stub / "stubcheck_cases.py")], "tip_cmd": [],
               "units_file": "units.json", "original_verdicts_file": "original-verdicts.json",
               "batch": {"min": 3, "max": 20, "wait_s": 900}, "poll_s": 0.1, "mem_floor_mb": 0, **extra}
        self.pipeline_cfg.update(stall_skip_s=20, window={"min": 2, "max": 20})
        (self.root / "recheck.json").write_text(json.dumps(cfg))
        (self.root / "pipeline.json").write_text(json.dumps(self.pipeline_cfg))
        return cfg

    def plan_checks(self, plan: dict) -> None:
        (self.state / "checker.json").write_text(json.dumps(plan))

    def checked(self) -> list[dict]:
        path = self.state / "checked.jsonl"
        return [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []

    def stop_lanes(self, lanes=(1, 2, 3)) -> None:
        for lane in lanes:
            subprocess.run(["bash", str(self.bindir / "lane-stack.sh"), "stop", str(lane)], capture_output=True)

    def write(self, files: dict, base=None) -> None:
        for rel, text in files.items():
            path = (base or self.repo) / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)

    def git(self, *args) -> str:
        return sh("git", "-C", str(self.repo), *args)

    def handoff_result(self, case: str) -> dict:
        return {"route": "/teams", "role": "admin", "viewport": "1280x720", "expected": f"{case}: the team saves",
                "steps": ["open /teams", "click Save"], "actual": "save fails"}

    def candidate(self, core, case: str, files: dict, deletes=(), declared=None, evidence=True, lease=None, **extra) -> str:
        """A writer's finished attempt: a commit on the work branch, a lease, a handoff and the candidate record."""
        wt = self.root / "writer"
        if not (wt / ".git").exists():
            sh("git", "-C", str(self.repo), "worktree", "add", "-q", str(wt), "audit-fix-work")
        sh("git", "-C", str(wt), "reset", "-q", "--hard", "audit-fix-work")
        self.write(files, wt)
        for rel in deletes:
            sh("git", "-C", str(wt), "rm", "-q", rel)
        sh("git", "-C", str(wt), "add", "-A")
        sh("git", "-C", str(wt), "commit", "-q", "-m", f"audit-fix {case}\n\nAudit-Case: {case}")
        sha = sh("git", "-C", str(wt), "rev-parse", "HEAD")
        p = core.Pipeline(self.root)
        p.save_lease(case, {"state": "candidate", "attempts": 0, **(lease or {})})
        result = self.handoff_result(case)
        core.wj(p.handoffs / f"{case}.json", {"case": {"case_id": case, "result": result}})
        turn = self.root / "turns" / case
        turn.mkdir(parents=True, exist_ok=True)
        (turn / "after.png").write_bytes(b"png")
        ev = {"role": result["role"], "viewport": result["viewport"], "expected": result["expected"], "passed": True,
              "steps": [{"step": s, "observed": "ok"} for s in result["steps"]], "evidence": [str(turn / "after.png")]}
        core.wj(p.candidates / f"{case}.json", {"case": case, "ts": core.now(), "sha": sha, "turn_dir": str(turn),
                                                "changed_files": list(declared if declared is not None else [*files, *deletes]),
                                                "recheck_evidence": ev if evidence else None, **extra})
        return sha

    def calls(self, tool=None) -> list[dict]:
        rows = [json.loads(x) for x in (self.state / "calls.jsonl").read_text().splitlines()] if (self.state / "calls.jsonl").exists() else []
        return [r for r in rows if tool is None or r["tool"] == tool]

    def queue(self, name: str, items: list) -> None:
        (self.state / name).write_text(json.dumps(items))

    def prompts(self, kind: str) -> list[str]:
        path = self.state / f"{kind}-prompts.jsonl"
        return [json.loads(x)["prompt"] for x in path.read_text().splitlines()] if path.exists() else []
