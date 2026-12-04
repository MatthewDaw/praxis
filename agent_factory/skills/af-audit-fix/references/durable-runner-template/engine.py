#!/usr/bin/env python3
"""TEMPLATE engine.py (generic copy of the MVPVU runner's bin/engine.py; set ENGINE_A or keep it in <run dir>/bin/): per-role choice between Claude and Codex for every model turn of the MVPVU debt campaign and audit (stdlib only).

The choice lives in ONE file, shared/engine.json (roles -> "claude" | "codex"); a missing or unreadable file means Claude everywhere (the old behaviour).

  engine.py resolve ROLE                    print "claude" or "codex" (what a launcher should use right now)
  engine.py run --role ROLE [--engine E] -- CLAUDE_ARGV...
        A drop-in for the `claude -p ...` command line the launchers already build. With E = claude it execs that command UNCHANGED.
        With E = codex it runs the same prompt (stdin) through `codex exec` with the equivalent permissions and prints Claude-compatible
        output (stream-json or json) so every existing parser keeps working. A Codex turn that fails for an ENGINE reason (auth, quota, model
        unavailable, crash before any work) is retried ONCE on Claude Sonnet and logged to shared/engine/events.jsonl.
  engine.py reconcile                       repeated Codex quota failures for a role switch that role back to Claude in engine.json and leave a
                                            doctor trigger (run on the host: wrapper, campaign tick, doctor start)
  engine.py status                          roles, engines, last events

Codex permissions (the same trust model as Claude's --dangerously-skip-permissions inside the launcher's systemd unit): sandbox workspace-write
with network allowed, approvals never, extra writable roots for the turn's directories and every .git directory of the tree (workspace-write
otherwise makes .git read-only and nothing could commit). A turn that Claude ran with `--tools ""` (the reviewer) gets sandbox read-only, no network.
A repair turn's PreToolUse claim hook (Claude --settings) becomes a Codex PreToolUse hook on apply_patch, enforced by the same claim-hook.py."""
import fcntl, json, os, re, shutil, signal, subprocess, sys, time
from pathlib import Path

A = Path(os.environ.get("ENGINE_A") or Path(__file__).resolve().parent.parent)
SH = A / "shared"
CFG_FILE = Path(os.environ.get("ENGINE_CONFIG") or SH / "engine.json")
ENGINE_DIR = Path(os.environ.get("ENGINE_DIR") or SH / "engine")
EVENTS = ENGINE_DIR / "events.jsonl"
CODEX_BIN = os.environ.get("ENGINE_CODEX_BIN") or shutil.which("codex") or str(Path.home() / ".local/bin/codex")
CODEX_HOME = os.environ.get("ENGINE_CODEX_HOME") or os.environ.get("CODEX_HOME") or str(Path.home() / ".codex")
# the codex launcher is a node script inside an npm package: a ProtectHome=tmpfs sandbox must bind that package read-only
_pkg = Path(os.path.realpath(CODEX_BIN)).parent.parent if os.path.exists(CODEX_BIN) else None
CODEX_LIB = os.environ.get("ENGINE_CODEX_LIB") or (str(_pkg.parent) if _pkg and _pkg.parent.name.startswith("@") else str(_pkg or ""))
DOCTOR_TRIGGER = SH / "doctor-trigger.json"

# Role names are the project's: list every launcher role here and in engine.json (a role not listed runs on Claude).
ROLES = ("campaign-area", "campaign-cleanup", "campaign-gate", "audit-writer", "audit-hands-on", "audit-reviewer", "audit-checker", "doctor")
ENGINES = ("claude", "codex")
DEFAULT_CFG = {
    "roles": {r: "claude" for r in ROLES},
    # Claude tier (what the launchers already pass as --model) -> Codex model + reasoning effort. PROBE which models the login can use before
    # naming one (`echo OK | codex exec --ignore-user-config -m MODEL --ephemeral -`): a listed model can still be refused for the account.
    # Escalation: the Opus tier -> the same model at high reasoning effort.
    "codex": {"sonnet": {"model": "gpt-6.1-sol", "effort": "medium"}, "opus": {"model": "gpt-6.1-sol", "effort": "high"},
              "haiku": {"model": "gpt-6.1-terra", "effort": "low"}},
    "fallback": {"claude_model": "sonnet"},
    "quota": {"threshold": 3, "window_s": 1800},
}
SECRET_RE = re.compile(r"(sk-[A-Za-z0-9_-]{16,}|(?i:bearer|token|secret|password|passwd|authorization|api[_-]?key)([\"'=: ]+)[A-Za-z0-9._~+/=-]{12,})")
AUTH_RE = re.compile(r"unauthori[sz]ed|\b401\b|\b403\b|not logged in|log ?in|sign ?in|authenticat|invalid[_ ]token|token (?:expired|revoked)|refresh token|access token", re.I)
QUOTA_RE = re.compile(r"usage limit|hit your (?:usage )?limit|limit reached|rate.?limit|too many requests|\b429\b|quota|insufficient|credits?|exceeded|try again (?:later|in)|capacity|overloaded|\b5\d\d\b", re.I)
MODEL_RE = re.compile(r"model_not_found|not supported when using codex|model .{0,40}not (?:found|available|supported)|unknown model", re.I)


def now():
    return time.time()


def load_cfg():
    cfg = json.loads(json.dumps(DEFAULT_CFG))
    try:   # inside a sandboxed launcher shared/ is not mounted: the host left a snapshot in the (mounted) engine dir
        user = json.loads((CFG_FILE if CFG_FILE.exists() else ENGINE_DIR / "config.snapshot.json").read_text())
    except (OSError, ValueError):
        return cfg
    if not isinstance(user, dict):
        return cfg
    roles = user.get("roles") if isinstance(user.get("roles"), dict) else {}
    cfg["roles"].update({k: v for k, v in roles.items() if v in ENGINES})
    for k in ("codex", "fallback", "quota"):
        if isinstance(user.get(k), dict):
            for kk, vv in user[k].items():
                if isinstance(vv, dict) and isinstance(cfg[k].get(kk), dict):
                    cfg[k][kk].update(vv)
                else:
                    cfg[k][kk] = vv
    return cfg


def engine_for(role):
    """'claude' or 'codex' for a role right now. Unknown role or unreadable config: claude."""
    return load_cfg()["roles"].get(role, "claude")


def codex_spec(tier, cfg=None):
    cfg = cfg or load_cfg()
    t = tier if tier in cfg["codex"] else "sonnet"
    return dict(cfg["codex"][t])


def wrap(role, engine):
    """The command prefix a launcher puts in front of its `claude -p ...` command: nothing for Claude (the launch stays byte-for-byte the old one),
    this wrapper for Codex."""
    return [] if engine != "codex" else ["/usr/bin/python3", str(A / "bin" / "engine.py"), "run", "--role", role, "--engine", "codex", "--"]


def sandbox_binds(roles):
    """(read-only paths, read-write paths) a launcher with ProtectHome=tmpfs must add when any of `roles` runs on Codex: the wrapper (bin/), the
    Codex node package, the Codex login directory (auth is read and refreshed IN PLACE; never copied) and the engine log directory, which also
    gets a snapshot of engine.json (shared/ is not mounted in those sandboxes)."""
    if not any(engine_for(r) == "codex" for r in roles):
        return [], []
    ENGINE_DIR.mkdir(parents=True, exist_ok=True)
    try:
        shutil.copyfile(CFG_FILE, ENGINE_DIR / "config.snapshot.json")
    except OSError:
        pass
    return [str(A / "bin"), CODEX_LIB], [CODEX_HOME, str(ENGINE_DIR)]


def log_event(row):
    row = dict(row, ts=now())
    try:
        ENGINE_DIR.mkdir(parents=True, exist_ok=True)
        with EVENTS.open("a") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            f.write(json.dumps(row, separators=(",", ":")) + "\n")
    except OSError:
        print("engine: " + json.dumps(row), file=sys.stderr)


def read_events(since=0):
    out = []
    try:
        for l in EVENTS.read_text(errors="ignore").splitlines():
            try:
                e = json.loads(l)
            except ValueError:
                continue
            if e.get("ts", 0) >= since:
                out.append(e)
    except OSError:
        pass
    return out


def reconcile(t=None):
    """Repeated Codex QUOTA failures for one role switch that role back to Claude (engine.json, atomic) and leave a doctor trigger. Returns the roles switched."""
    t = t or now()
    cfg = load_cfg()
    q = cfg["quota"]
    if not CFG_FILE.exists():
        return []
    switched = []
    evs = read_events(t - float(q["window_s"]))
    for role, eng in cfg["roles"].items():
        if eng != "codex":
            continue
        last_switch = max([e["ts"] for e in evs if e.get("kind") == "switch" and e.get("role") == role] or [0])
        hits = [e for e in evs if e.get("kind") == "fallback" and e.get("role") == role and e.get("reason") == "quota" and e["ts"] > last_switch]
        if len(hits) >= int(q["threshold"]):
            switched.append(role)
    if not switched:
        return []
    try:
        cur = json.loads(CFG_FILE.read_text())
    except (OSError, ValueError):
        cur = {}
    cur.setdefault("roles", {})
    for r in switched:
        cur["roles"][r] = "claude"
    tmp = CFG_FILE.with_name(CFG_FILE.name + f".tmp{os.getpid()}")
    tmp.write_text(json.dumps(cur, indent=1) + "\n")
    os.replace(tmp, CFG_FILE)
    for r in switched:
        log_event({"kind": "switch", "role": r, "to": "claude", "why": f"{q['threshold']} Codex quota failures in {int(q['window_s'] // 60)} min"})
    try:
        trig = {"kind": "engine", "reason": f"Codex quota failed repeatedly; role(s) {', '.join(switched)} switched back to Claude in shared/engine.json. "
                                            "When Codex quota is back, set them to codex again there."}
        if not DOCTOR_TRIGGER.exists():
            DOCTOR_TRIGGER.write_text(json.dumps(trig))
    except OSError:
        pass
    return switched


# ---- Claude command line -> what Codex needs ----------------------------------------------------------------------------------------
def parse_claude_argv(argv):
    d = {"bin": argv[0], "model": "sonnet", "fmt": "text", "tools": None, "settings": None}
    i = 1
    while i < len(argv):
        a = argv[i]
        if a == "--model" and i + 1 < len(argv):
            d["model"] = argv[i + 1]; i += 1
        elif a == "--output-format" and i + 1 < len(argv):
            d["fmt"] = argv[i + 1]; i += 1
        elif a == "--tools" and i + 1 < len(argv):
            d["tools"] = argv[i + 1]; i += 1
        elif a == "--settings" and i + 1 < len(argv):
            d["settings"] = argv[i + 1]; i += 1
        i += 1
    return d


def hook_command(settings):
    try:
        s = json.loads(settings) if settings else {}
        return s["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
    except (KeyError, IndexError, TypeError, ValueError):
        return None


def with_model(argv, model):
    out, i = list(argv), 0
    while i < len(out):
        if out[i] == "--model" and i + 1 < len(out):
            out[i + 1] = model
            return out
        i += 1
    return out[:1] + ["--model", model] + out[1:]


def add_dirs(cwd):
    """Writable roots beyond the working directory: the turn's own dirs, tool caches, and EVERY .git (workspace-write makes .git read-only)."""
    env = os.environ
    source_ro = [Path(p).resolve() for p in env.get("AUDIT_SOURCE_READ_ONLY_PATHS", "").split(os.pathsep) if p]
    cand = [env.get(k) for k in ("AUDIT_TURN_DIR", "AUDIT_WT", "AUDIT_EVIDENCE_DIR", "AUDIT_CLAIMS_DIR", "AUDIT_TSC_SLOTS", "TMPDIR", "DEBT_TURN_DIR")]
    if env.get("AUDIT_TURN_DIR"):   # sandboxed launcher: HOME is the lane's private writable home
        cand.append(env.get("HOME"))
    home = Path.home() if not env.get("AUDIT_TURN_DIR") else Path(env.get("HOME", "/"))
    cand += [str(home / ".npm"), str(home / ".cache")]
    for v in (env.get("ENGINE_ADD_DIRS") or "").split(":"):
        cand.append(v)
    gits = []
    # An explicitly writable worktree may be nested anywhere outside cwd/AUDIT_WT.
    # Its gitlink is a file; grant the real common and per-worktree admin directories.
    git_bases = {str(cwd), env.get("AUDIT_WT") or ""}
    git_bases.update(str(d) for d in cand if d and Path(d).is_dir() and (Path(d) / ".git").exists())
    for base in sorted(git_bases):
        if not base:
            continue
        r = subprocess.run(["git", "-C", base, "rev-parse", "--git-common-dir", "--git-dir"], capture_output=True, text=True)
        for line in r.stdout.split():
            gits.append(str((Path(base) / line).resolve()))
        if Path(base).is_dir() and Path(base) == A:   # the campaign's cwd is the run root: every tree below it
            for g in list(A.glob("*/.git")) + list(A.glob("*/*/.git")) + [A / "repo.git"]:
                if g.is_dir():   # a worktree's .git is a FILE (gitlink): its real dir is under repo.git, which is listed; a file cannot be a writable root
                    gits.append(str(g.resolve()))
    out, seen = [], set()
    for d in cand + gits:
        if d and any(Path(d).resolve().is_relative_to(p) for p in source_ro):
            continue  # Source and Git mounts are OS read-only; never ask Codex to create writable metadata there.
        if d and d not in seen and Path(d).is_dir() and Path(d).resolve() != Path(cwd).resolve():
            seen.add(d); out.append(d)
    return out


def codex_argv(spec, cwd, read_only, hook_cmd, dirs):
    a = [CODEX_BIN, "exec", "--ignore-user-config", "-m", spec["model"], "-c", f'model_reasoning_effort="{spec["effort"]}"', "-c", 'approval_policy="never"']
    if read_only:
        a += ["-s", "read-only"]
    else:
        a += ["-s", "workspace-write", "-c", "sandbox_workspace_write.network_access=true"]
        for d in dirs:
            a += ["--add-dir", d]
    if hook_cmd:
        a += ["--enable", "hooks", "--dangerously-bypass-hook-trust", "-c",
              "hooks.PreToolUse=[{matcher=\"apply_patch\",hooks=[{type=\"command\",command=" + json.dumps(hook_cmd) + ",timeout=20}]}]"]
    return a + ["--skip-git-repo-check", "--ephemeral", "--json", "-C", str(cwd), "-"]


def redact(s):
    s = SECRET_RE.sub("[redacted]", s)
    tok = os.environ.get("CLAUDE_CODE_OAUTH_TOKEN")
    return s.replace(tok, "[redacted]") if tok else s


# ---- running Codex and translating its events ---------------------------------------------------------------------------------------
class Out:
    def __init__(self, fmt):
        self.fmt, self.lines = fmt, []

    def emit(self, obj):
        line = redact(json.dumps(obj, separators=(",", ":")))
        if self.fmt == "stream-json":
            sys.stdout.write(line + "\n"); sys.stdout.flush()
        else:
            self.lines.append(line)


def run_codex(argv, prompt, out, spec, role, t0):
    """Run one Codex turn. Returns a dict: ok, text, kind (None | auth | quota | model | crash | error), work (items done), usage, err."""
    out.emit({"type": "system", "subtype": "init", "engine": "codex", "model": spec["model"], "effort": spec["effort"], "role": role})
    env = dict(os.environ, CODEX_HOME=CODEX_HOME, HOME=os.environ.get("HOME", "/home/mattd"))
    env.pop("CLAUDE_CODE_OAUTH_TOKEN", None)
    try:
        p = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env, start_new_session=True)
    except OSError as e:
        return {"ok": False, "text": "", "kind": "crash", "work": 0, "usage": {}, "err": f"could not start codex: {e}", "completed": False, "rc": 127}

    def stop(sig, _frm):
        try:
            os.killpg(p.pid, signal.SIGTERM)
        except OSError:
            pass
        raise SystemExit(128 + sig)
    signal.signal(signal.SIGTERM, stop); signal.signal(signal.SIGINT, stop)
    import threading
    errbuf = []
    threading.Thread(target=lambda: errbuf.append(p.stderr.read()), daemon=True).start()
    try:
        p.stdin.write(prompt); p.stdin.close()
    except OSError:
        pass
    res = {"ok": False, "text": "", "kind": None, "work": 0, "usage": {}, "err": "", "completed": False}
    errors = []
    for line in p.stdout:
        try:
            e = json.loads(line)
        except ValueError:
            continue
        t, it = e.get("type"), e.get("item") or {}
        if t == "item.completed":
            ty = it.get("type")
            if ty == "agent_message":
                res["text"] = it.get("text") or res["text"]
                out.emit({"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": it.get("text", "")}]}})
            elif ty == "command_execution":
                res["work"] += 1
                out.emit({"type": "assistant", "message": {"role": "assistant", "content": [{"type": "tool_use", "name": "Bash", "input": {"command": it.get("command")}}]}})
                out.emit({"type": "user", "message": {"role": "user", "content": [{"type": "tool_result", "content": str(it.get("aggregated_output") or "")[:1500], "is_error": bool(it.get("exit_code"))}]}})
            elif ty == "file_change":
                res["work"] += 1
                out.emit({"type": "assistant", "message": {"role": "assistant", "content": [{"type": "tool_use", "name": "Edit", "input": {"changes": it.get("changes")}}]}})
            elif ty == "error":
                if "dangerously-bypass-hook-trust" not in str(it.get("message")):
                    errors.append(str(it.get("message")))
        elif t == "error":
            errors.append(str(e.get("message")))
        elif t == "turn.failed":
            errors.append(str((e.get("error") or {}).get("message")))
        elif t == "turn.completed":
            res["completed"] = True
            res["usage"] = e.get("usage") or {}
    rc = p.wait()
    time.sleep(0.05)
    err = redact("".join(errbuf))
    res["err"] = " | ".join(errors)[-1500:] or err[-600:]
    res["rc"] = rc
    blob = res["err"] + " " + err[-1500:]
    if res["completed"] and rc == 0:
        res["ok"] = True
    elif MODEL_RE.search(blob):
        res["kind"] = "model"
    elif QUOTA_RE.search(blob) and not AUTH_RE.search(blob.replace("401", "")) :
        res["kind"] = "quota"
    elif AUTH_RE.search(blob):
        res["kind"] = "auth"
    elif QUOTA_RE.search(blob):
        res["kind"] = "quota"
    elif not res["work"]:
        res["kind"] = "crash"      # died before doing anything
    else:
        res["kind"] = "error"      # failed after real work: not an engine problem, the caller sees the failure
    return res


def finish(out, res, spec, role, t0, engine="codex", fell_back=False):
    ms = int((now() - t0) * 1000)
    msg = res["text"] if res["ok"] else (res["text"] + "\n" if res["text"] else "") + "Codex turn failed" + (f" ({res['kind']})" if res["kind"] else "") + ": " + res["err"][:600]
    obj = {"type": "result", "subtype": "success" if res["ok"] else "error", "is_error": not res["ok"], "duration_ms": ms,
           "num_turns": max(3, res["work"] + 1), "result": msg, "total_cost_usd": 0.0, "engine": engine, "model": spec["model"], "effort": spec["effort"],
           "usage": res["usage"], "role": role, "fell_back": fell_back}
    out.emit(obj)
    if out.fmt != "stream-json":
        sys.stdout.write(out.lines[-1] + "\n"); sys.stdout.flush()   # json format: ONE object, the result


def run_claude(argv, prompt):
    """Exec-equivalent that keeps stdin available: stream the child's output straight through. Returns its exit code."""
    p = subprocess.Popen(argv, stdin=subprocess.PIPE, text=True)
    signal.signal(signal.SIGTERM, lambda s, f: (p.terminate(), sys.exit(128 + s)))
    try:
        p.stdin.write(prompt); p.stdin.close()
    except OSError:
        pass
    return p.wait()


def cmd_run(role, engine, argv):
    if not argv:
        print("engine.py run: no command after --", file=sys.stderr); return 2
    cfg = load_cfg()
    engine = engine or cfg["roles"].get(role, "claude")
    if engine != "codex" or not os.access(CODEX_BIN, os.X_OK):
        if engine == "codex":
            log_event({"kind": "fallback", "role": role, "reason": "crash", "detail": "codex binary missing"})
            argv = with_model(argv, cfg["fallback"]["claude_model"])
        os.execv(argv[0], argv)   # the unchanged Claude launch
    info = parse_claude_argv(argv)
    prompt = sys.stdin.read()
    spec = codex_spec(info["model"], cfg)
    cwd = Path.cwd()
    read_only = info["tools"] == ""
    cargv = codex_argv(spec, cwd, read_only, None if read_only else hook_command(info["settings"]), add_dirs(cwd) if not read_only else [])
    out, t0 = Out("stream-json" if info["fmt"] == "stream-json" else "json"), now()
    res = run_codex(cargv, prompt, out, spec, role, t0)
    if res["ok"] or res["kind"] in (None, "error"):
        finish(out, res, spec, role, t0)
        if res["ok"]:
            log_event({"kind": "ok", "role": role, "model": spec["model"], "effort": spec["effort"], "usage": res["usage"], "s": round(now() - t0)})
        else:
            log_event({"kind": "failed", "role": role, "reason": res["kind"] or "error", "detail": res["err"][:300]})
        return 0 if res["ok"] else 1
    # an ENGINE failure: retry once on Claude Sonnet and log it
    log_event({"kind": "fallback", "role": role, "reason": res["kind"], "detail": res["err"][:300], "work_items": res["work"], "tier": info["model"]})
    reconcile()
    cmodel = cfg["fallback"]["claude_model"]
    out.emit({"type": "engine_fallback", "from": "codex", "to": f"claude/{cmodel}", "reason": res["kind"], "detail": res["err"][:300]})
    note = ""
    if res["work"]:
        note = ("\n\n(Engine note: an earlier engine attempt at this same task stopped part-way and may already have changed files. Run `git status` and "
                "`git diff` first and continue from what is there; do not redo or undo finished work.)\n")
    if out.fmt != "stream-json":
        # json format: the caller reads ONE object from stdout; Claude's own output is exactly that
        pass
    rc = run_claude(with_model(argv, cmodel), prompt + note)
    log_event({"kind": "fallback-done", "role": role, "rc": rc})
    return rc


def cmd_status():
    cfg = load_cfg()
    print(json.dumps({"config": str(CFG_FILE), "roles": cfg["roles"], "codex": cfg["codex"]}, indent=1))
    for e in read_events()[-12:]:
        print(json.dumps(e))
    return 0


def main(argv):
    if not argv:
        print(__doc__); return 2
    cmd = argv[0]
    if cmd == "resolve":
        print(engine_for(argv[1])); return 0
    if cmd == "reconcile":
        s = reconcile(); print("switched: " + (", ".join(s) or "none")); return 0
    if cmd == "status":
        return cmd_status()
    if cmd == "run":
        if "--" not in argv:
            print("engine.py run --role ROLE [--engine E] -- COMMAND...", file=sys.stderr); return 2
        i = argv.index("--")
        opts, rest = argv[1:i], argv[i + 1:]
        role = opts[opts.index("--role") + 1] if "--role" in opts else ""
        eng = opts[opts.index("--engine") + 1] if "--engine" in opts else None
        return cmd_run(role, eng, rest)
    print(__doc__); return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
