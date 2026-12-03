#!/usr/bin/env python3
"""Doctor kit: render and install the ONE AI fixer every unattended run gets (see "Doctor" in durable-local-runner.md).

    doctor_kit.py render  --root R [--config doctor.json]   print the rendered prompt
    doctor_kit.py install --root R --prefix P [--units] [--enable] [--env-file F]
                                                            write R/doctor/{doctor.sh,doctor-prompt.md}, R/doctor.json (never
                                                            overwrites an existing doctor.json or a prompt the doctor has evolved);
                                                            --units renders <prefix>-doctor.{service,timer} into ~/.config/systemd/user,
                                                            --enable also runs `systemctl --user enable --now <prefix>-doctor.timer`
                                                            (the standalone path for af-build and af-clean runs; install-units.sh does
                                                            the same for the audit runner)
install-units.sh calls `install` and enables <prefix>-doctor.timer by default, so af-build, af-clean and af-audit-fix runs
all get the doctor without configuration. The prompt asks three questions every run (not running? not as fast as normal?
a clear source of waste, found from first principles?) and judges by outcomes, never by activity. Since row 140 it also makes every
generic fix permanent: it ports it into a Praxis worktree (commit only; the sandbox has no ~/.ssh) and <prefix>-praxis-sync.timer pushes it."""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULTS = {
    "project": "this project",
    "goal": "keep the run moving to true completion, as fast as is safe.",
    "spec_files": "shared/lessons.md (read the relevant entries), owner-rules.md",
    "status_commands": "the run's status command, the tails of its logs, `git log` on its landing branch",
    "protected_services": "services of other projects, the Praxis API",
    "never_extra": "",
    "extra_questions": "",
    "doctor_dir": "doctor",
    "praxis_worktree": "$HOME/praxis-doctor",
    "praxis_skill_dir": "agent_factory/skills/af-audit-fix",
}
PLACEHOLDER = re.compile(r"\{\{([A-Z0-9_]+)\}\}")


def load_config(path: Path | None) -> dict:
    cfg = dict(DEFAULTS)
    if path and path.exists():
        cfg.update({k: v for k, v in json.loads(path.read_text()).items() if not k.startswith("_")})
    return cfg


def render_prompt(cfg: dict | None = None, template: Path | None = None) -> str:
    """One pass of plain {{KEY}} replacement (values may hold any braces). Raises on a placeholder with no value."""
    cfg = {**DEFAULTS, **(cfg or {})}
    text = (template or HERE / "doctor-prompt.template.md").read_text()
    values = {k.upper(): str(v) for k, v in cfg.items()}
    if values.get("NEVER_EXTRA"):
        values["NEVER_EXTRA"] = " " + values["NEVER_EXTRA"].strip()
    if values.get("EXTRA_QUESTIONS"):
        values["EXTRA_QUESTIONS"] = "\n" + values["EXTRA_QUESTIONS"].strip() + "\n"
    missing = sorted({m for m in PLACEHOLDER.findall(text) if m not in values})
    if missing:
        raise KeyError(f"doctor prompt placeholders without a value: {missing}")
    return PLACEHOLDER.sub(lambda m: values[m.group(1)], text)


def install(root: Path, prefix: str) -> list[str]:
    d = root / "doctor"
    d.mkdir(parents=True, exist_ok=True)
    done = []
    script = d / "doctor.sh"
    shutil.copyfile(HERE / "doctor.template.sh", script)
    script.chmod(0o755)
    done.append(str(script))
    sync = d / "praxis-sync.sh"   # row 140: the push half of "Make it permanent" (runs outside the doctor's sandbox)
    shutil.copyfile(HERE / "praxis-sync.template.sh", sync)
    sync.chmod(0o755)
    done.append(str(sync))
    conf = root / "doctor.json"
    if not conf.exists():
        shutil.copyfile(HERE / "doctor.example.json", conf)
        done.append(str(conf))
    prompt = d / "doctor-prompt.md"
    if not prompt.exists():   # a doctor that evolved its example list keeps it; re-render by deleting the file
        prompt.write_text(render_prompt(load_config(conf)))
        done.append(str(prompt))
    (root / "shared").mkdir(exist_ok=True)
    return done


def render_units(root: Path, prefix: str, env_file: str | None = None, dst: Path | None = None, praxis_worktree: str | None = None, praxis_server: str = "") -> list[Path]:
    """<prefix>-doctor.* and <prefix>-praxis-sync.* (service + timer) from systemd/PREFIX-*.* with @ROOT@ @PREFIX@ @MODEL_ENV_FILE@ @PRAXIS_WORKTREE@ @PRAXIS_SERVER@ filled in."""
    dst = dst or Path.home() / ".config/systemd/user"
    dst.mkdir(parents=True, exist_ok=True)
    out = []
    wt = praxis_worktree or os.path.expanduser("~/praxis-doctor")
    for unit in ("doctor", "praxis-sync"):
        for kind in ("service", "timer"):
            text = (HERE / "systemd" / f"PREFIX-{unit}.{kind}").read_text()
            text = (text.replace("@ROOT@", str(root)).replace("@PREFIX@", prefix).replace("@MODEL_ENV_FILE@", env_file or f"{root}/model.env")
                    .replace("@PRAXIS_WORKTREE@", wt).replace("@PRAXIS_SERVER@", praxis_server))
            path = dst / f"{prefix}-{unit}.{kind}"
            path.write_text(text)
            out.append(path)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("cmd", choices=["render", "install"])
    ap.add_argument("--root", required=True)
    ap.add_argument("--config")
    ap.add_argument("--prefix", default="run")
    ap.add_argument("--units", action="store_true", help="also render the systemd user units")
    ap.add_argument("--enable", action="store_true", help="also enable and start the timer (implies --units)")
    ap.add_argument("--env-file")
    ap.add_argument("--praxis-worktree", help="the doctor's Praxis worktree (default ~/praxis-doctor)")
    ap.add_argument("--praxis-server", default="", help="live Praxis checkout the sync fast-forwards (optional)")
    a = ap.parse_args(argv)
    root = Path(a.root)
    if a.cmd == "render":
        sys.stdout.write(render_prompt(load_config(Path(a.config) if a.config else root / "doctor.json")))
        return 0
    for line in install(root, a.prefix):
        print("installed", line)
    if a.units or a.enable:
        for path in render_units(root, a.prefix, a.env_file, praxis_worktree=a.praxis_worktree, praxis_server=a.praxis_server):
            print("installed", path)
        if a.enable:
            import subprocess
            subprocess.run(["systemctl", "--user", "daemon-reload"], check=False)
            rc = 0
            for timer in (f"{a.prefix}-doctor.timer", f"{a.prefix}-praxis-sync.timer"):
                r = subprocess.run(["systemctl", "--user", "enable", "--now", timer], capture_output=True, text=True)
                print("enabled" if r.returncode == 0 else f"enable FAILED: {r.stderr.strip()}", timer)
                rc = rc or r.returncode
            return rc
    return 0


if __name__ == "__main__":
    sys.exit(main())
