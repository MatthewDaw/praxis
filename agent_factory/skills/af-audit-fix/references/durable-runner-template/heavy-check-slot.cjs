"use strict";
// Explicit shared admission for compiler and Vitest processes. Kernel flock
// ownership survives PID namespaces and releases if the producer disappears.
const fs = require("fs");
const path = require("path");
const cp = require("child_process");
const kind = script => /[\\/](?:typescript[\\/]bin[\\/]tsc|\.bin[\\/]tsc|tsc)$/.test(script) ? "typecheck"
  : /[\\/](?:vitest[\\/](?:vitest\.mjs|dist[\\/]cli\.js)|\.bin[\\/]vitest)$/.test(script) ? "vitest" : null;
const sleep = ms => Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, ms);

function admit() {
  const selected = kind(process.argv[1] || "");
  if (!selected) return false;
  const file = process.env.AUDIT_HEAVY_CHECK_CONTROL || path.resolve(__dirname, "../shared/heavy-check-control.json");
  let cfg;
  try { cfg = JSON.parse(fs.readFileSync(file, "utf8")); }
  catch (e) { if (e.code === "ENOENT") return false; throw e; }
  if (cfg.enabled !== true) return false;
  if (cfg.slots !== 1 || !path.isAbsolute(cfg.slot_dir || "") || !Number.isFinite(cfg.need_mb) || cfg.need_mb <= 0
      || !Number.isFinite(cfg.wait_s) || cfg.wait_s <= 0 || cfg.wait_s > 1200) throw new Error("invalid heavy-check admission control");
  fs.mkdirSync(cfg.slot_dir, { recursive: true });
  const lock = path.join(cfg.slot_dir, "heavy.lock");
  const inherited = process.env.AUDIT_HEAVY_CHECK_OWNER;
  if (inherited && fs.existsSync(lock) && fs.readFileSync(lock, "utf8").trim() === inherited) {
    const probe = cp.spawnSync("flock", ["-n", lock, "true"], {stdio:"ignore"});
    if (probe.status === 1) return true; // inheritance requires an actual live kernel owner
  }
  const token = require("crypto").randomBytes(16).toString("hex");
  const holder = cp.spawn("flock", ["-x", "-w", String(cfg.wait_s), lock, "sh", "-c", "printf 'READY\\n'; cat >/dev/null"], { stdio: ["pipe", "pipe", "inherit"] });
  holder.on("error", () => {});
  const release = () => { holder.stdin?.destroy(); holder.stdout?.destroy(); try { holder.kill("SIGTERM"); } catch {} };
  process.once("exit", release);
  for (const signal of ["SIGINT", "SIGTERM"]) process.once(signal, () => { release(); process.exit(143); });
  holder.unref(); holder.stdin?.unref?.(); holder.stdout?.unref?.();
  const until = Date.now() + cfg.wait_s * 1000;
  const fd = holder.stdout?._handle?.fd;
  if (!holder.pid || !Number.isInteger(fd)) throw new Error("heavy-check lock process unavailable");
  let answer = "";
  while (!answer.endsWith("\n") && Date.now() < until) {
    try {
      const data = Buffer.alloc(16); const count = fs.readSync(fd, data, 0, data.length, null);
      if (!count) throw new Error("heavy-check lock admission refused");
      answer += data.subarray(0, count).toString();
    } catch (e) { if (e.code !== "EAGAIN" && e.code !== "EWOULDBLOCK") throw e; sleep(20); }
  }
  if (answer !== "READY\n") throw new Error("heavy-check lock admission timed out");
  fs.writeFileSync(lock, token + "\n");
  const available = () => {
    const match = /^MemAvailable:\s+(\d+)/m.exec(fs.readFileSync("/proc/meminfo", "utf8"));
    if (!match) throw new Error("host memory census unavailable");
    return Number(match[1]) / 1024;
  };
  const interval = cfg.sample_ms === undefined ? 2000 : cfg.sample_ms;
  if (!Number.isFinite(interval) || interval < 10 || interval > 2000) throw new Error("invalid heavy-check sample interval");
  const inheritedNeed = Number(process.env.AUDIT_TSC_NEED_MB || 0);
  if (!Number.isFinite(inheritedNeed) || inheritedNeed < 0) throw new Error("invalid inherited memory floor");
  const need = Math.max(cfg.need_mb, inheritedNeed);
  let steady = 0;
  while (Date.now() < until && steady < 3) {
    steady = available() >= need ? steady + 1 : 0;
    if (steady < 3) sleep(interval);
  }
  if (steady < 3) throw new Error("heavy-check memory admission timed out before execution");
  process.env.AUDIT_HEAVY_CHECK_OWNER = token;
  process.stderr.write(`[heavy-check admitted ${selected}; one shared slot, host floor ${need} MB]\n`);
  return true;
}
module.exports = { kind, admit };
