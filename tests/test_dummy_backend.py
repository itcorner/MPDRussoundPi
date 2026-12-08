from __future__ import annotations

import tempfile
from pathlib import Path
import threading
import time
import unittest

from web.russound_connector import Russound

from tool.dummy_backend.dummy_backend import (
    DEFAULT_STATE_PATH, DummyRussoundRequestHandler, DummyRussoundState, ThreadedDummyRussoundServer, ZoneState,
    load_state,
)


class RecordedControllerTrafficTest(unittest.TestCase):
    """Expected frames were recorded from a CAA66 (protocol audit log, 2026-10-10 to 2026-10-18)."""

    def setUp(self) -> None:
        self.state = DummyRussoundState(controllers={1: {number: ZoneState() for number in range(1, 7)}})
        self.sent: list[str] = []
        self.state.notification_callback = self._record

    def _record(self, data: bytes) -> None:
        self.sent += [(part + b"\xf7").hex(" ").upper() for part in data.split(b"\xf7")[:-1]]

    def send(self, request: str) -> str | None:
        self.sent.clear()
        reply = self.state.handle_frame(request.split())
        return None if reply is None else reply.hex(" ").upper()

    def test_zone_info_reply(self) -> None:
        self.state.controllers[1][1] = ZoneState(
            power=True, source=3, volume=44, bass=-7, treble=7, loudness=True, balance=0)
        self.assertEqual(
            self.send("F0 00 00 7F 00 00 70 01 04 02 00 00 07 00 00 7C F7"),
            "F0 00 00 70 00 00 7F 00 00 04 02 00 00 07 00 00 01 00 0C 00 01 02 16 03 11 01 0A 01 00 00 00 00 52 F7")

    def test_turn_on_volume_reply(self) -> None:
        self.state.controllers[1][1].turn_on_volume = 44
        self.assertEqual(
            self.send("F0 00 00 7F 00 00 70 01 05 02 00 00 00 04 00 00 7B F7"),
            "F0 00 00 70 00 00 7F 00 00 05 02 00 00 00 04 00 00 01 00 01 00 16 18 F7")

    def test_power_on_starts_at_the_turn_on_volume(self) -> None:
        self.state.controllers[1][2] = ZoneState(volume=60, turn_on_volume=22)
        self.assertIsNone(self.send("F0 00 00 7F 00 00 70 05 02 02 00 00 F1 23 00 01 00 01 00 01 13 F7"))
        self.assertEqual(self.state.controllers[1][2].volume, 22)
        self.assertEqual(self.sent, [
            "F0 00 01 7D 00 00 7F 00 03 04 04 06 02 04 00 00 00 01 00 01 00 00 1C F7",
            "F0 00 01 7D 00 00 7F 00 03 04 04 00 02 04 00 00 00 01 00 01 00 0B 21 F7",
            "F0 00 01 7D 00 00 7F 06 41 00 00 00 05 46 F7",
            "F0 00 01 7D 00 00 7F 05 02 01 00 02 01 00 F1 23 00 01 00 01 00 01 25 F7",
        ])

    def test_power_off_keeps_the_volume(self) -> None:
        self.state.controllers[1][2] = ZoneState(power=True, volume=60, turn_on_volume=22)
        self.send("F0 00 00 7F 00 00 70 05 02 02 00 00 F1 23 00 00 00 01 00 01 12 F7")
        self.assertEqual(self.state.controllers[1][2].volume, 60)
        self.assertEqual(self.sent, [
            "F0 00 01 7D 00 00 7F 00 03 04 04 06 02 04 00 00 00 01 00 01 00 00 1C F7",
            "F0 00 01 7D 00 00 7F 00 03 04 04 00 02 04 00 00 00 01 00 01 00 48 5E F7",
            "F0 00 01 7D 00 00 7F 00 03 04 04 04 02 04 00 00 00 01 00 01 00 00 1A F7",
            "F0 00 01 7D 00 00 7F 00 03 04 04 05 02 04 00 00 00 01 00 01 00 00 1B F7",
            "F0 00 01 7D 00 00 7F 00 03 04 04 02 02 04 00 00 00 01 00 01 00 00 18 F7",
            "F0 00 01 7D 00 00 7F 05 02 01 00 02 01 00 F1 23 00 00 00 01 00 01 24 F7",
        ])

    def test_repeated_power_command_changes_and_reports_nothing(self) -> None:
        self.state.controllers[1][2] = ZoneState(power=True, volume=60, turn_on_volume=22)
        self.send("F0 00 00 7F 00 00 70 05 02 02 00 00 F1 23 00 01 00 01 00 01 13 F7")
        self.assertEqual((self.state.controllers[1][2].volume, self.sent), (60, []))

    def test_volume_command_is_reported(self) -> None:
        self.state.controllers[1][2].power = True
        self.send("F0 00 00 7F 00 00 70 05 02 02 00 00 F1 21 00 1F 00 01 00 01 2F F7")
        self.assertEqual(self.state.controllers[1][2].volume, 62)
        self.assertEqual(self.sent, ["F0 00 01 7D 00 00 7F 06 1F 1E F1 6F 01 10 2F F7"])

    def test_source_command_reports_only_for_a_zone_that_is_on(self) -> None:
        request = "F0 00 00 7F 00 00 70 05 02 00 00 00 F1 3E 00 00 00 03 00 01 2D F7"
        self.send(request)
        zone = self.state.controllers[1][1]
        self.assertEqual((zone.power, zone.source, self.sent), (False, 4, []), "the zone stays off")
        zone.power = True
        self.send(request)
        self.assertEqual(self.sent, ["F0 00 00 7D 00 00 7F 06 00 03 00 00 05 07 F7"])

    def test_turn_on_volume_is_also_applied_as_the_current_volume(self) -> None:
        for power in (False, True):
            with self.subTest(power=power):
                self.state.controllers[1][6] = ZoneState(power=power, volume=40)
                self.assertEqual(
                    self.send("F0 00 00 7F 00 00 70 00 05 02 00 05 00 04 00 00 00 01 00 01 00 09 10 F7"),
                    "F0 00 00 70 00 00 7F 02 02 6C F7")
                zone = self.state.controllers[1][6]
                self.assertEqual((zone.power, zone.turn_on_volume, zone.volume, self.sent), (power, 18, 18, []))

    def test_all_zones_frame_is_ignored(self) -> None:
        self.state.controllers[1][1].power = True
        self.assertIsNone(self.send("F0 7E 00 7F 00 00 70 05 02 02 00 00 F1 22 00 00 00 00 00 01 0E F7"))
        self.assertTrue(self.state.controllers[1][1].power)
        self.assertEqual(self.sent, [])

    def test_missing_controller_does_not_answer(self) -> None:
        self.assertIsNone(self.send("F0 01 00 7F 00 00 70 01 04 02 00 00 07 00 00 7D F7"))
        self.assertEqual(list(self.state.controllers), [1])

    def test_system_power_and_shared_source_follow_the_other_zones(self) -> None:
        def flags(zone_number: int) -> tuple[int, int]:
            reply = self.state.build_zone_info_response(1, zone_number)
            return reply[27], reply[28]

        self.assertEqual(flags(1), (0, 0))
        self.state.controllers[1][1].power = True
        self.assertEqual((flags(1), flags(2)), ((1, 0), (1, 0)))
        self.state.controllers[1][2].power = True
        self.assertEqual((flags(1), flags(2), flags(3)), ((1, 1), (1, 1), (1, 0)))
        self.state.controllers[1][2].source = 2
        self.assertEqual(flags(1), (1, 0))

    def test_keypad_changes_are_reported(self) -> None:
        self.state.controllers[1][1] = ZoneState(power=True, volume=26)
        self.state.adjust_from_keypad(1, 1, "volume", 1)
        self.state.adjust_from_keypad(1, 1, "source", 1)
        self.assertEqual(self.sent, [
            "F0 00 00 7F 00 00 00 05 03 02 00 00 02 04 03 7F 00 00 00 00 00 01 18 F7",
            "F0 00 00 7D 00 00 7F 06 0E 0A F1 6F 01 10 09 F7",
            "F0 00 00 7F 00 00 00 05 03 02 00 00 02 04 03 6B 00 00 00 00 00 01 04 F7",
            "F0 00 00 7D 00 00 7F 06 00 01 00 00 05 05 F7",
        ])
        self.sent.clear()
        self.state.controllers[1][1].volume = 42
        self.state.adjust_from_keypad(1, 1, "volume", -1)
        self.state.adjust_from_keypad(1, 1, "power", 1)
        self.assertEqual(self.sent[:3], [
            "F0 00 00 7F 00 00 00 05 03 02 00 00 02 04 03 F1 7F 00 00 00 00 00 01 0A F7",
            "F0 00 00 7D 00 00 7F 06 14 0A F1 6F 01 10 0F F7",
            "F0 00 00 7F 00 00 00 05 03 02 00 00 02 04 03 6C 00 00 00 00 00 01 05 F7",
        ])


class DummyRussoundBackendTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.server = ThreadedDummyRussoundServer(("127.0.0.1", 0), DummyRussoundRequestHandler, load_state(None))
        cls.server_thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.server_thread.start()
        cls.port = cls.server.server_address[1]

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self) -> None:
        self.server.state = load_state(None)
        self.client = Russound("127.0.0.1", self.port)
        self.assertTrue(self.client.connect())

    def tearDown(self) -> None:
        self.client.__exit__(None, None, None)

    def test_zone_read_and_write_round_trip(self) -> None:
        initial_power = self.client.get_power(1, 1)
        initial_source = self.client.get_source(1, 1)
        initial_volume = self.client.get_volume(1, 1)
        initial_zone_info = self.client.get_zone_info(1, 1, 4)

        self.assertIsInstance(initial_power, int)
        self.assertIsInstance(initial_source, int)
        self.assertIsInstance(initial_volume, int)
        self.assertIsInstance(initial_zone_info, list)

        self.client.set_power(1, 1, 1)
        self.client.set_source(1, 1, 2)
        self.client.set_volume(1, 1, 50)

        self.assertEqual(self.client.get_power(1, 1), 1)
        self.assertEqual(self.client.get_source(1, 1), 2)
        self.assertEqual(self.client.get_volume(1, 1), 50)
        self.assertEqual(self.client.get_zone_info(1, 1, 4), [1, 2, 25])

    def test_the_connector_gets_no_answer_for_a_missing_controller(self) -> None:
        self.assertIsNone(self.client.get_zone_extended_info(5, 3))
        self.assertIsNotNone(self.client.get_zone_extended_info(1, 6), "a controller has all six zones")

    def test_state_save_and_reload_round_trip(self) -> None:
        state = load_state(None)
        initial_power = state.zone(2, 1).power
        initial_volume = state.zone(2, 1).volume
        state.zone(2, 1).adjust_field("volume", 7)
        state.zone(2, 1).adjust_field("power", 1)

        with tempfile.TemporaryDirectory() as temp_dir:
            state_path = Path(temp_dir) / "state.json"
            state.save_to_file(state_path)

            reloaded = load_state(state_path)
            expected_volume = min(100, initial_volume + 14)
            if expected_volume % 2 != 0:
                expected_volume -= 1
            self.assertEqual(reloaded.zone(2, 1).volume, expected_volume)
            self.assertEqual(reloaded.zone(2, 1).volume % 2, 0)
            self.assertEqual(reloaded.zone(2, 1).power, (not initial_power))

    def test_zero_volume_survives_a_reload(self) -> None:
        zone = ZoneState.from_dict({"volume": 0, "turn_on_volume": 0})
        self.assertEqual((zone.volume, zone.turn_on_volume), (0, 0))

    def test_commands_are_saved_without_the_tui_but_never_to_the_example(self) -> None:
        example = DEFAULT_STATE_PATH.read_bytes()
        with tempfile.TemporaryDirectory() as temp_dir:
            state_path = Path(temp_dir) / "state.json"
            state_path.write_bytes(example)
            for path in (state_path, DEFAULT_STATE_PATH):
                with ThreadedDummyRussoundServer(("127.0.0.1", 0), DummyRussoundRequestHandler, load_state(path), path) as server:
                    threading.Thread(target=server.serve_forever, daemon=True).start()
                    client = Russound("127.0.0.1", server.server_address[1])
                    self.assertTrue(client.connect())
                    client.set_source(1, 1, 4)
                    self.assertEqual(client.get_source(1, 1), 4)
                    client.close()
                    server.shutdown()
            self.assertEqual(load_state(state_path).zone(1, 1).source, 5)
        self.assertEqual(DEFAULT_STATE_PATH.read_bytes(), example)

    def test_changes_reach_every_connected_client(self) -> None:
        updates: list[dict[str, object]] = []
        listener = Russound("127.0.0.1", self.port)
        self.assertTrue(listener.connect())
        self.addCleanup(listener.close)
        listener.start_update_listener(updates.append)
        self.assertIsNotNone(listener.get_power(1, 1), "registered with the server")

        self.client.set_power(1, 1, 1)
        self.client.set_source(1, 1, 2)
        self.client.set_volume(1, 1, 50)
        self.server.state.adjust_from_keypad(1, 1, "volume", 1)

        address = {"controller": 1, "zone": 1}
        expected = [
            {**address, "setting": "power", "value": True},
            {**address, "setting": "volume", "value": 20},
            {**address, "setting": "source", "value": 3},
            {**address, "setting": "volume", "value": 50},
            {**address, "setting": "refresh"},
            {**address, "setting": "volume", "value": 52},
        ]
        deadline = time.monotonic() + 3.0
        while any(update not in updates for update in expected) and time.monotonic() < deadline:
            time.sleep(0.01)
        for update in expected:
            self.assertIn(update, updates)

    def test_display_on_all_keypads_round_trip(self) -> None:
        self.server.state.zone(1, 1)
        self.server.state.zone(2, 1)
        self.assertTrue(self.client.display_on_all_keypads("Hello", alignment=1, flash_time=25))

        keypad_display_c1z1 = self.server.state.keypad_display(1, 1, 1)
        keypad_display_c2z1 = self.server.state.keypad_display(2, 1, 1)
        self.assertEqual(keypad_display_c1z1.message, "Hello")
        self.assertEqual(keypad_display_c1z1.alignment, 1)
        self.assertEqual(keypad_display_c1z1.flash_time, 25)
        self.assertEqual(keypad_display_c2z1.message, "Hello")
        self.assertEqual(keypad_display_c2z1.alignment, 1)
        self.assertEqual(keypad_display_c2z1.flash_time, 25)

    def test_display_on_specific_keypad_round_trip(self) -> None:
        self.assertTrue(self.client.display_on_keypad(2, 1, 1, "Zone2", alignment=1, flash_time=40))

        keypad_display = self.server.state.keypad_display(2, 1, 1)
        self.assertEqual(keypad_display.message, "Zone2")
        self.assertEqual(keypad_display.alignment, 1)
        self.assertEqual(keypad_display.flash_time, 40)

    def test_display_for_an_unsimulated_keypad_is_ignored(self) -> None:
        self.assertTrue(self.client.display_on_keypad(2, 1, 3, "Zone2", alignment=1, flash_time=40))

        self.assertEqual(self.server.state.keypad_display(2, 1, 1).message, "")


if __name__ == "__main__":
    unittest.main()
