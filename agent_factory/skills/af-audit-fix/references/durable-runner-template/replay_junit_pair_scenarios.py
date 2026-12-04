"""Root spelling never hides a changed assertion, file location or runner error."""
import subprocess
from pathlib import Path


def fixture(e):
    m = e.mod("junit_pair"); roots=[]; shas=[]
    for name in ("base", "candidate"):
        repo=e.tmp/name; repo.mkdir(); p=repo/"project";p.mkdir();(p/"guard.test.js").write_text("same guard\n")
        def git(*args):return subprocess.check_output(["git","-C",str(repo),*args],stderr=subprocess.PIPE).decode().strip()
        git("init","-q");git("config","user.email","junit@example.test");git("config","user.name","JUnit");git("add",".");git("commit","-qm","source")
        roots.append(p);shas.append(git("rev-parse","HEAD"))
    def xml(root):
        return f'''<testsuites><testcase name="guard" classname="test" file="{root}/guard.test.js"><failure type="testCodeFailure" message="three missing variables">AssertionError: three missing variables
      at TestContext (file://{root}/guard.test.js:20:10)
code: ERR_ASSERTION</failure></testcase><testcase name="positive" classname="test" file="{root}/guard.test.js"/></testsuites>'''
    base=e.tmp/"base.xml";cand=e.tmp/"candidate.xml";base.write_text(xml(roots[0]));cand.write_text(xml(roots[1]))
    def compare():return m.compare(base,cand,base_project=roots[0],candidate_project=roots[1],base_sha=shas[0],candidate_sha=shas[1])
    return m,roots,base,cand,compare


def sc_junit_verified_roots_preserve_full_failure(e):
    try:m,roots,base,cand,compare=fixture(e)
    except FileNotFoundError:raise AssertionError("old four-space stack split mistakes verified project-root spelling for a changed failure")
    result=compare()
    if not result["equivalent"] or result["inherited_failures"]!=1:raise AssertionError("identical full assertion after verified-root normalization did not compare")
    # Demonstrate the exact old defect with real six-space Node stack indentation.
    import xml.etree.ElementTree as ET
    old=[ET.parse(p).find('.//failure').text.split('\n    at ')[0] for p in (base,cand)]
    if old[0]==old[1]:raise AssertionError("fixture no longer reproduces old absolute-root mismatch")


def sc_junit_changed_assertions_locations_and_unknown_census_hold(e):
    m,roots,base,cand,compare=fixture(e);original=cand.read_text()
    controls=[original.replace('three missing variables','different missing variables'),original.replace(':20:10',':21:10'),
              original.replace('ERR_ASSERTION','ERR_OTHER'),original.replace(str(roots[1]),str(roots[1])+'-other'),
              original.replace(str(roots[1]),'/foreign'+str(roots[1])),original.replace('<testcase name="positive"','<testcase name="guard"'),
              original.replace('<testcase name="positive" classname="test" file="'+str(roots[1])+'/guard.test.js"/>',''),
              original.replace('/></testsuites>','><skipped/></testcase></testsuites>'),
              original.replace('</testsuites>','<error>unknown runner error</error></testsuites>'),
              original.replace('<testsuites>','<testsuites errors="1">')]
    for changed in controls:
        cand.write_text(changed)
        try:compare();raise AssertionError("changed assertion/location/identity/unknown census was accepted")
        except ValueError:pass
    cand.write_text(original)
    (roots[1]/"guard.test.js").write_text('dirty source')
    try:compare();raise AssertionError("unverified dirty root normalized")
    except ValueError:pass


SCENARIOS=[sc_junit_verified_roots_preserve_full_failure,sc_junit_changed_assertions_locations_and_unknown_census_hold]
