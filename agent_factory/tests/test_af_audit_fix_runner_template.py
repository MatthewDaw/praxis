"""The durable runner template ships its own replay test; this keeps it green and project-neutral."""
import re
import subprocess
import sys
from pathlib import Path

TEMPLATE = Path(__file__).resolve().parents[1] / "skills/af-audit-fix/references/durable-runner-template"
# The macOS launchd files are a worked project example, kept as is; everything else must be generic.
PROJECT_EXAMPLE = {"audit-supervisor.py", "repair-queue.py", "audit-stack.sh", "recover-stack.sh",
                   "record-results.sh", "audit.plist", "repair.plist"}


def test_replay_test_passes_on_the_template():
    out = subprocess.run([sys.executable, str(TEMPLATE / "replay-test.py"), "--bindir", str(TEMPLATE)],
                         capture_output=True, text=True, timeout=300)
    assert out.returncode == 0, out.stdout[-3000:] + out.stderr[-2000:]
    assert "replay-test: PASS" in out.stdout


def test_generic_template_files_name_no_project_host_or_secret():
    leaks = re.compile(r"mvpvu|/home/mattd|/Users/matthewdaw|sk_(test|live)_[A-Za-z0-9]{8,}|CLAUDE_CODE_OAUTH_TOKEN=\S", re.I)
    for path in TEMPLATE.rglob("*"):
        if path.is_file() and path.name not in PROJECT_EXAMPLE and "__pycache__" not in path.parts:
            hit = leaks.search(path.read_text(errors="replace"))
            assert hit is None, f"{path.name}: {hit.group(0)}"


def test_shell_scripts_parse():
    for path in TEMPLATE.rglob("*.sh"):
        assert subprocess.run(["bash", "-n", str(path)]).returncode == 0, path.name


def test_repair_prompts_require_verbatim_replay_with_a_timing_margin():
    """Incident 111: the writer replays the recheck's own role, viewport, steps and expected text; timing at 75% over 3+ loads."""
    for name in ("prompts/worker-rules.md", "repair-queue.py"):
        text = " ".join((TEMPLATE / name).read_text().split())
        assert "VERIFY FIRST, VERBATIM" in text, name
        for clause in ("viewport", "verbatim", "WHOLE expected text" if name == "repair-queue.py" else "WHOLE case.result.expected",
                       "75% of the target or less", "at least 3 loads"):
            assert clause in text, f"{name}: {clause}"


def test_checker_prompt_carries_settled_page_source_location_and_speed_target_rules():
    """Incident 113: the checker waits for a settled page, searches where a control lives, and judges speed per page."""
    rules = (TEMPLATE / "prompts/checker-rules.md").read_text()
    for clause in ("Settled-page rule", "Source-backed locations", "Owner speed targets", "{speed_targets}"):
        assert clause in rules, clause
    supervisor = (TEMPLATE / "audit-supervisor.py").read_text()
    assert "SPEED_TARGETS = {" in supervisor and "{checker_rules()}" in supervisor


def test_scripts_keep_their_exec_bit_and_no_macos_metadata():
    """Incident row 100: kit copies lost exec bits and gained `._*` files."""
    for path in TEMPLATE.rglob("*"):
        if path.is_file() and "__pycache__" not in path.parts:
            assert not path.name.startswith("._") and path.name != ".DS_Store", path.name
            if path.suffix in (".py", ".sh") and path.read_text(errors="replace").startswith("#!"):
                assert path.stat().st_mode & 0o111, f"{path.name} has a shebang but no exec bit"
