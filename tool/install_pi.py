"""One command for a new Pi (docs/plans/general_done_installer.md, installer part 1, package P4).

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
7. the first operator ``deploy`` of the selected release
8. ``deploy-web-tls.yml`` again, now checking the web app through the proxy
9. the audio side (``audio-deploy``: PipeWire, MPD, supervisor, and with the agent its TLS
   proxy and stream filter)
10. the playback page's connection to the agent (``tool.connect_playback``): its update with
    the running images
11. ``deploy-wifi-setup.yml``: the Wi-Fi setup hotspot (Comitup), skipped with ``--no-wifi-setup``
12. the installer marker is removed: the Pi counts as installed

Every step can run again; after an interruption (for example a network error) the same
command continues. Steps 2, 7, 9 and 10 are skipped when the Pi already has them; ``--no-audio``
skips 9 and 10 (a Pi without a sound card). Only the new Pi reboots by itself, for the
image's updates.

Steps 7, 9 and 10 show their review and are approved automatically when the review is
exactly what a first installation of the chosen release must look like (``expectations``:
the selected images, no adoption, the first audio activation that creates everything, the
named playback connection); nothing on a new Pi can be interrupted, and you chose the release
when starting the installer. The plan is printed and kept in the evidence, bound to its
digest. Any difference, or ``--review``, makes you approve it yourself as usual. Updates
from the System page and the manual operator commands always ask.
"""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from typing import Any, Callable

import yaml

from tool.deployment_audio import proxy_url
from tool.deployment_compose import PLAYBACK_LAYOUT_CHANGE
from tool.install_host import BASE, HostError, add_audio, folder

ROOT = Path(__file__).resolve().parents[1]
PLAYS = ROOT / "ansible" / "playbooks"
BIN = Path(sys.executable).parent
INSTALL_DIR = "/var/lib/mpdrussoundpi-install"


class InstallError(RuntimeError):
    """A step failed; the same command continues after the cause is fixed."""


class Installer:
    def __init__(self, host: str, *, base: Path = BASE, version: str | None = None, channel: str = "stable",
                 verbose: bool = False, run: Callable[..., Any] = subprocess.run,
                 say: Callable[[str], None] | None = None, audio: bool = True, review: bool = False,
                 wifi_setup: bool = True) -> None:
        self.host, self.base, self.audio, self.review = host, base, audio, review
        self.wifi_setup = wifi_setup
        self.folder = folder(host, base)
        if not (self.folder / "inventory.yaml").is_file():
            raise InstallError(f"No files for {host}; run 'python -m tool.install_host init' first")
        entry = yaml.safe_load((self.folder / "inventory.yaml").read_text())["all"]["hosts"][host]
        self.address, self.user = entry["ansible_host"], entry["ansible_user"]
        self.spec_file = self.folder / "target.json"
        self.spec = json.loads(self.spec_file.read_text())
        self.selection_file = self.folder / "selection.json"
        self.config_file = self.folder / "russound_config.json"
        self.audio_file = self.folder / "audio.json"
        if channel not in ("stable", "dev") or (channel == "dev" and version):
            raise InstallError("Choose the Stable channel (optionally with --version) or the dev channel")
        self.version, self.channel, self.verbose = version, channel, verbose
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

    def pi_hostname(self) -> str:
        """The Pi's own host name, which makes its .local name and the hotspot's; the folder's name if unreadable."""
        try:
            name = self.ssh("hostname")
        except InstallError:
            return self.host
        return name if name and all(c.isalnum() or c == "-" for c in name) else self.host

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

    def committed(self, deployment: str | None = None) -> dict[str, Any] | None:
        status = json.loads(self.ssh("cd /opt/mpdrussoundpi-deploy && "
                                     "sudo -n .venv/bin/python -m tool.deployment_state status"))
        return status["deployments"].get(deployment or self.spec["deployment"], {}).get("committed")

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
        # Guided first-time setup (I4): without a configuration the browser opens the setup.
        # A configuration kept in the host folder (e.g. from an earlier Pi) is installed instead.
        if self.config_file.exists():
            self.say("Installing the web configuration from the host folder")
        if self.audio and not self.audio_file.exists():
            add_audio(self.host, self.base)  # a folder from before audio.json existed
            self.say("Wrote the audio specification (audio.json)")

    def install(self) -> None:
        self.prepare()
        steps = [
            ("Checks and packages", lambda: self.ansible("install-pi.yml")),
            ("Trusted tooling", self.bootstrap),
            ("mDNS name", lambda: self.ansible("deploy-mdns.yml")),
            ("HTTPS proxy and certificate", lambda: self.ansible("deploy-web-tls.yml", "web_tls_start=true")),
            ("Updater service", self.updater),
            ("Data, configuration, baseline and preflight", self.target),
            ("First deploy", self.deploy),
            ("HTTPS check through the proxy", lambda: self.ansible("deploy-web-tls.yml", "web_tls_start=true")),
            ("Audio and playback", self.audio_side),
            ("Playback page connection", self.connect_playback),
            # Last before finishing: Comitup's first start drops Wi-Fi for a moment.
            ("Wi-Fi setup hotspot", self.wifi_hotspot),
            ("Finishing", self.finish),
        ]
        for number, (name, step) in enumerate(steps, 1):
            self.say(f"Step {number}/{len(steps)}: {name}")
            step()
        # The folder's name (--host) need not be the Pi's host name: the addresses below use the latter.
        name = self.pi_hostname()
        self.say(f"Installed. Open https://{name}.local and trust the CA once ({self.folder / 'web-ca.crt'}).")
        if not self.config_file.exists():
            self.say("Open it right away: the guided setup asks for the administrator password first (whoever "
                     "opens it first sets it), then for controllers, zones and inputs.")
        if self.wifi_setup:
            self.say(f"Wi-Fi on site: without a cable and away from known networks the Pi opens the open "
                     f"hotspot {name}-setup; choose the network there (guide, 'On site').")
        if json.loads(self.selection_file.read_text()).get("kind") == "development-image-candidate":
            # Without a stored choice the updater follows the installed version's channel
            # (tool/deployment_updater.py, channel()), so nothing needs to be selected.
            self.say("This is a development build: the Pi follows the Development channel by itself.")
        # -t for the password prompt; sudo because the SSH user is not in the docker group.
        self.say("To reset the admin password later: ssh -t -o UserKnownHostsFile="
                 f"{self.folder / 'known_hosts'} {self.user}@{self.address} "
                 "'sudo docker exec -it $(sudo docker ps -qf name=russound-web) python -m web.admin_auth set "
                 "--file /data/russound-admin.scrypt'")

    def updater(self) -> None:
        # With audio.json the updater also offers the audio step on the System page (installer A6c).
        audio = [f"updater_audio_spec={self.audio_file}"] if self.audio and self.audio_file.exists() else []
        self.ansible("deploy-updater.yml", f"updater_target_spec={self.spec_file}", *audio)

    def expect(self, name: str, reason: str, plan: dict[str, Any]) -> list[str]:
        """``--expect`` for the operator: the review this step of a first installation must have."""
        if self.review:
            return []
        path = self.folder / f"expect-{name}.json"
        path.unlink(missing_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w") as output:
            output.write(json.dumps({"reason": reason, "plan": plan}, indent=2) + "\n")
        return ["--expect", str(path)]

    def audio_spec(self) -> dict[str, Any]:
        from tool.deployment_audio import specification
        return specification(json.loads(self.audio_file.read_text()))

    def audio_side(self) -> None:
        if not self.audio:
            self.say("Skipped (--no-audio)")
            return
        spec = self.audio_spec()
        if self.committed(spec["deployment"]) is not None:
            self.say("Audio already active; skipped")
            return
        argv = [str(BIN / "python"), "-m", "tool.deployment_operator", "audio-deploy", "--host", self.address,
                "--user", self.user, "--known-hosts", str(self.folder / "known_hosts"),
                "--spec", str(self.audio_file), "--evidence", str(self.folder / "evidence")] + (
                    ["--verbose"] if self.verbose else []) + self.expect("audio", "first activation of the audio side", {
                        "kind": "audio-activation-review", "action": "activate", "mode": "first-install",
                        "recorded": False, "deployment": spec["deployment"], "revision": self.revision,
                        "units": {"stop": []}, "components": {"*": {"keep": [], "regenerate": []}},
                        **({"agent": {"proxy": proxy_url(spec["agent"]), "certificate": "create"}}
                           if spec["schema_version"] == 2 else {})})
        if self.run(argv, cwd=ROOT, check=False).returncode != 0:
            raise InstallError("The audio activation did not complete; read its message and the guide's section on "
                               "recovering it (audio-recover) before running the same command again")

    def connect_playback(self) -> None:
        if not self.audio:
            self.say("Skipped (--no-audio)")
            return
        if self.audio_spec()["schema_version"] != 2:
            self.say("No playback agent in audio.json (the Pi's address is not an IPv4 address); skipped")
            return
        spec = json.loads(self.spec_file.read_text())
        if spec.get("require_playback") is True:
            self.say("Playback page already connected; skipped")
            return
        from tool.connect_playback import ConnectError, Connection
        agent = self.audio_spec()["agent"]
        url = proxy_url(agent)
        expect = self.expect("connection", "first connection of the playback page", {
            "deployment": spec["deployment"], "selection": json.loads(self.selection_file.read_text()),
            "scope": {"adoption": False, "playback_acceptance": True,
                      "layout_change": PLAYBACK_LAYOUT_CHANGE.format(agent=agent["id"], url=url)}})
        try:
            Connection(self.host, base=self.base, verbose=self.verbose, run=self.run, say=self.say,
                       expect=expect).connect()
        except ConnectError as error:
            raise InstallError(f"The playback connection did not complete: {error}") from None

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
        config = [f"install_config_file={self.config_file}"] if self.config_file.exists() else []
        self.ansible("install-pi-target.yml", f"install_spec_file={self.spec_file}", *config,
                     f"install_selection_file={self.selection_file}")

    def deploy(self) -> None:
        committed = self.committed()
        if committed is not None:
            if committed["selection"]["candidate"] != json.loads(self.selection_file.read_text()):
                raise InstallError("The Pi already runs another release; update it from the System page instead")
            self.say("Already deployed; skipped")
            return
        argv = [str(BIN / "python"), "-m", "tool.deployment_operator", "deploy", "--host", self.address,
                "--user", self.user, "--known-hosts", str(self.folder / "known_hosts"),
                "--spec", str(self.spec_file), "--evidence", str(self.folder / "evidence"),
                "--selection", str(self.selection_file)] + (["--verbose"] if self.verbose else [])
        spec = json.loads(self.spec_file.read_text())
        argv += self.expect("deploy", "first installation of the release you chose", {
            "deployment": spec["deployment"], "selection": json.loads(self.selection_file.read_text()),
            "scope": {"adoption": False, "layout_change": None, "playback_acceptance": spec["require_playback"]}})
        if self.run(argv, cwd=ROOT, check=False).returncode != 0:
            raise InstallError("The first deploy did not complete; keep the evidence folder and read its message")

    def wifi_hotspot(self) -> None:
        if not self.wifi_setup:
            self.say("Skipped (--no-wifi-setup)")
            return
        self.ansible("deploy-wifi-setup.yml")

    def finish(self) -> None:
        self.ssh(f"sudo -n rm -f {INSTALL_DIR}/pending")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--host", required=True, help="the name given to 'tool.install_host init'")
    parser.add_argument("--version", help="install exactly this release instead of the newest Stable one")
    parser.add_argument("--channel", choices=("stable", "dev"), default="stable",
                        help="dev: the newest develop build, for development and test installations")
    parser.add_argument("--verbose", action="store_true", help="detailed progress of the deploys")
    parser.add_argument("--review", action="store_true",
                        help="approve each deploy step yourself instead of automatically when it is as expected")
    parser.add_argument("--no-audio", action="store_true",
                        help="install without the audio side and playback (a Pi without a sound card)")
    parser.add_argument("--no-wifi-setup", action="store_true",
                        help="install without the Wi-Fi setup hotspot (a Pi that always uses Ethernet)")
    args = parser.parse_args()
    try:
        Installer(args.host, version=args.version, channel=args.channel, verbose=args.verbose, audio=not args.no_audio,
                  review=args.review, wifi_setup=not args.no_wifi_setup).install()
    except (InstallError, HostError, OSError, ValueError, KeyError) as error:
        print(f"Installation stopped: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
