"""One command for a new Pi (docs/plans/general_open_installer.md, installer part 1, package P4).

    python -m tool.install_host init --host musicpi --address 192.168.1.105 --user musicpi
    python -m tool.install_pi --host musicpi

Runs, from the Pi's folder ``~/.config/russound/<host>/`` (tool/install_host.py):

1. ``install-pi.yml``: checks, upgrade (reboots the new Pi itself if needed), packages
2. the trusted tooling at this controller checkout's commit (``bootstrap-deployment.yml``); the
   plays come from the same checkout, so both sides match. The images have their own commit
   (an image is only rebuilt when it changes).
3. ``deploy-mdns.yml``
4. ``deploy-web-tls.yml`` with the proxy started
5. ``deploy-updater.yml``
6. ``install-pi-target.yml``: directories, web configuration, baseline, preflight
7. the first operator ``deploy`` of the selected release: **you approve it** in the terminal
8. ``deploy-web-tls.yml`` again, now checking the web app through the proxy
9. the installer marker is removed: the Pi counts as installed

Every step can run again; after an interruption (for example a network error) the same
command continues. Steps 2 and 7 are skipped when the Pi already has them. Nothing is
approved on your behalf; only the new Pi reboots by itself, for the image's updates.
"""

import argparse
import json
from pathlib import Path
import subprocess
import sys
import time
from typing import Any, Callable

import yaml

from tool.install_host import BASE, HostError, folder

ROOT = Path(__file__).resolve().parents[1]
PLAYS = ROOT / "ansible" / "playbooks"
BIN = Path(sys.executable).parent
INSTALL_DIR = "/var/lib/mpdrussoundpi-install"


class InstallError(RuntimeError):
    """A step failed; the same command continues after the cause is fixed."""


def minimal_config(zones: int, inputs: int) -> dict[str, Any]:
    """Installer decision D6, until guided setup I4: one controller with plain names."""
    if not 1 <= zones <= 8 or not 1 <= inputs <= 8:
        raise InstallError("Choose 1 to 8 zones and inputs")
    config = {
        "backend": {"host": "russound-ser2net", "port": 6666, "poll_interval_seconds": 5.0},
        "controllers": [{"id": 1, "zone_count": zones}],
        "zones": [{"name": f"Zone {number}", "controller": 1, "zone": number, "keypad_id": 1}
                  for number in range(1, zones + 1)],
        "inputs": [{"id": number, "name": f"Input {number}"} for number in range(1, inputs + 1)],
        "shortcuts": [],
    }
    from web.config_types import validate_russound_config
    validate_russound_config(config)
    return config


class Installer:
    def __init__(self, host: str, *, base: Path = BASE, version: str | None = None, channel: str = "stable",
                 zones: int = 6,
                 inputs: int = 6, verbose: bool = False, run: Callable[..., Any] = subprocess.run,
                 say: Callable[[str], None] | None = None) -> None:
        self.host = host
        self.folder = folder(host, base)
        if not (self.folder / "inventory.yaml").is_file():
            raise InstallError(f"No files for {host}; run 'python -m tool.install_host init' first")
        entry = yaml.safe_load((self.folder / "inventory.yaml").read_text())["all"]["hosts"][host]
        self.address, self.user = entry["ansible_host"], entry["ansible_user"]
        self.spec_file = self.folder / "target.json"
        self.spec = json.loads(self.spec_file.read_text())
        self.selection_file = self.folder / "selection.json"
        self.config_file = self.folder / "russound_config.json"
        if channel not in ("stable", "dev") or (channel == "dev" and version):
            raise InstallError("Choose the Stable channel (optionally with --version) or the dev channel")
        self.version, self.channel, self.zones, self.inputs, self.verbose = version, channel, zones, inputs, verbose
        self.run = run
        self.say = say or (lambda line: print(f"[{time.strftime('%H:%M:%S')}] {line}", file=sys.stderr, flush=True))

    # ------------------------------------------------------------------- helpers

    def ansible(self, play: str, *extra: str) -> None:
        argv = [str(BIN / "ansible-playbook"), "-i", str(self.folder / "inventory.yaml"), str(PLAYS / play)]
        for value in extra:
            argv += ["-e", value]
        if self.run(argv, cwd=ROOT, check=False).returncode != 0:
            raise InstallError(f"{play} did not complete; fix the cause it names, then run the same command again")

    def ssh(self, command: str) -> str:
        argv = ["ssh", "-o", f"UserKnownHostsFile={self.folder / 'known_hosts'}", "-o", "StrictHostKeyChecking=yes",
                "-o", "BatchMode=yes", f"{self.user}@{self.address}", command]
        result = self.run(argv, capture_output=True, text=True, timeout=120, check=False)
        if result.returncode != 0:
            raise InstallError(f"Could not read the Pi's state over SSH: {result.stderr.strip()[-200:]}")
        return result.stdout.strip()

    def controller_revision(self) -> str:
        """This checkout's commit: clean where the Pi's tooling comes from, and pushed (the Pi fetches it)."""
        def git(*args: str) -> str:
            result = self.run(["git", *args], cwd=ROOT, capture_output=True, text=True, timeout=60, check=False)
            if result.returncode != 0:
                raise InstallError("Could not read the controller checkout: " + result.stderr.strip()[-200:])
            return result.stdout.strip()
        if git("status", "--porcelain", "--", "tool", "ansible"):
            raise InstallError("tool/ or ansible/ has local changes; the Pi's tooling must be a pushed commit")
        revision = git("rev-parse", "HEAD")
        if not git("branch", "-r", "--contains", revision):
            raise InstallError(f"Commit {revision[:7]} is not pushed; the Pi fetches its tooling from GitHub")
        return revision

    def tooling(self) -> str:
        """'absent', 'pending' (an unfinished bootstrap) or the installed tooling commit."""
        return self.ssh("if [ -e /var/lib/mpdrussoundpi-deploy/bootstrap-pending ]; then echo pending; "
                        "elif [ -d /opt/mpdrussoundpi-deploy ]; then "
                        "sudo -n git -C /opt/mpdrussoundpi-deploy rev-parse HEAD; else echo absent; fi")

    def committed(self) -> dict[str, Any] | None:
        status = json.loads(self.ssh("cd /opt/mpdrussoundpi-deploy && "
                                     "sudo -n .venv/bin/python -m tool.deployment_state status"))
        return status["deployments"].get(self.spec["deployment"], {}).get("committed")

    # --------------------------------------------------------------------- steps

    def prepare(self) -> None:
        if not self.selection_file.exists():
            self.say("Resolving the release to install" + (
                f" ({self.version})" if self.version else " (newest develop build)" if self.channel == "dev"
                else " (Stable)"))
            argv = [str(BIN / "python"), "-m", "tool.deployment_images", "resolve", "--gateway",
                    self.spec["gateway"], "--platform", self.spec["platform"], "--channel", self.channel,
                    "--output", str(self.selection_file)]
            if self.version:
                argv += ["--version", self.version]
            if self.run(argv, cwd=ROOT, check=False).returncode != 0:
                raise InstallError("The release could not be resolved on Docker Hub")
            self.selection_file.chmod(0o600)
        selection = json.loads(self.selection_file.read_text())
        self.revision = self.controller_revision()
        self.say(f"Installing {selection.get('version') or selection['revision'][:7]}")
        if not self.config_file.exists():
            self.config_file.write_text(json.dumps(minimal_config(self.zones, self.inputs), indent=2) + "\n")
            self.config_file.chmod(0o600)
            self.say(f"Wrote a minimal web configuration ({self.zones} zones, {self.inputs} inputs); "
                     "rename zones and inputs later in the browser")

    def install(self) -> None:
        self.prepare()
        steps = [
            ("Checks and packages", lambda: self.ansible("install-pi.yml")),
            ("Trusted tooling", self.bootstrap),
            ("mDNS name", lambda: self.ansible("deploy-mdns.yml")),
            ("HTTPS proxy and certificate", lambda: self.ansible("deploy-web-tls.yml", "web_tls_start=true")),
            ("Updater service", lambda: self.ansible("deploy-updater.yml", f"updater_target_spec={self.spec_file}")),
            ("Data, configuration, baseline and preflight", self.target),
            ("First deploy (you approve it)", self.deploy),
            ("HTTPS check through the proxy", lambda: self.ansible("deploy-web-tls.yml", "web_tls_start=true")),
            ("Finishing", self.finish),
        ]
        for number, (name, step) in enumerate(steps, 1):
            self.say(f"Step {number}/{len(steps)}: {name}")
            step()
        self.say(f"Installed. Open https://{self.host}.local and trust the CA once ({self.folder / 'web-ca.crt'}).")
        if json.loads(self.selection_file.read_text()).get("kind") == "development-image-candidate":
            # Without a stored choice the updater follows the installed version's channel
            # (tool/deployment_updater.py, channel()), so nothing needs to be selected.
            self.say("This is a development build: the Pi follows the Development channel by itself.")
        # -t for the password prompt; sudo because the SSH user is not in the docker group.
        self.say("Set the admin password on the Pi: ssh -t -o UserKnownHostsFile="
                 f"{self.folder / 'known_hosts'} {self.user}@{self.address} "
                 "'sudo docker exec -it $(sudo docker ps -qf name=russound-web) python -m web.admin_auth set "
                 "--file /data/russound-admin.scrypt'")

    def bootstrap(self) -> None:
        state = self.tooling()
        if state not in ("absent", "pending"):
            if state != self.revision:
                raise InstallError(f"The Pi's tooling is at {state[:7]}, not this checkout's {self.revision[:7]}; "
                                   "check out that commit or inspect the Pi before continuing")
            self.say("Tooling already installed; skipped")
            return
        self.ansible("bootstrap-deployment.yml", f"deployment_tools_revision={self.revision}")

    def target(self) -> None:
        if self.committed() is not None:
            self.say("Already deployed; skipped")
            return
        self.ansible("install-pi-target.yml", f"install_spec_file={self.spec_file}",
                     f"install_config_file={self.config_file}", f"install_selection_file={self.selection_file}")

    def deploy(self) -> None:
        committed = self.committed()
        if committed is not None:
            if committed["selection"]["candidate"] != json.loads(self.selection_file.read_text()):
                raise InstallError("The Pi already runs another release; update it from the Status page instead")
            self.say("Already deployed; skipped")
            return
        argv = [str(BIN / "python"), "-m", "tool.deployment_operator", "deploy", "--host", self.address,
                "--user", self.user, "--known-hosts", str(self.folder / "known_hosts"),
                "--spec", str(self.spec_file), "--evidence", str(self.folder / "evidence"),
                "--selection", str(self.selection_file)] + (["--verbose"] if self.verbose else [])
        if self.run(argv, cwd=ROOT, check=False).returncode != 0:
            raise InstallError("The first deploy did not complete; keep the evidence folder and read its message")

    def finish(self) -> None:
        self.ssh(f"sudo -n rm -f {INSTALL_DIR}/pending")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--host", required=True, help="the name given to 'tool.install_host init'")
    parser.add_argument("--version", help="install exactly this release instead of the newest Stable one")
    parser.add_argument("--channel", choices=("stable", "dev"), default="stable",
                        help="dev: the newest develop build, for development and test installations")
    parser.add_argument("--zones", type=int, default=6, help="zones of the minimal web configuration (default 6)")
    parser.add_argument("--inputs", type=int, default=6, help="inputs of the minimal web configuration (default 6)")
    parser.add_argument("--verbose", action="store_true", help="detailed progress of the first deploy")
    args = parser.parse_args()
    try:
        Installer(args.host, version=args.version, channel=args.channel, zones=args.zones, inputs=args.inputs,
                  verbose=args.verbose).install()
    except (InstallError, HostError, OSError, ValueError, KeyError) as error:
        print(f"Installation stopped: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
