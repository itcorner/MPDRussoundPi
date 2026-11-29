"""Per-Pi controller files for the installer (docs/plans/general_open_installer.md, package P3).

Everything the controller keeps for one Pi lives in ``~/.config/russound/<host>/``:

    inventory.yaml   the Ansible inventory with only this host and its pinned host key
    known_hosts      the pinned SSH host key (never updated implicitly)
    target.json      the target specification for the operator
    audio.json       the audio specification for ``audio-deploy`` (deployment record and audio user)
    web-ca.crt       the Pi's public web CA copy (written by deploy-web-tls.yml)
    evidence/        private operator evidence

so a second Pi never reads or overwrites the first one's files. Existing files are never
replaced; ``init`` refuses a folder that already exists.

    python -m tool.install_host init --host musicpi --address 192.168.1.105 --user musicpi
    python -m tool.install_host show --host musicpi
    python -m tool.install_host audio --host musicpi   # adds audio.json to an older folder

The host key is pinned on first contact: ``init`` scans it, shows its fingerprint and asks
the operator to confirm on the terminal (compare it on the Pi's console where possible), or
takes an already pinned file with ``--known-hosts-from``.
"""

import argparse
import ipaddress
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import Any, Callable

import yaml

from tool.deployment_compose import ComposeError, specification

BASE = Path.home() / ".config" / "russound"
HOST = re.compile(r"[a-z0-9][a-z0-9-]{0,62}")
USER = re.compile(r"[a-z_][a-z0-9_-]{0,31}")
DNS = re.compile(r"(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*")
# The reference layout (installer decisions D2 and D4): managed USB gateway on the same Pi,
# web listener on loopback behind the HTTPS proxy.
DEFAULT_SPEC: dict[str, Any] = {
    "schema_version": 1, "deployment": "russound", "project": "russound",
    "compose": "/etc/mpdrussoundpi-deploy/russound-compose.json", "data_dir": "/srv/russound",
    "uid": 1000, "gid": 1000, "gateway": "managed", "platform": "linux/arm64",
    "publish_host": "127.0.0.1", "publish_port": 8000, "serial_device": "/dev/ttyUSB0",
    "serial_gid": 20, "require_controller": True, "require_playback": False, "adopt": False,
}


class HostError(ValueError):
    """The per-host files could not be created; nothing was replaced."""


def folder(host: str, base: Path = BASE) -> Path:
    if not HOST.fullmatch(host):
        raise HostError("Use a plain host name: lowercase letters, digits and dashes")
    return base / host


def check_address(address: str) -> str:
    try:
        ipaddress.ip_address(address)
        return address
    except ValueError:
        if DNS.fullmatch(address.lower()):
            return address.lower()
    raise HostError("The address must be an IP address or a DNS name")


def inventory(host: str, address: str, user: str, directory: Path) -> dict[str, Any]:
    return {"all": {"hosts": {host: {
        "ansible_host": address,
        "ansible_user": user,
        "ansible_ssh_common_args": (f"-o UserKnownHostsFile={directory / 'known_hosts'} "
                                    "-o StrictHostKeyChecking=yes"),
        "web_tls_ca_copy": str(directory / "web-ca.crt"),
        # Raspberry Pi OS ships one system Python; naming it avoids the discovery warning.
        "ansible_python_interpreter": "/usr/bin/python3",
    }}}}


def target(**changes: Any) -> dict[str, Any]:
    value = {**DEFAULT_SPEC, **changes}
    try:
        return specification(value)
    except (ComposeError, ValueError) as error:
        raise HostError(f"Invalid target specification: {error}") from None


def scan(address: str, run: Callable[..., Any] = subprocess.run) -> str:
    """The Pi's ED25519 host key line, keyed by the address the inventory connects to."""
    result = run(["ssh-keyscan", "-T", "10", "-t", "ed25519", address], capture_output=True, text=True,
                 timeout=30, check=False)
    lines = [line for line in result.stdout.splitlines() if line and not line.startswith("#")]
    if result.returncode != 0 or len(lines) != 1 or lines[0].split()[1:2] != ["ssh-ed25519"]:
        raise HostError(f"Could not read the SSH host key of {address}; is the Pi up and SSH enabled?")
    return lines[0] + "\n"


def fingerprint(line: str, run: Callable[..., Any] = subprocess.run) -> str:
    result = run(["ssh-keygen", "-lf", "-"], input=line, capture_output=True, text=True, timeout=30, check=False)
    parts = result.stdout.split()
    if result.returncode != 0 or len(parts) < 2 or not parts[1].startswith("SHA256:"):
        raise HostError("Could not compute the host key fingerprint")
    return parts[1]


def confirm_on_terminal(address: str, print_fingerprint: str) -> bool:
    with open("/dev/tty", "r", encoding="utf-8") as source, open("/dev/tty", "w", encoding="utf-8") as terminal:
        terminal.write(f"SSH host key of {address}: ED25519 {print_fingerprint}\n"
                       "Compare it with 'ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub' on the Pi's console "
                       "if you can.\nType 'trust' to pin this key: ")
        terminal.flush()
        return source.readline().strip() == "trust"


def write_private(path: Path, data: bytes) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as target_file:
        target_file.write(data)


def init(host: str, address: str, user: str, *, base: Path = BASE, known_hosts_from: Path | None = None,
         spec_changes: dict[str, Any] | None = None, run: Callable[..., Any] = subprocess.run,
         confirm: Callable[[str, str], bool] = confirm_on_terminal) -> Path:
    directory = folder(host, base)
    address = check_address(address)
    if not USER.fullmatch(user):
        raise HostError("The SSH user must be a plain Linux user name")
    spec = target(**(spec_changes or {}))
    if directory.exists() or directory.is_symlink():
        raise HostError(f"{directory} already exists; the installer never replaces a Pi's files")
    if known_hosts_from is not None:
        pinned = known_hosts_from.read_text()
        if not pinned.strip():
            raise HostError("The known-hosts file to import is empty")
    else:
        line = scan(address, run)
        if not confirm(address, fingerprint(line, run)):
            raise HostError("The host key was not confirmed; nothing was written")
        pinned = line
    base.mkdir(mode=0o700, parents=True, exist_ok=True)
    directory.mkdir(mode=0o700)
    write_private(directory / "known_hosts", pinned.encode())
    write_private(directory / "inventory.yaml",
                  yaml.safe_dump(inventory(host, address, user, directory), sort_keys=False).encode())
    write_private(directory / "target.json", (json.dumps(spec, indent=2) + "\n").encode())
    write_private(directory / "audio.json",
                  (json.dumps(audio_spec(host, address, user, spec), indent=2) + "\n").encode())
    (directory / "evidence").mkdir(mode=0o700)
    return directory


def audio_spec(host: str, address: str, user: str, spec: dict[str, Any]) -> dict[str, Any]:
    """The audio side is its own deployment record; the SSH user is the audio user (reference layout).

    The agent is named after the host; the web app on the same Pi reaches its proxy by the fixed
    name ``mpdrussoundpi-agent`` (``access: local``, independent of the Pi's address). The
    controller address is kept as ``proxy_host`` and must be an IPv4 literal (the certificate
    names it too).
    """
    value: dict[str, Any] = {"schema_version": 1, "deployment": f"{spec['deployment']}-audio", "user": user}
    try:
        if ipaddress.ip_address(address).version != 4:
            return value
    except ValueError:
        return value  # a DNS name: the agent needs the Pi's fixed IPv4 address
    return {**value, "schema_version": 2, "agent": {"id": host, "proxy_host": address, "access": "local"},
            "web": {"project": spec["project"], "secrets_dir": spec["data_dir"].rstrip("/") + "/secrets",
                    "uid": spec["uid"], "gid": spec["gid"]}}


def add_audio(host: str, base: Path = BASE) -> Path:
    """Write audio.json into an existing folder from its inventory and target.

    An existing schema-1 file (audio only) is moved aside to ``audio.json.schema-1``; any other
    existing file is never replaced."""
    directory = folder(host, base)
    if not directory.is_dir():
        raise HostError(f"No files for {host}; run 'init' first")
    entry = yaml.safe_load((directory / "inventory.yaml").read_text())["all"]["hosts"][host]
    spec = json.loads((directory / "target.json").read_text())
    value = audio_spec(host, entry["ansible_host"], entry["ansible_user"], spec)
    path = directory / "audio.json"
    if path.exists() or path.is_symlink():
        current = json.loads(path.read_text()) if path.is_file() and not path.is_symlink() else None
        aside = directory / "audio.json.schema-1"
        if (not isinstance(current, dict) or current.get("schema_version") != 1 or value["schema_version"] != 2
                or aside.exists() or aside.is_symlink()):
            raise HostError(f"{path} already exists; the installer never replaces a Pi's files")
        os.rename(path, aside)
    write_private(path, (json.dumps(value, indent=2) + "\n").encode())
    return path


def show(host: str, base: Path = BASE) -> dict[str, str]:
    directory = folder(host, base)
    if not directory.is_dir():
        raise HostError(f"No files for {host}; run 'init' first")
    return {name: str(directory / name)
            for name in ("inventory.yaml", "known_hosts", "target.json", "audio.json", "web-ca.crt", "evidence")}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="action", required=True)
    create = sub.add_parser("init", help="create the files for a new Pi")
    create.add_argument("--host", required=True, help="inventory name, for example musicpi")
    create.add_argument("--address", required=True, help="IP address or DNS name the controller connects to")
    create.add_argument("--user", required=True, help="SSH user on the Pi")
    create.add_argument("--known-hosts-from", type=Path, help="import an already pinned known-hosts file")
    create.add_argument("--uid", type=int, help="service UID on the Pi (default 1000)")
    create.add_argument("--gid", type=int, help="service GID on the Pi (default 1000)")
    create.add_argument("--serial-device", help="USB serial adapter (default /dev/ttyUSB0)")
    create.add_argument("--serial-gid", type=int, help="group owning the serial device (default 20, dialout)")
    listing = sub.add_parser("show", help="print the file paths of a Pi")
    listing.add_argument("--host", required=True)
    adding = sub.add_parser("audio", help="add audio.json to a folder created before it existed")
    adding.add_argument("--host", required=True)
    args = parser.parse_args()
    try:
        if args.action == "init":
            changes = {key: value for key, value in (
                ("uid", args.uid), ("gid", args.gid), ("serial_device", args.serial_device),
                ("serial_gid", args.serial_gid)) if value is not None}
            directory = init(args.host, args.address, args.user, known_hosts_from=args.known_hosts_from,
                             spec_changes=changes)
            print(json.dumps({"host": args.host, "folder": str(directory)}))
        elif args.action == "audio":
            print(json.dumps({"host": args.host, "audio": str(add_audio(args.host))}))
        else:
            print(json.dumps(show(args.host), indent=2))
    except (HostError, OSError) as error:
        print(f"Not created: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
