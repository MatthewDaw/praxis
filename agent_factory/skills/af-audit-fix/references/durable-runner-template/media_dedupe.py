#!/usr/bin/env python3
"""Hardlink byte-identical lane media objects (row 129: lane stacks transcoding the same audit samples held ~46 GB of identical
renditions; a disk hold then stalled an unattended campaign for an hour).

ONLY for an object store that never writes a file in place: every write is temp file + rename (check the project's storage code
first and say so in the ops note). Then two lanes may share one inode: a later write or delete replaces or unlinks a NAME, never the
shared bytes. Never point it at anything written in place (recordings being captured, multipart parts, databases, logs).
Skipped: directories named in --skip (default multipart, phone-recordings, metadata), *.partial, files any process holds open,
files modified in the last --quiet-s seconds, files whose owner or mode differ from the canonical copy, other filesystems.
Identity: same size AND same sha256 (cache keyed by dev:inode:size:mtime_ns, so later passes take seconds). The replacement is
atomic: link(canonical, dir/.name.dedupe-tmp) then rename over the name. Every relink is a ledger row. UNDO for one file (content is
identical either way): cp -p --remove-destination F F.u && mv F.u F

  media_dedupe.py --roots 'RUN/lanes/*/media/objects' --state-dir RUN/campaign [--dry-run] [--min-kb 64]"""
import argparse, glob, hashlib, json, os, sys, time
from collections import defaultdict
from pathlib import Path

SKIP_PARTS = {"multipart", "phone-recordings", "metadata"}
QUIET_S = 600
CACHE = LEDGER = None


def open_paths(prefixes):
    """Every file path some process of ours holds open under the given prefixes (root-owned docker processes never mount objects/)."""
    held = set()
    if not os.path.isdir("/proc"):   # no procfs (macOS): ask lsof; refuse rather than relink a file someone may be writing
        import shutil, subprocess
        if not shutil.which("lsof"):
            raise SystemExit("media_dedupe: cannot see open files (no /proc, no lsof); refusing to relink")
        out = subprocess.run(["lsof", "-Fn"], capture_output=True, text=True).stdout
        return {l[1:] for l in out.splitlines() if l.startswith("n") and any(l[1:].startswith(p) for p in prefixes)}
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            for fd in os.listdir(f"/proc/{pid}/fd"):
                try:
                    t = os.readlink(f"/proc/{pid}/fd/{fd}")
                except OSError:
                    continue
                if any(t.startswith(p) for p in prefixes):
                    held.add(t)
        except OSError:
            continue
    return held


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb", buffering=0) as f:
        while True:
            b = f.read(4 << 20)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def main(argv=None):
    global CACHE, LEDGER, SKIP_PARTS, QUIET_S
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--min-kb", type=int, default=64)
    ap.add_argument("--roots", nargs="+", required=True, help="globs of object-store roots")
    ap.add_argument("--state-dir", required=True, help="where dedupe-cache.json and dedupe-ledger.jsonl live")
    ap.add_argument("--skip", nargs="*", default=sorted(SKIP_PARTS))
    ap.add_argument("--quiet-s", type=int, default=QUIET_S)
    a = ap.parse_args(argv)
    CACHE, LEDGER = Path(a.state_dir) / "dedupe-cache.json", Path(a.state_dir) / "dedupe-ledger.jsonl"
    SKIP_PARTS, QUIET_S = set(a.skip), a.quiet_s
    roots = sorted({os.path.realpath(r) for g in a.roots for r in glob.glob(g) if os.path.isdir(r)})
    if not roots:
        print("no roots"); return 0
    cache = {}
    try:
        cache = json.loads(CACHE.read_text())
    except (OSError, ValueError):
        pass
    t0 = time.time()
    by_size = defaultdict(list)
    nfiles = 0
    for r in roots:
        for dp, dns, fns in os.walk(r):
            dns[:] = [d for d in dns if d not in SKIP_PARTS]
            for fn in fns:
                if fn.endswith(".partial") or ".dedupe-tmp" in fn:
                    continue
                p = os.path.join(dp, fn)
                try:
                    s = os.lstat(p)
                except OSError:
                    continue
                if not os.path.isfile(p) or os.path.islink(p) or s.st_size < a.min_kb * 1024:
                    continue
                nfiles += 1
                by_size[s.st_size].append((p, s))
    held = open_paths([r + "/" for r in roots])
    cand = {sz: v for sz, v in by_size.items() if len({(s.st_dev, s.st_ino) for _, s in v}) > 1}
    hashed = 0
    groups = defaultdict(list)
    for sz, v in cand.items():
        for p, s in v:
            key = f"{s.st_dev}:{s.st_ino}:{s.st_size}:{s.st_mtime_ns}"
            h = cache.get(key)
            if not h:
                try:
                    h = sha256(p)
                except OSError:
                    continue
                cache[key] = h
                hashed += s.st_size
            groups[(sz, h)].append((p, s))
    freed = 0
    relinked = skipped = 0
    led = None if a.dry_run else open(LEDGER, "a")
    now = time.time()
    for (sz, h), v in groups.items():
        inodes = {}
        for p, s in v:
            inodes.setdefault((s.st_dev, s.st_ino), []).append((p, s))
        if len(inodes) < 2:
            continue
        # canonical inode: the one with most links (fewest renames), ties by path
        canon_key = max(inodes, key=lambda k: (inodes[k][0][1].st_nlink, -len(inodes[k][0][0])))
        cp, cs = inodes[canon_key][0]
        for k, names in inodes.items():
            if k == canon_key:
                continue
            if k[0] != canon_key[0]:
                skipped += len(names); continue   # another filesystem
            # bytes freed only when every name of this inode is replaced
            all_names_here = len(names) == names[0][1].st_nlink
            done_here = 0
            for p, s in names:
                if p in held or now - s.st_mtime < QUIET_S or s.st_uid != cs.st_uid or (s.st_mode & 0o7777) != (cs.st_mode & 0o7777):
                    skipped += 1; continue
                if a.dry_run:
                    done_here += 1; continue
                try:
                    cur = os.lstat(p)
                    if (cur.st_ino, cur.st_size, cur.st_mtime_ns) != (s.st_ino, s.st_size, s.st_mtime_ns):
                        skipped += 1; continue   # changed since it was hashed
                    tmp = os.path.join(os.path.dirname(p), f".{os.path.basename(p)}.dedupe-tmp")
                    if os.path.lexists(tmp):
                        os.unlink(tmp)
                    os.link(cp, tmp)
                    os.replace(tmp, p)
                    done_here += 1
                    led.write(json.dumps({"ts": now, "path": p, "old_ino": s.st_ino, "new_ino": cs.st_ino, "canonical": cp, "sha256": h, "size": sz}) + "\n")
                except OSError as e:
                    skipped += 1
                    print(f"skip {p}: {e}", file=sys.stderr)
            relinked += done_here
            if all_names_here and done_here == len(names):
                freed += sz
    if led:
        led.close()
    try:
        live = {f"{s.st_dev}:{s.st_ino}:{s.st_size}:{s.st_mtime_ns}" for v in by_size.values() for _, s in v}
        cache = {k: v for k, v in cache.items() if k in live}
        tmpc = CACHE.with_name(".dedupe-cache.json.tmp")
        tmpc.write_text(json.dumps(cache))
        os.replace(tmpc, CACHE)
    except OSError:
        pass
    verb = "would free" if a.dry_run else "freed"
    print(f"media_dedupe: roots={len(roots)} files>={a.min_kb}KB={nfiles} hashed={hashed / 1e9:.2f}GB groups={sum(1 for v in groups.values() if len({(s.st_dev, s.st_ino) for _, s in v}) > 1)} "
          f"{'would relink' if a.dry_run else 'relinked'}={relinked} skipped={skipped} {verb}={freed / 1e9:.2f}GB in {time.time() - t0:.0f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
