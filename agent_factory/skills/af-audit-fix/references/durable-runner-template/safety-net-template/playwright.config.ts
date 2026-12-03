// Safety net: one worker, no web server. It runs against an already provisioned stack (the lane's origin) so the same specs
// serve the base and the candidate; the gate compares the two by NEW failures only.
import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: "./specs",
  workers: 1,
  retries: 0,
  reporter: [["json", { outputFile: process.env.SAFETY_REPORT ?? "safety-report.json" }], ["list"]],
  use: { baseURL: process.env.SAFETY_ORIGIN, trace: "off", screenshot: "only-on-failure" },
});
