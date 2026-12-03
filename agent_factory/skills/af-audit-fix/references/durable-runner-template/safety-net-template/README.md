# Safety net (Phase 0)

Characterization tests that lock today's behavior before any consolidation, so cleaning can happen continuously inside audit-and-fix.
`safety_net_gen.py` writes one page-load spec per audit scenario that last passed (guards) and `test.fixme` for failing ones;
`support/world.ts` (copy `world.example.ts`) signs in as a role from the fixture kit; baselines are recorded on the unchanged base
(`SAFETY_RECORD=1`). Core flows get hand-written specs in `specs/<area>/flows/` (see `flows/EXAMPLE.flow.spec.ts.txt`).
The landing gate's `safety_net.cmd` (gate.json) runs this suite for a consolidation item and compares with the base by NEW failures only.
