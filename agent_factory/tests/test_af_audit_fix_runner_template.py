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
