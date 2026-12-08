from __future__ import annotations

import argparse
import curses
import os
from collections import deque
import json
import logging
import socket
import threading
import socketserver
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, cast


LOG = logging.getLogger("tool.dummy_backend")
DEFAULT_STATE_PATH = Path(__file__).with_name("example_state.json")
DEFAULT_KEYPAD_ID = 1
# A CAA66 answers for all six zones, whether or not a room is connected.
ZONES_PER_CONTROLLER = 6
KEYPAD_POWER = (0x6C,)
KEYPAD_SOURCE = (0x6B,)
KEYPAD_VOLUME_UP = (0x7F,)
KEYPAD_VOLUME_DOWN = (0xF1, 0x7F)
# Second byte of the volume feedback: what changed the volume.
VOLUME_CHANGED_BY_KEYPAD = 0x0A
VOLUME_CHANGED_BY_RS232 = 0x1E
ZONE_FIELD_DEFS: tuple[tuple[str, str, str, int | None, int | None], ...] = (
    ("power", "Power", "bool", None, None),
    ("source", "Source", "int", 1, 8),
    ("volume", "Volume", "int", 0, 100),
    ("bass", "Bass", "int", -10, 10),
    ("treble", "Treble", "int", -10, 10),
    ("loudness", "Loudness", "bool", None, None),
    ("balance", "Balance", "int", -10, 10),
    ("turn_on_volume", "Turn On Volume", "int", 0, 100),
    ("background_color", "Background Color", "int", 0, 15),
    ("do_not_disturb", "Do Not Disturb", "bool", None, None),
    ("party_mode", "Party Mode", "int", 0, 2),
)


def _int_or(value: Any, default: int) -> int:
    return default if value is None else int(value)


def build_frame(body: list[int] | tuple[int, ...]) -> bytes:
    """Complete an RNET frame: `F0`, the body, checksum, `F7`."""
    frame = bytes((0xF0, *body))
    return frame + bytes(((len(frame) + sum(frame)) & 0x7F, 0xF7))


def _to_hex_bytes(payload: bytes | bytearray) -> list[str]:
    return [f"{byte:02X}" for byte in payload]


def _clamp(value: int, minimum: int, maximum: int) -> int:
    return max(minimum, min(maximum, int(value)))


def _clamp_even(value: int, minimum: int, maximum: int) -> int:
    clamped_value = _clamp(value, minimum, maximum)
    if clamped_value % 2 != 0:
        if clamped_value >= maximum:
            clamped_value -= 1
        else:
            clamped_value += 1
    return _clamp(clamped_value, minimum, maximum)


class TuiLogBuffer:
    def __init__(self, max_lines: int = 500) -> None:
        self._lines: deque[str] = deque(maxlen=max_lines)
        self._lock = threading.Lock()

    def append(self, message: str) -> None:
        with self._lock:
            self._lines.append(message)

    def snapshot(self) -> list[str]:
        with self._lock:
            return list(self._lines)


class TuiLogHandler(logging.Handler):
    def __init__(self, log_buffer: TuiLogBuffer) -> None:
        super().__init__()
        self._log_buffer = log_buffer

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self._log_buffer.append(self.format(record))
        except Exception:
            self.handleError(record)


@dataclass
class ZoneState:
    power: bool = False
    source: int = 1
    volume: int = 20
    bass: int = 0
    treble: int = 0
    loudness: bool = False
    balance: int = 0
    turn_on_volume: int = 20
    background_color: int = 0
    do_not_disturb: bool = False
    party_mode: int = 0

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "ZoneState":
        if not isinstance(data, dict):
            return cls()
        return cls(
            power=bool(data.get("power", False)),
            source=int(data.get("source", 1) or 1),
            volume=_clamp_even(_int_or(data.get("volume"), 20), 0, 100),
            bass=int(data.get("bass", 0) or 0),
            treble=int(data.get("treble", 0) or 0),
            loudness=bool(data.get("loudness", False)),
            balance=int(data.get("balance", 0) or 0),
            turn_on_volume=_clamp_even(_int_or(data.get("turn_on_volume"), 20), 0, 100),
            background_color=int(data.get("background_color", 0) or 0),
            do_not_disturb=bool(data.get("do_not_disturb", False)),
            party_mode=int(data.get("party_mode", 0) or 0),
        )

    def parameter_raw_value(self, parameter_id: int) -> int:
        if parameter_id == 0:
            return _clamp(int(self.bass) + 10, 0, 20)
        if parameter_id == 1:
            return _clamp(int(self.treble) + 10, 0, 20)
        if parameter_id == 2:
            return 1 if self.loudness else 0
        if parameter_id == 3:
            return _clamp(int(self.balance) + 10, 0, 20)
        if parameter_id == 4:
            return _clamp(int(self.turn_on_volume) // 2, 0, 50)
        return 0

    def apply_parameter_value(self, parameter_id: int, value: int) -> None:
        if parameter_id == 0:
            self.bass = value - 10
        elif parameter_id == 1:
            self.treble = value - 10
        elif parameter_id == 2:
            self.loudness = bool(value)
        elif parameter_id == 3:
            self.balance = value - 10
        elif parameter_id == 4:
            self.apply_turn_on_volume(value * 2)
        elif parameter_id == 5:
            self.background_color = value
        elif parameter_id == 6:
            self.do_not_disturb = bool(value)
        elif parameter_id == 7:
            self.party_mode = value

    def apply_power_value(self, power_value: int) -> bool:
        """Return whether the power changed; a zone starts at its turn-on volume."""
        power = bool(power_value)
        if power == self.power:
            return False
        self.power = power
        if power:
            self.volume = self.turn_on_volume
        return True

    def apply_turn_on_volume(self, volume: int) -> None:
        # The controller also applies the value as the current volume, for a zone on or off.
        self.turn_on_volume = _clamp_even(volume, 0, 100)
        self.volume = self.turn_on_volume

    def apply_source_value(self, source_value: int) -> None:
        # A zone that is off takes the source and stays off.
        self.source = max(1, int(source_value) + 1)

    def apply_volume_value(self, volume_value: int) -> None:
        self.volume = _clamp_even(int(volume_value) * 2, 0, 100)

    def as_dict(self) -> dict[str, int | bool]:
        return {
            "power": self.power,
            "source": self.source,
            "volume": self.volume,
            "bass": self.bass,
            "treble": self.treble,
            "loudness": self.loudness,
            "balance": self.balance,
            "turn_on_volume": self.turn_on_volume,
            "background_color": self.background_color,
            "do_not_disturb": self.do_not_disturb,
            "party_mode": self.party_mode,
        }

    def adjust_field(self, field_name: str, delta: int) -> None:
        if field_name == "power":
            if delta:
                self.apply_power_value(not self.power)
            return
        if field_name == "source":
            self.source = _clamp(self.source + delta, 1, 8)
            return
        if field_name == "volume":
            self.volume = _clamp_even(self.volume + (delta * 2), 0, 100)
            return
        if field_name == "bass":
            self.bass = _clamp(self.bass + delta, -10, 10)
            return
        if field_name == "treble":
            self.treble = _clamp(self.treble + delta, -10, 10)
            return
        if field_name == "loudness":
            if delta:
                self.loudness = not self.loudness
            return
        if field_name == "balance":
            self.balance = _clamp(self.balance + delta, -10, 10)
            return
        if field_name == "turn_on_volume":
            self.apply_turn_on_volume(self.turn_on_volume + (delta * 2))
            return
        if field_name == "background_color":
            self.background_color = _clamp(self.background_color + delta, 0, 15)
            return
        if field_name == "do_not_disturb":
            if delta:
                self.do_not_disturb = not self.do_not_disturb
            return
        if field_name == "party_mode":
            self.party_mode = _clamp(self.party_mode + delta, 0, 2)


@dataclass
class KeypadDisplayState:
    message: str = ""
    alignment: int = 0
    flash_time: int = 0

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "KeypadDisplayState":
        if not isinstance(data, dict):
            return cls()
        return cls(
            message=str(data.get("message", "")),
            alignment=_clamp(int(data.get("alignment", 0) or 0), 0, 1),
            flash_time=_clamp(int(data.get("flash_time", 0) or 0), 0, 0xFFFF),
        )

    def as_dict(self) -> dict[str, int | str]:
        return {
            "message": self.message,
            "alignment": self.alignment,
            "flash_time": self.flash_time,
        }


@dataclass
class DummyRussoundState:
    controllers: dict[int, dict[int, ZoneState]] = field(default_factory=lambda: {})
    keypad_overrides: dict[int, dict[int, dict[int, KeypadDisplayState]]] = field(default_factory=lambda: {})
    # Runtime-only toggle; when off the backend stays silent to simulate unresponsive hardware.
    responses_enabled: bool = field(default=True, compare=False)
    # Receives the frames the controller sends on its own; set by the TCP server.
    notification_callback: Callable[[bytes], None] | None = field(default=None, repr=False, compare=False)

    def _notify(self, *frames: bytes) -> None:
        if self.notification_callback is not None:
            self.notification_callback(b"".join(frames))

    def _source_class_frame(self, controller_id: int, zone_number: int, *body: int) -> bytes:
        # Zone changes are published to the source class 0x7D.
        return build_frame((controller_id - 1, zone_number - 1, 0x7D, 0x00, 0x00, 0x7F, *body))

    def notify_power(self, controller_id: int, zone_number: int) -> None:
        zone = self.controllers[controller_id][zone_number]

        def publish(leaf: int, value: int) -> bytes:
            return self._source_class_frame(
                controller_id, zone_number,
                0x00, 0x03, 0x04, 0x04, leaf, 0x02, 0x04, 0x00, 0x00, 0x00, 0x01, 0x00, 0x01, 0x00, value)

        if zone.power:
            frames = [publish(0x06, 0), publish(0x00, zone.volume // 2), self._source_feedback(controller_id, zone_number)]
        else:
            frames = [publish(0x06, 0), publish(0x00, 0x48), publish(0x04, 0), publish(0x05, 0), publish(0x02, 0)]
        frames.append(self._source_class_frame(
            controller_id, zone_number,
            0x05, 0x02, 0x01, 0x00, 0x02, 0x01, 0x00, 0xF1, 0x23, 0x00, int(zone.power), 0x00, zone_number - 1, 0x00, 0x01))
        self._notify(*frames)

    def notify_volume(self, controller_id: int, zone_number: int, changed_by: int) -> None:
        zone = self.controllers[controller_id][zone_number]
        if zone.power:
            self._notify(self._source_class_frame(
                controller_id, zone_number, 0x06, zone.volume // 2, changed_by, 0xF1, 0x6F, 0x01, 0x10))

    def _source_feedback(self, controller_id: int, zone_number: int) -> bytes:
        source_index = self.controllers[controller_id][zone_number].source - 1
        return self._source_class_frame(
            controller_id, zone_number, 0x06, 0x00 if source_index else 0x41, source_index, 0x00, 0x00, 0x05)

    def notify_source(self, controller_id: int, zone_number: int) -> None:
        if self.controllers[controller_id][zone_number].power:
            self._notify(self._source_feedback(controller_id, zone_number))

    def adjust_from_keypad(self, controller_id: int, zone_number: int, field_name: str, delta: int) -> None:
        """Change a value as if on the zone's keypad; only power, source and volume have keys."""
        zone = self.controllers[controller_id][zone_number]
        zone.adjust_field(field_name, delta)
        if field_name not in {"power", "source", "volume"}:
            return
        key = {
            "power": KEYPAD_POWER,
            "source": KEYPAD_SOURCE,
            "volume": KEYPAD_VOLUME_UP if delta > 0 else KEYPAD_VOLUME_DOWN,
        }[field_name]
        self._notify(build_frame((
            controller_id - 1, 0x00, 0x7F, controller_id - 1, zone_number - 1, 0x00,
            0x05, 0x03, 0x02, 0x00, 0x00, 0x02, 0x04, 0x03, *key, 0x00, 0x00, 0x00, 0x00, zone_number - 1, 0x01)))
        if field_name == "power":
            self.notify_power(controller_id, zone_number)
        elif field_name == "source":
            self.notify_source(controller_id, zone_number)
        else:
            self.notify_volume(controller_id, zone_number, VOLUME_CHANGED_BY_KEYPAD)

    @classmethod
    def from_file(cls, state_path: Path | None) -> "DummyRussoundState":
        if state_path is None or not state_path.exists():
            return cls()
        with state_path.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
        controllers: dict[int, dict[int, ZoneState]] = {}
        raw_controllers = cast(dict[str, Any], data.get("controllers") or {})
        for controller_key, zone_map in raw_controllers.items():
            if not isinstance(zone_map, dict):
                continue
            try:
                controller_id = int(controller_key)
            except (TypeError, ValueError):
                continue
            controllers[controller_id] = {}
            raw_zone_map = cast(dict[str, Any], zone_map)
            for zone_key, zone_data in raw_zone_map.items():
                try:
                    zone_number = int(zone_key)
                except (TypeError, ValueError):
                    continue
                controllers[controller_id][zone_number] = ZoneState.from_dict(zone_data)
            for zone_number in range(1, ZONES_PER_CONTROLLER + 1):
                controllers[controller_id].setdefault(zone_number, ZoneState())

        keypad_overrides: dict[int, dict[int, dict[int, KeypadDisplayState]]] = {}
        raw_keypad_overrides = cast(dict[str, Any], data.get("keypad_overrides") or {})
        for controller_key, zone_map in raw_keypad_overrides.items():
            if not isinstance(zone_map, dict):
                continue
            try:
                controller_id = int(controller_key)
            except (TypeError, ValueError):
                continue
            keypad_overrides[controller_id] = {}
            raw_zone_map = cast(dict[str, Any], zone_map)
            for zone_key, keypad_map in raw_zone_map.items():
                if not isinstance(keypad_map, dict):
                    continue
                try:
                    zone_number = int(zone_key)
                except (TypeError, ValueError):
                    continue
                keypad_overrides[controller_id][zone_number] = {}
                raw_keypad_map = cast(dict[str, Any], keypad_map)
                display_state = raw_keypad_map.get(str(DEFAULT_KEYPAD_ID))
                if isinstance(display_state, dict):
                    keypad_overrides[controller_id][zone_number][DEFAULT_KEYPAD_ID] = KeypadDisplayState.from_dict(
                        cast(dict[str, Any], display_state)
                    )

        state = cls(
            controllers=controllers,
            keypad_overrides=keypad_overrides,
        )
        # Created up front so that saving never races with the first use of a display.
        for controller_id, zone_number in state.zone_addresses():
            state.keypad_display(controller_id, zone_number, DEFAULT_KEYPAD_ID)
        return state

    def zone(self, controller_id: int, zone_number: int) -> ZoneState:
        controller = self.controllers.setdefault(controller_id, {})
        if zone_number not in controller:
            controller[zone_number] = ZoneState()
        return controller[zone_number]

    def has_zone(self, controller_id: int | None, zone_number: int | None) -> bool:
        return zone_number in self.controllers.get(controller_id, {})

    def zone_addresses(self) -> list[tuple[int, int]]:
        addresses: list[tuple[int, int]] = []
        for controller_id in sorted(self.controllers):
            for zone_number in sorted(self.controllers[controller_id]):
                addresses.append((controller_id, zone_number))
        return addresses

    def to_dict(self) -> dict[str, Any]:
        return {
            "controllers": {
                str(controller_id): {
                    str(zone_number): zone_state.as_dict()
                    for zone_number, zone_state in sorted(zone_map.items())
                }
                for controller_id, zone_map in sorted(self.controllers.items())
            },
            "keypad_overrides": {
                str(controller_id): {
                    str(zone_number): {
                        str(keypad_number): display_state.as_dict()
                        for keypad_number, display_state in sorted(keypad_map.items())
                    }
                    for zone_number, keypad_map in sorted(zone_map.items())
                }
                for controller_id, zone_map in sorted(self.keypad_overrides.items())
            },
        }

    def keypad_display(self, controller_id: int, zone_number: int, keypad_number: int) -> KeypadDisplayState:
        if keypad_number != DEFAULT_KEYPAD_ID:
            raise ValueError(f"Dummy backend only simulates keypad {DEFAULT_KEYPAD_ID}")
        controller = self.keypad_overrides.setdefault(controller_id, {})
        zone_map = controller.setdefault(zone_number, {})
        if keypad_number not in zone_map:
            zone_map[keypad_number] = KeypadDisplayState()
        return zone_map[keypad_number]

    def save_to_file(self, state_path: Path) -> None:
        temporary_path = state_path.with_name(state_path.name + ".tmp")
        temporary_path.write_text(json.dumps(self.to_dict(), indent=2) + "\n", encoding="utf-8")
        os.replace(temporary_path, state_path)

    def _build_reply(self, controller_id: int, *body: int) -> bytes:
        return build_frame((controller_id - 1, 0x00, 0x70, 0x00, 0x00, 0x7F, *body))

    def build_zone_info_response(self, controller_id: int, zone_number: int) -> bytes:
        zones = self.controllers[controller_id]
        zone = zones[zone_number]
        shared_source = zone.power and any(
            other.power and other.source == zone.source for number, other in zones.items() if number != zone_number)
        return self._build_reply(
            controller_id,
            0x00, 0x00, 0x04, 0x02, 0x00, zone_number - 1, 0x07, 0x00, 0x00, 0x01, 0x00, 0x0C, 0x00,
            int(zone.power), zone.source - 1, zone.volume // 2,
            *(zone.parameter_raw_value(parameter_id) for parameter_id in range(4)),
            int(any(other.power for other in zones.values())), int(shared_source),
            0x00, 0x00, 0x00)

    def _build_parameter_response(self, controller_id: int, zone_number: int, parameter_id: int) -> bytes:
        return self._build_reply(
            controller_id,
            0x00, 0x00, 0x05, 0x02, 0x00, zone_number - 1, 0x00, parameter_id, 0x00, 0x00, 0x01, 0x00, 0x01, 0x00,
            self.zone(controller_id, zone_number).parameter_raw_value(parameter_id))

    def handle_frame(self, payload: list[str]) -> bytes | None:
        """Apply one request; return the controller's direct reply, if it sends one."""
        if len(payload) < 2:
            return None

        if self._is_all_keypads_display_frame(payload):
            self._apply_all_keypads_display_frame(payload)
            return None

        if self._is_specific_keypad_display_frame(payload):
            self._apply_specific_keypad_display_frame(payload)
            return None

        # A controller ignores the all-zones frame (0xF1 0x22), so it is not handled here either.
        # Nothing answers for a controller or zone that does not exist.
        controller_id, zone_number = self.request_target(payload)
        if controller_id is None or zone_number is None or not self.has_zone(controller_id, zone_number):
            return None
        zone = self.controllers[controller_id][zone_number]

        if self._is_zone_info_request(payload):
            return self.build_zone_info_response(controller_id, zone_number)

        if self._is_user_parameter_get_request(payload):
            return self._build_parameter_response(controller_id, zone_number, int(payload[13], 16))

        if self._is_power_set_frame(payload):
            if zone.apply_power_value(int(payload[15], 16)):
                self.notify_power(controller_id, zone_number)
        elif self._is_source_set_frame(payload):
            zone.apply_source_value(int(payload[17], 16))
            self.notify_source(controller_id, zone_number)
        elif self._is_volume_set_frame(payload):
            # Not observed on hardware for a zone that is off; stored silently here.
            zone.apply_volume_value(int(payload[15], 16))
            self.notify_volume(controller_id, zone_number, VOLUME_CHANGED_BY_RS232)
        elif self._is_user_parameter_set_frame(payload):
            zone.apply_parameter_value(int(payload[13], 16), int(payload[21], 16))
            # Set Data is acknowledged with a handshake, without any change message.
            return self._build_reply(controller_id, 0x02, 0x02)
        return None

    def request_label(self, payload: list[str]) -> str | None:
        if self._is_all_keypads_display_frame(payload):
            return "display on all keypads"

        if self._is_specific_keypad_display_frame(payload):
            return "display on keypad"

        if self._is_zone_info_request(payload):
            return "get zone info"

        if self._is_user_parameter_get_request(payload):
            parameter_id = self._extract_hex(payload, 13)
            return self._parameter_name(parameter_id, "get")

        if self._is_all_power_set_frame(payload):
            return "set system power"

        if self._is_power_set_frame(payload):
            return "set power"

        if self._is_source_set_frame(payload):
            return "set source"

        if self._is_volume_set_frame(payload):
            return "set volume"

        if self._is_user_parameter_set_frame(payload):
            parameter_id = self._extract_hex(payload, 13)
            return self._parameter_name(parameter_id, "set")

        return None

    def request_target(self, payload: list[str]) -> tuple[int | None, int | None]:
        if self._is_zone_info_request(payload) or self._is_user_parameter_get_request(payload):
            return self._extract_controller_zone(payload, zone_index=11)

        if self._is_all_keypads_display_frame(payload):
            return None, None

        if self._is_all_power_set_frame(payload):
            return None, None

        if self._is_specific_keypad_display_frame(payload):
            return self._extract_controller_zone(payload, zone_index=2)

        if self._is_power_set_frame(payload) or self._is_volume_set_frame(payload):
            controller_id = self._extract_hex(payload, 1)
            zone_number = self._extract_hex(payload, 17)
            if controller_id is None or zone_number is None:
                return None, None
            return controller_id + 1, zone_number + 1

        if self._is_source_set_frame(payload):
            controller_id = self._extract_hex(payload, 1)
            zone_number = self._extract_hex(payload, 5)
            if controller_id is None or zone_number is None:
                return None, None
            return controller_id + 1, zone_number + 1

        if self._is_user_parameter_set_frame(payload):
            return self._extract_controller_zone(payload, zone_index=11)

        return None, None

    def _parameter_name(self, parameter_id: int | None, action: str) -> str | None:
        if parameter_id is None:
            return None

        parameter_labels = {
            0: "bass",
            1: "treble",
            2: "loudness",
            3: "balance",
            4: "turn on volume",
            5: "background color",
            6: "do not disturb",
            7: "party mode",
        }
        parameter_label = parameter_labels.get(parameter_id)
        if parameter_label is None:
            return None
        return f"{action} {parameter_label}"

    def _apply_all_keypads_display_frame(self, payload: list[str]) -> None:
        display_state = self._decode_display_payload(payload)

        for controller_id, zone_number in self.zone_addresses():
            keypad_state = self.keypad_display(controller_id, zone_number, DEFAULT_KEYPAD_ID)
            keypad_state.message = display_state.message
            keypad_state.alignment = display_state.alignment
            keypad_state.flash_time = display_state.flash_time

    def _apply_specific_keypad_display_frame(self, payload: list[str]) -> None:
        controller_id = self._extract_hex(payload, 1)
        zone_number = self._extract_hex(payload, 2)
        keypad_number = self._extract_hex(payload, 3)
        if controller_id is None or zone_number is None or keypad_number is None:
            return
        if keypad_number + 1 != DEFAULT_KEYPAD_ID:
            return

        display_state = self._decode_display_payload(payload)
        keypad_state = self.keypad_display(controller_id + 1, zone_number + 1, DEFAULT_KEYPAD_ID)
        keypad_state.message = display_state.message
        keypad_state.alignment = display_state.alignment
        keypad_state.flash_time = display_state.flash_time

    def _decode_display_payload(self, payload: list[str]) -> KeypadDisplayState:
        alignment = self._extract_hex(payload, 18) or 0
        flash_low = self._extract_hex(payload, 19) or 0
        flash_high = self._extract_hex(payload, 20) or 0
        flash_time = flash_low | (flash_high << 8)
        text_bytes = bytes(self._extract_hex(payload, index) or 0 for index in range(21, 34))
        message = text_bytes.split(b"\x00", 1)[0].decode("ascii", errors="replace")
        return KeypadDisplayState(message=message, alignment=alignment, flash_time=flash_time)

    def _extract_hex(self, payload: list[str], index: int) -> int | None:
        if index >= len(payload):
            return None
        try:
            return int(payload[index], 16)
        except ValueError:
            return None

    def _extract_controller_zone(self, payload: list[str], zone_index: int) -> tuple[int | None, int | None]:
        controller_id = self._extract_hex(payload, 1)
        zone_number = self._extract_hex(payload, zone_index)
        if controller_id is None or zone_number is None:
            return None, None
        return controller_id + 1, zone_number + 1

    def _is_zone_info_request(self, payload: list[str]) -> bool:
        return len(payload) >= 17 and payload[0:15] == ["F0", payload[1], "00", "7F", "00", "00", "70", "01", "04", "02", "00", payload[11], "07", "00", "00"]

    def _is_user_parameter_get_request(self, payload: list[str]) -> bool:
        return len(payload) >= 18 and payload[0:16] == ["F0", payload[1], "00", "7F", "00", "00", "70", "01", "05", "02", "00", payload[11], "00", payload[13], "00", "00"]

    def _is_power_set_frame(self, payload: list[str]) -> bool:
        return len(payload) >= 22 and payload[0:20] == ["F0", payload[1], "00", "7F", "00", "00", "70", "05", "02", "02", "00", "00", "F1", "23", "00", payload[15], "00", payload[17], "00", "01"]

    def _is_all_power_set_frame(self, payload: list[str]) -> bool:
        return len(payload) >= 21 and payload[0:20] == ["F0", "7E", "00", "7F", "00", "00", "70", "05", "02", "02", "00", "00", "F1", "22", "00", "00", payload[16], "00", "00", "01"]

    def _is_source_set_frame(self, payload: list[str]) -> bool:
        return len(payload) >= 22 and payload[0:20] == ["F0", payload[1], "00", "7F", "00", payload[5], "70", "05", "02", "00", "00", "00", "F1", "3E", "00", "00", "00", payload[17], "00", "01"]

    def _is_volume_set_frame(self, payload: list[str]) -> bool:
        return len(payload) >= 22 and payload[0:20] == ["F0", payload[1], "00", "7F", "00", "00", "70", "05", "02", "02", "00", "00", "F1", "21", "00", payload[15], "00", payload[17], "00", "01"]

    def _is_user_parameter_set_frame(self, payload: list[str]) -> bool:
        return len(payload) >= 24 and payload[0:22] == ["F0", payload[1], "00", "7F", "00", "00", "70", "00", "05", "02", "00", payload[11], "00", payload[13], "00", "00", "00", "01", "00", "01", "00", payload[21]]

    def _is_all_keypads_display_frame(self, payload: list[str]) -> bool:
        return len(payload) >= 36 and payload[0:18] == [
            "F0",
            "7F",
            "00",
            "00",
            "00",
            "00",
            "70",
            "00",
            "02",
            "01",
            "01",
            "00",
            "00",
            "00",
            "01",
            "00",
            "10",
            "00",
        ]

    def _is_specific_keypad_display_frame(self, payload: list[str]) -> bool:
        return len(payload) >= 36 and payload[0] == "F0" and payload[1] != "7F" and payload[4:18] == [
            "00",
            "00",
            "70",
            "00",
            "02",
            "01",
            "01",
            "00",
            "00",
            "00",
            "01",
            "00",
            "10",
            "00",
        ]


class DummyRussoundRequestHandler(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        server = cast(Any, self.server)
        state = cast(DummyRussoundState, server.state)
        server.register_client(self.request)
        buffer = bytearray()
        LOG.debug("client connected from %s", self.client_address)

        try:
            while True:
                try:
                    chunk = self.request.recv(4096)
                    if not chunk:
                        break
                    buffer.extend(chunk)
                except TimeoutError:
                    continue
                except OSError:
                    break

                while True:
                    try:
                        end_index = buffer.index(0xF7)
                    except ValueError:
                        break

                    raw_message = bytes(buffer[: end_index + 1])
                    del buffer[: end_index + 1]
                    payload = _to_hex_bytes(raw_message)
                    if len(payload) < 14 or payload[0] != "F0":
                        continue

                    LOG.debug("received frame from %s: %s", self.client_address, " ".join(payload))
                    request_label = state.request_label(payload)
                    if request_label is not None:
                        controller_id, zone_number = state.request_target(payload)
                        if controller_id is None or zone_number is None:
                            LOG.info("%s from %s", request_label, self.client_address)
                        else:
                            LOG.info("%s c%d z%d from %s", request_label, controller_id, zone_number, self.client_address)
                    response = state.handle_frame(payload)
                    server.save_changes()
                    if response is not None:
                        if not state.responses_enabled:
                            LOG.debug("responses disabled, dropping response to %s", self.client_address)
                            continue
                        LOG.debug("sending response to %s: %s", self.client_address, response.hex(" "))
                        self.request.sendall(response)
        finally:
            server.unregister_client(self.request)
            LOG.debug("client disconnected from %s", self.client_address)


class ThreadedDummyRussoundServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        server_address: tuple[str, int],
        handler_class: type[socketserver.BaseRequestHandler],
        state: DummyRussoundState,
        state_path: str | Path | None = None,
    ):
        self._client_sockets: set[socket.socket] = set()
        self._client_sockets_lock = threading.Lock()
        self._save_lock = threading.Lock()
        self.state = state
        # The example in the repository is a template: received commands never rewrite it.
        path = Path(state_path) if state_path is not None else None
        self._state_path = path if path is not None and path.resolve() != DEFAULT_STATE_PATH.resolve() else None
        self._saved_state = state.to_dict()
        super().__init__(server_address, handler_class)

    @property
    def state(self) -> DummyRussoundState:
        return self._state

    @state.setter
    def state(self, state: DummyRussoundState) -> None:
        self._state = state
        state.notification_callback = self.broadcast

    def save_changes(self) -> None:
        """Keep the state across restarts, like the controller does."""
        if self._state_path is None:
            return
        with self._save_lock:
            current_state = self.state.to_dict()
            if current_state == self._saved_state:
                return
            try:
                self.state.save_to_file(self._state_path)
            except OSError as exc:
                LOG.warning("could not save %s: %s", self._state_path, exc)
                return
            self._saved_state = current_state

    def register_client(self, client_socket: socket.socket) -> None:
        with self._client_sockets_lock:
            self._client_sockets.add(client_socket)

    def unregister_client(self, client_socket: socket.socket) -> None:
        with self._client_sockets_lock:
            self._client_sockets.discard(client_socket)

    def broadcast(self, frame_bytes: bytes) -> None:
        if not self.state.responses_enabled:
            return
        with self._client_sockets_lock:
            clients = list(self._client_sockets)
        for client_socket in clients:
            try:
                client_socket.sendall(frame_bytes)
            except OSError:
                self.unregister_client(client_socket)


def load_state(path: str | Path | None) -> DummyRussoundState:
    return DummyRussoundState.from_file(Path(path) if path else DEFAULT_STATE_PATH)


def save_state(state: DummyRussoundState, state_path: str | Path | None) -> None:
    if state_path is None:
        return
    state.save_to_file(Path(state_path))


def configure_logging(debug: bool, tui_enabled: bool, state_path: str | Path | None) -> TuiLogBuffer | None:
    level = logging.DEBUG if debug else logging.INFO
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(message)s")

    if tui_enabled:
        log_path = Path(state_path) if state_path is not None else DEFAULT_STATE_PATH
        file_handler = logging.FileHandler(log_path.with_suffix(".log"), encoding="utf-8")
        file_handler.setFormatter(formatter)
        tui_buffer = TuiLogBuffer()
        tui_handler = TuiLogHandler(tui_buffer)
        tui_handler.setFormatter(formatter)
        logging.basicConfig(level=level, handlers=[file_handler, tui_handler], force=True)
        return tui_buffer

    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(formatter)
    logging.basicConfig(level=level, handlers=[stream_handler], force=True)
    return None


def run_tui(state: DummyRussoundState, state_path: str | Path | None, log_buffer: TuiLogBuffer | None) -> None:
    try:
        curses.wrapper(_run_tui, state, Path(state_path) if state_path is not None else None, log_buffer)
    except KeyboardInterrupt:
        return


def _run_tui(stdscr: curses.window, state: DummyRussoundState, state_path: Path | None, log_buffer: TuiLogBuffer | None) -> None:
    curses.curs_set(0)
    stdscr.keypad(True)
    stdscr.timeout(100)
    curses.use_default_colors()

    selected_zone_index = 0
    selected_field_index = 0
    focus = "zones"
    log_scroll = 0
    status_message = "Tab switches panes. Arrows navigate. +/- adjust. PgUp/PgDn scroll logs. R toggles responses. S saves. Q quits."

    def persist(message: str | None = None) -> None:
        nonlocal status_message
        if state_path is None:
            status_message = message or "State updated in memory."
            return
        save_state(state, state_path)
        status_message = message or f"Saved {state_path.name}."

    while True:
        zones = state.zone_addresses()
        if zones:
            selected_zone_index = min(selected_zone_index, len(zones) - 1)
        else:
            selected_zone_index = 0
        selected_field_index = min(selected_field_index, len(ZONE_FIELD_DEFS) - 1)

        stdscr.erase()
        height, width = stdscr.getmaxyx()
        log_box_height = 7 if height >= 14 else max(5, height // 3)
        editor_height = max(1, height - log_box_height)
        log_top = editor_height
        left_width = min(28, max(22, width // 3))
        right_width = max(20, width - left_width - 2)

        stdscr.addnstr(0, 0, "Dummy Russound Backend TUI", width - 1, curses.A_BOLD)
        stdscr.addnstr(1, 0, status_message, width - 1)
        responses_label = "Responses: ON" if state.responses_enabled else "Responses: OFF (unresponsive hardware)"
        responses_attribute = curses.A_NORMAL if state.responses_enabled else curses.A_BOLD | curses.A_REVERSE
        stdscr.addnstr(2, 0, f"Focus: {focus}", max(0, min(width - 1, left_width)))
        stdscr.addnstr(2, left_width + 1, responses_label, max(0, width - left_width - 2), responses_attribute)

        stdscr.addnstr(4, 0, "Zones", left_width - 1, curses.A_UNDERLINE)
        for row, (controller_id, zone_number) in enumerate(zones[: max(0, editor_height - 7)]):
            zone_label = f"C{controller_id} Z{zone_number}"
            if row + 5 >= editor_height - 1:
                break
            attribute = curses.A_REVERSE if row == selected_zone_index and focus == "zones" else curses.A_NORMAL
            stdscr.addnstr(row + 5, 0, zone_label.ljust(left_width - 1), left_width - 1, attribute)

        if zones:
            controller_id, zone_number = zones[selected_zone_index]
            zone = state.zone(controller_id, zone_number)
            stdscr.addnstr(4, left_width + 1, f"Zone C{controller_id} Z{zone_number}", right_width - 1, curses.A_UNDERLINE)
            stdscr.addnstr(5, left_width + 1, f"Power: {'On' if zone.power else 'Off'}", right_width - 1)
            zone_keypad_display = state.keypad_display(controller_id, zone_number, 1)
            zone_display_text = zone_keypad_display.message if zone_keypad_display.message else "<none>"
            stdscr.addnstr(6, left_width + 1, f"Display (k1): {zone_display_text}", right_width - 1)
            stdscr.addnstr(
                7,
                left_width + 1,
                f"Display Align/Flash: {zone_keypad_display.alignment}/{zone_keypad_display.flash_time}",
                right_width - 1,
            )
            for row, (field_name, field_label, field_kind, minimum, maximum) in enumerate(ZONE_FIELD_DEFS):
                value = getattr(zone, field_name)
                if field_kind == "bool":
                    display_value = "Yes" if bool(value) else "No"
                else:
                    display_value = str(value)
                    if minimum is not None and maximum is not None:
                        display_value = f"{display_value} [{minimum}..{maximum}]"
                attribute = curses.A_REVERSE if row == selected_field_index and focus == "fields" else curses.A_NORMAL
                line = f"{field_label:<18} {display_value}"
                field_row = 8 + row
                if field_row >= editor_height - 1:
                    break
                stdscr.addnstr(field_row, left_width + 1, line.ljust(right_width - 1), right_width - 1, attribute)

        if log_buffer is not None and editor_height < height:
            stdscr.hline(log_top, 0, curses.ACS_HLINE, width)
            stdscr.addnstr(log_top, 2, " Logs ", width - 4, curses.A_BOLD)
            log_lines = log_buffer.snapshot()
            log_inner_height = max(0, height - log_top - 1)
            visible_lines = max(0, log_inner_height - 1)
            max_scroll = max(0, len(log_lines) - visible_lines)
            log_scroll = min(log_scroll, max_scroll)
            start_index = max(0, len(log_lines) - visible_lines - log_scroll)
            visible_log_lines = log_lines[start_index : start_index + visible_lines]
            for row in range(visible_lines):
                line = visible_log_lines[row] if row < len(visible_log_lines) else ""
                stdscr.addnstr(log_top + 1 + row, 0, line.ljust(width - 1), width - 1)

        stdscr.refresh()
        key = stdscr.getch()

        if key == -1:
            continue

        if key in (ord("q"), ord("Q")):
            if state_path is not None:
                save_state(state, state_path)
            break
        if key == ord("s") or key == ord("S"):
            persist()
            continue
        if key in (ord("r"), ord("R")):
            state.responses_enabled = not state.responses_enabled
            status_message = (
                "Responses enabled." if state.responses_enabled else "Responses disabled: backend stays silent."
            )
            LOG.info("responses %s", "enabled" if state.responses_enabled else "disabled")
            continue
        if key == 9:  # Tab
            focus = "fields" if focus == "zones" else "zones"
            continue
        if key == curses.KEY_RESIZE:
            continue
        if key == curses.KEY_PPAGE and log_buffer is not None:
            log_scroll = min(len(log_buffer.snapshot()), log_scroll + max(1, log_box_height - 2))
            continue
        if key == curses.KEY_NPAGE and log_buffer is not None:
            log_scroll = max(0, log_scroll - max(1, log_box_height - 2))
            continue
        if not zones:
            continue

        if focus == "zones":
            if key in (curses.KEY_UP, ord("k")):
                selected_zone_index = max(0, selected_zone_index - 1)
            elif key in (curses.KEY_DOWN, ord("j")):
                selected_zone_index = min(len(zones) - 1, selected_zone_index + 1)
            elif key in (curses.KEY_RIGHT, ord("l")):
                focus = "fields"
            elif key in (curses.KEY_ENTER, 10, 13):
                focus = "fields"
            continue

        controller_id, zone_number = zones[selected_zone_index]
        zone = state.zone(controller_id, zone_number)
        field_name, _, field_kind, _, _ = ZONE_FIELD_DEFS[selected_field_index]

        if key in (curses.KEY_UP, ord("k")):
            selected_field_index = max(0, selected_field_index - 1)
        elif key in (curses.KEY_DOWN, ord("j")):
            selected_field_index = min(len(ZONE_FIELD_DEFS) - 1, selected_field_index + 1)
        elif key in (curses.KEY_LEFT, ord("h")):
            focus = "zones"
        elif key in (curses.KEY_RIGHT, ord("l"), ord("+"), ord("="), ord("-"), ord("_"), ord(" ")):
            delta = 1 if key in (curses.KEY_RIGHT, ord("l"), ord("+"), ord("="), ord(" ")) else -1
            if field_kind == "bool" and key == ord(" "):
                delta = 1
            state.adjust_from_keypad(controller_id, zone_number, field_name, delta)
            persist(f"Updated C{controller_id} Z{zone_number} {field_name}.")



def main() -> None:
    parser = argparse.ArgumentParser(description="Run a TCP dummy Russound backend for local testing")
    parser.add_argument("--host", default="127.0.0.1", help="TCP host to bind")
    parser.add_argument("--port", type=int, default=6666, help="TCP port to bind")
    parser.add_argument("--state", default=str(DEFAULT_STATE_PATH), help="Path to the initial JSON state file")
    parser.add_argument("--tui", action="store_true", help="Open an interactive curses TUI to edit zone values")
    parser.add_argument("--serve", action="store_true", help="Run the TCP dummy backend server alongside the TUI")
    parser.add_argument("--debug", action="store_true", help="Enable verbose logging")
    args = parser.parse_args()

    log_buffer = configure_logging(args.debug, args.tui, args.state)

    state = load_state(args.state)

    if args.tui and args.serve:
        with ThreadedDummyRussoundServer((args.host, args.port), DummyRussoundRequestHandler, state, args.state) as server:
            server_thread: threading.Thread = threading.Thread(target=server.serve_forever, daemon=True)
            server_thread.start()
            LOG.info("Dummy Russound backend listening on %s:%d", args.host, args.port)
            try:
                run_tui(state, args.state, log_buffer)
            except KeyboardInterrupt:
                pass
            finally:
                server.shutdown()
                server.server_close()
        return

    if args.tui:
        run_tui(state, args.state, log_buffer)
        return

    with ThreadedDummyRussoundServer((args.host, args.port), DummyRussoundRequestHandler, state, args.state) as server:
        LOG.info("Dummy Russound backend listening on %s:%d", args.host, args.port)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            LOG.info("Shutting down dummy backend")


if __name__ == "__main__":
    main()