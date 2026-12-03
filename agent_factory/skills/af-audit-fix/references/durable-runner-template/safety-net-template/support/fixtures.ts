import { test as base, expect } from "@playwright/test";
import * as fs from "node:fs";
import * as path from "node:path";
import { resolveRoute, signIn } from "./world";

type Visit = { case_id: string; area: string; role: string; route: string; viewport?: string };

const normalize = (s: string) => s.replace(/[0-9a-f]{8}-[0-9a-f-]{27}/gi, "<id>").replace(/\d+/g, "#").trim();

export const test = base.extend<{ visit: (v: Visit) => Promise<void> }>({
  visit: async ({ page }, use) => {
    await use(async (v) => {
      const errors: string[] = [];
      page.on("pageerror", (e) => errors.push(`script error: ${e.message}`));
      page.on("response", (r) => { if (r.status() >= 500) errors.push(`5xx ${r.status()} ${r.url()}`); });
      if (v.viewport) { const [w, h] = v.viewport.split("x").map(Number); await page.setViewportSize({ width: w, height: h }); }
      await signIn(page, v.role);
      await page.goto(resolveRoute(v.route));
      await page.waitForLoadState("networkidle");
      const landmarks = {
        path: normalize(new URL(page.url()).pathname),
        headings: (await page.locator("h1, h2").allInnerTexts()).map(normalize),
        tabs: (await page.getByRole("tab").allInnerTexts()).map(normalize),
      };
      const file = path.join(__dirname, "..", "baselines", `${v.area}.json`);
      const all = fs.existsSync(file) ? JSON.parse(fs.readFileSync(file, "utf8")) : {};
      if (process.env.SAFETY_RECORD) {
        all[v.case_id] = landmarks;
        fs.mkdirSync(path.dirname(file), { recursive: true });
        fs.writeFileSync(file, JSON.stringify(all, null, 1));
      } else {
        expect(all[v.case_id], `no baseline for ${v.case_id}: record on the unchanged base with SAFETY_RECORD=1`).toBeTruthy();
        expect(landmarks).toEqual(all[v.case_id]);
      }
      expect(errors).toEqual([]);
    });
  },
});
