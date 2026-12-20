"""Tooling update and restore run by the updater on the Pi (installer A6b).

The same steps as ``ansible/playbooks/upgrade-deployment.yml`` and
``restore-deployment-tools.yml``, without Ansible: the updater would otherwise run
Ansible from ``/opt/mpdrussoundpi-deploy/.venv``, the directory the update swaps away.
Every step is a subprocess; the guarded switch itself is ``tool/deployment_tool_upgrade.py``
(standard library only), run by ``/usr/bin/python3`` from a private copy made before
anything changes. The caller imports nothing after the switch and restarts the updater.

Update: preflight, the host-wide reservation, a fresh clone of exactly the target commit
beside the live checkout, the atomic exchange, a new venv with the deployment requirements,
``pip check`` and the operator's ``--help``, verification, release; on a failure after the
reservation, ``reconcile`` puts the previous checkout back (as the play's rescue does). The
replaced checkout stays as ``/opt/mpdrussoundpi-deploy.upgrade-<target>``; checkouts older
than the previous two are pruned.

Restore: exchange back to that retained checkout (its venv is valid again at the fixed
path), verify, release; no network.
"""

from __future__ import annotations

from pathlib import Path
import re
import shutil
import subprocess
from typing import Any, Callable

TOOLS = Path("/opt/mpdrussoundpi-deploy")
REPOSITORY = "https://github.com/itcorner/MPDRussoundPi.git"
SCRIPT = "tool/deployment_tool_upgrade.py"
COMMIT = re.compile(r"[0-9a-f]{40}")
PYTHON = "/usr/bin/python3"

Run = Callable[..., tuple[int, str]]
Report = Callable[[str], None]


class ToolingError(RuntimeError):
    """A step failed; the message names it. After a switch, reconcile has already run."""


# The checkout must stay readable by the audio user, who clones its audio code from it, and by
# the SSH user, whose commands start with ``cd /opt/mpdrussoundpi-deploy``. The updater service
# itself runs with UMask=0077, which would make the new checkout root-only (found on the fresh
# Pi after the first tooling update from the System page).
UMASK = 0o022


def default_run(argv: list[str], *, cwd: Path | None = None, timeout: int = 900) -> tuple[int, str]:
    result = subprocess.run(argv, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            timeout=timeout, check=False, stdin=subprocess.DEVNULL, umask=UMASK,
                            env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "GIT_TERMINAL_PROMPT": "0", "LANG": "C.UTF-8"})
    return result.returncode, result.stdout


def _checked(run: Run, argv: list[str], what: str, **kwargs: Any) -> str:
    code, output = run(argv, **kwargs)
    if code:
        tail = " ".join(output.strip().splitlines()[-2:])[-300:]
        raise ToolingError(f"{what} failed" + (f": {tail}" if tail else ""))
    return output.strip()


def revision(path: Path, *, run: Run = default_run) -> str | None:
    """The commit of a checkout, or None when it is not one."""
    code, output = run(["git", "-C", str(path), "rev-parse", "--verify", "HEAD"])
    value = output.strip()
    return value if code == 0 and COMMIT.fullmatch(value) else None


def retained(active: str, *, tools: Path = TOOLS, run: Run = default_run) -> str | None:
    """The commit of the checkout the last update replaced, kept for a restore."""
    path = tools.with_name(f"{tools.name}.upgrade-{active}")
    return revision(path, run=run) if path.is_dir() and not path.is_symlink() else None


class Steps:
    def __init__(self, workdir: Path, *, run: Run = default_run, report: Report = lambda line: None,
                 tools: Path = TOOLS, repository: str = REPOSITORY) -> None:
        self.workdir, self.run, self.report, self.tools, self.repository = workdir, run, report, tools, repository
        self.script = workdir / "deployment_tool_upgrade.py"

    def _copy_script(self) -> None:
        """The switch runs from a private copy, never from the directory it swaps."""
        self.workdir.mkdir(mode=0o700, parents=True, exist_ok=True)
        shutil.copyfile(self.tools / SCRIPT, self.script)
        self.script.chmod(0o600)

    def _switch(self, *arguments: str, what: str) -> str:
        return _checked(self.run, [PYTHON, "-I", "-B", str(self.script), *arguments], what)

    def _check_active(self, expected: str) -> None:
        if self.tools.is_symlink() or not self.tools.is_dir():
            raise ToolingError(f"{self.tools} is not a real directory")
        if revision(self.tools, run=self.run) != expected:
            raise ToolingError("The installed tooling is not at the reviewed commit")
        if _checked(self.run, ["git", "-C", str(self.tools), "status", "--porcelain", "--untracked-files=all"],
                    "Checking the installed tooling"):
            raise ToolingError("The installed tooling has local changes; inspect them first")

    def _verify_environment(self) -> None:
        python = str(self.tools / ".venv/bin/python")
        _checked(self.run, [python, "-m", "pip", "check"], "Checking the tooling's packages")
        _checked(self.run, [python, "-m", "tool.deployment_operator", "--help"], "Starting the operator",
                 cwd=self.tools)

    def upgrade(self, installed: str, target: str) -> dict[str, Any]:
        for value in (installed, target):
            if not COMMIT.fullmatch(value):
                raise ToolingError("Expected full commit identifiers")
        if installed == target:
            raise ToolingError("The tooling is already at the target commit")
        self._check_active(installed)
        stage = self.tools.with_name(f"{self.tools.name}.upgrade-{target}")
        if stage.exists() or stage.is_symlink():
            raise ToolingError(f"{stage} already exists; inspect it before updating")
        self._copy_script()
        self.report("Checking that nothing else runs")
        self._switch("preflight", what="Checking the prerequisites")
        operation = _parse_operation(self._switch("acquire", what="Reserving the host"))
        try:
            self.report(f"Fetching the tooling {target[:7]}")
            _checked(self.run, ["git", "clone", "--quiet", "--no-checkout", self.repository, str(stage)],
                     "Fetching the tooling", timeout=900)
            _checked(self.run, ["git", "-C", str(stage), "checkout", "--quiet", "--detach", target],
                     "Checking out the tooling")
            if revision(stage, run=self.run) != target or _checked(
                    self.run, ["git", "-C", str(stage), "status", "--porcelain", "--untracked-files=all"],
                    "Checking the fetched tooling"):
                raise ToolingError("The fetched tooling is not exactly the reviewed commit")
            self.report("Switching to the new tooling")
            self._switch("exchange", "--active-revision", installed, "--staged-revision", target,
                         "--path-revision", target, "--operation", operation, what="Switching the tooling")
            self.report("Installing the tooling's packages")
            _checked(self.run, [PYTHON, "-m", "venv", str(self.tools / ".venv")], "Creating the tooling venv")
            _checked(self.run, [str(self.tools / ".venv/bin/pip"), "install", "--quiet", "--disable-pip-version-check",
                                "-r", str(self.tools / "ansible/requirements-deployment.txt")],
                     "Installing the tooling's packages", timeout=1800)
            self.report("Checking the new tooling")
            self._verify_environment()
            self._switch("verify", "--active-revision", target, "--operation", operation,
                         what="Verifying the switch")
            self._switch("release", "--active-revision", target, "--staged-revision", installed,
                         "--path-revision", target, "--operation", operation, what="Releasing the host")
        except (ToolingError, OSError, subprocess.SubprocessError) as error:
            code, output = self.run([PYTHON, "-I", "-B", str(self.script), "reconcile", "--old-revision", installed,
                                     "--new-revision", target, "--operation", operation])
            raise ToolingError(f"{error}. The previous tooling was "
                               f"{'kept or put back' if code == 0 else 'NOT reliably put back: inspect the Pi'}") from None
        code, output = self.run([PYTHON, "-I", "-B", str(self.script), "prune", "--keep", target, "--keep", installed])
        return {"from": installed, "to": target, "operation": operation, "pruned": code == 0}

    def restore(self, active: str, previous: str) -> dict[str, Any]:
        for value in (active, previous):
            if not COMMIT.fullmatch(value):
                raise ToolingError("Expected full commit identifiers")
        if revision(self.tools, run=self.run) != active:
            raise ToolingError("The installed tooling is not at the reviewed commit")
        if retained(active, tools=self.tools, run=self.run) != previous:
            raise ToolingError("The kept previous tooling is not the reviewed commit")
        self._copy_script()
        self._switch("preflight", what="Checking the prerequisites")
        operation = _parse_operation(self._switch("acquire", what="Reserving the host"))
        try:
            self.report(f"Switching back to the tooling {previous[:7]}")
            self._switch("exchange", "--active-revision", active, "--staged-revision", previous,
                         "--path-revision", active, "--operation", operation, what="Switching back")
            self._verify_environment()
            self._switch("release", "--active-revision", previous, "--staged-revision", active,
                         "--path-revision", active, "--operation", operation, what="Releasing the host")
        except (ToolingError, OSError, subprocess.SubprocessError) as error:
            code, _ = self.run([PYTHON, "-I", "-B", str(self.script), "reconcile", "--old-revision", previous,
                                "--new-revision", active, "--operation", operation])
            raise ToolingError(f"{error}. The tooling was "
                               f"{'left as it was' if code == 0 else 'NOT reliably left as it was: inspect the Pi'}") from None
        return {"from": active, "to": previous, "operation": operation}


def _parse_operation(output: str) -> str:
    import json
    try:
        value = json.loads(output.splitlines()[-1])["operation"]
    except (ValueError, KeyError, IndexError, TypeError):
        raise ToolingError("The host reservation returned no operation") from None
    if not isinstance(value, str):
        raise ToolingError("The host reservation returned no operation")
    return value


def plan(installed: str, target: str, parts: dict[str, Any], *, version: str | None) -> dict[str, Any]:
    """The tooling review: what changes and that nothing stops."""
    tooling, audio = parts["tooling"], parts["audio"]
    return {
        "kind": "tooling-update-review", "from": installed, "to": target, "version": version,
        "own_files_changed": bool(tooling.get("own_files_changed")),
        "changed_paths": list(tooling.get("changed_paths") or []),
        "brings_audio_code": bool(audio.get("changed")),
        "interruption": "None. Music and Russound control keep running; the updater restarts (a few seconds).",
        "backup": "The previous tooling stays on this Pi; Restore switches back to it.",
        "on_failure": "The switch is atomic: a failed update keeps or puts back the previous tooling.",
    }
