"""The installation ID: which installation this is, for apps that look for it again.

See docs/plans/general_open_app-finds-its-pi.md. 128 random bits as 32 lowercase hex
characters, created once and kept in the updater's state directory next to the
chosen channel. It is not secret: it identifies, it does not prove anything. Trust
stays with the web CA, whose key never leaves the Pi. A restore from a backup may set
the ID of the installation it replaces (docs/plans/general_open_backup-and-restore.md).

The network announcement (``/etc/avahi/services/mpdrussoundpi.service``, written by
``deploy-web-tls.yml``) carries the ID as a TXT record ``id=…``. When the ID changes,
:func:`sync_announcement` rewrites that one record; Avahi reloads the file by itself.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import secrets
import tempfile

from mpdrussoundpi.common.atomicjson import write_json

INSTALLATION_ID = re.compile(r"[0-9a-f]{32}\Z")
ANNOUNCEMENT = Path("/etc/avahi/services/mpdrussoundpi.service")
_RECORD = re.compile(r"[ \t]*<txt-record>id=[^<]*</txt-record>\n?")
_VERSION = re.compile(r"([ \t]*)<txt-record>txtvers=[^<]*</txt-record>\n")


class IdentityError(ValueError):
    """The ID is not a valid installation ID."""


def valid(value: object) -> bool:
    return isinstance(value, str) and INSTALLATION_ID.fullmatch(value) is not None


def read(path: Path) -> str | None:
    """The stored ID, or None when there is none or the file is damaged."""
    try:
        stored = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    value = stored.get("installation_id") if isinstance(stored, dict) else None
    return value if valid(value) else None


def write(path: Path, value: str) -> None:
    if not valid(value):
        raise IdentityError("An installation ID is 32 lowercase hexadecimal characters")
    write_json(path, {"schema_version": 1, "installation_id": value})


def ensure(path: Path) -> str:
    """The stored ID; a new one is created when there is none."""
    current = read(path)
    if current is None:
        current = secrets.token_hex(16)
        write(path, current)
    return current


def sync_announcement(value: str, announcement: Path = ANNOUNCEMENT) -> bool:
    """Put ``id=<value>`` into the announcement; True when the file changed.

    A missing announcement is left alone: the host has no Avahi, or the web proxy
    was never started. The record goes right after ``txtvers``.
    """
    if not valid(value):
        raise IdentityError("An installation ID is 32 lowercase hexadecimal characters")
    try:
        text = announcement.read_text(encoding="utf-8")
    except FileNotFoundError:
        return False
    stripped = _RECORD.sub("", text)
    version = _VERSION.search(stripped)
    if version is None:
        return False  # not the file this project writes
    record = f"{version.group(1)}<txt-record>id={value}</txt-record>\n"
    updated = stripped[:version.end()] + record + stripped[version.end():]
    if updated == text:
        return False
    # Avahi runs as its own user and must read the file, whatever the caller's umask.
    temporary: str | None = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=announcement.parent, delete=False) as output:
            temporary = output.name
            os.fchmod(output.fileno(), 0o644)
            output.write(updated)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, announcement)
        temporary = None
    finally:
        if temporary is not None and os.path.exists(temporary):
            os.unlink(temporary)
    return True
