"""Concrete Linux development deployment for prepared, self-contained Compose inputs.

Only the selected project's web and/or managed gateway are changed.
Native services, networks, credentials and data paths are never migrated.
"""

import copy
from itertools import chain
import json
import os
from pathlib import Path
import re
import shutil
import socket
import stat
import subprocess
import sys
import time
from typing import Any, Callable, Protocol
from uuid import uuid4

from tool.deployment_backup import MAX_BYTES, FileBackup, extended_metadata, source_info
from tool.deployment_build import archive_identity, digest_stream, image_identity, local_engine
from tool.deployment_files import checked_directory, is_mapping
from tool.deployment_images import DIGEST, components
from tool.deployment_inputs import attributes, read_file, write_file
from tool.deployment_local import LOCAL_CANDIDATE
from tool.deployment_native_source import NATIVE_CANDIDATE, NativeError
from tool.deployment_preflight import check_data, check_port, check_serial, mode_access, overlap, safe_path
from tool.deployment_runner import DevelopmentRun, RunHooks
from tool.deployment_state import StateError, StateStore, candidate, identity, operation_id


# The one layout addition an update may make: the read-only directory that holds the
# updater service's Unix socket (see docs/plans/general_done_user-triggered-image-updates.md).
# It lives outside the data root, so file backups never meet the socket.
UPDATER_SOCKET_DIR = "/var/lib/mpdrussoundpi-updater/socket"
UPDATER_SOCKET_TARGET = "/run/mpdrussoundpi-updater"
UPDATER_LAYOUT_CHANGE = "adds the read-only updater socket mount to the web service"


def is_updater_mount(mount: Any) -> bool:
    return (is_mapping(mount) and mount.get("type") == "bind" and mount.get("source") == UPDATER_SOCKET_DIR
            and mount.get("target") == UPDATER_SOCKET_TARGET and mount.get("read_only") is True
            and set(mount) <= {"type", "source", "target", "read_only", "bind"}
            and mount.get("bind", {}).get("create_host_path", False) is False)


# HTTPS for the web UI (docs/plans/general_done_web-ui-https.md): the web listener moves to loopback
# behind the host's Caddy proxy, the app trusts that one proxy and refuses plain-HTTP logins, and the
# proxy certificate's public facts are mounted for the Status page. All three parts or none.
WEB_TLS_PUBLIC_DIR = "/etc/mpdrussoundpi-web-tls/public"
WEB_TLS_TARGET = "/run/web-tls"
WEB_TLS_STATUS = WEB_TLS_PUBLIC_DIR + "/status.json"
WEB_TLS_CA = "/etc/mpdrussoundpi-web-tls/ca/ca.crt"
WEB_TLS_PROXY_UNIT = "mpdrussoundpi-web-proxy.service"
HTTPS_ENVIRONMENT = {"RUSSOUND_TRUSTED_PROXY_COUNT": "1", "RUSSOUND_REQUIRE_HTTPS_LOGIN": "true"}
LOOPBACK = "127.0.0.1"
HTTPS_LAYOUT_CHANGE = ("moves the web listener to 127.0.0.1 behind the HTTPS proxy, trusts that proxy, refuses "
                       "logins over plain HTTP and mounts the certificate status read-only")


def is_web_tls_mount(mount: Any) -> bool:
    return (is_mapping(mount) and mount.get("type") == "bind" and mount.get("source") == WEB_TLS_PUBLIC_DIR
            and mount.get("target") == WEB_TLS_TARGET and mount.get("read_only") is True
            and set(mount) <= {"type", "source", "target", "read_only", "bind"}
            and mount.get("bind", {}).get("create_host_path", False) is False)


def https_parts(service: dict[str, Any]) -> dict[str, bool]:
    """Which parts of the HTTPS layout a web service carries."""
    environment = service.get("environment") or {}
    ports = service.get("ports") or []
    return {
        "mount": any(is_web_tls_mount(mount) for mount in service.get("volumes", [])),
        "environment": any(key in environment for key in HTTPS_ENVIRONMENT),
        "exact_environment": all(environment.get(key) == value for key, value in HTTPS_ENVIRONMENT.items()),
        "loopback": len(ports) == 1 and is_mapping(ports[0]) and ports[0].get("host_ip") == LOOPBACK,
    }


def with_https_layout(config: dict[str, Any], mount: dict[str, Any]) -> dict[str, Any]:
    result = copy.deepcopy(config)
    web = result["services"]["russound-web"]
    web.setdefault("volumes", []).append(mount)
    web["environment"] = {**web.get("environment", {}), **HTTPS_ENVIRONMENT}
    web["ports"][0]["host_ip"] = LOOPBACK
    return result


# The playback connection (installer A5, docs/plans/general_open_installer.md): the web service learns the
# one playback agent on the same Pi, reached through its TLS proxy, with the token and the proxy
# certificate under the existing read-only secrets bind. Only from empty to exactly this shape.
PLAYBACK_AGENTS = "RUSSOUND_PLAYBACK_AGENTS"
PLAYBACK_PROXY_PORT = 8443
PLAYBACK_LAYOUT_CHANGE = "connects the web app to the playback agent {agent} at {url}"
# The agent on the same Pi by a fixed name instead of its LAN address (network relocation idea,
# aspect 2): Docker maps the name to the host's docker0 address, independent of Wi-Fi, Ethernet
# and DHCP. The name form needs exactly this extra_hosts entry on the web service.
AGENT_HOST = "mpdrussoundpi-agent"
AGENT_EXTRA_HOST = AGENT_HOST + ":host-gateway"
PLAYBACK_NAME_CHANGE = ("switches the playback connection of agent {agent} from {old} to {url} "
                        "(a fixed name through the Docker host gateway, independent of the Pi's address)")


def playback_agents_value(agent_id: str, proxy_host: str) -> str:
    """The exact environment value of the playback connection."""
    return json.dumps([{"agent_id": agent_id, "url": f"https://{proxy_host}:{PLAYBACK_PROXY_PORT}",
                        "token_file": f"/run/secrets/{agent_id}-playback-token",
                        "tls_ca_file": f"/run/secrets/{agent_id}-proxy.crt"}], separators=(",", ":"))


def playback_connection(value: Any) -> tuple[str, str] | None:
    """(agent ID, URL) when ``value`` is exactly a playback connection this tooling writes, else None.

    The URL names the proxy by its IPv4 address (installer A5) or by ``AGENT_HOST``.
    """
    import ipaddress
    try:
        agents = json.loads(value) if isinstance(value, str) else None
        if not isinstance(agents, list) or len(agents) != 1 or not is_mapping(agents[0]):
            return None
        agent = agents[0]
        agent_id, url = agent.get("agent_id"), agent.get("url")
        host = url.removeprefix("https://").removesuffix(f":{PLAYBACK_PROXY_PORT}") if isinstance(url, str) else ""
        if (not isinstance(agent_id, str) or not re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", agent_id)
                or (host != AGENT_HOST and ipaddress.ip_address(host).version != 4)
                or value != playback_agents_value(agent_id, host)):
            return None
        return agent_id, url
    except ValueError:
        return None


def by_name(connection: tuple[str, str] | None) -> bool:
    return connection is not None and connection[1] == f"https://{AGENT_HOST}:{PLAYBACK_PROXY_PORT}"


def _sorted_volumes(config: dict[str, Any]) -> dict[str, Any]:
    result = copy.deepcopy(config)
    for service in result.get("services", {}).values():
        if isinstance(service, dict) and isinstance(service.get("volumes"), list):
            service["volumes"] = sorted(service["volumes"], key=lambda mount: json.dumps(mount, sort_keys=True))
    return result


def layout_changes(previous: dict[str, Any], current: dict[str, Any]) -> tuple[dict[str, Any], list[str]] | None:
    """The accepted layout additions from ``previous`` to ``current``: the new layout and the review texts.

    Four named, forward-only additions exist: the updater socket mount, the HTTPS layout, the
    playback connection, and switching that connection from the agent's address to its fixed
    name. None when anything else differs (including removing one of them again).
    """
    try:
        web = current["services"]["russound-web"]
        before = previous["services"]["russound-web"]
        added = [mount for mount in web.get("volumes", []) if mount not in before.get("volumes", [])]
    except (KeyError, TypeError, AttributeError):
        return None
    updater = [mount for mount in added if is_updater_mount(mount)]
    tls = [mount for mount in added if is_web_tls_mount(mount)]
    trial, texts = copy.deepcopy(previous), []
    if updater:
        trial["services"]["russound-web"].setdefault("volumes", []).append(updater[0])
        texts.append(UPDATER_LAYOUT_CHANGE)
    if tls and not https_parts(before)["mount"]:
        trial = with_https_layout(trial, tls[0])
        texts.append(HTTPS_LAYOUT_CHANGE)
    agents = (web.get("environment") or {}).get(PLAYBACK_AGENTS)
    connection = playback_connection(agents)
    previous_agents = (before.get("environment") or {}).get(PLAYBACK_AGENTS)
    previous_connection = playback_connection(previous_agents)
    trial_web = trial["services"]["russound-web"]
    if not previous_agents and connection is not None:
        trial_web["environment"] = {**(trial_web.get("environment") or {}), PLAYBACK_AGENTS: agents}
        if by_name(connection):
            trial_web["extra_hosts"] = [AGENT_EXTRA_HOST]
        texts.append(PLAYBACK_LAYOUT_CHANGE.format(agent=connection[0], url=connection[1]))
    elif (previous_connection is not None and not by_name(previous_connection) and by_name(connection)
          and connection is not None and connection[0] == previous_connection[0]):
        trial_web["environment"] = {**(trial_web.get("environment") or {}), PLAYBACK_AGENTS: agents}
        trial_web["extra_hosts"] = [AGENT_EXTRA_HOST]
        texts.append(PLAYBACK_NAME_CHANGE.format(agent=connection[0], old=previous_connection[1], url=connection[1]))
    if not texts or len(updater) > 1 or len(tls) > 1:
        return None
    return (trial, texts) if _sorted_volumes(trial) == _sorted_volumes(current) else None


class ComposeError(ValueError):
    """Target validation or service work failed; retain state and private evidence."""


def web_tls_ready() -> None:
    """The HTTPS proxy runs and has published its certificate status (deploy-web-tls.yml)."""
    status = Path(WEB_TLS_STATUS)
    if status.is_symlink() or not status.is_file() or status.parent.is_symlink():
        raise ComposeError("HTTPS certificate status is missing; run deploy-web-tls.yml first")
    active = subprocess.run(["systemctl", "is-active", "--quiet", WEB_TLS_PROXY_UNIT], check=False, timeout=30)
    if active.returncode != 0:
        raise ComposeError("The HTTPS proxy is not running; run deploy-web-tls.yml with web_tls_start=true first")


def encoded(value: Any) -> bytes:
    return (json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n").encode()


def private_read(path: Path) -> bytes:
    with checked_directory(path.parent, os.getuid(), private=False) as directory:
        return read_file(directory, path.name, os.getuid(), (0o400, 0o600))[0]


def private_write(path: Path, value: Any) -> None:
    with checked_directory(path.parent, os.getuid()) as directory:
        write_file(directory, path.name, encoded(value), owner=os.getuid(), group=os.getgid(), mode=0o400)


def paths(root: Path, *, state_root: Path | None = None) -> dict[str, Path]:
    """Create only explicitly requested private control storage; never repair it."""
    with checked_directory(root, os.getuid()):
        pass
    result: dict[str, Path] = {}
    for name in ("state", "incoming", "staging", "runtime", "backups", "evidence", "assets", "restores"):
        path = state_root if name == "state" and state_root is not None else root / name
        if not path.exists():
            path.mkdir(mode=0o700)
        with checked_directory(path, os.getuid()):
            pass
        result[name] = path
    return result


def specification(value: Any) -> dict[str, Any]:
    required = {"schema_version", "deployment", "project", "compose", "data_dir",
                "uid", "gid", "gateway", "platform", "publish_host", "publish_port",
                "serial_device", "serial_gid", "require_controller", "require_playback", "adopt"}
    if (not is_mapping(value) or set(value) != required or type(value["schema_version"]) is not int
            or value["schema_version"] != 1):
        raise ComposeError("Select exactly the documented development deployment fields")
    from tool.deployment_preflight import validate_request
    validate_request({key: value[key] for key in (
        "project", "data_dir", "uid", "gid", "gateway", "platform", "publish_host",
        "publish_port", "serial_device", "serial_gid")})
    identity(value["deployment"])
    for key in ("require_controller", "require_playback", "adopt"):
        if type(value[key]) is not bool:
            raise ComposeError("Acceptance and adoption choices must be explicit booleans")
    if value["gateway"] == "dummy" and not value["require_controller"]:
        raise ComposeError("Dummy acceptance must require a connected backend route")
    if value["gateway"] == "standalone" and (value["require_controller"] or value["require_playback"]):
        raise ComposeError("Standalone acceptance covers the gateway listener; require controller/playback on the web host")
    path = Path(value["compose"]) if isinstance(value["compose"], str) else Path()
    if not path.is_absolute() or ".." in path.parts or path == Path("/"):
        raise ComposeError("Compose input must be an explicit absolute private file")
    return copy.deepcopy(value)


class ComposeDeployment:
    def __init__(self, spec: dict[str, Any], selection: dict[str, Any], storage: dict[str, Path],
                 *, operation: str | None = None, restoring_native: bool = False):
        self.spec = specification(spec)
        candidate(selection)
        if selection["kind"] == NATIVE_CANDIDATE:
            raise ComposeError("Native source candidates require the native deployment workflow")
        self.selection = copy.deepcopy(selection)
        metadata = selection["manifest"] if selection["kind"] == LOCAL_CANDIDATE else selection
        if any(metadata[key] != spec[key] for key in ("gateway", "platform")):
            raise ComposeError("Image selection and target layout differ")
        self.operation = operation or str(uuid4())
        operation_id(self.operation)
        self.storage = storage
        self.store = StateStore(storage["state"], owner_uid=os.getuid())
        self.store.initialize()
        self.docker = ["docker", "--context", local_engine()]
        self.env = {key: value for key, value in os.environ.items()
                    if not key.startswith(("COMPOSE_", "DOCKER_", "RUSSOUND_"))}
        self.env["COMPOSE_DISABLE_ENV_FILE"] = "1"
        self.input = Path(spec["compose"])
        self.raw = private_read(self.input)
        self.input_attributes = attributes(self.input.stat())
        self.config: dict[str, Any] = json.loads(self.raw)
        self.config.setdefault("name", spec["project"])
        service_names = {"web": "russound-web", "ser2net": "russound-ser2net", "dummy": "russound-dummy"}
        self.services = {service_names[name]: name for name in components(spec["gateway"])}
        if spec["gateway"] == "dummy":
            if selection["kind"] != LOCAL_CANDIDATE:
                raise ComposeError("Dummy requires a pinned local web/dummy image bundle")
        self.committed = self.store.status()["deployments"].get(spec["deployment"], {}).get("committed")
        self.layout_change: str | None = None
        self.running_config: dict[str, Any] | None = None
        if restoring_native:
            state = self.store.status()
            pending = state["deployments"].get(spec["deployment"], {}).get("pending")
            if (not state["blocked"] or pending is None
                    or pending["candidate"]["kind"] != NATIVE_CANDIDATE
                    or state["reservation"] != {"schema_version": 1, "deployment": spec["deployment"],
                                               "operation": pending["operation"]}):
                raise ComposeError("Native baseline restoration requires its reserved native operation")
            self.committed = None
        if self.committed is not None:
            if self.committed["selection"]["candidate"]["kind"] == NATIVE_CANDIDATE:
                raise ComposeError("Native-to-Docker migration requires explicit native recovery, not Compose apply")
            previous_operation = self.committed["selection"]["operation"]
            previous = json.loads(private_read(storage["runtime"] / previous_operation / "active.json"))
            def without_images(value: dict[str, Any]) -> dict[str, Any]:
                result = copy.deepcopy(value)
                for service in result["services"].values():
                    service.pop("image", None)
                return result
            if without_images(previous) != without_images(self.config):
                changed = layout_changes(without_images(previous), without_images(self.config))
                if changed is None:
                    raise ComposeError("Recorded layout changed; settings/mount/network migration needs separate review")
                # Only the named additions are accepted, applied to the recorded layout (images stay recorded).
                self.running_config = previous
                images = {name: service.get("image") for name, service in previous["services"].items()}
                previous = changed[0]
                for name, image in images.items():
                    if image is not None:
                        previous["services"][name]["image"] = image
                self.layout_change = "; ".join(changed[1])
            self.config = previous
        self.validate_config()
        self.baseline: list[dict[str, Any]] | None = None
        self.engine_id: str | None = None
        self.asset = storage["assets"] / self.operation
        self.asset.mkdir(mode=0o700)
        private_write(self.asset / "compose.json", self.config)
        if self.running_config is not None:
            # Running containers still carry the recorded layout until apply.
            private_write(self.asset / "running.json", self.running_config)
        private_write(self.asset / "spec.json", self.spec)
        self.generated_play = self.asset / "apply.yml"
        self.inventory = self.asset / "inventory.yml"
        self.host = target_host()
        self.inventory.write_text(self.host + " ansible_connection=local ansible_python_interpreter=" + sys.executable + "\n")
        self.inventory.chmod(0o600)
        # The play contains only a fixed invocation of our shipped apply helper.
        self.generated_play.write_text(json.dumps([{
            "hosts": "all", "gather_facts": False,
            "tasks": [{"name": "Apply the approved project",
                       "ansible.builtin.command": {"argv": [
                           sys.executable, "-m", "tool.deployment_compose", "apply",
                           "{{ deployment_inputs.compose }}", "{{ deployment_images | to_json }}"]},
                       "environment": {"PYTHONPATH": str(Path(__file__).resolve().parents[1])},
                       "tags": ["deployment_required_apply"]}],
        }]))
        self.generated_play.chmod(0o600)
        self.recovery_sources = {"data": Path(spec["data_dir"]), "deployment": self.asset}

    def command(self, args: list[str], *, timeout: int = 60, output: Any = subprocess.PIPE) -> bytes:
        result = subprocess.run(self.docker + args, env=self.env, stdout=output,
                                stderr=subprocess.PIPE, timeout=timeout)
        if result.returncode:
            raise ComposeError("Docker/Compose action failed; inspect retained target state before retrying")
        return result.stdout or b""

    def compose(self, path: Path | None = None) -> list[str]:
        return ["compose", "--env-file", "/dev/null", "--project-name", self.spec["project"],
                "-f", str(path or self.asset / "compose.json")]

    def inspect_all(self) -> list[dict[str, Any]]:
        ids = self.command(["container", "ls", "--all", "--quiet", "--no-trunc"]).decode().split()
        return json.loads(self.command(["container", "inspect", *ids])) if ids else []

    def own(self, containers: list[dict[str, Any]]) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        for item in containers:
            labels: dict[str, Any] = item["Config"].get("Labels") or {}
            if labels.get("com.docker.compose.project") == self.spec["project"]:
                result.append(item)
        return result

    def validate_config(self) -> None:
        config, spec = self.config, self.spec
        if (not is_mapping(config) or set(config) - {"name", "services", "networks"}
                or not is_mapping(config.get("services")) or set(config["services"]) != set(self.services)
                or config.get("name", spec["project"]) != spec["project"]):
            raise ComposeError("Use one rendered self-contained Compose JSON with exactly the selected services")
        if b"${" in self.raw:
            raise ComposeError("Compose inputs must be fully rendered, not interpolated at deployment time")
        for name, service in config["services"].items():
            fields = {
                "image", "platform", "restart", "stop_grace_period", "user", "ports", "environment",
                "volumes", "logging", "healthcheck", "networks", "depends_on", "devices", "group_add",
                "extra_hosts", "command", "entrypoint", "init", "tty",
            }
            if (not is_mapping(service) or "build" in service or service.get("privileged")
                    or set(service) - fields
                    or service.get("network_mode") or service.get("pid") or service.get("ipc")
                    or service.get("volumes_from") or service.get("cap_add")
                    or service.get("user") != f'{spec["uid"]}:{spec["gid"]}'
                    or service.get("platform") != spec["platform"]
                    or not isinstance(service.get("image"), str)
                    or service.get("command") is not None or service.get("entrypoint") is not None
                    or service.get("healthcheck", {}).get("disable")):
                raise ComposeError("Unsupported build, privilege, identity, platform or disabled healthcheck")
            if name == "russound-web" and (service.get("devices") or service.get("group_add")):
                raise ComposeError("Web scope must not acquire gateway hardware permissions")
            if name == "russound-dummy" and (service.get("devices") or service.get("group_add")
                                            or service.get("environment", {}).get("RUSSOUND_DUMMY_TUI") != "false"):
                raise ComposeError("Automated dummy must be headless without serial device permissions")
            mounts_value: list[dict[str, Any]] = service.get("volumes", [])
            for mount in mounts_value:
                if name == "russound-web" and (is_updater_mount(mount) or is_web_tls_mount(mount)):
                    continue
                if (mount.get("type") != "bind" or not Path(mount.get("source", "")).is_absolute()
                        or not overlap(Path(mount["source"]), Path(spec["data_dir"]))
                        or mount.get("bind", {}).get("create_host_path", False)):
                    raise ComposeError("Every mount must be an existing bind strictly inside the approved data root")
                if Path(mount["source"]) == Path(spec["data_dir"]):
                    raise ComposeError("Mount specific data subdirectories, not the entire data root")
            if name != "russound-web" and spec["gateway"] != "standalone" and service.get("ports"):
                raise ComposeError("Managed gateway ports must not be published")
        for network in config.get("networks", {}).values():
            if network.get("driver", "bridge") != "bridge" or set(network) - {
                    "name", "external", "driver", "internal", "enable_ipv6", "ipam", "labels"}:
                raise ComposeError("Only ordinary bridge or explicitly reused networks are supported")
        if spec["gateway"] in ("managed", "standalone"):
            gateway = config["services"]["russound-ser2net"]
            devices = gateway.get("devices", [])
            if (len(devices) != 1 or devices[0].get("source") != spec["serial_device"]
                    or devices[0].get("target") != spec["serial_device"]
                    or str(spec["serial_gid"]) not in [str(item) for item in gateway.get("group_add", [])]):
                raise ComposeError("Managed serial device/group differs from reviewed hardware")
        if spec["gateway"] == "standalone":
            gateway = config["services"]["russound-ser2net"]
            self.validate_listener(gateway, 6666)
            environment = gateway.get("environment", {})
            if (gateway.get("volumes") or gateway.get("depends_on")
                    or set(environment) != {"RUSSOUND_SERIAL_DEVICE", "RUSSOUND_SERIAL_OPTIONS",
                                            "RUSSOUND_SER2NET_BIND", "RUSSOUND_SER2NET_PORT"}
                    or [str(item) for item in gateway.get("group_add", [])] != [str(spec["serial_gid"])]
                    or environment.get("RUSSOUND_SERIAL_DEVICE") != spec["serial_device"]
                    or environment.get("RUSSOUND_SER2NET_BIND") != "0.0.0.0"
                    or str(environment.get("RUSSOUND_SER2NET_PORT")) != "6666"):
                raise ComposeError("Standalone gateway must use the reviewed device and listener without mounts or dependencies")
            return
        web = config["services"]["russound-web"]
        expected = {"/config": "config", "/data": "data", "/logs": "logs", "/run/secrets": "secrets"}
        mounts = {mount["target"]: mount for mount in web.get("volumes", [])
                  if not is_updater_mount(mount) and not is_web_tls_mount(mount)}
        if set(mounts) != set(expected) or any(
                Path(mounts[target]["source"]) != Path(spec["data_dir"]) / child
                or bool(mounts[target].get("read_only")) != (child == "secrets")
                for target, child in expected.items()):
            raise ComposeError("Web mounts must preserve exactly config/data/logs/secrets")
        self.validate_listener(web, 8000)
        parts = https_parts(web)
        if (parts["mount"] or parts["environment"]) and not (
                parts["mount"] and parts["exact_environment"] and parts["loopback"]):
            # Trusting X-Forwarded-* on a port the network can reach lets any client claim HTTPS
            # or another address, so the proxy settings exist only with a loopback listener.
            raise ComposeError("The HTTPS layout needs all of: loopback listener, proxy settings and certificate mount")
        agents = web.get("environment", {}).get("RUSSOUND_PLAYBACK_AGENTS", "")
        if bool(agents) != spec["require_playback"]:
            raise ComposeError("Configured playback requires acceptance; disabled playback must have no agent input")
        # The only host mapping of the web service: the agent's fixed name, exactly when it is used.
        if web.get("extra_hosts", []) != ([AGENT_EXTRA_HOST] if by_name(playback_connection(agents)) else []):
            raise ComposeError("The web service maps exactly the playback agent's name when it connects by name, "
                               "and nothing else")
        if spec["gateway"] == "dummy":
            dummy = config["services"]["russound-dummy"]
            volumes = dummy.get("volumes", [])
            dependencies = web.get("depends_on")
            if (len(volumes) != 1 or volumes[0].get("target") != "/data"
                    or volumes[0].get("read_only") or Path(volumes[0]["source"]) != Path(spec["data_dir"]) / "dummy-data"
                    or web.get("environment", {}).get("RUSSOUND_BACKEND_HOST") != "russound-dummy"
                    or str(web.get("environment", {}).get("RUSSOUND_BACKEND_PORT")) != "6666"
                    or dummy.get("ports")
                    or not is_mapping(dependencies)
                    or not is_mapping(dependencies.get("russound-dummy"))
                    or dependencies["russound-dummy"].get("condition") != "service_healthy"):
                raise ComposeError("Dummy requires its isolated writable state bind and web-to-dummy route")

    def validate_listener(self, service: dict[str, Any], port: int) -> None:
        ports = service.get("ports", [])
        if (len(ports) != 1 or ports[0].get("target") != port
                or str(ports[0].get("published")) != str(self.spec["publish_port"])
                or ports[0].get("host_ip") != self.spec["publish_host"]
                or ports[0].get("protocol", "tcp") != "tcp"
                or ports[0].get("mode", "ingress") != "ingress"):
            raise ComposeError("Listener differs from the explicit reviewed TCP host and port")

    def current_signature(self, containers: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return sorted([{
            "id": item["Id"], "image": item["Image"],
            "mounts": sorted(item["Mounts"], key=lambda mount: mount["Destination"]),
            "config": item["Config"], "host": item["HostConfig"],
            "networks": {name: network["NetworkID"] for name, network in item["NetworkSettings"]["Networks"].items()},
        } for item in containers], key=lambda item: item["id"])

    def preflight(self) -> None:
        spec = self.spec
        if not sys.platform.startswith("linux") or os.geteuid() != 0:
            raise ComposeError("Concrete target deployment requires Linux root and a local Docker daemon")
        if private_read(self.input) != self.raw or attributes(self.input.stat()) != self.input_attributes:
            raise ComposeError("Reviewed Compose input changed")
        info = json.loads(self.command(["info", "--format", "{{json .}}"]))
        arch = {"aarch64": "arm64", "x86_64": "amd64"}.get(info["Architecture"], info["Architecture"])
        if (info["OSType"] + "/" + arch != spec["platform"]
                or any("rootless" in option or "userns" in option for option in info["SecurityOptions"])):
            raise ComposeError("Target platform or Docker namespace mode differs from the reviewed layout")
        if self.engine_id is not None and info["ID"] != self.engine_id:
            raise ComposeError("Docker daemon identity changed after review")
        self.engine_id = info["ID"]
        check_data(spec)
        web = self.config["services"].get("russound-web", {})
        if any(is_updater_mount(mount) for mount in web.get("volumes", [])):
            socket_dir = Path(UPDATER_SOCKET_DIR)
            if socket_dir.is_symlink() or not socket_dir.is_dir():
                raise ComposeError("Updater socket directory is missing; install the updater service first")
        if https_parts(web)["mount"]:
            web_tls_ready()
        validate_runtime_files(spec, web.get("environment", {}))
        self.configuration_present = True
        if spec["gateway"] != "standalone":
            path = Path(spec["data_dir"]) / "config/russound_config.json"
            # Guided setup (docs/plans/general_open_guided-first-time-setup.md, I4): without a
            # configuration the web app opens the setup in the browser. Accepted as exactly that;
            # an existing file must be a valid configuration, as before.
            self.configuration_present = path.exists() or path.is_symlink()
            if self.configuration_present:
                safe_path(path)
                # Validate the actual application configuration, not just its JSON shape.
                from web.config_types import validate_russound_config
                configuration = json.loads(path.read_bytes())
                validate_russound_config(configuration)
                if spec["require_controller"] and not configuration.get("zones"):
                    raise ComposeError("Controller acceptance requires explicit configured zone mappings")
        all_containers = self.inspect_all()
        own = self.own(all_containers)
        for item in all_containers:
            if item in own:
                continue
            if any(mount.get("Type") == "bind" and overlap(Path(mount["Source"]), Path(spec["data_dir"]))
                   for mount in item.get("Mounts", [])):
                raise ComposeError("Another container shares deployment data; no writers were stopped")
            devices: list[dict[str, Any]] = item["HostConfig"].get("Devices") or []
            if spec["gateway"] in ("managed", "standalone") and any(
                    device["PathOnHost"] == spec["serial_device"]
                    for device in devices):
                raise ComposeError("Another container owns the serial adapter")
        if own:
            names: list[Any] = [item["Config"]["Labels"].get("com.docker.compose.service") for item in own]
            if len(names) != len(self.services) or set(names) != set(self.services):
                raise ComposeError("Project contains unexpected, duplicated or missing services")
            # Compare actual Compose generation hashes before adopting/rerunning.
            hashes = {}
            running = self.asset / "running.json" if self.running_config is not None else None
            for line in self.command(self.compose(running) + ["config", "--hash", "*"]).decode().splitlines():
                name, checksum = line.split()
                hashes[name] = checksum
            for item in own:
                labels = item["Config"]["Labels"]
                if labels.get("com.docker.compose.config-hash") != hashes[labels["com.docker.compose.service"]]:
                    raise ComposeError("Running layout differs from supplied baseline; migration needs separate review")
            committed = self.store.status()["deployments"].get(spec["deployment"], {}).get("committed")
            if committed is None and not spec["adopt"]:
                raise ComposeError("Existing unrecorded installation requires explicit adoption approval")
            signature = self.current_signature(own)
            if self.baseline is not None and signature != self.baseline:
                raise ComposeError("Project identity changed after review")
            self.baseline = signature
        elif self.baseline:
            raise ComposeError("Reviewed installation disappeared")
        else:
            check_port(spec["publish_host"], spec["publish_port"])
            if spec["gateway"] in ("managed", "standalone"):
                check_serial(spec)
            self.baseline = []
        if Path(spec["data_dir"]).parent.stat().st_dev != self.storage["restores"].stat().st_dev:
            raise ComposeError("Recovery storage and live data must share a filesystem for preserved-tree activation")
        size = sum(path.stat().st_size for path in Path(spec["data_dir"]).rglob("*") if path.is_file())
        # Images are accounted independently by their actual Docker size.
        for image in {item["image"] for item in self.baseline}:
            actual = json.loads(self.command(["image", "inspect", image]))[0]
            if actual["Os"] + "/" + actual["Architecture"] != spec["platform"]:
                raise ComposeError("Previous runtime image platform differs from the declared recovery platform")
            size += actual["Size"]
        if size > MAX_BYTES - 64 * 1024**2:
            raise ComposeError("Recovery contents exceed the verified backup size limit")
        self.backup_estimate = 2 * size + 64 * 1024**2
        incoming = sum(image["bytes"] for image in self.selection.get("manifest", {}).get("images", {}).values())
        if shutil.disk_usage(self.storage["backups"]).free < 3 * size + incoming + 256 * 1024**2:
            raise ComposeError("Insufficient target space for incoming images, backup and isolated restore")

    def scope(self) -> dict[str, Any]:
        if self.baseline is None:
            raise ComposeError("Target scope requires a completed read-only preflight")
        return {"project": self.spec["project"], "services": sorted(self.services),
                "adoption": bool(self.baseline and self.spec["adopt"]),
                "controller_acceptance": self.spec["require_controller"],
                "playback_acceptance": self.spec["require_playback"],
                "listener": {"host": self.spec["publish_host"], "port": self.spec["publish_port"]},
                "offhost_free_bytes_required": self.backup_estimate,
                "backend": {key: self.config["services"].get("russound-web", {}).get("environment", {}).get(key)
                            for key in ("RUSSOUND_BACKEND_HOST", "RUSSOUND_BACKEND_PORT")},
                "native_services": "untouched", "existing_data_and_secrets": "preserved",
                "configuration": "present" if getattr(self, "configuration_present", True)
                                 else "absent: the web app opens the guided setup in the browser",
                **({"layout_change": self.layout_change} if self.layout_change else {})}

    def stop(self, *, recovery_operation: str | None = None) -> None:
        recovery_operation = self.operation if recovery_operation is None else recovery_operation
        operation_id(recovery_operation)
        self.preflight()
        self.command(self.compose() + ["stop", "--timeout", "30"], timeout=90)
        self.quiescent()
        images: dict[str, Any] = {}
        for name, component in self.services.items():
            item = next((entry for entry in self.baseline or []
                         if entry["config"]["Labels"]["com.docker.compose.service"] == name), None)
            if item is None:
                continue
            reference = item["image"]
            tag = f"mpdrussoundpi-recovery/{component}:{recovery_operation}"
            self.command(["image", "tag", reference, tag])
            archive = self.asset / (component + ".tar")
            with archive.open("xb") as output:
                os.fchmod(output.fileno(), 0o600)
                self.command(["image", "save", tag], timeout=600, output=output)
                output.flush()
                os.fchmod(output.fileno(), 0o400)
                os.fsync(output.fileno())
            image: dict[str, Any] = {"tag": tag, "reference": reference}
            with archive.open("rb") as source:
                image["config"] = archive_identity(source, image, self.spec["platform"], None)
                source.seek(0)
                image["sha256"], image["bytes"] = digest_stream(source)
            image["archive"] = archive.name
            images[component] = image
            self.quiescent()
        private_write(self.asset / "images.json", images)

    def quiescent(self) -> None:
        info = json.loads(self.command(["info", "--format", "{{json .}}"]))
        if self.engine_id is not None and info["ID"] != self.engine_id:
            raise ComposeError("Docker daemon identity changed while writers should be stopped")
        containers = self.inspect_all()
        own = self.own(containers)
        if any(item["State"]["Running"] or item["State"]["Restarting"] or item["State"]["Paused"] for item in own):
            raise ComposeError("Approved container writers are not stopped")
        if self.baseline is not None:
            if {item["Id"] for item in own} != {item["id"] for item in self.baseline}:
                raise ComposeError("Container identities changed while writers should be stopped")
        for item in containers:
            if item["State"]["Running"] and any(
                    mount.get("Type") == "bind" and overlap(Path(mount["Source"]), Path(self.spec["data_dir"]))
                    for mount in item.get("Mounts", [])):
                raise ComposeError("A container still writes deployment data")
        check_host_writers(Path(self.spec["data_dir"]))
        if self.spec["gateway"] in ("managed", "standalone"):
            check_serial(self.spec)

    def checks(self, images: dict[str, str]) -> dict[str, str]:
        return runtime_checks(self, images)

    def unchanged_images(self) -> dict[str, str] | None:
        if self.committed is None or self.committed["selection"]["candidate"] != self.selection:
            return None
        images = {self.services[entry["config"]["Labels"]["com.docker.compose.service"]]: entry["image"]
                  for entry in self.baseline or []}
        if set(images) != set(self.services.values()):
            raise ComposeError("Recorded project is incomplete")
        if self.selection["kind"] == LOCAL_CANDIDATE:
            if images != self.committed["selection"]["loaded_images"]:
                raise ComposeError("Running images differ from the committed pin")
        else:
            for name, reference in images.items():
                image = self.selection["images"][name]
                if reference not in (image["index_digest"], image["platform_digest"], image["config_digest"]):
                    raise ComposeError("Running registry image differs from committed metadata")
                actual = json.loads(self.command(["image", "inspect", reference]))[0]
                image_identity(actual, reference, self.spec["platform"], self.selection["revision"])
        return images

    def runner(self, verify_backup: Callable[[FileBackup], None],
               receive_bundle: Callable[[str, str], Path] | None = None) -> DevelopmentRun:
        self.preflight()
        private_write(self.asset / "baseline.json", self.baseline)
        return DevelopmentRun(
            store=self.store, deployment=self.spec["deployment"], host=self.host,
            bundle=self.storage["incoming"], manifest_sha256="", gateway=self.spec["gateway"],
            platform=self.spec["platform"], ansible=Path(sys.executable).parent / "ansible-playbook",
            playbook=self.generated_play, inventory=self.inventory,
            protected_inputs={"compose": self.asset / "compose.json"},
            recovery_sources=self.recovery_sources,
            **{name: self.storage[name] for name in ("staging", "runtime", "backups", "evidence")},
            required_apply=["apply"], required_checks=(
                ["containers", "gateway"] if self.spec["gateway"] == "standalone"
                else ["containers", "http", "backend", "playback"]),
            hooks=RunHooks(self.preflight, self.stop, self.quiescent, verify_backup, self.checks),
            operation=self.operation, selection=self.selection, receive_bundle=receive_bundle,
            scope=self.scope(), source_owner_uid=self.spec["uid"])


def target_host() -> str:
    """The target's own short host name for the review and the local apply inventory.

    Named in the reviewed plan so the operator sees which machine runs the update; an
    unusable name (empty, or not a valid identifier) falls back to ``localhost``.
    """
    name = socket.gethostname().split(".", 1)[0].lower()
    try:
        identity(name)
    except StateError:
        return "localhost"
    return name


def check_host_writers(root: Path, *, check_files: bool = True) -> None:
    """Reject open native writers and outstanding orchestration, not just containers."""
    for process in Path("/proc").iterdir():
        if not process.name.isdecimal() or int(process.name) == os.getpid():
            continue
        try:
            args = (process / "cmdline").read_bytes().split(b"\0")
            if any(b"ansible-playbook" in arg or b"AnsiballZ_" in arg for arg in args):
                raise ComposeError("Ansible work may still be active; investigate before recovery or backup")
            if not check_files:
                continue
            for descriptor in (process / "fd").iterdir():
                try:
                    target = Path(os.readlink(descriptor).removesuffix(" (deleted)"))
                    if not target.is_absolute() or not overlap(root, target):
                        continue
                    info = (process / "fdinfo" / descriptor.name).read_text()
                    flags = next(line.split()[1] for line in info.splitlines() if line.startswith("flags:"))
                    if int(flags, 8) & os.O_ACCMODE in (os.O_WRONLY, os.O_RDWR):
                        raise ComposeError("A native process still has deployment data open for writing")
                except FileNotFoundError:
                    continue
        except FileNotFoundError:
            continue
        except PermissionError:
            raise ComposeError("Cannot establish host writer quiescence from /proc") from None


def validate_runtime_files(spec: dict[str, Any], environment: dict[str, Any]) -> None:
    root = Path(spec["data_dir"])
    with checked_directory(root.parent, spec["uid"], private=False):
        pass
    source_info(root.lstat(), spec["uid"])
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        extended_metadata(fd)
    finally:
        os.close(fd)
    count = 0
    for folder in ("config", "data", "logs", "secrets") + (("dummy-data",) if spec["gateway"] == "dummy" else ()):
        for path in chain((root / folder,), (root / folder).rglob("*")):
            count += 1
            info = safe_path(path)
            if count > 10000 or not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)):
                raise ComposeError("Runtime trees exceed limits or contain special objects")
            source_info(info, spec["uid"])
            required = 5 if stat.S_ISDIR(info.st_mode) else 4 if folder == "secrets" else 6
            if not mode_access(info, spec["uid"], {spec["gid"]}, required):
                raise ComposeError("Service identity lacks required access to runtime data or protected inputs")
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            try:
                extended_metadata(fd)
            finally:
                os.close(fd)
    from web.playback_status import PlaybackAgentConfig, PlaybackStatusClient
    agents = PlaybackAgentConfig.from_json(environment.get("RUSSOUND_PLAYBACK_AGENTS") or None)
    if bool(agents) != spec["require_playback"]:
        raise ComposeError("Playback configuration and required acceptance differ")
    def secret(path: str) -> str:
        value = Path(path)
        if not value.is_relative_to("/run/secrets") or ".." in value.parts:
            raise ComposeError("Playback credentials and CA must use the protected /run/secrets bind")
        result = root / "secrets" / value.relative_to("/run/secrets")
        if not result.is_file():
            raise ComposeError("A required playback credential or CA file is missing")
        return str(result)
    for agent in agents or ():
        mapped = PlaybackAgentConfig(agent.base_url, agent.agent_id, secret(agent.token_file),
                                     secret(agent.tls_ca_file) if agent.tls_ca_file is not None else None)
        PlaybackStatusClient(mapped)


class RuntimeTarget(Protocol):
    spec: dict[str, Any]
    services: dict[str, str]

    def command(self, args: list[str], *, timeout: int = 60) -> bytes: ...
    def inspect_all(self) -> list[dict[str, Any]]: ...
    def own(self, containers: list[dict[str, Any]]) -> list[dict[str, Any]]: ...


def runtime_checks(target: RuntimeTarget, images: dict[str, str]) -> dict[str, str]:
    deadline = time.monotonic() + 60
    expected = {name: images[component] for name, component in target.services.items()}
    while True:
        own = target.own(target.inspect_all())
        if (len(own) != len(expected) or {
                item["Config"]["Labels"]["com.docker.compose.service"] for item in own} != set(expected)):
            raise ComposeError("Runtime service set differs from approved scope")
        if any(item["Image"] != expected[item["Config"]["Labels"]["com.docker.compose.service"]]
               or not item["State"]["Running"] or item["RestartCount"] for item in own):
            raise ComposeError("Runtime image, running state or restart count failed verification")
        if target.spec["gateway"] == "standalone":
            try:
                if all(item["State"].get("Health", {}).get("Status") == "healthy" for item in own):
                    with socket.create_connection(
                            (target.spec["publish_host"], target.spec["publish_port"]), timeout=5):
                        return dict.fromkeys(("containers", "gateway"), "passed")
            except OSError:
                if time.monotonic() >= deadline:
                    raise ComposeError("Published gateway TCP route failed; pending state and backup are retained") from None
            if time.monotonic() >= deadline:
                raise ComposeError("Gateway health/routing deadline exceeded; pending state is retained")
            time.sleep(1)
            continue
        web = next(item for item in own
                   if item["Config"]["Labels"]["com.docker.compose.service"] == "russound-web")
        script = (
            "import json,urllib.request\n"
            "def get(path):\n"
            " return json.load(urllib.request.urlopen('http://127.0.0.1:8000'+path,timeout=5))\n"
            "r=get('/api/rooms'); p=get('/api/playback/health')\n"
            "print(json.dumps({'http':True,'configured':not r.get('config_required',True),"
            "'backend':r.get('backend_status',{}).get('connected',False),"
            "'playback':p.get('status')=='ok','playback_configured':p.get('configured',False)}))")
        # Configured exactly when a configuration file exists (guided setup, I4): no file means the
        # web app waits for the setup in the browser; an existing file must load as configured.
        data_dir = target.spec.get("data_dir")
        expect_configured = data_dir is None or (Path(data_dir) / "config/russound_config.json").exists()
        try:
            status = json.loads(target.command(["exec", web["Id"], "python", "-c", script], timeout=20))
            passed = (status["configured"] == expect_configured
                      and (status["backend"] or not target.spec["require_controller"] or not expect_configured)
                      and (status["playback"] and status["playback_configured"]
                           if target.spec["require_playback"] else not status["playback_configured"])
                      and all(item["State"].get("Health", {}).get("Status") == "healthy" for item in own))
            if passed:
                # Check the published host route too, not only container loopback.
                import urllib.request
                host = target.spec["publish_host"]
                host = "127.0.0.1" if host == "0.0.0.0" else "::1" if host == "::" else host
                url_host = "[" + host + "]" if ":" in host else host
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                with opener.open(f'http://{url_host}:{target.spec["publish_port"]}/api/rooms', timeout=5) as response:
                    if response.status != 200:
                        raise ComposeError("Published host HTTP route did not return 200")
                config = getattr(target, "config", None)
                services = config.get("services") if is_mapping(config) else None
                web = services.get("russound-web") if is_mapping(services) else None
                if is_mapping(web) and isinstance(web.get("volumes", []), list) and https_parts(web)["mount"]:
                    https_route_check()
                return dict.fromkeys(("containers", "http", "backend", "playback"), "passed")
        except NativeError:
            raise
        except (ComposeError, OSError, ValueError):
            if time.monotonic() >= deadline:
                raise ComposeError("Runtime health/routing failed; pending state and backup are retained") from None
        if time.monotonic() >= deadline:
            raise ComposeError("Runtime health/routing deadline exceeded; pending state is retained")
        time.sleep(1)


def https_route_check() -> None:
    """The HTTPS layout's route: through the host's proxy, certificate verified against the local CA."""
    import http.client
    import ssl
    from urllib.parse import urlsplit

    url = urlsplit(str(json.loads(Path(WEB_TLS_STATUS).read_text())["https_url"]))
    if url.scheme != "https" or not url.hostname:
        raise ComposeError("HTTPS certificate status names no HTTPS address")
    context = ssl.create_default_context(cafile=WEB_TLS_CA)

    class Connection(http.client.HTTPSConnection):
        # Connect to this host's proxy but verify the certificate for the published name.
        def connect(self) -> None:
            raw = socket.create_connection((LOOPBACK, url.port or 443), timeout=5)
            self.sock = context.wrap_socket(raw, server_hostname=url.hostname)

    connection = Connection(url.hostname, url.port or 443, timeout=5, context=context)
    try:
        connection.request("GET", "/api/rooms", headers={"Host": url.netloc})
        if connection.getresponse().status != 200:
            raise ComposeError("HTTPS route through the proxy did not return 200")
    finally:
        connection.close()


def apply(path: Path, images: dict[str, str]) -> None:
    """Fixed Ansible consumer: replace images only, never build/pull/change data."""
    value: dict[str, Any] = json.loads(private_read(path))
    components = {"russound-web": "web", "russound-ser2net": "ser2net", "russound-dummy": "dummy"}
    if (not is_mapping(images) or set(images) != {components[name] for name in value["services"]}
            or any(not isinstance(image, str) or not DIGEST.fullmatch(image) for image in images.values())):
        raise ComposeError("Apply requires the exact verified target image-ID set")
    for name, service in value["services"].items():
        service["image"] = images[components[name]]
    output = path.parent / "active.json"
    private_write(output, value)
    docker: list[str] = ["docker", "--context", local_engine(), "compose", "--env-file", "/dev/null",
              "-p", value["name"], "-f", str(output)]
    env = {key: item for key, item in os.environ.items() if not key.startswith(("COMPOSE_", "DOCKER_"))}
    env["COMPOSE_DISABLE_ENV_FILE"] = "1"
    result = subprocess.run(docker + ["up", "--detach", "--no-build", "--pull", "never",
                                     "--wait", "--wait-timeout", "60"], env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120)
    if result.returncode:
        raise ComposeError("Approved Compose apply failed; no rollback was attempted")


if __name__ == "__main__":
    if len(sys.argv) != 4 or sys.argv[1] != "apply":
        raise SystemExit("Internal apply is invoked only by the controlled deployment runner")
    apply(Path(sys.argv[2]), json.loads(sys.argv[3]))
