"""Write the Compose input that connects the web app to the playback agent (installer A5).

Runs as root on the Pi, from the trusted tooling. It reads the protected Compose input the
target specification names, sets ``RUSSOUND_PLAYBACK_AGENTS`` to the one agent of the audio
specification (schema 2) and writes the result beside it as ``<name>-playback.json``, root
0600. With the agent's ``access`` ``local`` the URL names the proxy by its fixed name
(``mpdrussoundpi-agent`` through the Docker host gateway, with the web service's one
``extra_hosts`` entry); with ``lan`` (and in audio specifications without ``access``) by its
address. An existing address connection of the same agent is switched to the name (the fourth
named layout addition); anything else that differs is refused. It checks that the change is
exactly the named layout addition and that the token and proxy certificate copies (written by
``audio-deploy``) are where the web service reads them. It never replaces a file and never
deploys; the operator's ``deploy`` applies it.

    ssh pi 'cd /opt/mpdrussoundpi-deploy && sudo -n .venv/bin/python -m tool.deployment_playback_connect' \
        < '{"spec": <target.json>, "audio": <audio.json>}'

Prints ``{"compose": <path>, "status": "installed" | "unchanged" | "connected"}``.
"""

import copy
import json
from pathlib import Path
import sys
from typing import Any

from tool.deployment_audio import AudioError, agent_access, specification as audio_specification
from tool.deployment_baseline import install
from tool.deployment_compose import (
    AGENT_EXTRA_HOST, AGENT_HOST, PLAYBACK_AGENTS, PLAYBACK_LAYOUT_CHANGE, PLAYBACK_NAME_CHANGE, ComposeError,
    by_name, layout_changes, playback_agents_value, playback_connection, private_read, specification,
    validate_runtime_files,
)


def target_path(compose: Path, by_name: bool = False) -> Path:
    """``<name>-playback.json`` for the connection by address, ``<name>-playback-name.json`` by name."""
    suffix = "-playback-name" if by_name else "-playback"
    if compose.stem.endswith(suffix):
        return compose
    base = compose.stem.removesuffix("-playback-name").removesuffix("-playback")
    return compose.with_name(base + suffix + ".json")


def connected(spec: dict[str, Any], audio: dict[str, Any]) -> tuple[dict[str, Any], str]:
    """The connected Compose input and the agent value; checks spec, audio spec and the change."""
    spec, audio = specification(spec), audio_specification(audio)
    if audio["schema_version"] != 2:
        raise AudioError("The audio specification names no agent; run install_host audio first")
    web = audio["web"]
    if (web["project"] != spec["project"] or web["uid"] != spec["uid"] or web["gid"] != spec["gid"]
            or Path(web["secrets_dir"]) != Path(spec["data_dir"]) / "secrets"):
        raise ComposeError("The audio specification's web service differs from the target specification")
    host = AGENT_HOST if agent_access(audio["agent"]) == "local" else audio["agent"]["proxy_host"]
    value = playback_agents_value(audio["agent"]["id"], host)
    current = json.loads(private_read(Path(spec["compose"])))
    existing = current["services"]["russound-web"].get("environment", {}).get(PLAYBACK_AGENTS)
    old = playback_connection(existing) if existing else None
    if existing == value:
        return current, value
    agent_id, url = playback_connection(value) or ("", "")
    if existing and not (old is not None and old[0] == agent_id and not by_name(old) and host == AGENT_HOST):
        raise ComposeError("The web app is connected to another playback agent; change it by hand")
    result = copy.deepcopy(current)
    web_service = result["services"]["russound-web"]
    web_service["environment"] = {**(web_service.get("environment") or {}), PLAYBACK_AGENTS: value}
    if host == AGENT_HOST:
        web_service["extra_hosts"] = [AGENT_EXTRA_HOST]
    expected = (PLAYBACK_NAME_CHANGE.format(agent=agent_id, old=old[1], url=url) if old is not None
                else PLAYBACK_LAYOUT_CHANGE.format(agent=agent_id, url=url))
    change = layout_changes(current, result)
    if change is None or change[1] != [expected]:
        raise ComposeError("The connection is not exactly the named playback layout addition")
    return result, value


def connect(spec: dict[str, Any], audio: dict[str, Any]) -> dict[str, str]:
    config, value = connected(spec, audio)
    compose = Path(spec["compose"])
    # The token and the certificate must be readable by the web service through /run/secrets.
    validate_runtime_files({**spec, "require_playback": True}, {PLAYBACK_AGENTS: value})
    if config == json.loads(private_read(compose)):
        return {"compose": str(compose), "status": "connected"}
    named = config["services"]["russound-web"].get("extra_hosts") == [AGENT_EXTRA_HOST]
    path = target_path(compose, named)
    return {"compose": str(path), "status": install(path, config)}


def main() -> int:
    try:
        request = json.loads(sys.stdin.read(1024 * 1024))
        if not isinstance(request, dict) or set(request) != {"spec", "audio"}:
            raise ValueError("Send exactly the target and audio specifications")
        print(json.dumps(connect(request["spec"], request["audio"])))
        return 0
    except (AudioError, ComposeError, OSError, ValueError) as error:
        print(f"Not connected: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
