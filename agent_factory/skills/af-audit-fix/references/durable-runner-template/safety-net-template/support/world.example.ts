// Adapt per project: how a role signs in (identities come from the fixture kit, never hard-coded credentials) and how a route's
// parameters resolve to owned fixture ids. Copy to world.ts.
import type { Page } from "@playwright/test";

export async function signIn(page: Page, role: string): Promise<void> {
  throw new Error(`world.ts: implement signIn for role ${role} with the fixture kit's identity`);
}

export function resolveRoute(route: string): string {
  return route; // replace :param segments with ids from the fixture manifest
}
