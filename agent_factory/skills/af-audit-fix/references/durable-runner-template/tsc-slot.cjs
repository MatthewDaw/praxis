// Preloaded (NODE_OPTIONS=--require) into repair turns and landing-gate checks. A TypeScript compiler run needs ~2.7 GB for apps/web; with up to six
// concurrent repair writers plus the gate, unbounded parallel typechecks would push the host below its 3 GB floor. A tsc process therefore waits for
// one of AUDIT_TSC_SLOTS_N host-wide slots (a directory under AUDIT_TSC_SLOTS, taken with an atomic mkdir, released on exit, reclaimed when its pid is gone).
// 2026-11-29: the gate's checks (AUDIT_TSC_PRIORITY=1) also take the writers' slot (AUDIT_TSC_HOST_SLOTS), so only ONE typecheck runs host-wide; while
// a gate tsc waits for it, it leaves a want-<pid> marker there and writers do not take a free slot, so the gate goes next. After its slot(s), a tsc
// waits (bounded, AUDIT_TSC_MEM_WAIT_S) until host MemAvailable >= AUDIT_TSC_NEED_MB, so it does not start into a dip and get killed by memguard.
"use strict";
let sharedHeavyAdmission=false;
try { sharedHeavyAdmission=require("./heavy-check-slot.cjs").admit(); }
catch(error){process.stderr.write(`[heavy-check refused before execution: ${error.message}]\n`);process.exit(75);}
if(sharedHeavyAdmission) return;

const fs = require("fs");
const path = require("path");
const script = process.argv[1] || "";
const dir = process.env.AUDIT_TSC_SLOTS;
if (dir && /[\\/](typescript[\\/]bin[\\/]tsc|\.bin[\\/]tsc|tsc)$/.test(script)) {
  const priority = process.env.AUDIT_TSC_PRIORITY === "1";
  const hostDir = process.env.AUDIT_TSC_HOST_SLOTS;
  const sleep = (ms) => Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, ms);
  const alive = (pid) => { try { process.kill(pid, 0); return true; } catch (e) { return e.code !== "ESRCH"; } };
  const stale = (p) => {
    let pid;
    try {
      pid = Number(fs.readFileSync(path.join(p, "pid"), "utf8"));
    } catch {
      try { return Date.now() - fs.statSync(p).mtimeMs > 30000; } catch { return true; } // just created, pid not written yet
    }
    return !alive(pid);
  };
  const gateWaiting = (d) => {
    let names = [];
    try { names = fs.readdirSync(d); } catch { return false; }
    let any = false;
    for (const f of names) {
      if (!f.startsWith("want-")) continue;
      if (alive(Number(f.slice(5)))) any = true;
      else { try { fs.rmSync(path.join(d, f), { force: true }); } catch {} }
    }
    return any;
  };
  const held = [];
  const release = () => { for (const p of held) { try { fs.rmSync(p, { recursive: true, force: true }); } catch {} } };
  process.on("exit", release);
  for (const s of ["SIGINT", "SIGTERM"]) process.on(s, () => { release(); process.exit(143); });
  const t0 = Date.now();
  const acquire = (d, n, yieldToGate, marker) => {
    try { fs.mkdirSync(d, { recursive: true }); } catch {}
    let told = false;
    while (Date.now() - t0 < 20 * 60 * 1000) {
      if (!(yieldToGate && gateWaiting(d))) {
        for (let i = 0; i < n; i++) {
          const p = path.join(d, "slot" + i);
          try {
            fs.mkdirSync(p);
            fs.writeFileSync(path.join(p, "pid"), String(process.pid));
            held.push(p);
            if (marker) { try { fs.rmSync(marker, { force: true }); } catch {} }
            return p;
          } catch {
            if (stale(p)) { try { fs.rmSync(p, { recursive: true, force: true }); } catch {} }
          }
        }
      }
      if (marker) { try { fs.writeFileSync(marker, ""); } catch {} }
      if (!told) { process.stderr.write(`[tsc waits for a host-wide typecheck slot (${n} at a time)]\n`); told = true; }
      sleep(2000);
    }
    if (marker) { try { fs.rmSync(marker, { force: true }); } catch {} }
    return null;
  };
  acquire(dir, Number(process.env.AUDIT_TSC_SLOTS_N || 2), !priority, null);
  if (priority && hostDir && hostDir !== dir) {
    const marker = path.join(hostDir, "want-" + process.pid);
    process.on("exit", () => { try { fs.rmSync(marker, { force: true }); } catch {} });
    acquire(hostDir, 1, false, marker);
  }
  const need = Number(process.env.AUDIT_TSC_NEED_MB || 0);
  if (need > 0) {
    const avail = () => {
      try { return Number(/MemAvailable:\s+(\d+)/.exec(fs.readFileSync("/proc/meminfo", "utf8"))[1]) / 1024; } catch { return Infinity; }
    };
    const until = Date.now() + 1000 * Number(process.env.AUDIT_TSC_MEM_WAIT_S || 120);
    // 2026-11-29: MemAvailable swings 3-7 GB within 30 s while audit turns launch browsers; one sample often caught a trough. Start only when three
    // samples 2 s apart all clear the need (still bounded by the wait).
    const steady = () => { for (let i = 0; i < 3; i++) { if (avail() < need) return false; if (i < 2) sleep(2000); } return true; };
    if (!steady()) {
      process.stderr.write(`[tsc waits for host MemAvailable >= ${need} MB, steady for 4 s (now ${Math.round(avail())} MB)]\n`);
      while (!steady() && Date.now() < until) sleep(2000);
    }
  }
}
