"""Backup file of an installation: build it, and check one completely before a restore.

See docs/plans/general_done_backup-and-restore.md. A backup is a zip archive with

- ``manifest.json``: format and version, the software version and time it was made,
  the Pi's name, the installation ID and, per member, its size, SHA-256 and the
  schema version of its data;
- ``config.json``: the web configuration as saved (rooms, sources, shortcuts,
  connection), in its :mod:`mpdrussoundpi.common.dataschema` version;
- ``stations.json``: per playback agent its favorites and each output's station;
- ``settings.json``: the release channel.

It never contains secrets: no password hash, keys, tokens or Wi-Fi passwords, and not
the zone state (the controller holds the real one). :func:`read` refuses the whole
file, before anything is written, when a member is missing or extra, when a size or
checksum differs, or when any content does not pass the same checks as the API.
Checksums catch damage, not edits: anyone who edits a file can compute new ones, so
the content checks matter as much.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import io
import json
import re
import struct
from typing import Any
import zipfile
import zlib

from mpdrussoundpi.common import dataschema
from web.config_types import validate_russound_config

FORMAT = "mpdrussoundpi-backup"
FORMAT_VERSION = 1
MAX_FILE = 1024 * 1024          # a real backup has a few KB
MAX_MEMBER = 512 * 1024
MEMBERS = ("config.json", "stations.json", "settings.json")
CHANNELS = ("stable", "development")
INSTALLATION_ID = re.compile(r"[0-9a-f]{32}\Z")
# Everything zipfile raises for a damaged or foreign archive (a flipped byte in compressed data is a zlib.error).
ZIP_ERRORS = (zipfile.BadZipFile, zlib.error, struct.error, RuntimeError, OSError, EOFError, ValueError,
              NotImplementedError, KeyError)
SHA256 = re.compile(r"[0-9a-f]{64}\Z")
IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}\Z")
STATION_ID = re.compile(r"[a-z][0-9]{1,12}\Z")
MAX_FAVORITES = 20
MAX_AGENTS = 8
MAX_OUTPUTS = 16


class BackupError(ValueError):
    """The file is not a usable backup; the message is safe to show."""


class NewerBackupError(BackupError):
    """Made by a newer version: update this Pi first."""


@dataclass(frozen=True)
class Backup:
    config: dict[str, Any]
    stations: dict[str, Any]
    channel: str | None
    installation_id: str | None
    name: str
    created_at: str
    software_version: str | None

    def summary(self) -> dict[str, Any]:
        """What the restore shows before anything is written."""
        zones = [zone for zone in self.config.get("zones", []) if isinstance(zone, dict)]
        inputs = [item for item in self.config.get("inputs", []) if isinstance(item, dict)]
        return {
            "name": self.name, "created_at": self.created_at, "software_version": self.software_version,
            "installation_id": self.installation_id, "channel": self.channel,
            "controllers": sorted(int(item.get("id", 1)) for item in self.config.get("controllers", [])
                                  if isinstance(item, dict)),
            "rooms": [str(zone.get("name", "")) for zone in zones],
            "sources": [str(item.get("name", "")) for item in inputs],
            "shortcuts": [str(item.get("name", "")) for item in self.config.get("shortcuts", [])
                          if isinstance(item, dict)],
            "stations": [{"agent_id": agent["agent_id"], "output_id": output["output_id"],
                          "label": output["label"], "station": output["station"]["name"] if output["station"] else None}
                         for agent in self.stations["agents"] for output in agent["outputs"]],
            "favorites": sum(len(agent["favorites"]) for agent in self.stations["agents"]),
        }


def _dump(value: Any) -> bytes:
    return (json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode()


def _text(value: object, limit: int) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > limit or not value.isprintable():
        raise BackupError("The backup contains an invalid name")
    return value


def stations_from_playback(playback: dict[str, Any]) -> dict[str, Any]:
    """The stations part of a backup from ``GET /api/playback``'s snapshot (stream URLs never in it)."""
    agents = []
    for agent in playback.get("agents") or []:
        snapshot = agent.get("snapshot") if isinstance(agent, dict) else None
        if not isinstance(snapshot, dict) or agent.get("status") != "ok":
            continue
        favorites = []
        for item in ((snapshot.get("favorites") or {}).get("stations") or [])[:MAX_FAVORITES]:
            if isinstance(item, dict) and isinstance(item.get("key"), str):
                favorites.append({"key": item["key"], "name": item.get("name") or item["key"],
                                  "type": item.get("type"), "station_id": item.get("station_id")})
        outputs = []
        for output in (snapshot.get("outputs") or [])[:MAX_OUTPUTS]:
            if not isinstance(output, dict) or not isinstance(output.get("id"), str):
                continue
            selection = output.get("selection") or {}
            station = None
            if selection.get("key") or selection.get("station_id"):
                station = {"key": selection.get("key"), "station_id": selection.get("station_id"),
                           "name": selection.get("station_name") or selection.get("label") or selection.get("key")}
            outputs.append({"output_id": output["id"], "label": output.get("label") or output["id"], "station": station})
        agents.append({"agent_id": agent["agent_id"], "favorites": favorites, "outputs": outputs})
    return _checked_stations({"agents": agents[:MAX_AGENTS]})


def build(*, config: dict[str, Any], stations: dict[str, Any], channel: str | None, installation_id: str | None,
          name: str, software_version: str | None, created_at: datetime | None = None) -> bytes:
    """The backup file's bytes. ``config`` is the saved configuration (it is checked like on a restore)."""
    validate_russound_config(config)
    members = {
        "config.json": _dump(dataschema.stamp("config", {k: v for k, v in config.items() if k != dataschema.FIELD})),
        "stations.json": _dump(_checked_stations(stations)),
        "settings.json": _dump({"release_channel": channel if channel in CHANNELS else None}),
    }
    moment = (created_at or datetime.now(timezone.utc)).astimezone(timezone.utc)
    manifest = {
        "format": FORMAT, "format_version": FORMAT_VERSION,
        "created_at": moment.isoformat(timespec="seconds").replace("+00:00", "Z"),
        "software_version": software_version, "name": name,
        "installation_id": installation_id if isinstance(installation_id, str)
        and INSTALLATION_ID.fullmatch(installation_id) else None,
        "members": [{"path": path, "size": len(data), "sha256": hashlib.sha256(data).hexdigest(),
                     **({"schema_version": dataschema.SCHEMAS["config"].current} if path == "config.json" else {})}
                    for path, data in members.items()],
    }
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        # A fixed time inside the zip, so the same content gives the same bytes apart from the manifest.
        for path, data in [("manifest.json", _dump(manifest)), *members.items()]:
            info = zipfile.ZipInfo(path, date_time=moment.timetuple()[:6])
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(info, data)
    return output.getvalue()


def file_name(name: str, created_at: datetime | None = None) -> str:
    moment = (created_at or datetime.now(timezone.utc)).astimezone(timezone.utc)
    safe = re.sub(r"[^A-Za-z0-9-]+", "-", name).strip("-")[:40] or "musicpi"
    return f"{safe}-{moment:%Y-%m-%d}.musicpi-backup"


def read(data: bytes) -> Backup:
    """The checked backup; raises :class:`BackupError` (or :class:`NewerBackupError`) otherwise."""
    if not isinstance(data, (bytes, bytearray)) or not data:
        raise BackupError("Choose a backup file.")
    if len(data) > MAX_FILE:
        raise BackupError("This file is too large to be a backup.")
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except ZIP_ERRORS:
        raise BackupError("This file is not a backup (.musicpi-backup), or it is damaged.") from None
    with archive:
        infos = archive.infolist()
        names = [info.filename for info in infos]
        if len(names) != len(set(names)) or "manifest.json" not in names:
            raise BackupError("This file is not a backup (.musicpi-backup), or it is damaged.")
        if any(info.file_size > MAX_MEMBER for info in infos):
            raise BackupError("The backup is damaged: a part of it is too large.")
        try:
            raw = {info.filename: archive.read(info) for info in infos}
        except ZIP_ERRORS:
            # Also a CRC-32 mismatch inside the zip, which covers the manifest itself.
            raise BackupError("The backup is damaged and cannot be read.") from None
    manifest = _json(raw["manifest.json"], "manifest.json")
    if not isinstance(manifest, dict) or manifest.get("format") != FORMAT:
        raise BackupError("This file is not a backup (.musicpi-backup).")
    version = manifest.get("format_version")
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        raise BackupError("The backup is damaged: its format version is invalid.")
    if version > FORMAT_VERSION:
        raise NewerBackupError("This backup was made by a newer version of the software. Update this Pi first, "
                               "then restore it.")
    listed = manifest.get("members")
    if not isinstance(listed, list) or any(not isinstance(item, dict) for item in listed):
        raise BackupError("The backup is damaged: its list of contents is invalid.")
    paths = [item.get("path") for item in listed]
    if sorted(map(str, paths)) != sorted(MEMBERS) or set(names) != {"manifest.json", *MEMBERS}:
        raise BackupError("The backup is damaged: parts of it are missing or unexpected.")
    for item in listed:
        data_bytes = raw[item["path"]]
        size, digest = item.get("size"), item.get("sha256")
        if (isinstance(size, bool) or not isinstance(size, int) or not isinstance(digest, str)
                or not SHA256.fullmatch(digest)):
            raise BackupError("The backup is damaged: its list of contents is invalid.")
        if size != len(data_bytes) or hashlib.sha256(data_bytes).hexdigest() != digest:
            raise BackupError(f"The backup is damaged: {item['path']} does not match its checksum.")

    config = _json(raw["config.json"], "config.json")
    try:
        config, _version = dataschema.load("config", config)
    except dataschema.NewerSchemaError:
        raise NewerBackupError("This backup was made by a newer version of the software. Update this Pi first, "
                               "then restore it.") from None
    except dataschema.SchemaError as error:
        raise BackupError(f"The backup's settings cannot be read: {error}") from None
    config = {key: value for key, value in config.items() if key != dataschema.FIELD}
    try:
        validate_russound_config(config)
    except ValueError as error:
        raise BackupError(f"The backup's settings are invalid: {error}") from None
    if not config.get("controllers"):
        raise BackupError("The backup's settings are invalid: they contain no controller.")
    stations = _checked_stations(_json(raw["stations.json"], "stations.json"))
    settings = _json(raw["settings.json"], "settings.json")
    if not isinstance(settings, dict) or settings.get("release_channel") not in (*CHANNELS, None):
        raise BackupError("The backup is damaged: settings.json is invalid.")
    installation_id = manifest.get("installation_id")
    if installation_id is not None and not (isinstance(installation_id, str)
                                            and INSTALLATION_ID.fullmatch(installation_id)):
        raise BackupError("The backup is damaged: its installation ID is invalid.")
    created = manifest.get("created_at")
    if not isinstance(created, str) or len(created) > 40:
        raise BackupError("The backup is damaged: its date is invalid.")
    try:
        datetime.fromisoformat(created.replace("Z", "+00:00"))
    except ValueError:
        raise BackupError("The backup is damaged: its date is invalid.") from None
    software = manifest.get("software_version")
    return Backup(config=config, stations=stations, channel=settings.get("release_channel"),
                  installation_id=installation_id, name=_text(manifest.get("name"), 64), created_at=created,
                  software_version=software if isinstance(software, str) and len(software) <= 40 else None)


def _json(data: bytes, path: str) -> Any:
    try:
        return json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise BackupError(f"The backup is damaged: {path} cannot be read.") from None


def _checked_stations(value: object) -> dict[str, Any]:
    """Only the documented fields, each checked; stream URLs have no place here."""
    if not isinstance(value, dict) or not isinstance(value.get("agents"), list) or len(value["agents"]) > MAX_AGENTS:
        raise BackupError("The backup is damaged: stations.json is invalid.")
    agents = []
    for agent in value["agents"]:
        if not isinstance(agent, dict) or not isinstance(agent.get("agent_id"), str) \
                or not IDENTIFIER.fullmatch(agent["agent_id"]):
            raise BackupError("The backup is damaged: stations.json is invalid.")
        favorites, outputs = agent.get("favorites"), agent.get("outputs")
        if not isinstance(favorites, list) or len(favorites) > MAX_FAVORITES \
                or not isinstance(outputs, list) or len(outputs) > MAX_OUTPUTS:
            raise BackupError("The backup is damaged: stations.json is invalid.")
        checked_favorites = []
        for item in favorites:
            if not isinstance(item, dict) or not isinstance(item.get("key"), str) or len(item["key"]) > 80:
                raise BackupError("The backup is damaged: stations.json is invalid.")
            station_id = item.get("station_id")
            if station_id is not None and not (isinstance(station_id, str) and STATION_ID.fullmatch(station_id)):
                raise BackupError("The backup is damaged: stations.json is invalid.")
            checked_favorites.append({"key": item["key"], "name": _text(item.get("name"), 120),
                                      "type": item.get("type") if item.get("type") in ("tunein", "url") else None,
                                      "station_id": station_id})
        checked_outputs = []
        for output in outputs:
            if not isinstance(output, dict) or not isinstance(output.get("output_id"), str) \
                    or not IDENTIFIER.fullmatch(output["output_id"]):
                raise BackupError("The backup is damaged: stations.json is invalid.")
            station = output.get("station")
            if station is not None:
                if not isinstance(station, dict):
                    raise BackupError("The backup is damaged: stations.json is invalid.")
                key, station_id = station.get("key"), station.get("station_id")
                if (key is not None and not (isinstance(key, str) and len(key) <= 80)) or (
                        station_id is not None and not (isinstance(station_id, str) and STATION_ID.fullmatch(station_id))) \
                        or (key is None and station_id is None):
                    raise BackupError("The backup is damaged: stations.json is invalid.")
                station = {"key": key, "station_id": station_id, "name": _text(station.get("name"), 120)}
            checked_outputs.append({"output_id": output["output_id"], "label": _text(output.get("label"), 80),
                                    "station": station})
        agents.append({"agent_id": agent["agent_id"], "favorites": checked_favorites, "outputs": checked_outputs})
    return {"agents": agents}
