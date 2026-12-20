"""Client for the updater service's Unix socket (stage 3 of the web-triggered update plan).

The socket is mounted read-only into the web container at
``/run/mpdrussoundpi-updater`` (``RUSSOUND_UPDATER_SOCKET`` overrides the path).
When it is absent, updates from the page are simply not set up: single-host
Docker installations with the updater service only. Responses are reduced to the
documented fields before they reach a browser.
"""

from __future__ import annotations

import json
import re
import os
from pathlib import Path
import socket
import time
from typing import Any

DEFAULT_SOCKET = "/run/mpdrussoundpi-updater/updater.sock"
TIMEOUT_SECONDS = 10.0
MAX_RESPONSE = 256 * 1024
PHASES = {
    "idle", "resolving", "awaiting_approval", "approved", "running", "succeeded", "up_to_date", "cancelled",
    "failed", "failed_before_interruption", "outcome_unknown", "restore_awaiting_approval", "restoring",
    "restored", "waiting_for_release",
}
RELEASE = re.compile(r"\d{1,4}\.\d{1,4}\.\d{1,4}(?:-rc\.\d{1,4})?\Z")
INSTALLATION_ID = re.compile(r"[0-9a-f]{32}\Z")


def _release(value: object) -> str | None:
    return value if isinstance(value, str) and RELEASE.fullmatch(value) else None


class UpdaterUnavailable(RuntimeError):
    """The updater service cannot be reached."""


class UpdaterRefused(ValueError):
    """The updater refused the request; the message is safe to show."""


def _text(value: object, limit: int = 200) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = "".join(character for character in value if character.isprintable())
    return cleaned[:limit] or None


def _revision(value: object) -> str | None:
    return value if isinstance(value, str) and len(value) == 40 and all(c in "0123456789abcdef" for c in value) else None


def _cleanup(value: object) -> dict[str, int] | None:
    """How many old images the update removed and how much space it freed."""
    if not isinstance(value, dict):
        return None
    counts = {key: value.get(key) for key in ("removed", "freed_bytes")}
    if any(type(count) is not int or count < 0 for count in counts.values()):
        return None
    return counts


def _retention(value: object) -> dict[str, int] | None:
    """How many older operations' files the update removed and how much space it freed."""
    if not isinstance(value, dict):
        return None
    counts = {key: value.get(key) for key in ("operations", "freed_bytes")}
    if any(type(count) is not int or count < 0 for count in counts.values()):
        return None
    return counts


TIMESTAMP = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,6})?(Z|[+-]\d{2}:\d{2})\Z")
MAX_BACKUPS = 5


def _bounded(value: object, limit: int) -> int | None:
    return value if type(value) is int and 0 <= value <= limit else None


def _progress(value: object) -> dict[str, Any] | None:
    """Which step of an approved update runs, for how long, and how long each took last time."""
    if not isinstance(value, dict):
        return None
    steps, step = _bounded(value.get("steps"), 20), _bounded(value.get("step"), 20)
    elapsed, step_elapsed = _bounded(value.get("elapsed_seconds"), 86400), _bounded(value.get("step_elapsed_seconds"), 86400)
    if not steps or not step or step > steps or elapsed is None or step_elapsed is None:
        return None
    typical = value.get("typical_seconds")
    if not (isinstance(typical, list) and len(typical) == steps and all(_bounded(item, 86400) is not None for item in typical)):
        typical = None
    return {"step": step, "steps": steps, "elapsed_seconds": elapsed, "step_elapsed_seconds": step_elapsed,
            "typical_seconds": typical}


def _backups(value: object) -> list[dict[str, Any]]:
    """Restorable backups (newest first) with when they were taken, their version and size."""
    if not isinstance(value, list):
        return []
    backups = []
    for item in value[:MAX_BACKUPS]:
        if not isinstance(item, dict) or not _text(item.get("operation"), 64):
            continue
        taken = item.get("taken_at")
        size = item.get("size_bytes")
        backups.append({
            "operation": _text(item.get("operation"), 64),
            "taken_at": taken if isinstance(taken, str) and TIMESTAMP.fullmatch(taken) else None,
            "revision": _revision(item.get("revision")),
            "size_bytes": size if type(size) is int and size >= 0 else None,
            "reason": _text(item.get("reason"), 80),
        })
    return backups


KINDS = ("update", "restore", "tooling", "tooling_restore", "audio", "audio_restore")
PART_STATES = ("changed", "unchanged", "not_installed", "ahead")  # ahead: installed is newer than the target
PARTS_STATES = ("unchecked", "checking", "checked", "failed")
# What the page offers when the updater predates its capabilities (installer A6, first update).
DEFAULT_CAPABILITIES = {"steps": ["images"], "parts": False}


def _names_list(value: object, limit: int, length: int = 40) -> list[str]:
    return [str(item)[:length] for item in value[:limit]] if isinstance(value, list) else []


def _part(value: object) -> dict[str, Any] | None:
    if not isinstance(value, dict):
        return None
    # A state a newer updater knows and this web app does not (the guided update installs the
    # tooling with the updater before the web image): shown as unknown, never hidden and never
    # offered; found 2026-12-01 when "ahead" made the audio step disappear.
    known = value.get("state") in PART_STATES
    return {
        "state": value["state"] if known else "unknown", "installed": _revision(value.get("installed")), "target": _revision(value.get("target")),
        "installed_version": _release(value.get("installed_version")),
        "target_version": _release(value.get("target_version")),
        "changed_paths": _names_list(value.get("changed_paths"), 10),
        "moves": known and value.get("moves") is True, "own_files_changed": value.get("own_files_changed") is True,
    }


def _parts(value: object) -> dict[str, Any]:
    """Which parts the newest version changes (installer A6a); only the documented fields."""
    if not isinstance(value, dict) or value.get("state") not in PARTS_STATES:
        return {"state": "unchecked"}
    if value["state"] in ("unchecked", "checking"):
        return {"state": value["state"]}
    result: dict[str, Any] = {"state": value["state"], "error": _text(value.get("error"), 300),
                              "checked_at": _text(value.get("checked_at"), 32),
                              "channel": value.get("channel") if value.get("channel") in ("stable", "development") else None}
    target = value.get("target") if isinstance(value.get("target"), dict) else {}
    result["target"] = {"commit": _revision(target.get("commit")), "version": _release(target.get("version"))}
    parts = value.get("parts") if isinstance(value.get("parts"), dict) else {}
    result["parts"] = {name: part for name in ("tooling", "audio") if (part := _part(parts.get(name))) is not None}
    return result


def sanitize_capabilities(value: object) -> dict[str, Any]:
    if not isinstance(value, dict):
        return dict(DEFAULT_CAPABILITIES)
    steps = [step for step in ("tooling", "audio", "images") if step in (value.get("steps") or [])]
    return {"steps": steps or ["images"], "parts": value.get("parts") is True}


def sanitize_status(value: dict[str, Any], *, include_review: bool) -> dict[str, Any]:
    """Only the documented fields; the review (with its confirmation digest) only for administrators."""
    phase = value.get("phase") if value.get("phase") in PHASES else "idle"
    result = value.get("result") if isinstance(value.get("result"), dict) else None
    status: dict[str, Any] = {
        "api_version": 1, "configured": True, "phase": phase,
        "kind": value.get("kind") if value.get("kind") in KINDS else None,
        "operation": _text(value.get("operation"), 64),
        "installed_revision": _revision(value.get("installed_revision")),
        "installed_version": _release(value.get("installed_version")),
        "candidate_revision": _revision(value.get("candidate_revision")),
        "candidate_version": _release(value.get("candidate_version")),
        # docs/plans/general_done_release-channels.md: stable releases or development builds.
        "channel": value.get("channel") if value.get("channel") in ("stable", "development") else None,
        # docs/plans/general_open_app-finds-its-pi.md: which installation this is (not secret).
        "installation_id": value.get("installation_id") if isinstance(value.get("installation_id"), str)
        and INSTALLATION_ID.fullmatch(value["installation_id"]) else None,
        "error": _text(value.get("error")),
        "finished_at": _text(result.get("finished_at"), 32) if result else None,
        "cleanup": _cleanup(result.get("cleanup")) if result else None,
        "retention": _retention(result.get("retention")) if result else None,
        "restore_available": value.get("restore_available") is True,
        "backups": _backups(value.get("backups")),
        "busy": value.get("busy") is True,
        "updated_at": _text(value.get("updated_at"), 32),
        "progress": _progress(value.get("progress")) if phase == "running" else None,
        "parts": _parts(value.get("parts")),
        "tooling": {"installed": _revision((value.get("tooling") or {}).get("installed")),
                    "restore_to": _revision((value.get("tooling") or {}).get("restore_to"))}
        if isinstance(value.get("tooling"), dict) else {"installed": None, "restore_to": None},
        "step_text": _text(value.get("step_text"), 120) if phase in ("running", "restoring") else None,
    }
    review = value.get("review")
    if include_review and isinstance(review, dict) and isinstance(review.get("summary"), dict):
        summary = review["summary"]
        images = summary.get("images") if isinstance(summary.get("images"), dict) else {}
        status["review"] = {
            "operation": _text(review.get("operation"), 64), "digest": _text(review.get("digest"), 80),
            "expires_in_seconds": review.get("expires_in_seconds") if isinstance(review.get("expires_in_seconds"), int) else 0,
            "action": "restore" if summary.get("action") == "restore" else "update",
            "revision": _revision(summary.get("revision")),
            "version": _release(summary.get("version")),
            "images": {str(name)[:16]: _text(reference, 160) for name, reference in list(images.items())[:4]},
            "layout_change": _text(summary.get("layout_change"), 400),  # up to two named changes
            "interruption": _text(summary.get("interruption"), 300),
            "backup": _text(summary.get("backup"), 300),
            "cleanup": _text(summary.get("cleanup"), 300),
            "retention": _text(summary.get("retention"), 300),
            "changes": _changes(summary.get("changes")),
        }
        if summary.get("part") in ("tooling", "audio"):
            start = summary.get("start")
            status["review"].update({
                "part": summary["part"], "from": _revision(summary.get("from")), "to": _revision(summary.get("to")),
                "own_files_changed": summary.get("own_files_changed") is True,
                "brings_audio_code": summary.get("brings_audio_code") is True,
                "changed_paths": _names_list(summary.get("changed_paths"), 10),
                "on_failure": _text(summary.get("on_failure"), 300), "mode": _text(summary.get("mode"), 20),
                "components": _names_list(summary.get("components"), 12, 20),
                "outputs": _names_list(summary.get("outputs"), 8, 40), "kept": _text(summary.get("kept"), 300),
                "restore_files": _count(summary.get("restore_files")),
                "move_aside_files": _count(summary.get("move_aside_files")),
                "start": _names_list(start, 16, 60),
            })
    return status


def _changes(value: object) -> dict[str, Any] | None:
    """The merged pull requests a review brings (sourcehistory.changes): numbers and short titles only."""
    if not isinstance(value, dict):
        return None
    if value.get("available") is not True:
        return {"available": False, "entries": [], "more": 0}
    entries = [{"number": item["number"], "title": _text(item.get("title"), 120) or ""}
               for item in (value.get("entries") if isinstance(value.get("entries"), list) else [])[:30]
               if isinstance(item, dict) and isinstance(item.get("number"), int)
               and not isinstance(item["number"], bool) and 0 < item["number"] < 1_000_000]
    more = value.get("more")
    return {"available": True, "entries": entries,
            "more": more if isinstance(more, int) and not isinstance(more, bool) and -1 <= more <= 10_000 else 0}


SYSTEM_PHASES = {
    "idle", "preparing", "awaiting_approval", "installing", "verifying", "installed", "checks_failed",
    "install_failed", "failed_before_install", "outcome_unknown", "up_to_date", "cancelled", "rebooting",
    "verifying_restart", "restarted", "restart_failed", "shutting_down", "shut_down", "shutdown_failed",
}
SYSTEM_KINDS = ("install", "restart", "shutdown")
CHECK_STATES = {"pending", "checking", "ready", "failed"}
MAX_PACKAGES = 600


def _count(value: object) -> int | None:
    return value if type(value) is int and value >= 0 else None


def _stamp(value: object) -> str | None:
    return value if isinstance(value, str) and TIMESTAMP.fullmatch(value) else None


def _names(value: object, limit: int, length: int = 100) -> list[str]:
    return [name for name in (_text(item, length) for item in value[:limit]) if name] if isinstance(value, list) else []


def sanitize_system(value: dict[str, Any], *, include_details: bool) -> dict[str, Any]:
    """Pi system updates: counts for everyone; packages, reasons, results and the review for administrators."""
    check = value.get("check") if isinstance(value.get("check"), dict) else {}
    restart = check.get("restart") if isinstance(check.get("restart"), dict) else {}
    phase = value.get("phase") if value.get("phase") in SYSTEM_PHASES else "idle"
    public_check = {
        "state": check.get("state") if check.get("state") in CHECK_STATES else "pending",
        "checked_at": _stamp(check.get("checked_at")),
        "index_updated_at": _stamp(check.get("index_updated_at")),
        "index_stale": check.get("index_stale") is True,
        **{key: _count(check.get(key)) for key in ("upgrades", "new", "removals", "security")},
        "restart_needed": restart.get("needed") is True,
        "error": _text(check.get("error")),
    }
    status: dict[str, Any] = {
        "api_version": 1, "configured": True, "phase": phase,
        "kind": value.get("kind") if value.get("kind") in SYSTEM_KINDS else None,
        "busy": value.get("busy") is True, "error": _text(value.get("error"), 300),
        "updated_at": _text(value.get("updated_at"), 32), "check": public_check,
    }
    if not include_details:
        return status
    packages = []
    for item in (check.get("packages") if isinstance(check.get("packages"), list) else [])[:MAX_PACKAGES]:
        if isinstance(item, dict) and _text(item.get("name"), 100):
            packages.append({"name": _text(item.get("name"), 100), "from": _text(item.get("from"), 100),
                             "to": _text(item.get("to"), 100), "security": item.get("security") is True})
    automatic = check.get("automatic") if isinstance(check.get("automatic"), dict) else None
    public_check.update(
        packages=packages, removed=_names(check.get("removed"), 50),
        restart_reasons=_names(restart.get("reasons"), 4, 200),
        retry_after_seconds=_count(check.get("retry_after_seconds")) or 0,
        automatic={"at": _stamp(automatic.get("at")),
                   "result": automatic.get("result") if automatic.get("result") in
                   ("installed", "nothing", "failed", "running") else None,
                   "packages": _names(automatic.get("packages"), 50)} if automatic else None)
    result = value.get("result") if isinstance(value.get("result"), dict) else None
    status["result"] = {
        "finished_at": _stamp(result.get("finished_at")),
        "checks": result.get("checks") if result.get("checks") in ("passed", "failed") else None,
        "missing": _names(result.get("missing"), 10), "kept_configs": _names(result.get("kept_configs"), 20),
        "restart_needed": result.get("restart_needed") is True,
    } if result else None
    review = value.get("review")
    if isinstance(review, dict) and isinstance(review.get("summary"), dict):
        summary = review["summary"]
        status["review"] = {
            "operation": _text(review.get("operation"), 64), "digest": _text(review.get("digest"), 80),
            "expires_in_seconds": review.get("expires_in_seconds") if isinstance(review.get("expires_in_seconds"), int) else 0,
            "action": summary.get("action") if summary.get("action") in SYSTEM_KINDS else "install",
            **{key: _count(summary.get(key)) for key in ("upgrades", "new", "removals", "security")},
            "removed": _names(summary.get("removed"), 10), "reasons": _names(summary.get("reasons"), 4, 200),
            "index_updated_at": _stamp(summary.get("index_updated_at")), "index_stale": summary.get("index_stale") is True,
            "docker": summary.get("docker") is True,
            **{key: _text(summary.get(key), 300) for key in ("restart_after", "interruption", "undo", "config",
                                                                   "power")},
        }
    return status


class UpdaterClient:
    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path or os.environ.get("RUSSOUND_UPDATER_SOCKET") or DEFAULT_SOCKET)

    def configured(self) -> bool:
        try:
            return self.path.is_socket()
        except OSError:
            return False

    def request(self, value: dict[str, Any]) -> dict[str, Any]:
        if not self.configured():
            raise UpdaterUnavailable("The updater service is not installed on this host.")
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
                client.settimeout(TIMEOUT_SECONDS)
                client.connect(str(self.path))
                client.sendall(json.dumps(value).encode() + b"\n")
                data = b""
                while not data.endswith(b"\n") and len(data) <= MAX_RESPONSE:
                    chunk = client.recv(65536)
                    if not chunk:
                        break
                    data += chunk
            response = json.loads(data)
        except (OSError, ValueError) as error:
            raise UpdaterUnavailable("The updater service did not answer.") from error
        if not isinstance(response, dict):
            raise UpdaterUnavailable("The updater service answered unexpectedly.")
        if response.get("ok") is not True:
            raise UpdaterRefused(_text(response.get("error")) or "The updater refused the request.")
        return response

    def host(self) -> dict[str, Any]:
        """Raw host facts from the updater; the caller validates them (web/host_status.py)."""
        return self.request({"op": "host"})

    def capabilities(self) -> dict[str, Any]:
        """What the updater supports, cached for a minute; an older updater offers image updates only."""
        now = time.monotonic()
        cached = getattr(self, "_capabilities", None)
        if cached and now - cached[0] < 60:
            return dict(cached[1])
        try:
            value = sanitize_capabilities(self.request({"op": "capabilities"}))
        except UpdaterRefused:
            value = dict(DEFAULT_CAPABILITIES)
        self._capabilities = (now, value)
        return dict(value)

    def status(self, *, include_review: bool) -> dict[str, Any]:
        if not self.configured():
            return {"api_version": 1, "configured": False, "phase": "idle"}
        return sanitize_status(self.request({"op": "status"}), include_review=include_review)

    def system_status(self, *, include_details: bool) -> dict[str, Any]:
        if not self.configured():
            return {"api_version": 1, "configured": False, "phase": "idle"}
        # An administrator's page shows a pending review: the updater starts its confirmation window then.
        request = {"op": "system_status", "seen": True} if include_details else {"op": "system_status"}
        return sanitize_system(self.request(request), include_details=include_details)
