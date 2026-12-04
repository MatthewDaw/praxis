"""Origin-configurable browser request lifetimes survive only their actual document."""
import os
import subprocess


def sc_navigation_readiness_old_failure_and_lifetime_contracts(e):
    # Frozen prior implementation: no document-boundary reconciliation. Run the
    # identical actual Node contract against old and repaired event bindings.
    old = e.tmp / "old_page_data.mjs"
    old.write_text("""export function trackPageData(page, origin) {
 const pending=new Set(); const resources=new Set(['document','script','stylesheet','fetch','xhr']);
 page.on('request',r=>{if(new URL(r.url()).origin===origin&&resources.has(r.resourceType()))pending.add(r);});
 page.on('requestfinished',r=>pending.delete(r));page.on('requestfailed',r=>pending.delete(r));
 page.on('response',r=>{if((r.headers()['content-type']??'').split(';',1)[0].trim().toLowerCase()==='text/event-stream')pending.delete(r.request());});
 return {count:()=>pending.size};
}
""")
    script = e.bindir / "page_data_readiness.test.mjs"
    env = dict(os.environ, PAGE_DATA_MODULE=old.as_uri())
    before = subprocess.run(["node", "--test", "--test-reporter=tap", str(script)], env=env, capture_output=True, text=True, timeout=20)
    if before.returncode == 0 or "only incoming document and new resources remain" not in before.stdout:
        raise AssertionError("old tracker did not reproduce stale prior-document blocking")
    env["PAGE_DATA_MODULE"] = (e.bindir / "page_data_readiness.mjs").as_uri()
    after = subprocess.run(["node", "--test", "--test-reporter=tap", str(script)], env=env, capture_output=True, text=True, timeout=20)
    if after.returncode or "# pass 9" not in after.stdout:
        raise AssertionError("navigation readiness lifetime contract failed: " + after.stdout + after.stderr)


SCENARIOS = [sc_navigation_readiness_old_failure_and_lifetime_contracts]
