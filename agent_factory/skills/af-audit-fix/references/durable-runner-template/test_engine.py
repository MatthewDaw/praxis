#!/usr/bin/env python3
"""Tests for engine.py (stdlib only; fake Codex and fake Claude in a throwaway root, nothing live is touched).

  python3 test_engine.py        -> "test_engine: PASS n/n" or "FAIL ..." (exit 1)
Covers: Claude passthrough (command unchanged), a Codex turn (flags, tier -> effort, stream-json and json output, claim hook carried), engine-failure
fallback to Claude Sonnet (quota, auth, crash, missing binary, quota after work), no retry for an ordinary failure after work, repeated quota
switching a role back to claude with a doctor trigger, and the apply_patch payload the claim hook must parse."""
import json, os, re, shutil, subprocess, sys, tempfile, traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
ENGINE = HERE / "engine.py"
FAKE_CODEX = r'''#!/usr/bin/env python3
import json, os, sys
mode = os.environ.get("FAKE_CODEX_MODE", "ok")
prompt = sys.stdin.read()
open(os.environ["FAKE_CODEX_LOG"], "a").write(json.dumps({"argv": sys.argv[1:], "prompt": prompt}) + "\n")
print(json.dumps({"type": "thread.started", "thread_id": "t"}))
def item(t, **k): print(json.dumps({"type": "item.completed", "item": dict(id="i", type=t, **k)}))
if mode == "ok":
    item("command_execution", command="echo hi", aggregated_output="hi", exit_code=0, status="completed")
    item("agent_message", text="DONE codex")
    print(json.dumps({"type": "turn.completed", "usage": {"input_tokens": 10, "output_tokens": 2}})); sys.exit(0)
if mode == "quota": print(json.dumps({"type": "turn.failed", "error": {"message": "You have hit your usage limit."}})); sys.exit(1)
if mode == "auth": print(json.dumps({"type": "error", "message": "401 Unauthorized: not logged in"})); sys.exit(1)
if mode == "crash": sys.exit(139)
if mode == "late-error":
    item("command_execution", command="make", aggregated_output="boom", exit_code=2, status="completed")
    print(json.dumps({"type": "turn.failed", "error": {"message": "tool loop aborted"}})); sys.exit(1)
if mode == "quota-late":
    item("file_change", changes=[{"path": "x", "kind": "add"}], status="completed")
    print(json.dumps({"type": "turn.failed", "error": {"message": "rate limit exceeded"}})); sys.exit(1)
'''
FAKE_CLAUDE = r'''#!/usr/bin/env python3
import json, sys
prompt = sys.stdin.read(); a = sys.argv[1:]
model = a[a.index("--model") + 1] if "--model" in a else "?"
print(json.dumps({"type": "system", "subtype": "init"}))
print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "num_turns": 4, "total_cost_usd": 0.01,
                  "result": f"claude ran model={model} args={' '.join(a)} prompt={prompt[:30]!r} note={'Engine note' in prompt}"}))
'''


class Fail(Exception):
    pass


def check(c, msg):
    if not c:
        raise Fail(msg)


def env_for(d, mode, roles):
    for n, body in (("fake-codex", FAKE_CODEX), ("fake-claude", FAKE_CLAUDE)):
        (d / n).write_text(body); (d / n).chmod(0o755)
    (d / "shared").mkdir(exist_ok=True)
    (d / "shared/engine.json").write_text(json.dumps({"roles": roles}))
    return dict(os.environ, ENGINE_A=str(d), ENGINE_CODEX_BIN=str(d / "fake-codex"), FAKE_CODEX_LOG=str(d / "codex.log"), FAKE_CODEX_MODE=mode,
                ENGINE_CODEX_HOME=str(d / "codex-home"), CLAUDE_CODE_OAUTH_TOKEN="")


def run(d, mode, argv, engine="codex", role="audit-writer", roles=None, prompt="the prompt text"):
    env = env_for(d, mode, roles or {"audit-writer": "codex"})
    p = subprocess.run([sys.executable, str(ENGINE), "run", "--role", role, "--engine", engine, "--", str(d / "fake-claude")] + argv,
                       input=prompt, capture_output=True, text=True, env=env, cwd=d, timeout=60)
    return p, [json.loads(l) for l in p.stdout.splitlines() if l.startswith("{")]


def last_call(d):
    return json.loads((d / "codex.log").read_text().splitlines()[-1])


def t_codex_turn_and_passthrough(d):
    sj = ["-p", "--model", "opus", "--output-format", "stream-json", "--verbose", "--tools", "Bash,Read,Write,Edit"]
    p, evs = run(d, "ok", sj)
    check(p.returncode == 0 and evs[0]["type"] == "system" and evs[0]["engine"] == "codex", f"codex turn: rc {p.returncode} {p.stderr[-200:]}")
    res = [e for e in evs if e["type"] == "result"][-1]
    check(res["result"] == "DONE codex" and not res["is_error"] and res["total_cost_usd"] == 0.0 and res["num_turns"] >= 3, f"result {res}")
    a = last_call(d)["argv"]
    check(a[0] == "exec" and "workspace-write" in a and "sandbox_workspace_write.network_access=true" in a and 'approval_policy="never"' in a, f"flags {a}")
    check('model_reasoning_effort="high"' in a, "opus tier must run at high effort")
    check(last_call(d)["prompt"] == "the prompt text", "the prompt must be passed unchanged on stdin")
    p, evs = run(d, "ok", ["-p", "--model", "sonnet", "--output-format", "json", "--tools", ""], role="audit-reviewer")
    a = last_call(d)["argv"]
    check(len(evs) == 1 and "read-only" in a and "sandbox_workspace_write.network_access=true" not in a and 'model_reasoning_effort="medium"' in a, f"reviewer: {p.stdout[:200]} {a}")
    hook = {"hooks": {"PreToolUse": [{"matcher": "Edit|Write", "hooks": [{"type": "command", "command": "python3 /x/claim-hook.py", "timeout": 20}]}]}}
    run(d, "ok", ["-p", "--model", "sonnet", "--output-format", "stream-json", "--settings", json.dumps(hook)])
    a = last_call(d)["argv"]
    check(any(x.startswith("hooks.PreToolUse=") and "apply_patch" in x and "claim-hook.py" in x for x in a), f"hook not carried: {a}")
    n = len((d / "codex.log").read_text().splitlines())
    p, evs = run(d, "ok", ["-p", "--model", "opus", "--output-format", "stream-json"], engine="claude")
    r = [e for e in evs if e["type"] == "result"][-1]["result"]
    check("model=opus" in r and "args=-p --model opus --output-format stream-json" in r and len((d / "codex.log").read_text().splitlines()) == n, f"claude path changed: {r}")


def t_fallback(d):
    argv = ["-p", "--model", "opus", "--output-format", "stream-json"]
    for mode in ("quota", "auth", "crash"):
        p, evs = run(d, mode, argv)
        res = [e for e in evs if e["type"] == "result"][-1]
        check("model=sonnet" in res["result"] and any(e["type"] == "engine_fallback" and e["reason"] == mode for e in evs), f"{mode}: {res['result']} {[e['type'] for e in evs]}")
    log = [json.loads(l) for l in (d / "shared/engine/events.jsonl").read_text().splitlines()]
    check([e["reason"] for e in log if e["kind"] == "fallback"] == ["quota", "auth", "crash"], f"log {log}")
    p, evs = run(d, "quota-late", argv)
    check("model=sonnet" in evs[-1]["result"] and "note=True" in evs[-1]["result"], "quota after work: fallback with the git-status note")
    n = len((d / "codex.log").read_text().splitlines())
    p, evs = run(d, "late-error", argv)
    res = [e for e in evs if e["type"] == "result"][-1]
    check(res["is_error"] and res["engine"] == "codex" and p.returncode == 1 and len((d / "codex.log").read_text().splitlines()) == n + 1, "an ordinary failure after work must not be retried")
    p, evs = run(d, "quota", ["-p", "--model", "sonnet", "--output-format", "json", "--tools", ""], role="audit-reviewer")
    check(len([e for e in evs if e["type"] == "result"]) == 1 and "model=sonnet" in evs[-1]["result"], f"json fallback: {p.stdout[:200]}")
    env = env_for(d, "ok", {"audit-writer": "codex"}); env["ENGINE_CODEX_BIN"] = str(d / "missing")
    p = subprocess.run([sys.executable, str(ENGINE), "run", "--role", "audit-writer", "--engine", "codex", "--", str(d / "fake-claude"), "-p", "--model", "opus"],
                       input="x", capture_output=True, text=True, env=env, cwd=d, timeout=60)
    check("model=sonnet" in p.stdout, f"missing binary: {p.stdout[:200]}")


def t_quota_switch_back(d):
    roles = {"audit-writer": "codex", "campaign-area": "codex"}
    for _ in range(3):
        run(d, "quota", ["-p", "--model", "sonnet", "--output-format", "stream-json"], roles=roles)
    cfg = json.loads((d / "shared/engine.json").read_text())
    check(cfg["roles"]["audit-writer"] == "claude" and cfg["roles"]["campaign-area"] == "codex", f"switch-back: {cfg}")
    trig = json.loads((d / "shared/doctor-trigger.json").read_text())
    check(trig["kind"] == "engine" and "audit-writer" in trig["reason"], f"doctor trigger {trig}")


def t_patch_paths_regex(d):
    # the claim hook lives in the project; this regex is the contract it must implement for Codex apply_patch payloads
    rx = re.compile(r"^\*\*\* (?:Add File|Update File|Delete File|Move to): (.+?)\s*$", re.M)
    patch = "*** Begin Patch\n*** Add File: a/new.ts\n+x\n*** Update File: /abs/b.ts\n*** Move to: c.ts\n*** Delete File: d.ts\n*** End Patch"
    check(rx.findall(patch) == ["a/new.ts", "/abs/b.ts", "c.ts", "d.ts"], "patch path regex")


TESTS = [t_codex_turn_and_passthrough, t_fallback, t_quota_switch_back, t_patch_paths_regex]


def main():
    ok, fails = [], []
    for fn in TESTS:
        d = Path(tempfile.mkdtemp(prefix="engine-test-"))
        try:
            fn(d); ok.append(fn.__name__)
        except Fail as e:
            fails.append(f"{fn.__name__}: {e}")
        except Exception as e:
            fails.append(f"{fn.__name__}: {type(e).__name__}: {e} {traceback.format_exc()[-400:]}")
        finally:
            shutil.rmtree(d, ignore_errors=True)
    if fails:
        print(f"test_engine: FAIL {len(ok)}/{len(TESTS)}; " + " | ".join(fails)); return 1
    print(f"test_engine: PASS {len(ok)}/{len(TESTS)} ({', '.join(x[2:] for x in ok)})"); return 0


if __name__ == "__main__":
    sys.exit(main())
