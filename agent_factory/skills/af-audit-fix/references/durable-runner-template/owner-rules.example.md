# Owner rules (binding policy for writers AND the gate reviewer)

Every owner decision made during the run goes here as ONE dated bullet, the same day it is made. The repair
driver pastes this file into the writer prompt (RULES) and the gate pastes it into the reviewer prompt
(REVIEW_RULES), so a fix the owner allowed is never rejected as "risky" and a case the owner settled is never
re-asked. A decision that outdates an existing test assertion names the file and the exact line in the case's
handoff (`owner_outdated_assertions`), so the gate's test-weakening scan accepts exactly that line and no other.

Format: `- <date> <decision>. Behavior this grants is CORRECT, not a risk; an audit expectation that contradicts it is outdated.`

- 2026-01-01 Example: a save is last-write-wins unless there is a validation error; a stale-revision rejection is a defect.
- 2026-01-01 Example: page speed targets are the per-page numbers in pipeline.json speed_targets, measured as content-ready in a real browser on the lane stack. Speed work gets at most two repair rounds per case.
- 2026-01-01 Example: could not reproduce = passed. Never ask the owner about a case a repair could not reproduce.
