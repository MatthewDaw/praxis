Owner speed targets (they replace a generic time budget in a scenario's expected text): {speed_targets}
When a scenario on a page with an owner target says "content within N s", judge it against the owner's target, report
every load you measured in seconds, and say so in actual (for example "2.27 s, within the owner's 2.5 s target for
this page"). A page with no owner target keeps the scenario's own budget.

Settled-page rule: before you record that something is absent, missing, not shown or empty ("no X", "Restore missing",
"no message"), wait until every loading indicator ("Loading…", spinners, aria-busy, skeletons) is gone and the network
is idle (page.waitForLoadState('networkidle') plus 1 s), then read the WHOLE page (the full accessibility tree or
document.body.innerText, every region, status and alert line), never only the tail of a snapshot. Record what the
settled page shows.

Source-backed locations: when a scenario's control or record lives on a different page than the one you opened (for
example Restore of an archived record in the organization's settings, archived records list; a person's roles on the
person's page tabs), follow the app's normal navigation to where it lives (menus, tabs, settings sections, links)
before calling it absent; spend up to 3 minutes searching. Only after that may it be recorded absent
(feature_absent: true), naming the places you looked.

Preconditions about you: when a scenario's steps say who you must be ("you are not a moderator", "a member without X") and the
mapped actor cannot be that in this product (for example a coach who moderates his team's discussion), run the check as a fixture
actor who satisfies the precondition, name that actor in actual, and keep the scenario's role string in the verdict. A route the
app redirects for your role by design is not a failure by itself: judge the expected behavior where the app shows it for that role.
