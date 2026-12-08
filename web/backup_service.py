"""Backups and restores for the web application (docs/plans/general_open_backup-and-restore.md).

The routes in :mod:`web.russound_server` call this module. It keeps

- a checked backup between "check" and "save" (one at a time, for 30 minutes, bound to
  the administrator session that uploaded it), so the browser never sends the file twice
  and the save cannot use content that was not checked;
- the safety copy before a restore on an installed Pi: one file in the data directory,
  replaced by the next restore;
- when the last backup was downloaded and for which configuration revision, for the
  hint "changed since the last backup".

A restore saves through the configuration save of the editor, with the backup's
configuration as the base instead of the current one (see ``RussoundController.
update_config_zones``), so it gets the same validation as any save.
"""

from __future__ import annotations

import base64
import binascii
from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import secrets
import threading
import time
from typing import Any, Callable

from mpdrussoundpi.common.atomicjson import write_json
from web import installation_backup
from web.installation_backup import Backup, BackupError

PENDING_SECONDS = 30 * 60
SAFETY_COPY = "before-restore.musicpi-backup"
STATUS_FILE = "backup-status.json"
DEFAULT_NAME = "musicpi"

audit = logging.getLogger("russound.audit")


@dataclass
class Pending:
    backup: Backup
    session: str
    created: float = field(default_factory=time.monotonic)


class BackupService:
    def __init__(self, directory: Path | None, *, clock: Callable[[], float] = time.monotonic) -> None:
        # None (no state path: tests, read-only setups): downloads work, nothing is remembered.
        self.directory = directory
        self._clock = clock
        self._lock = threading.Lock()
        self._pending: dict[str, Pending] = {}

    # ---------------------------------------------------------------- making

    def make(self, *, config: dict[str, Any] | None, playback: dict[str, Any], channel: str | None,
             installation_id: str | None, name: str, software_version: str | None) -> tuple[str, bytes]:
        if config is None:
            raise BackupError("There is no configuration to back up yet.")
        moment = datetime.now(timezone.utc)
        data = installation_backup.build(config=config, stations=installation_backup.stations_from_playback(playback),
                                         channel=channel, installation_id=installation_id, name=name,
                                         software_version=software_version, created_at=moment)
        return installation_backup.file_name(name, moment), data

    def record_download(self, revision: str) -> None:
        if self.directory is None:
            return
        try:
            write_json(self.directory / STATUS_FILE, {
                "schema_version": 1, "downloaded_at": _now(), "revision": revision})
        except OSError as error:
            logging.getLogger(__name__).warning("The backup download could not be recorded: %s", error)

    def status(self, revision: str, configured: bool) -> dict[str, Any]:
        recorded = self._read_status()
        downloaded_at = recorded.get("downloaded_at") if isinstance(recorded.get("downloaded_at"), str) else None
        return {
            "api_version": 1,
            "available": configured,
            "last_download_at": downloaded_at,
            "changed_since_download": configured and recorded.get("revision") != revision,
            "safety_copy": self._safety_copy_info(),
        }

    # ------------------------------------------------------------- checking

    def check_upload(self, body: dict[str, Any], session: str) -> tuple[str, Backup]:
        encoded = body.get("file")
        if not isinstance(encoded, str) or not encoded:
            raise BackupError("Choose a backup file.")
        if len(encoded) > installation_backup.MAX_FILE * 4 // 3 + 8:
            raise BackupError("This file is too large to be a backup of this Pi.")
        try:
            data = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError):
            raise BackupError("The file could not be read. Choose it again.") from None
        return self._remember(installation_backup.read(data), session)

    def check_safety_copy(self, session: str) -> tuple[str, Backup]:
        path = self._safety_copy_path()
        try:
            data = path.read_bytes() if path is not None else None
        except FileNotFoundError:
            data = None
        if data is None:
            raise BackupError("There is no safety copy from a restore on this Pi.")
        return self._remember(installation_backup.read(data), session)

    def safety_copy(self) -> bytes | None:
        path = self._safety_copy_path()
        try:
            return path.read_bytes() if path is not None else None
        except FileNotFoundError:
            return None

    def pending(self, token: str | None, session: str) -> Backup:
        """The checked backup for ``token``; refused when unknown, expired or from another session."""
        with self._lock:
            self._expire()
            entry = self._pending.get(token or "")
            if entry is None or not secrets.compare_digest(entry.session, session):
                raise BackupError("The checked backup is no longer available. Choose the file again.")
            return entry.backup

    def finish(self, token: str) -> None:
        with self._lock:
            self._pending.pop(token, None)

    # -------------------------------------------------------------- restoring

    def write_safety_copy(self, data: bytes) -> None:
        """Before a restore on an installed Pi: the current state, replacing the previous copy."""
        path = self._safety_copy_path()
        if path is None:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(path.name + ".tmp")
        temporary.write_bytes(data)
        temporary.chmod(0o600)
        temporary.replace(path)

    # --------------------------------------------------------------- helpers

    def _remember(self, backup: Backup, session: str) -> tuple[str, Backup]:
        token = secrets.token_urlsafe(24)
        with self._lock:
            self._expire()
            # One restore at a time per session; an older checked file is forgotten.
            for key in [key for key, entry in self._pending.items() if entry.session == session]:
                del self._pending[key]
            self._pending[token] = Pending(backup, session, self._clock())
        return token, backup

    def _expire(self) -> None:
        now = self._clock()
        for key in [key for key, entry in self._pending.items() if now - entry.created > PENDING_SECONDS]:
            del self._pending[key]

    def _safety_copy_path(self) -> Path | None:
        return None if self.directory is None else self.directory / SAFETY_COPY

    def _safety_copy_info(self) -> dict[str, Any] | None:
        data = self.safety_copy()
        if data is None:
            return None
        try:
            backup = installation_backup.read(data)
        except BackupError:
            return {"created_at": None, "valid": False}
        return {"created_at": backup.created_at, "valid": True}

    def _read_status(self) -> dict[str, Any]:
        if self.directory is None:
            return {}
        try:
            value = json.loads((self.directory / STATUS_FILE).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return value if isinstance(value, dict) else {}


def pi_name(tls_names: list[str] | None) -> str:
    """The Pi's short name from its certificate names (musicpi, musicpi.local), or "musicpi"."""
    for name in tls_names or []:
        if name and "." not in name and not name[0].isdigit() and ":" not in name:
            return name[:64]
    for name in tls_names or []:
        if name.endswith(".local"):
            return name[: -len(".local")][:64] or DEFAULT_NAME
    return DEFAULT_NAME


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
