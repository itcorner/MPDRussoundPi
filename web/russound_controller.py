from __future__ import annotations

from contextlib import suppress
from copy import deepcopy
import errno
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import shutil
import stat
import tempfile
import time
from pathlib import Path
from typing import Any, cast

from mpdrussoundpi.common import dataschema

from .config_store import ConfigStore, FileSnapshot, JsonFileStore
from .config_types import (BACKEND_HOST_ENV_VAR, backend_endpoint_metadata, coerce_russound_config, env_str,
                           validate_russound_config)
from .russound_backend import RussoundBackend
from .russound_state import RussoundState
from .zone import Zone

_BACKEND_UNAVAILABLE_MESSAGE = "Communication with Russound hardware is currently unavailable."
_BACKEND_SILENT_MESSAGE = "The Russound gateway is reachable, but the hardware is not responding."
_SOURCE_SLOT_COUNT = 6
# Backend fields the configuration API may change. Anything else (for example
# protocol_audit_log_file) is a file-system path owned by the administrator: the
# API accepts it only unchanged, so editor round-trips keep working.
_API_EDITABLE_BACKEND_FIELDS = frozenset({"host", "port", "device", "baud", "poll_interval_seconds"})
# The API opens a changed serial device on the server, so restrict it to serial
# device nodes (Linux tty/serial links, macOS cu devices).
_SERIAL_DEVICE_PATTERN = re.compile(
    r"/dev/(?:tty[A-Za-z0-9._-]+|cu\.[A-Za-z0-9._-]+|serial/by-(?:id|path)/[A-Za-z0-9._:+-]+)"
)


LOGGER = logging.getLogger(__name__)


class ConfigConflictError(Exception):
    """The configuration changed after the editor loaded it."""


class RussoundController:
    """Application logic over the config and state files, which its stores own."""

    def __init__(self, config_path: str | Path | None = None, state_path: str | Path | None = None) -> None:
        # Keys the config revision so it does not expose a plain fingerprint of
        # the config bytes. A restart deliberately invalidates open editors.
        self._revision_key = secrets.token_bytes(32)
        self._config_store: ConfigStore | None = None
        self._state_store: JsonFileStore | None = None
        self._state_read_only_logged = False
        self.config_path = _resolve_config_path(config_path)
        self.state_path = _resolve_state_path(state_path)
        self._backend_health: dict[str, Any] | None = None
        self._backend_health_at: float | None = None
        self._shared_backend: RussoundBackend | None = None

    # The stores own the files; assigning a different path starts a new store.
    @property
    def config_path(self) -> Path | None:
        return self._config_store.path if self._config_store is not None else None

    @config_path.setter
    def config_path(self, path: str | Path | None) -> None:
        resolved = _resolve_config_path(path)
        if resolved != self.config_path:
            self._config_store = (None if resolved is None
                                  else ConfigStore(resolved, validate_russound_config, self._revision_key))

    @property
    def state_path(self) -> Path:
        assert self._state_store is not None
        return self._state_store.path

    @state_path.setter
    def state_path(self, path: str | Path | None) -> None:
        resolved = _resolve_state_path(path)
        if self._state_store is None or resolved != self._state_store.path:
            self._state_store = JsonFileStore(resolved, error_prefix="Cannot load state", schema="state")

    def config_snapshot(self) -> FileSnapshot:
        """The current config file contents as one consistent snapshot."""
        if self._config_store is None:
            return _NO_CONFIG_PATH
        return self._config_store.current()

    def file_generations(self) -> tuple[int, int]:
        """Change counters of the config and state files; equal values mean unchanged content."""
        assert self._state_store is not None
        return self.config_snapshot().generation, self._state_store.current().generation

    def config_revision(self) -> str:
        """Opaque token for the exact config bytes, or for their absence."""
        if self._config_store is None:
            return hmac.new(self._revision_key, b"None\0no-path", hashlib.sha256).hexdigest()[:32]
        return self._config_store.revision()

    def config_load_state(self) -> str:
        """Classify the config file as missing, valid, invalid or unreadable."""
        return self.config_snapshot().load_state

    def setup_required(self) -> bool:
        """No configuration yet and one can be saved: every page leads to the guided setup."""
        return (self.config_path is not None and self.config_snapshot().read_only is None
                and self.config_load_state() == "missing")

    def configuration_metadata(self) -> dict[str, str]:
        return {"load_state": self.config_load_state(), "revision": self.config_revision()}

    def set_shared_backend(self, backend: RussoundBackend | None) -> None:
        """Use the server-owned backend for all controller hardware operations."""
        self._shared_backend = backend
        self._backend_health = None
        self._backend_health_at = None

    def load_config(self) -> dict[str, Any] | None:
        """A private copy of the valid configuration, or None (see ``config_message``)."""
        snapshot = self.config_snapshot()
        if snapshot.load_state != "valid":
            return None
        return cast(dict[str, Any], deepcopy(snapshot.value))

    def config_message(self) -> str | None:
        """Why no valid configuration is available, or None when it is."""
        snapshot = self.config_snapshot()
        if snapshot.load_state == "missing":
            return "A config file is required. Complete setup on the Configuration page."
        return snapshot.error

    def build_config_editor_payload(
        self,
        draft: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """The editor's view of the saved configuration, or of ``draft`` (a checked backup to restore).

        A draft only replaces what the editor shows: whether a configuration exists, whether it can be
        written and its revision stay those of the saved file, so the save remains conditional.
        """
        saved = self.load_config()
        config_required = saved is None
        config = deepcopy(draft) if draft is not None else saved
        if config is None:
            config = {
                "backend": {"host": "", "port": 6666},
                "controllers": [{"id": 1, "zone_count": 6}],
                "zones": [], "inputs": [], "shortcuts": [],
            }

        zone_lookup = {
            (int(zone.get("controller", 1)), int(zone.get("zone", 1))): zone
            for zone in _config_dict_list(config, "zones")
        }
        zone_slots: list[dict[str, Any]] = []
        for controller in sorted(_config_dict_list(config, "controllers"), key=lambda item: int(item.get("id", 1))):
            controller_id = int(controller.get("id", 1))
            zone_count = int(controller.get("zone_count", 0))
            for zone_number in range(1, zone_count + 1):
                existing_zone = zone_lookup.get((controller_id, zone_number))
                zone_slots.append(
                    {
                        "controller": controller_id,
                        "zone": zone_number,
                        "keypad_id": _keypad_id(existing_zone.get("keypad_id")) if existing_zone else 1,
                        "enabled": existing_zone is not None,
                        "visible": bool(existing_zone.get("visible", True)) if existing_zone else True,
                        "name": existing_zone.get("name", _default_zone_name(controller_id, zone_number)) if existing_zone else _default_zone_name(controller_id, zone_number),
                    }
                )

        input_lookup = {
            int(input_item["id"]): input_item
            for input_item in _config_dict_list(config, "inputs")
            if isinstance(input_item.get("id"), int) and not isinstance(input_item.get("id"), bool)
        }
        source_slots: list[dict[str, Any]] = []
        for source_id in range(1, _SOURCE_SLOT_COUNT + 1):
            input_item = input_lookup.get(source_id)
            source_slots.append(
                {
                    "id": source_id,
                    "name": input_item.get("name", _default_source_name(source_id)) if input_item else _default_source_name(source_id),
                    "enabled": bool(input_item.get("enabled", True)) if input_item else False,
                    **({"playback_output": dict(input_item["playback_output"])}
                       if input_item and "playback_output" in input_item else {}),
                }
            )

        return {
            "config": {key: value for key, value in config.items() if key not in ("notes", dataschema.FIELD)},
            "config_required": config_required,
            "message": self.config_message() if config_required else "",
            # Settings saved by a newer application version are shown, never saved (dataschema).
            "config_writable": self.config_path is not None and self.config_snapshot().read_only is None,
            "read_only": self.config_snapshot().read_only,
            "effective_backend": backend_endpoint_metadata(None if config_required and draft is None
                                                           else coerce_russound_config(config)),
            "backend_overrides": {
                name: value for name in ("RUSSOUND_BACKEND_HOST", "RUSSOUND_BACKEND_PORT")
                if (value := env_str(name))
            },
            "zone_slots": zone_slots,
            "source_slots": source_slots,
            "configuration": self.configuration_metadata(),
        }

    def update_config_zones(
        self,
        payload: dict[str, Any] | None = None,
        expected_revision: str | None = None,
        base: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Validate and save the editor payload.

        With ``expected_revision`` the save only proceeds if the config file is
        still exactly the one the editor loaded; callers serialize writers.
        ``base`` is what the payload is applied to instead of the saved configuration:
        a checked backup on a restore, so fields the editor does not show (notes, the
        protocol log) come from the backup too.
        """
        if payload is None:
            raise ValueError("Invalid request body")
        if expected_revision is not None and not hmac.compare_digest(
                expected_revision.encode("utf-8", "surrogateescape"), self.config_revision().encode()):
            raise ConfigConflictError(
                "The configuration was changed in another tab or by another device. "
                "Reload the page to load the latest configuration, then reapply your changes."
            )
        if self._config_store is not None:
            self._config_store.writable()  # settings saved by a newer version stay read-only
        config = self.load_config()
        replacing_invalid = config is None
        if base is not None:
            config = deepcopy(base)
        if config is None:
            config = {"zones": [], "inputs": [], "shortcuts": []}
            if "backend" not in payload or "controllers" not in payload:
                raise ValueError("Backend and controllers are required for initial setup")

        config = dict(config)
        if "backend" in payload:
            backend = payload["backend"]
            if not isinstance(backend, dict):
                raise ValueError("backend must be an object")
            validate_russound_config({"backend": backend})
            _check_api_backend_fields(backend, config.get("backend") or {})
            # The environment (the Pi's Compose setup) may provide the TCP endpoint: then the
            # file needs none of its own (guided setup; environment values are never written).
            if (not backend.get("device") and env_str(BACKEND_HOST_ENV_VAR) is None
                    and (not isinstance(backend.get("host"), str) or not backend["host"].strip() or "port" not in backend)):
                raise ValueError("Backend host and port are required")
            config["backend"] = {**config.get("backend", {}), **backend}
            if not backend.get("device"):
                config["backend"].pop("device", None)
            else:
                config["backend"].pop("host", None)
                config["backend"].pop("port", None)
        if "controllers" in payload:
            validate_russound_config({"controllers": payload["controllers"]})
            if not payload["controllers"]:
                raise ValueError("At least one controller is required")
            config["controllers"] = payload["controllers"]

        zone_slots = payload.get("zone_slots")
        if not isinstance(zone_slots, list):
            raise ValueError("Invalid request body: 'zone_slots' must be a list")
        if any(not isinstance(slot, dict) for slot in zone_slots):
            raise ValueError("Zone slots must be objects")

        source_slots = payload.get("source_slots")
        if source_slots is None:
            source_slots = []
        if not isinstance(source_slots, list):
            raise ValueError("Invalid request body: 'source_slots' must be a list")
        if any(not isinstance(slot, dict) for slot in source_slots):
            raise ValueError("Source slots must be objects")

        controller_limits: dict[int, int] = {}
        for controller in _config_dict_list(config, "controllers"):
            controller_limits[int(controller.get("id", 1))] = int(controller.get("zone_count", 0))

        existing_zone_lookup = {
            (int(zone.get("controller", 1)), int(zone.get("zone", 1))): zone
            for zone in _config_dict_list(config, "zones")
        }
        seen_addresses: set[tuple[int, int]] = set()
        new_zones: list[dict[str, Any]] = []

        for raw_slot in _dict_list(zone_slots):
            controller_id = raw_slot.get("controller")
            zone_number = raw_slot.get("zone")
            enabled = raw_slot.get("enabled")
            visible = raw_slot.get("visible")
            name = raw_slot.get("name")
            keypad_id = raw_slot.get("keypad_id", 1)

            if not isinstance(controller_id, int) or isinstance(controller_id, bool):
                raise ValueError("Invalid request body: slot controller must be an integer")
            if not isinstance(zone_number, int) or isinstance(zone_number, bool):
                raise ValueError("Invalid request body: slot zone must be an integer")
            if not isinstance(enabled, bool):
                raise ValueError("Invalid request body: slot enabled must be a boolean")
            if not isinstance(visible, bool):
                raise ValueError("Invalid request body: slot visible must be a boolean")
            if not isinstance(name, str):
                raise ValueError("Invalid request body: slot name must be a string")
            if not isinstance(keypad_id, int) or isinstance(keypad_id, bool) or not 1 <= keypad_id <= 6:
                raise ValueError("Invalid request body: slot keypad_id must be an integer from 1 to 6")
            if controller_id not in controller_limits:
                raise ValueError(f"Invalid request body: unknown controller {controller_id}")
            if zone_number < 1 or zone_number > controller_limits[controller_id]:
                raise ValueError(
                    f"Invalid request body: controller {controller_id} only supports zones 1..{controller_limits[controller_id]}"
                )

            address = (controller_id, zone_number)
            if address in seen_addresses:
                raise ValueError(f"Invalid request body: duplicate controller/zone slot {controller_id}/{zone_number}")
            seen_addresses.add(address)

            if not enabled:
                continue

            existing_zone = existing_zone_lookup.get(address)
            normalized_zone = dict(existing_zone) if existing_zone else {}
            normalized_zone.update(
                {
                    "name": name.strip() or _default_zone_name(controller_id, zone_number),
                    "controller": controller_id,
                    "zone": zone_number,
                    "keypad_id": keypad_id,
                    "visible": visible,
                }
            )
            new_zones.append(normalized_zone)

        new_zones.sort(key=lambda zone: (int(zone.get("controller", 1)), int(zone.get("zone", 1))))
        valid_zone_addresses = {_zone_address(zone) for zone in new_zones}

        updated_shortcuts: list[dict[str, Any]] = []
        for shortcut in _config_dict_list(config, "shortcuts"):
            updated_shortcut = dict(shortcut)
            updated_shortcut["zone_addresses"] = [
                {"controller": controller_id, "zone": zone_number}
                for controller_id, zone_number in shortcut_zone_addresses(shortcut, config)
                if (controller_id, zone_number) in valid_zone_addresses
            ]
            updated_shortcuts.append(updated_shortcut)

        updated_config = dict(config)
        updated_config["zones"] = new_zones
        updated_config["shortcuts"] = updated_shortcuts

        input_lookup: dict[int, dict[str, Any]] = {}
        for input_item in _config_dict_list(config, "inputs"):
            source_id = int(input_item.get("id", 0))
            if not 1 <= source_id <= _SOURCE_SLOT_COUNT:
                continue
            normalized_input = dict(input_item)
            normalized_input.setdefault("name", _default_source_name(source_id))
            input_lookup[source_id] = normalized_input

        if source_slots:
            seen_source_ids: set[int] = set()
            for raw_source in _dict_list(source_slots):
                source_id = raw_source.get("id")
                source_name = raw_source.get("name")
                source_enabled = raw_source.get("enabled")

                if not isinstance(source_id, int) or isinstance(source_id, bool):
                    raise ValueError("Invalid request body: source id must be an integer")
                if not isinstance(source_name, str):
                    raise ValueError("Invalid request body: source name must be a string")
                if not isinstance(source_enabled, bool):
                    raise ValueError("Invalid request body: source enabled must be a boolean")
                if not 1 <= source_id <= _SOURCE_SLOT_COUNT:
                    raise ValueError(f"Invalid request body: source id must be from 1 to {_SOURCE_SLOT_COUNT}")
                if source_id in seen_source_ids:
                    raise ValueError(f"Invalid request body: duplicate source slot {source_id}")
                seen_source_ids.add(source_id)

                if not source_enabled:
                    input_lookup.pop(source_id, None)
                    continue
                if source_id not in input_lookup:
                    normalized_input = {"id": source_id}
                    input_lookup[source_id] = normalized_input
                input_lookup[source_id]["name"] = source_name.strip() or _default_source_name(source_id)
                if "playback_output" in raw_source:
                    binding = raw_source["playback_output"]
                    if binding is None:
                        input_lookup[source_id].pop("playback_output", None)
                    else:
                        binding_config: dict[str, Any] = {"inputs": [{"id": source_id, "playback_output": binding}]}
                        validate_russound_config(binding_config)
                        input_lookup[source_id]["playback_output"] = dict(binding)

        updated_config["inputs"] = sorted(
            (
                {key: value for key, value in input_item.items() if key != "enabled"}
                for input_item in input_lookup.values()
                if input_item.get("enabled", True) is not False
            ),
            key=lambda input_item: int(input_item["id"]),
        )
        if "shortcuts" in payload:
            shortcuts = payload["shortcuts"]
            validate_russound_config({"shortcuts": shortcuts})
            source_ids = {item["id"] for item in updated_config["inputs"]}
            seen_shortcut_ids: set[str] = set()
            normalized_shortcuts = []
            for shortcut in shortcuts:
                shortcut_id = shortcut.get("id")
                name = shortcut.get("name")
                if not isinstance(shortcut_id, str) or not shortcut_id.strip():
                    raise ValueError("Shortcut id must be a non-empty string")
                shortcut_id = shortcut_id.strip()
                if shortcut_id in seen_shortcut_ids:
                    raise ValueError("Shortcut ids must be unique")
                seen_shortcut_ids.add(shortcut_id)
                if not isinstance(name, str) or not name.strip():
                    raise ValueError("Shortcut name must be a non-empty string")
                if shortcut.get("source") not in source_ids:
                    raise ValueError(f"Shortcut {name}: select an enabled source")
                addresses = shortcut.get("zone_addresses", [])
                if not addresses:
                    raise ValueError(f"Shortcut {name}: select at least one enabled zone")
                targets = [(address["controller"], address["zone"]) for address in addresses]
                if len(set(targets)) != len(targets) or any(target not in valid_zone_addresses for target in targets):
                    raise ValueError(f"Shortcut {name}: targets must be unique enabled zones")
                normalized_shortcuts.append({**shortcut, "id": shortcut_id, "name": name.strip(), "zone_addresses": addresses})
            updated_config["shortcuts"] = normalized_shortcuts
        validate_russound_config(updated_config)
        if self.config_path is None:
            raise ValueError("A config path is required to persist configuration")
        updated_state = self.ensure_state_matches_config(self.load_state(refresh_backend=False), updated_config)
        self.persist_state(updated_state)
        if replacing_invalid and self.config_path is not None and self.config_path.exists():
            with tempfile.NamedTemporaryFile(dir=self.config_path.parent, prefix=f"{self.config_path.name}.invalid-", suffix=".bak", delete=False) as backup:
                backup_path = Path(backup.name)
            shutil.copyfile(self.config_path, backup_path)
            _fsync_path(backup_path)
        assert self._config_store is not None
        _persist_config(self.config_path, self._config_store.prepare(updated_config))
        self._config_store.record_write()
        return self.build_config_editor_payload()

    def _sync_system_power(self, state: RussoundState) -> RussoundState:
        return state.sync_system_power()

    def _sync_state_from_backend(
        self,
        state: RussoundState,
        config: dict[str, Any],
        backend: RussoundBackend | None = None,
        zone_addresses: set[tuple[int, int]] | None = None,
    ) -> RussoundState:
        refreshed_state, health = self.read_state_from_backend(state, config, backend, zone_addresses)
        if health is not None:
            self.set_backend_health_snapshot(health)
        return refreshed_state

    def read_state_from_backend(
        self,
        state: RussoundState,
        config: dict[str, Any],
        backend: RussoundBackend | None = None,
        zone_addresses: set[tuple[int, int]] | None = None,
    ) -> tuple[RussoundState, dict[str, Any] | None]:
        """Read hardware into a private state snapshot without publishing health."""
        backend = backend or RussoundBackend(config=config)
        inputs = [
            {"id": input_item["id"], "name": input_item["name"]}
            for input_item in _config_dict_list(config, "inputs")
            if "id" in input_item and "name" in input_item
        ]
        zone_items = list(state.zones)
        reachable = False
        answered = False
        try:
            reachable = backend.connect()
        except Exception:
            reachable = False
        for zone_index, zone_item in enumerate(zone_items):
            zone = _coerce_zone(zone_item, default_source=inputs[0].get("id") if inputs else None)
            if zone_addresses is not None and zone.address not in zone_addresses:
                continue
            zone_state = backend.read_zone(zone, inputs)
            if zone_state is None:
                if not answered:
                    # Silent hardware: stop here so detection does not cost one read timeout per zone.
                    break
                continue
            answered = True
            zone.update_from_state(
                {
                    "power": zone_state.get("power", zone.power),
                    "source": zone_state.get("source", zone.source),
                    "volume": zone_state.get("volume", zone.volume),
                    "bass": zone_state.get("bass", zone.bass),
                    "treble": zone_state.get("treble", zone.treble),
                    "loudness": zone_state.get("loudness", zone.loudness),
                    "balance": zone_state.get("balance", zone.balance),
                    "turn_on_volume": zone_state.get("turn_on_volume", zone.turn_on_volume),
                    "controller": zone.controller,
                    "zone": zone.zone_number,
                },
            )
            zone_items[zone_index] = zone
        state.zones = zone_items
        health = None
        if zone_addresses is None:
            health = self._backend_health_for_poll(reachable, answered, len(zone_items))
        return self._sync_system_power(state), health

    def refresh_zones(self, zone_addresses: set[tuple[int, int]], backend: RussoundBackend | None = None) -> RussoundState:
        """Re-read only the given zones from hardware; other zones keep their persisted values."""
        state = self.load_state(refresh_backend=False)
        config = self.load_config()
        if config is None:
            return state
        return self._sync_state_from_backend(state, config, backend, zone_addresses=zone_addresses)

    def _record_backend_health(self, reachable: bool, answered: bool, polled_zone_count: int) -> None:
        """Derive hardware health from the zone reads that just ran."""
        self._backend_health = self._backend_health_for_poll(reachable, answered, polled_zone_count)
        self._backend_health_at = time.time()

    @staticmethod
    def _backend_health_for_poll(reachable: bool, answered: bool, polled_zone_count: int) -> dict[str, Any]:
        if answered:
            return {"connected": True, "message": ""}
        if not reachable:
            return {"connected": False, "message": _BACKEND_UNAVAILABLE_MESSAGE}
        if polled_zone_count == 0:
            return {"connected": True, "message": ""}
        return {"connected": False, "message": _BACKEND_SILENT_MESSAGE}

    def set_backend_health_snapshot(self, health: dict[str, Any]) -> None:
        """Publish the health result from a current backend poll."""
        self._backend_health = dict(health)
        self._backend_health_at = time.time()

    def backend_health_observed_at(self) -> float | None:
        """Wall-clock time of the last backend poll result, or None before the first one."""
        return self._backend_health_at

    def backend_health_snapshot(self) -> dict[str, Any] | None:
        """Health recorded by the last backend refresh, or None when nothing has been polled yet."""
        return dict(self._backend_health) if self._backend_health is not None else None

    def load_state(
        self,
        refresh_backend: bool = True,
        backend: RussoundBackend | None = None,
    ) -> RussoundState:
        config = self.load_config()
        if config is None:
            return RussoundState()

        assert self._state_store is not None
        data = self._state_store.value()
        if isinstance(data, dict):
            state = self.ensure_state_matches_config(cast(dict[str, Any], data), config)
            if refresh_backend:
                return self._sync_state_from_backend(state, config, backend)
            return self._sync_system_power(state)

        inputs: list[dict[str, Any]] = [
            {"id": input_item["id"], "name": input_item["name"]}
            for input_item in _config_dict_list(config, "inputs")
            if "id" in input_item and "name" in input_item and input_item.get("enabled", True) is not False
        ]
        state = RussoundState(system_power=False, zones=[], inputs=inputs)
        for zone_config in _config_dict_list(config, "zones"):
            controller_id, zone_number = _zone_address(zone_config)
            default_source = inputs[0]["id"] if inputs else None
            state.zones.append(
                Zone(
                    name=zone_config.get("name", _default_zone_name(controller_id, zone_number)),
                    power=False,
                    source=default_source,
                    volume=20,
                    bass=0,
                    treble=0,
                    loudness=False,
                    balance=0,
                    controller=controller_id,
                    zone_number=zone_number,
                    keypad_id=_keypad_id(zone_config.get("keypad_id")),
                    enabled=bool(zone_config.get("enabled", True)),
                    visible=bool(zone_config.get("visible", True)),
                )
            )
        if refresh_backend:
            return self._sync_state_from_backend(state, config, backend)
        return self._sync_system_power(state)

    def ensure_state_matches_config(
        self,
        state: dict[str, Any] | RussoundState,
        config: dict[str, Any],
    ) -> RussoundState:
        if not isinstance(state, RussoundState):
            state = RussoundState.from_payload(state)
        state.inputs = [
            {"id": input_item["id"], "name": input_item["name"]}
            for input_item in _config_dict_list(config, "inputs")
            if "id" in input_item and "name" in input_item and input_item.get("enabled", True) is not False
        ]

        zone_lookup = {
            _zone_address(zone): zone
            for zone in _config_dict_list(config, "zones")
        }
        existing_zone_lookup = {
            _zone_address(zone): _coerce_zone(zone, default_source=state.inputs[0]["id"] if state.inputs else None)
            for zone in state.zones
        }

        merged_zones: list[Zone] = []
        for zone_address, zone_config in zone_lookup.items():
            existing_zone = existing_zone_lookup.get(zone_address)
            default_source = state.inputs[0]["id"] if state.inputs else None
            controller_id, zone_number = zone_address
            merged_zone = Zone(
                name=zone_config.get("name", _default_zone_name(controller_id, zone_number)),
                power=bool(existing_zone.power if isinstance(existing_zone, Zone) else False),
                source=(existing_zone.source if isinstance(existing_zone, Zone) else default_source),
                volume=int(existing_zone.volume if isinstance(existing_zone, Zone) else 20),
                bass=int(existing_zone.bass if isinstance(existing_zone, Zone) else 0),
                treble=int(existing_zone.treble if isinstance(existing_zone, Zone) else 0),
                loudness=bool(existing_zone.loudness if isinstance(existing_zone, Zone) else False),
                balance=int(existing_zone.balance if isinstance(existing_zone, Zone) else 0),
                turn_on_volume=int(existing_zone.turn_on_volume if isinstance(existing_zone, Zone) else 0),
                controller=int(existing_zone.controller if isinstance(existing_zone, Zone) else controller_id),
                zone_number=int(existing_zone.zone_number if isinstance(existing_zone, Zone) else zone_number),
                keypad_id=_keypad_id(zone_config.get("keypad_id")),
                enabled=bool(zone_config.get("enabled", getattr(existing_zone, "enabled", True) if isinstance(existing_zone, Zone) else True)),
                visible=bool(zone_config.get("visible", getattr(existing_zone, "visible", True) if isinstance(existing_zone, Zone) else True)),
            )
            if merged_zone.source not in {input_item["id"] for input_item in state.inputs}:
                merged_zone.source = default_source if isinstance(default_source, int) else 0
            merged_zones.append(merged_zone)

        state.zones = merged_zones
        return self._sync_system_power(state)

    def persist_state(self, state: RussoundState | dict[str, Any] | None = None) -> Path:
        assert self._state_store is not None
        try:
            self._state_store.writable()
        except dataschema.NewerSchemaError as exc:
            # The room state is a cache of the amplifier's state: rooms keep working,
            # only saving it is skipped while a newer version's file is in place.
            if not self._state_read_only_logged:
                LOGGER.warning("Not saving the room state: %s", exc)
                self._state_read_only_logged = True
            return self._state_store.path
        payload = state if state is not None else RussoundState()
        prepared_payload = self._state_store.prepare(_prepare_state_payload_for_persistence(payload))
        path = _persist_json_file(self._state_store.path, prepared_payload)
        self._state_store.record_write()
        return path

    def _backend_for_config(self, config: dict[str, Any] | None = None) -> RussoundBackend | None:
        if self._shared_backend is not None:
            return self._shared_backend
        resolved_config = config if isinstance(config, dict) else self.load_config()
        backend = RussoundBackend(config=resolved_config)
        try:
            if not backend.connect():
                return None
            backend.close()
        except Exception:
            return None
        return backend

    def _backend_status(self, config: dict[str, Any] | None = None, probe: bool = True) -> dict[str, Any]:
        resolved_config = config if isinstance(config, dict) else self.load_config()
        if not isinstance(resolved_config, dict):
            return {"connected": False, "message": _BACKEND_UNAVAILABLE_MESSAGE}

        recorded_health = self._backend_health
        if self._shared_backend is not None:
            # An open gateway socket does not prove the controller answers; prefer the last poll result.
            if not self._shared_backend.is_connected():
                return {"connected": False, "message": _BACKEND_UNAVAILABLE_MESSAGE}
            return dict(recorded_health) if recorded_health is not None else {"connected": True, "message": ""}

        if recorded_health is not None:
            return dict(recorded_health)
        if not probe:
            return {"connected": False, "message": _BACKEND_UNAVAILABLE_MESSAGE}

        # Nothing polled yet: fall back to reachability without issuing a hardware request.
        backend = RussoundBackend(config=resolved_config)
        try:
            reachable = backend.connect()
        except Exception:
            reachable = False
        finally:
            backend.close()

        return {
            "connected": reachable,
            "message": "" if reachable else _BACKEND_UNAVAILABLE_MESSAGE,
        }

    def update_system_power(self, power: bool, state: RussoundState | None = None) -> RussoundState:
        current_state = state if state is not None else self.load_state(refresh_backend=False)
        config = self.load_config()
        return current_state.set_system_power(power, backend=self._backend_for_config(config))

    def set_shared_source(self, source: int | None, state: RussoundState | None = None) -> RussoundState:
        current_state = state if state is not None else self.load_state(refresh_backend=False)
        config = self.load_config()
        return current_state.set_shared_source(source, backend=self._backend_for_config(config))

    def update_zone_setting(
        self,
        controller_id: int,
        zone_number: int,
        setting: str,
        value: Any,
        state: RussoundState | None = None,
    ) -> RussoundState:
        current_state = state if state is not None else self.load_state(refresh_backend=False)
        config = self.load_config()
        return current_state.update_zone_setting(controller_id, zone_number, setting, value, backend=self._backend_for_config(config))

    def apply_shortcut(self, shortcut: dict[str, Any], state: RussoundState | None = None) -> RussoundState:
        current_state = state if state is not None else self.load_state(refresh_backend=False)
        config = self.load_config()
        return current_state.apply_shortcut(shortcut, backend=self._backend_for_config(config))

    def handle_system_power_change(
        self,
        power: bool | None = None,
    ) -> dict[str, Any]:
        if power is None:
            raise ValueError("Power value is required")
        state = self.load_state(refresh_backend=False)
        self.update_system_power(power, state)
        self.persist_state(state)
        return self.build_view_payload(refresh_backend=False)

    def handle_source_change(
        self,
        source: int | None = None,
    ) -> dict[str, Any]:
        if source is None:
            raise ValueError("Source value is required")
        state = self.load_state(refresh_backend=False)
        if not state.has_input(source):
            raise LookupError("Source not found")
        self.set_shared_source(source, state)
        self.persist_state(state)
        return self.build_view_payload(refresh_backend=False)

    def handle_shortcut_activation(
        self,
        shortcut_id: str | None = None,
    ) -> dict[str, Any]:
        if shortcut_id is None:
            raise ValueError("Shortcut id is required")
        state = self.load_state(refresh_backend=False)
        config = self.load_config()
        if config is None:
            raise RuntimeError("A config file is required before shortcuts can be activated")
        shortcut = next((item for item in _config_dict_list(config, "shortcuts") if item.get("id") == shortcut_id), None)
        if shortcut is None:
            raise LookupError("Shortcut not found")
        resolved_zone_addresses = shortcut_zone_addresses(shortcut, config)
        if not state.has_zone_addresses(resolved_zone_addresses):
            raise RuntimeError("Shortcut configuration error: shortcut references unknown zone")
        shortcut_source = shortcut.get("source")
        if shortcut_source is not None and not state.has_input(shortcut_source):
            raise RuntimeError("Shortcut configuration error: shortcut references unknown source")
        normalized_shortcut = dict(shortcut)
        normalized_shortcut["zone_addresses"] = [
            {"controller": controller_id, "zone": zone_number}
            for controller_id, zone_number in resolved_zone_addresses
        ]
        self.apply_shortcut(normalized_shortcut, state)
        self.persist_state(state)
        return self.build_view_payload(refresh_backend=False)

    def handle_zone_setting_change(
        self,
        controller_id: int | None = None,
        zone_number: int | None = None,
        setting: str | None = None,
        value: Any = None,
    ) -> dict[str, Any]:
        if controller_id is None or zone_number is None or setting is None:
            raise ValueError("Zone target and setting are required")
        state = self.load_state(refresh_backend=False)
        if not state.has_zone_address(controller_id, zone_number):
            raise LookupError("Zone not found")
        if setting == "source" and not state.has_input(value):
            raise LookupError("Source not found")
        try:
            self.update_zone_setting(controller_id, zone_number, setting, value, state)
        except RuntimeError as exc:
            raise RuntimeError(str(exc)) from exc
        self.persist_state(state)
        return self.build_view_payload(refresh_backend=False)

    def build_view_payload(
        self,
        refresh_backend: bool = True,
    ) -> dict[str, Any]:
        config = self.load_config()
        state = self.load_state(refresh_backend=refresh_backend)
        backend_status = self._backend_status(config, probe=refresh_backend)
        if config is None:
            return {
                "config": None,
                "config_required": True,
                "message": self.config_message() or "Complete setup on the Configuration page.",
                "backend_status": backend_status,
                "state": state.to_payload(),
            }
        visible_zone_addresses = _visible_zone_addresses(config)
        return {
            "config": _filter_config_for_overview(config),
            "config_required": False,
            "backend_status": backend_status,
            "state": _filter_state_for_overview(state, visible_zone_addresses),
        }


def _check_api_backend_fields(backend: dict[str, Any], saved_backend: dict[str, Any]) -> None:
    """Reject backend changes the configuration API must not make."""
    for field in sorted(set(backend) - _API_EDITABLE_BACKEND_FIELDS):
        if backend[field] != saved_backend.get(field):
            raise ValueError(f"Backend {field} cannot be changed through the web configuration")
    device = backend.get("device")
    if device and device != saved_backend.get("device") and not _SERIAL_DEVICE_PATTERN.fullmatch(device):
        raise ValueError("Backend device must be a serial device such as /dev/ttyUSB0 or /dev/serial/by-id/...")


_NO_CONFIG_PATH = FileSnapshot("missing", None, None, None, None, 0)


def backend_status_kind(status: object) -> str:
    """Classify a ``backend_status`` payload: ``responding``, ``silent``, ``unreachable`` or ``unknown``."""
    if not isinstance(status, dict):
        return "unknown"
    fields = cast(dict[str, Any], status)
    if fields.get("connected") is True:
        return "responding"
    message = fields.get("message")
    if message == _BACKEND_SILENT_MESSAGE:
        return "silent"
    return "unreachable" if message == _BACKEND_UNAVAILABLE_MESSAGE else "unknown"


def _resolve_config_path(path: str | Path | None) -> Path | None:
    if path is None:
        return None
    return Path(path).expanduser().resolve()


def _resolve_state_path(path: str | Path | None) -> Path:
    if path is None:
        return Path(__file__).resolve().parent / "russound_state.json"
    return Path(path).expanduser().resolve()


def _default_zone_name(controller_id: int, zone_number: int) -> str:
    return f"Controller {controller_id} Zone {zone_number}"


def _default_source_name(source_id: int) -> str:
    return f"Source {source_id}"


def _keypad_id(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= 6 else 1


def _zone_address(zone: Zone | dict[str, Any]) -> tuple[int, int]:
    if isinstance(zone, Zone):
        return zone.controller, zone.zone_number
    return int(zone.get("controller", 1)), int(zone.get("zone", 1))


def _coerce_zone(zone_data: Zone | dict[str, Any] | None, default_source: int | None = None) -> Zone:
    if isinstance(zone_data, Zone):
        return zone_data
    if isinstance(zone_data, dict):
        return Zone.from_dict(zone_data, default_source=default_source)
    return Zone(name="", source=default_source)


def _dict_list(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    items = cast(list[object], value)
    return [cast(dict[str, Any], item) for item in items if isinstance(item, dict)]


def _config_dict_list(config: dict[str, Any], key: str) -> list[dict[str, Any]]:
    return _dict_list(config.get(key, []))


def shortcut_zone_addresses(shortcut: dict[str, Any], config: dict[str, Any]) -> list[tuple[int, int]]:
    raw_addresses = shortcut.get("zone_addresses")
    normalized_addresses: list[tuple[int, int]] = []
    for raw_address in _dict_list(raw_addresses):
        controller_id = raw_address.get("controller")
        zone_number = raw_address.get("zone")
        if isinstance(controller_id, int) and isinstance(zone_number, int):
            normalized_addresses.append((controller_id, zone_number))
    return normalized_addresses


def _visible_zone_addresses(config: dict[str, Any]) -> set[tuple[int, int]]:
    return {
        _zone_address(zone)
        for zone in _config_dict_list(config, "zones")
        if bool(zone.get("visible", True))
    }


def _filter_config_for_overview(config: dict[str, Any]) -> dict[str, Any]:
    visible_zone_addresses = _visible_zone_addresses(config)
    filtered_config = dict(config)
    # notes are file-only documentation; no API response carries them.
    filtered_config.pop("notes", None)
    filtered_config["zones"] = [
        zone for zone in _config_dict_list(config, "zones")
        if _zone_address(zone) in visible_zone_addresses
    ]
    return filtered_config


def _filter_state_for_overview(state: RussoundState | dict[str, Any], visible_zone_addresses: set[tuple[int, int]]) -> dict[str, Any]:
    if isinstance(state, RussoundState):
        filtered_state = state.to_payload()
        filtered_state["zones"] = [
            zone.to_frontend_payload()
            for zone in state.zones
            if _zone_address(zone) in visible_zone_addresses
        ]
        return filtered_state
    normalized_state = RussoundState.from_payload(state)
    filtered_state = normalized_state.to_payload()
    filtered_state["zones"] = [
        zone.to_frontend_payload() for zone in normalized_state.zones if _zone_address(zone) in visible_zone_addresses
    ]
    return filtered_state


def _prepare_state_payload_for_persistence(payload: RussoundState | dict[str, Any] | None) -> dict[str, Any]:
    if isinstance(payload, RussoundState):
        prepared_payload = payload.to_payload()
    elif isinstance(payload, dict):
        prepared_payload = dict(payload)
    else:
        prepared_payload = {}

    if "zones" in prepared_payload:
        prepared_payload["zones"] = [
            zone.to_state_payload() if isinstance(zone, Zone) else zone
            for zone in prepared_payload.get("zones", [])
        ]
    if "system_power" in prepared_payload and "inputs" in prepared_payload:
        prepared_payload.pop("inputs", None)
    return prepared_payload


def _prepare_config_payload_for_persistence(config: dict[str, Any]) -> dict[str, Any]:
    prepared_config = dict(config)
    if "zones" in prepared_config:
        raw_zones = prepared_config.get("zones", [])
        prepared_config["zones"] = [
            zone.to_config_payload() if isinstance(zone, Zone) else zone
            for zone in raw_zones
            if isinstance(zone, (Zone, dict))
        ]
    return prepared_config


def _fsync_path(path: Path) -> None:
    with path.open("rb") as handle:
        os.fsync(handle.fileno())


def _fsync_directory(directory: Path) -> None:
    """Make a completed rename durable; filesystems without directory sync only get a warning."""
    try:
        fd = os.open(directory, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    except OSError as exc:
        LOGGER.warning("Cannot open %s to sync the directory: %s", directory, exc.strerror)
        return
    try:
        os.fsync(fd)
    except OSError as exc:
        if exc.errno not in (errno.EINVAL, errno.ENOTSUP, errno.EBADF):
            LOGGER.warning("Directory sync failed for %s: %s", directory, exc.strerror)
    finally:
        os.close(fd)


def _persist_json_file(destination: Path, payload: Any) -> Path:
    """Replace ``destination`` atomically and durably, keeping its permissions.

    The new content is synced before the rename and the directory afterwards, so
    a power loss leaves either the old or the new file, never a truncated one.
    """
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        mode: int | None = stat.S_IMODE(destination.stat().st_mode)
    except FileNotFoundError:
        mode = None  # mkstemp creates new files private (0600).
    fd, temporary = tempfile.mkstemp(dir=destination.parent, prefix=f".{destination.stem}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            if mode is not None:
                os.fchmod(handle.fileno(), mode)
            json.dump(payload, handle, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, destination)
    except BaseException:
        with suppress(FileNotFoundError):
            os.unlink(temporary)
        raise
    _fsync_directory(destination.parent)
    return destination


def _persist_config(config_path: str | Path | None, config: dict[str, Any]) -> Path:
    resolved_config_path = _resolve_config_path(config_path)
    if resolved_config_path is None:
        raise ValueError("A config path is required to persist configuration")
    prepared_config = _prepare_config_payload_for_persistence(config)
    return _persist_json_file(resolved_config_path, prepared_config)
