"""Connect the web app to the playback agent on the same Pi (installer A5).

Run on the controller after a successful ``audio-deploy`` with an agent (audio.json schema 2):

    .venv/bin/python -m tool.connect_playback --host musicpi

1. On the Pi, ``tool.deployment_playback_connect`` writes the Compose input with the playback
   connection beside the current one (never replacing a file) and checks the token and proxy
   certificate copies the web service reads.
2. ``target.json`` in the Pi's folder points to it and requires playback acceptance; the
   previous file is kept as ``target.json.before-playback``.
3. The updater gets the new specification, so later updates from the System page keep the
   connection.
4. The operator's ``deploy`` applies it as a reviewed update with the running images: the review
   names the layout change, you approve it, and the checks require the web app's playback health.

Each step is skipped when it is already done, so the same command continues after a stop.
"""

import argparse
import json
from pathlib import Path
import subprocess
import sys
import time
from typing import Any, Callable

import yaml

from tool.install_host import BASE, folder

ROOT = Path(__file__).resolve().parents[1]
PLAYS = ROOT / "ansible" / "playbooks"
BIN = Path(sys.executable).parent
TOOLS = "/opt/mpdrussoundpi-deploy"


class ConnectError(RuntimeError):
    """A step did not complete; the message names what to do."""


class Connection:
    def __init__(self, host: str, *, base: Path = BASE, verbose: bool = False,
                 run: Callable[..., Any] = subprocess.run, say: Callable[[str], None] | None = None,
                 expect: list[str] | None = None) -> None:
        self.folder = folder(host, base)
        if not (self.folder / "inventory.yaml").is_file():
            raise ConnectError(f"No files for {host}; run 'python -m tool.install_host init' first")
        entry = yaml.safe_load((self.folder / "inventory.yaml").read_text())["all"]["hosts"][host]
        self.address, self.user = entry["ansible_host"], entry["ansible_user"]
        self.spec_file, self.audio_file = self.folder / "target.json", self.folder / "audio.json"
        if not self.audio_file.is_file():
            raise ConnectError("audio.json is missing; run 'python -m tool.install_host audio' and audio-deploy first")
        # The installer's expectation of the review (``--expect``); the command itself always asks.
        self.verbose, self.run, self.expect = verbose, run, expect or []
        self.say = say or (lambda line: print(f"[{time.strftime('%H:%M:%S')}] {line}", file=sys.stderr, flush=True))

    def compose_on_pi(self) -> dict[str, str]:
        request = json.dumps({"spec": json.loads(self.spec_file.read_text()),
                              "audio": json.loads(self.audio_file.read_text())})
        argv = ["ssh", "-o", f"UserKnownHostsFile={self.folder / 'known_hosts'}", "-o", "StrictHostKeyChecking=yes",
                "-o", "BatchMode=yes", f"{self.user}@{self.address}",
                f"cd {TOOLS} && sudo -n .venv/bin/python -m tool.deployment_playback_connect"]
        result = self.run(argv, input=request, capture_output=True, text=True, timeout=120, check=False)
        if result.returncode != 0:
            raise ConnectError(result.stderr.strip()[-400:] or "The Pi did not write the connected Compose input")
        return json.loads(result.stdout)

    def update_spec(self, compose: str) -> bool:
        spec = json.loads(self.spec_file.read_text())
        if spec["compose"] == compose and spec["require_playback"] is True:
            return False
        # Already connected (by address): this is the switch to the agent's fixed name.
        kept = self.folder / ("target.json.before-agent-name" if spec["require_playback"] is True
                              else "target.json.before-playback")
        if kept.exists() or kept.is_symlink():
            raise ConnectError(f"{kept} exists from an earlier attempt; compare it with target.json by hand")
        self.spec_file.rename(kept)
        data = (json.dumps({**spec, "compose": compose, "require_playback": True}, indent=2) + "\n").encode()
        import os
        fd = os.open(self.spec_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "wb") as target:
            target.write(data)
        return True

    def step(self, argv: list[str], failure: str) -> None:
        if self.run(argv, cwd=ROOT, check=False).returncode != 0:
            raise ConnectError(failure)

    def connect(self) -> None:
        self.say("Writing the connected Compose input on the Pi")
        result = self.compose_on_pi()
        self.say(f"Compose input {result['compose']} ({result['status']})")
        if self.update_spec(result["compose"]):
            self.say("target.json now requires playback (previous copy: target.json.before-playback)")
        self.say("Giving the updater the new specification")
        self.step([str(BIN / "ansible-playbook"), "-i", str(self.folder / "inventory.yaml"),
                   str(PLAYS / "deploy-updater.yml"), "-e", f"updater_target_spec={self.spec_file}",
                   "-e", f"updater_audio_spec={self.audio_file}"],
                  "deploy-updater.yml did not complete; fix the cause it names, then run the same command again")
        self.say("Applying the connection as a reviewed update" + ("" if self.expect else " (approve it below)"))
        self.step([str(BIN / "python"), "-m", "tool.deployment_operator", "deploy", "--host", self.address,
                   "--user", self.user, "--known-hosts", str(self.folder / "known_hosts"),
                   "--spec", str(self.spec_file), "--evidence", str(self.folder / "evidence")]
                  + (["--verbose"] if self.verbose else []) + self.expect,
                  "The update did not complete; keep the evidence folder and read its message")
        self.say("The playback page is connected")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--host", required=True, help="the name given to 'tool.install_host init'")
    parser.add_argument("--verbose", action="store_true", help="detailed progress of the update")
    args = parser.parse_args()
    try:
        Connection(args.host, verbose=args.verbose).connect()
        return 0
    except (ConnectError, OSError, ValueError, KeyError) as error:
        print(f"Not connected: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
