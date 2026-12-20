"""Render and install the protected Compose baseline of a first install (installer package P2).

Automates "Prepare the target baseline (first install)" in
docs/documentation/container-deployment.md: on the target, from the trusted tooling
checkout, render ``compose.dev.yml`` + ``compose.gateway.yml`` with a clean interpolation
environment taken from the target specification and the image selection, add the two
accepted layout additions (updater socket mount, HTTPS layout), check the result and
install it as root, mode 0600, at the specification's ``compose`` path.

It never replaces a different existing baseline (an identical one is left as it is), and
it never starts, stops or deploys anything; the operator's first ``deploy`` does that.

    sudo .venv/bin/python -m tool.deployment_baseline --spec SPEC --selection SELECTION
"""

import argparse
import copy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any

from tool.deployment_compose import (
    HTTPS_ENVIRONMENT, LOOPBACK, UPDATER_SOCKET_DIR, UPDATER_SOCKET_TARGET, WEB_TLS_PUBLIC_DIR,
    WEB_TLS_TARGET, ComposeError, encoded, https_parts, is_updater_mount, specification,
    with_https_layout,
)
from tool.deployment_local import LOCAL_CANDIDATE
from tool.deployment_native_source import NATIVE_CANDIDATE
from tool.deployment_state import candidate

TOOLS = Path(__file__).resolve().parents[1]
# Installer decision D4: the managed USB gateway on the same host is the supported layout.
FILES = {"managed": ("compose.dev.yml", "compose.gateway.yml")}
UPDATER_MOUNT = {"type": "bind", "source": UPDATER_SOCKET_DIR, "target": UPDATER_SOCKET_TARGET,
                 "read_only": True, "bind": {"create_host_path": False}}
TLS_MOUNT = {"type": "bind", "source": WEB_TLS_PUBLIC_DIR, "target": WEB_TLS_TARGET,
             "read_only": True, "bind": {"create_host_path": False}}


def references(spec: dict[str, Any], selection: dict[str, Any]) -> dict[str, str]:
    """The exact image references of a registry selection matching the target layout."""
    candidate(selection)
    if selection["kind"] in (LOCAL_CANDIDATE, NATIVE_CANDIDATE):
        raise ComposeError("The installer baseline needs a registry image selection")
    if selection["gateway"] != spec["gateway"] or selection["platform"] != spec["platform"]:
        raise ComposeError("Image selection and target layout differ")
    return {name: selection["images"][name]["reference"] for name in ("web", "ser2net")}


def environment(spec: dict[str, Any], images: dict[str, str]) -> dict[str, str]:
    """The complete interpolation environment, as the Ansible preview supplies it; nothing ambient."""
    return {
        "PATH": "/usr/sbin:/usr/bin:/sbin:/bin",
        "COMPOSE_DISABLE_ENV_FILE": "1",
        "RUSSOUND_WEB_IMAGE": images["web"],
        "RUSSOUND_SER2NET_IMAGE": images["ser2net"],
        "RUSSOUND_PLATFORM": spec["platform"],
        "RUSSOUND_DATA_DIR": spec["data_dir"],
        "RUSSOUND_UID": str(spec["uid"]),
        "RUSSOUND_GID": str(spec["gid"]),
        "RUSSOUND_PUBLISH_HOST": spec["publish_host"],
        "RUSSOUND_PUBLISH_PORT": str(spec["publish_port"]),
        "RUSSOUND_SERIAL_DEVICE": spec["serial_device"],
        "RUSSOUND_SERIAL_GID": str(spec["serial_gid"]),
        "RUSSOUND_SERIAL_OPTIONS": "",
        "RUSSOUND_BACKEND_HOST": "",
        "RUSSOUND_BACKEND_PORT": "",
        "RUSSOUND_PLAYBACK_AGENTS": "",
        "RUSSOUND_ALLOWED_HOSTS": "",
        "RUSSOUND_ALLOWED_ORIGINS": "",
        "RUSSOUND_TRUSTED_PROXY_COUNT": "0",
    }


def check(spec: dict[str, Any]) -> None:
    if spec["gateway"] not in FILES:
        raise ComposeError("The installer supports the managed USB gateway only")
    if spec["publish_host"] != LOOPBACK:
        raise ComposeError("The HTTPS layout needs the web listener on 127.0.0.1 (publish_host)")
    if spec["adopt"]:
        raise ComposeError("A first-install baseline never adopts an existing project")


def with_additions(config: dict[str, Any]) -> dict[str, Any]:
    """The rendered layout plus exactly the two accepted additions, verified afterwards."""
    result = with_https_layout(config, copy.deepcopy(TLS_MOUNT))
    web = result["services"]["russound-web"]
    web["volumes"].append(copy.deepcopy(UPDATER_MOUNT))
    parts = https_parts(web)
    if not all(parts.values()) or sum(1 for mount in web["volumes"] if is_updater_mount(mount)) != 1:
        raise ComposeError("The baseline does not carry the complete HTTPS layout and updater mount")
    if any(web["environment"].get(key) != value for key, value in HTTPS_ENVIRONMENT.items()):
        raise ComposeError("The baseline's proxy settings differ from the HTTPS layout")
    if web["environment"].get("RUSSOUND_DEBUG") != "false":
        raise ComposeError("A new installation must not log at debug level")
    return result


def render(spec: dict[str, Any], selection: dict[str, Any], *, tools: Path = TOOLS,
           run: Any = subprocess.run) -> dict[str, Any]:
    spec = specification(spec)
    check(spec)
    images = references(spec, selection)
    docker = shutil.which("docker")
    if docker is None:
        raise ComposeError("docker is not installed")
    argv = [docker, "compose", "--env-file", "/dev/null", "--project-name", spec["project"]]
    for name in FILES[spec["gateway"]]:
        argv += ["-f", str(tools / name)]
    result = run(argv + ["config", "--format", "json"], cwd=tools, env=environment(spec, images),
                 capture_output=True, text=True, timeout=60, check=False)
    if result.returncode != 0:
        raise ComposeError("docker compose could not render the baseline: " + result.stderr.strip()[-300:])
    config = json.loads(result.stdout)
    if set(config.get("services", {})) != {"russound-web", "russound-ser2net"}:
        raise ComposeError("The rendered baseline has unexpected services")
    for service, name in (("russound-web", "web"), ("russound-ser2net", "ser2net")):
        if config["services"][service].get("image") != images[name]:
            raise ComposeError("The rendered baseline names other images than the selection")
    return with_additions(config)


def install(path: Path, config: dict[str, Any]) -> str:
    """Write ``config`` as root 0600; "unchanged" for an identical existing file, never a replacement."""
    if os.geteuid() != 0:
        raise ComposeError("Installing the baseline requires root")
    raw = encoded(config)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.parent.is_symlink() or path.is_symlink():
        raise ComposeError("The baseline path must not be a symlink")
    if path.exists():
        if path.read_bytes() == raw:
            return "unchanged"
        raise ComposeError(f"{path} already exists with other content; the installer never replaces a baseline")
    temporary = path.with_name("." + path.name + ".new")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, "wb") as target:
            target.write(raw)
            target.flush()
            os.fsync(target.fileno())
        os.chown(temporary, 0, 0)
        os.rename(temporary, path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
    directory = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)
    return "installed"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--spec", type=Path, required=True)
    parser.add_argument("--selection", type=Path, required=True)
    args = parser.parse_args()
    try:
        spec = json.loads(args.spec.read_text())
        config = render(spec, json.loads(args.selection.read_text()))
        outcome = install(Path(spec["compose"]), config)
    except (ComposeError, OSError, ValueError, KeyError) as error:
        print(f"Baseline not installed: {error}", file=sys.stderr)
        return 1
    print(json.dumps({"compose": spec["compose"], "outcome": outcome}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
