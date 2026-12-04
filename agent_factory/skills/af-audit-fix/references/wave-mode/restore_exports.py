#!/usr/bin/env python3
"""wave/restore_exports.py ROOT RESTORE_REV [--rounds N] -- repair a dead-code pass with the compiler as the judge.

knip on this repo does not follow every import: `@mvpvu/domain/<sub>` subpaths resolved through tsconfig paths and some barrel re-export chains
look unused to it. After knip_unexport.cjs / file deletion, this runs tsc over every workspace and undoes exactly what the compiler proves
is used: a module that cannot be found is restored from RESTORE_REV; a name a module "does not export" gets its `export` back (or, when a
move-only split moved the declaration to a sibling module, a re-export from that sibling). Repeats until no NEW diagnostics remain
(diagnostics already present on RESTORE_REV are pre-existing)."""
import json, os, re, subprocess, sys
from pathlib import Path

root = Path(sys.argv[1]).resolve()
restore_rev = sys.argv[2]
rounds = int(sys.argv[sys.argv.index("--rounds") + 1]) if "--rounds" in sys.argv else 6
WS = ["packages/contracts", "packages/domain", "packages/ml-contracts", "apps/worker", "apps/api", "apps/web", "infra", "."]
ERR = re.compile(r"^(.+?)\((\d+),(\d+)\): error (TS\d+): (.*)$")


def tsc(ws):
    env = dict(os.environ, NODE_OPTIONS="--max-old-space-size=4608")
    r = subprocess.run([str(root / "node_modules/.bin/tsc"), "--noEmit", "--pretty", "false"], cwd=root / ws if ws != "." else root,
                       capture_output=True, text=True, env=env, timeout=1800)
    out = []
    for l in r.stdout.splitlines():
        m = ERR.match(l)
        if m:
            f = os.path.normpath(os.path.join(ws, m.group(1))) if ws != "." else m.group(1)
            out.append((f, int(m.group(2)), m.group(4), m.group(5)))
    return out


def resolve(from_file, spec):
    if spec.startswith("@mvpvu/"):
        pkg, _, sub = spec[len("@mvpvu/"):].partition("/")
        base = root / "packages" / pkg / "src" / (sub or "index")
    elif spec.startswith("."):
        base = (root / from_file).parent / spec
    else:
        return None
    base = Path(os.path.normpath(base))
    stem = re.sub(r"\.(tsx?|jsx?)$", "", str(base))
    for c in (stem + ".ts", stem + ".tsx", stem + "/index.ts", stem + "/index.tsx"):
        if Path(c).exists() or subprocess.run(["git", "cat-file", "-e", f"{restore_rev}:mvpvu/{os.path.relpath(c, root)}"], cwd=root,
                                              capture_output=True).returncode == 0:
            return os.path.relpath(c, root)
    return None


DECL = r"^(?:declare\s+)?(?:async\s+)?(?:function\*?|const|let|var|type|interface|enum|class|abstract\s+class)\s+{name}\b"


def add_export(mod, name):
    p = root / mod
    if not p.exists():
        return False
    t = p.read_text()
    rx = re.compile(DECL.format(name=re.escape(name)), re.M)
    m = rx.search(t)
    if m:
        p.write_text(t[: m.start()] + "export " + t[m.start():])
        return True
    # moved by a split: the module imports it from a sibling -> re-export it from there
    im = re.search(r"^import\s+(type\s+)?\{[^}]*\b" + re.escape(name) + r"\b[^}]*\}\s+from\s+(\"[^\"]+\"|'[^']+');", t, re.M)
    if im:
        kw = "export type" if im.group(1) else "export"
        p.write_text(t.rstrip("\n") + f"\n{kw} {{ {name} }} from {im.group(2)};\n")
        return True
    return False


base_errs = None
log = []
for rnd in range(rounds):
    errs = []
    for ws in WS:
        errs += tsc(ws)
    if base_errs is None:
        base_errs = set(json.loads(Path(sys.argv[sys.argv.index("--base-errors") + 1]).read_text())) if "--base-errors" in sys.argv else set()
    new = [e for e in errs if f"{e[0]}: {e[2]} {e[3][:200]}" not in base_errs]
    print(f"round {rnd}: {len(errs)} diagnostics, {len(new)} new", flush=True)
    if not new:
        break
    fixed = 0
    for f, line, code, msg in new:
        if code == "TS2307":
            m = re.search(r"Cannot find module '([^']+)'", msg)
            target = resolve(f, m.group(1)) if m else None
            if target and not (root / target).exists():
                r = subprocess.run(["git", "checkout", restore_rev, "--", target], cwd=root, capture_output=True, text=True)
                if r.returncode == 0:
                    fixed += 1
                    log.append(f"restored {target} (imported by {f} as {m.group(1)})")
        elif code == "TS2306":   # every export of the module was dropped: it is not a module any more -> restore it
            m = re.search(r"File '([^']+)' is not a module", msg)
            if m:
                target = os.path.relpath(m.group(1), root)
                r = subprocess.run(["git", "checkout", restore_rev, "--", target], cwd=root, capture_output=True, text=True)
                if r.returncode == 0:
                    fixed += 1
                    log.append(f"restored {target} (not a module after the unexport)")
        elif code in ("TS2459", "TS2724", "TS2305", "TS2614"):
            m = re.search(r"'\"?([^'\"]+)\"?' (?:declares|has no exported member(?: named)?) '([^']+)'", msg)
            if not m:
                continue
            spec, name = m.group(1), m.group(2)
            src = (root / f).read_text().splitlines()[line - 1] if (root / f).exists() else ""
            sm = re.search(r"from\s+[\"']([^\"']+)[\"']", src)
            spec = sm.group(1) if sm else spec
            target = resolve(f, spec) if not spec.startswith("/") else os.path.relpath(re.sub(r"\.(tsx?)$", "", spec), root)
            if target and add_export(target, name):
                fixed += 1
                log.append(f"export {name} in {target} (used by {f})")
    print(f"round {rnd}: applied {fixed} repairs", flush=True)
    if not fixed:
        print("NO PROGRESS; remaining new diagnostics:\n" + "\n".join(f"{e[0]}:{e[1]} {e[2]} {e[3][:160]}" for e in new[:40]))
        sys.exit(1)
Path("/tmp/wave-restore-log.txt").write_text("\n".join(log))
print("\n".join(log[:200]))
