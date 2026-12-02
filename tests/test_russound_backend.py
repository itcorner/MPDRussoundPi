import unittest
from contextlib import nullcontext
from unittest.mock import Mock, call, patch

from web.russound_backend import RussoundBackend
from web.zone import Zone


class RussoundBackendTests(unittest.TestCase):
    def test_backend_connect_forwards_protocol_audit_log_file(self):
        class DummyRussoundClient:
            def __init__(self, host, port, protocol_audit_log_file=None):
                self.host = host
                self.port = port
                self.protocol_audit_log_file = protocol_audit_log_file
                self.connected = True

            def connect(self):
                return True

            def is_connected(self):
                return self.connected

            def disconnect(self):
                self.connected = False

        backend = RussoundBackend(
            config={"backend": {"host": "127.0.0.1", "port": 6666, "protocol_audit_log_file": "/tmp/rnet.log"}}
        )
        with patch("web.russound_backend.Russound", DummyRussoundClient):
            client = backend._connect()

        self.assertIsNotNone(client)
        self.assertEqual(client.protocol_audit_log_file, "/tmp/rnet.log")

    def test_update_listener_is_reattached_after_reconnect(self):
        class DummyRussoundClient:
            def __init__(self, host, port, protocol_audit_log_file=None):
                self.connected = True
                self.listener_callbacks = []

            def connect(self):
                return True

            def is_connected(self):
                return self.connected

            def disconnect(self):
                self.connected = False

            def start_update_listener(self, callback):
                self.listener_callbacks.append(callback)

        def callback(_update):
            return None

        backend = RussoundBackend(config={"backend": {"host": "127.0.0.1", "port": 6666}})
        with patch("web.russound_backend.Russound", DummyRussoundClient):
            self.assertTrue(backend.start_update_listener(callback))
            first_client = backend.client
            first_client.connected = False

            self.assertTrue(backend.connect())

        self.assertIsNot(backend.client, first_client)
        self.assertEqual(backend.client.listener_callbacks, [callback])

    def test_update_listener_callback_is_kept_when_gateway_is_down(self):
        backend = RussoundBackend(config={"backend": {"host": "127.0.0.1", "port": 6666}})
        with patch.object(RussoundBackend, "_connect", return_value=None):
            self.assertFalse(backend.start_update_listener(print))

        self.assertIs(backend._update_callback, print)

    def test_close_client_falls_back_to_socket_close_when_disconnect_missing(self):
        class DummySocket:
            def __init__(self) -> None:
                self.closed = False

            def close(self) -> None:
                self.closed = True

        class DummyRussoundClient:
            def __init__(self) -> None:
                self.sock = DummySocket()

            def connect(self):
                return True

            def is_connected(self):
                return True

        backend = RussoundBackend()
        client = DummyRussoundClient()
        backend.client = client

        backend.close()

        self.assertTrue(client.sock.closed)
        self.assertIsNone(backend.client)

    def test_backend_connect_stores_reusable_client_member(self):
        class DummyRussoundClient:
            def __init__(self, host, port, protocol_audit_log_file=None):
                self.host = host
                self.port = port
                self.protocol_audit_log_file = protocol_audit_log_file
                self.connected = True

            def connect(self):
                return True

            def is_connected(self):
                return self.connected

            def disconnect(self):
                self.connected = False

        backend = RussoundBackend()
        with patch("web.russound_backend.Russound", DummyRussoundClient):
            self.assertFalse(backend.is_connected())
            first_client = backend._connect()
            second_client = backend._connect()

        self.assertIsNotNone(first_client)
        self.assertIs(first_client, second_client)
        self.assertIs(backend.client, first_client)
        self.assertTrue(backend.is_connected())

    def test_backend_connect_sets_client_none_when_unavailable(self):
        class DummyFailingRussoundClient:
            def __init__(self, host, port, protocol_audit_log_file=None):
                self.host = host
                self.port = port
                self.protocol_audit_log_file = protocol_audit_log_file

            def connect(self):
                return False

            def is_connected(self):
                return False

            def disconnect(self):
                return None

        backend = RussoundBackend()
        with patch("web.russound_backend.Russound", DummyFailingRussoundClient):
            self.assertIsNone(backend._connect())

        self.assertIsNone(backend.client)
        self.assertFalse(backend.is_connected())

    def test_repeated_failed_connect_attempts_log_once_per_failure_state(self):
        class DummyFailingRussoundClient:
            def __init__(self, host, port, protocol_audit_log_file=None):
                self.host = host
                self.port = port
                self.protocol_audit_log_file = protocol_audit_log_file

            def connect(self):
                return False

            def is_connected(self):
                return False

            @property
            def sock(self):
                return None

        backend = RussoundBackend()
        backend._connect_backoff_seconds = 0.0

        with patch("web.russound_backend.Russound", DummyFailingRussoundClient), patch("web.russound_backend.logging.debug") as debug_log:
            self.assertIsNone(backend._connect())
            self.assertIsNone(backend._connect())

        matching_calls = [call for call in debug_log.call_args_list if call.args and isinstance(call.args[0], str) and "Russound backend unavailable at %s:%d; retrying in %.1fs" in call.args[0]]
        self.assertEqual(len(matching_calls), 1)

    def test_backend_endpoint_is_loaded_from_config(self):
        backend = RussoundBackend(config={"backend": {"host": "192.168.1.50", "port": 6100}})

        self.assertEqual(backend.host, "192.168.1.50")
        self.assertEqual(backend.port, 6100)

    def test_backend_serial_endpoint_is_loaded_from_config(self):
        backend = RussoundBackend(config={"backend": {"device": "/dev/cu.test", "baud": 19200}})

        self.assertEqual(backend.device, "/dev/cu.test")
        self.assertEqual(backend.baud, 19200)

    def test_backend_endpoint_defaults_when_config_missing(self):
        backend = RussoundBackend(config={"controllers": [{"id": 1, "zone_count": 6}]})

        self.assertEqual(backend.host, "127.0.0.1")
        self.assertEqual(backend.port, 6666)

    def test_read_zone_returns_none_when_the_hardware_answers_nothing(self):
        class SilentClient:
            def get_zone_extended_info(self, controller, zone):
                return None

            def get_power(self, controller, zone):
                return None

            def get_source(self, controller, zone):
                return None

            def get_volume(self, controller, zone):
                return None

        backend = RussoundBackend()

        with patch.object(backend, "_connect", return_value=SilentClient()):
            zone_state = backend.read_zone(Zone(name="Zone 1", controller=1, zone_number=1), [{"id": 1, "name": "Radio"}])

        self.assertIsNone(zone_state)

    def test_read_zone_does_not_repeat_all_zone_info_when_extended_info_is_missing(self):
        class SilentClient:
            def __init__(self):
                self.calls = []

            def get_zone_extended_info(self, controller, zone):
                self.calls.append("extended")
                return None

            def get_power(self, controller, zone):
                self.calls.append("power")
                return 1

            def get_source(self, controller, zone):
                self.calls.append("source")
                return 0

            def get_volume(self, controller, zone):
                self.calls.append("volume")
                return 40

        backend = RussoundBackend()
        client = SilentClient()

        with patch.object(backend, "_connect", return_value=client):
            zone_state = backend.read_zone(Zone(name="Zone 1", controller=1, zone_number=1), [{"id": 1, "name": "Radio"}])

        self.assertIsNone(zone_state)
        self.assertEqual(client.calls, ["extended"])

    def test_read_zone_does_not_repeat_all_zone_info_when_extended_info_raises(self):
        class ResetClient:
            def __init__(self):
                self.calls = []

            def get_zone_extended_info(self, controller, zone):
                self.calls.append("extended")
                raise ConnectionResetError(54, "Connection reset by peer")

            def get_power(self, controller, zone):
                self.calls.append("power")
                return 1

            def get_source(self, controller, zone):
                self.calls.append("source")
                return 0

            def get_volume(self, controller, zone):
                self.calls.append("volume")
                return 40

        backend = RussoundBackend()
        client = ResetClient()

        with patch.object(backend, "_connect", return_value=client):
            zone_state = backend.read_zone(Zone(name="Zone 1", controller=1, zone_number=1), [{"id": 1, "name": "Radio"}])

        self.assertIsNone(zone_state)
        self.assertEqual(client.calls, ["extended"])

    def test_read_zone_parameters_returns_none_when_extended_info_raises(self):
        class ResetClient:
            def get_zone_extended_info(self, controller, zone):
                raise ConnectionResetError(54, "Connection reset by peer")

        backend = RussoundBackend()

        with patch.object(backend, "_connect", return_value=ResetClient()):
            zone_state = backend.read_zone_parameters(Zone(name="Zone 1", controller=1, zone_number=1))

        self.assertIsNone(zone_state)

    def test_read_zone_keeps_hardware_source_indexes_stable_when_a_source_is_disabled(self):
        class ExtendedInfoClient:
            def get_zone_extended_info(self, controller, zone):
                return {"power": True, "source_index": 2, "volume": 40, "bass": 0, "treble": 0, "loudness": False, "balance": 0}

        backend = RussoundBackend()

        with patch.object(backend, "_connect", return_value=ExtendedInfoClient()):
            zone_state = backend.read_zone(
                Zone(name="Zone 1", controller=1, zone_number=1),
                [{"id": 1, "name": "Radio"}, {"id": 3, "name": "Bluetooth"}],
            )

        self.assertEqual(zone_state["source"], 3)

    def test_read_zone_reports_the_turn_on_volume_the_controller_answered(self):
        # rc.2 acceptance (2026-12-02): the value was read but dropped, so a fresh install showed 0.
        info = {"power": True, "source_index": 0, "volume": 40, "bass": -1, "treble": 1, "loudness": True, "balance": 3}

        class Client:
            def __init__(self, extra):
                self.extra = extra

            def get_zone_extended_info(self, controller, zone):
                return {**info, **self.extra}

        backend = RussoundBackend()
        zone = Zone(name="Zone 1", controller=1, zone_number=1)
        with patch.object(backend, "_connect", return_value=Client({"turn_on_volume": 56})):
            self.assertEqual(backend.read_zone(zone, [{"id": 1, "name": "Radio"}])["turn_on_volume"], 56)
        with patch.object(backend, "_connect", return_value=Client({})):
            self.assertNotIn("turn_on_volume", backend.read_zone(zone, [{"id": 1, "name": "Radio"}]),
                             "an unanswered read keeps the known value")

    def test_read_zone_parameters_parses_cav_zone_info_and_discrete_parameters(self):
        class DummyClient:
            def __init__(self) -> None:
                self.requests = []

            def get_zone_extended_info(self, controller, zone):
                self.requests.append(("get_zone_extended_info", controller, zone))
                return {
                    "power": True,
                    "source_index": 2,
                    "volume": 30,
                    "bass": 2,
                    "treble": -1,
                    "loudness": True,
                    "balance": 3,
                    "system_power": True,
                    "shared_source": False,
                    "turn_on_volume": 36,
                }

        backend = RussoundBackend()
        client = DummyClient()

        with patch.object(backend, "_connect", return_value=client):
            parameters = backend.read_zone_parameters(Zone(name="Zone 1", controller=1, zone_number=1))

        self.assertEqual(
            parameters,
            {
                "power": True,
                "source_index": 2,
                "volume": 30,
                "bass": 2,
                "treble": -1,
                "loudness": True,
                "balance": 3,
                "system_power": True,
                "shared_source": False,
                "turn_on_volume": 36,
            },
        )
        with patch.object(backend, "_connect", return_value=client):
            self.assertTrue(backend.read_zone_user_parameter(Zone(name="Zone 1", controller=1, zone_number=1), "power"))
            self.assertEqual(backend.read_zone_user_parameter(Zone(name="Zone 1", controller=1, zone_number=1), "volume"), 30)

    def test_read_zone_parameter_accessors_return_normalized_values(self):
        backend = RussoundBackend()

        with patch.object(backend, "read_zone_parameters", return_value={"bass": 4, "treble": -2, "balance": 1, "loudness": True}):
            self.assertEqual(backend.read_zone_bass(Zone(name="Zone 1", controller=1, zone_number=1)), 4)
            self.assertEqual(backend.read_zone_treble(Zone(name="Zone 1", controller=1, zone_number=1)), -2)
            self.assertEqual(backend.read_zone_balance(Zone(name="Zone 1", controller=1, zone_number=1)), 1)
            self.assertTrue(backend.read_zone_loudness(Zone(name="Zone 1", controller=1, zone_number=1)))

    def test_read_discrete_zone_parameter_accessors_use_connector_parameter_read(self):
        backend = RussoundBackend()

        class DummyClient:
            def get_zone_user_parameter(self, controller, zone, parameter):
                if parameter == "turn_on_volume":
                    return 38
                return None

        with patch.object(backend, "_connect", return_value=DummyClient()), patch.object(backend, "_resolve_zone_address", return_value=(1, 1)):
            self.assertEqual(backend.read_zone_turn_on_volume(Zone(name="Zone 1", controller=1, zone_number=1)), 38)

        self.assertIsNone(backend.read_zone_user_parameter({"controller": 1, "zone": 1}, "background_color"))
        self.assertIsNone(backend.read_zone_user_parameter({"controller": 1, "zone": 1}, "do_not_disturb"))
        self.assertIsNone(backend.read_zone_user_parameter({"controller": 1, "zone": 1}, "party_mode"))
        self.assertIsNone(backend.read_zone_user_parameter({"controller": 1, "zone": 1}, "front_av_enable"))

    def test_set_zone_user_parameter_delegates_to_connector(self):
        class DummyClient:
            def __init__(self) -> None:
                self.calls = []

            def set_zone_user_parameter(self, controller, zone, parameter, value):
                self.calls.append((controller, zone, parameter, value))
                return True

        backend = RussoundBackend()
        client = DummyClient()

        with patch.object(backend, "_connect", return_value=client):
            self.assertTrue(backend.set_zone_bass(Zone(name="Zone 1", controller=1, zone_number=1), -4))
            self.assertTrue(backend.set_zone_treble(Zone(name="Zone 1", controller=1, zone_number=1), -4))
            self.assertTrue(backend.set_zone_loudness(Zone(name="Zone 1", controller=1, zone_number=1), True))
            self.assertTrue(backend.set_zone_balance(Zone(name="Zone 1", controller=1, zone_number=1), 3))

        self.assertEqual(client.calls[0], (1, 1, "bass", -4))
        self.assertEqual(client.calls[1], (1, 1, "treble", -4))
        self.assertEqual(client.calls[2], (1, 1, "loudness", True))
        self.assertEqual(client.calls[3], (1, 1, "balance", 3))

    def test_zone_address_uses_controller_limits_when_configured(self):
        backend = RussoundBackend(config={"controllers": [{"id": 2, "zone_count": 4}]})

        self.assertTrue(backend.is_address_in_scope((2, 4)))
        self.assertFalse(backend.is_address_in_scope((2, 6)))

        self.assertEqual(backend._resolve_zone_address(Zone(name="Zone 4", controller=2, zone_number=4)), (2, 4))

    def test_zone_address_raises_when_zone_is_out_of_scope(self):
        backend = RussoundBackend(config={"controllers": [{"id": 2, "zone_count": 4}]})

        with self.assertRaisesRegex(ValueError, "out of scope"):
            backend._resolve_zone_address(Zone(name="Zone 6", controller=2, zone_number=6))

    def test_zone_address_raises_when_controller_is_unknown(self):
        backend = RussoundBackend(config={"controllers": [{"id": 2, "zone_count": 4}]})

        with self.assertRaisesRegex(ValueError, "Unsupported controller id"):
            backend._resolve_zone_address(Zone(name="Zone 3", controller=9, zone_number=3))

    def test_set_zone_power_returns_false_when_backend_is_unavailable(self):
        backend = RussoundBackend()
        with patch.object(backend, "_connect", return_value=None):
            self.assertFalse(backend.set_zone_power(Zone(name="Zone 1", controller=1, zone_number=1), True))

    def test_set_zone_source_returns_false_for_unknown_source(self):
        backend = RussoundBackend()
        with patch.object(backend, "_connect", return_value=object()):
            self.assertFalse(backend.set_zone_source(Zone(name="Zone 1", controller=1, zone_number=1), 3, [{"id": 1, "name": "Radio"}]))

    def test_set_zone_source_uses_zero_based_index_for_known_source(self):
        class DummyClient:
            def __init__(self) -> None:
                self.calls = []

            def set_source(self, controller, zone, source):
                self.calls.append((controller, zone, source))

        backend = RussoundBackend()
        client = DummyClient()
        zone = Zone(name="Zone 1", controller=1, zone_number=1)

        with patch.object(backend, "_connect", return_value=client):
            self.assertTrue(backend.set_zone_source(zone, 2, [{"id": 1, "name": "Radio"}, {"id": 2, "name": "TV"}]))

        self.assertEqual(client.calls, [(1, 1, 1)])

    def test_write_methods_accept_zone_objects_without_config(self):
        backend = RussoundBackend()
        zone = Zone(name="Living Room", controller=2, zone_number=3)

        with patch.object(backend, "_connect", return_value=object()):
            self.assertFalse(backend.set_zone_power(zone, True))
            self.assertFalse(backend.set_zone_volume(zone, 50))

    def test_turn_all_zones_off_uses_client_all_off(self):
        class DummyClient:
            def __init__(self) -> None:
                self.calls = []

            def all_on_off(self, power):
                self.calls.append(("all_on_off", power))

            def set_power(self, controller, zone, power):
                self.calls.append(("set_power", controller, zone, power))

        backend = RussoundBackend()
        client = DummyClient()

        with patch.object(backend, "_connect", return_value=client):
            self.assertTrue(backend.turn_all_zones_off())

        self.assertEqual(client.calls, [("all_on_off", 0)])

    def test_turn_all_zones_off_addresses_every_configured_controller_zone(self):
        backend = RussoundBackend({"controllers": [{"id": 1, "zone_count": 6}, {"id": 2, "zone_count": 2}]})
        client = Mock()
        with patch.object(backend, "_connect", return_value=client):
            self.assertTrue(backend.turn_all_zones_off())
        self.assertEqual(client.set_power.call_args_list, [
            call(controller, zone, 0)
            for controller, count in ((1, 6), (2, 2)) for zone in range(1, count + 1)
        ])
        client.all_on_off.assert_not_called()

    def test_turn_all_zones_on_only_turns_on_provided_zones(self):
        class DummyClient:
            def __init__(self) -> None:
                self.calls = []

            def all_on_off(self, power):
                self.calls.append(("all_on_off", power))

            def set_power(self, controller, zone, power):
                self.calls.append(("set_power", controller, zone, power))

        backend = RussoundBackend()
        client = DummyClient()
        zones = [Zone(name="Zone 1", controller=2, zone_number=1), Zone(name="Zone 3", controller=2, zone_number=3)]

        with patch.object(backend, "_connect", return_value=client):
            self.assertTrue(backend.turn_all_zones_on(zones))

        self.assertEqual(
            client.calls,
            [
                ("set_power", 2, 1, 1),
                ("set_power", 2, 3, 1),
            ],
        )

    def test_display_on_all_keypads_sends_padded_ascii_broadcast_message(self):
        class DummyClient:
            def __init__(self) -> None:
                self.calls = []

            def display_on_all_keypads(self, message, alignment=0, flash_time=0):
                self.calls.append((message, alignment, flash_time))
                return True

        backend = RussoundBackend()
        client = DummyClient()

        with patch.object(backend, "_connect", return_value=client):
            self.assertTrue(backend.display_on_all_keypads("Hello", alignment=1, flash_time=25))

        self.assertEqual(client.calls[0], ("Hello", 1, 25))

    def test_display_on_all_keypads_rejects_non_ascii_or_long_messages(self):
        backend = RussoundBackend()

        class DummyClient:
            def display_on_all_keypads(self, message, alignment=0, flash_time=0):
                if len(message) > 12:
                    return False
                try:
                    message.encode("ascii")
                except UnicodeEncodeError:
                    return False
                return True

        with patch.object(backend, "_connect") as connect:
            connect.return_value = DummyClient()
            self.assertFalse(backend.display_on_all_keypads("x" * 13))
            self.assertFalse(backend.display_on_all_keypads("café"))

        connect.assert_called()

    def test_display_on_keypad_sends_padded_ascii_message_to_target_keypad(self):
        class DummyClient:
            def __init__(self) -> None:
                self.calls = []

            def display_on_keypad(self, controller, zone, keypad_number, message, alignment=0, flash_time=0):
                self.calls.append((controller, zone, keypad_number, message, alignment, flash_time))
                return True

        backend = RussoundBackend()
        client = DummyClient()

        with patch.object(backend, "_connect", return_value=client):
            self.assertTrue(backend.display_on_keypad(2, 3, 1, "Hi", alignment=1, flash_time=40))

        self.assertEqual(client.calls[0], (2, 3, 1, "Hi", 1, 40))

    def test_display_on_keypad_rejects_invalid_inputs(self):
        backend = RussoundBackend(config={"controllers": [{"id": 1, "zone_count": 6}]})

        class DummyClient:
            def display_on_keypad(self, controller, zone, keypad_number, message, alignment=0, flash_time=0):
                if not 1 <= int(keypad_number) <= 6:
                    return False
                if len(message) > 12:
                    return False
                try:
                    message.encode("ascii")
                except UnicodeEncodeError:
                    return False
                return True

        with patch.object(backend, "_connect") as connect:
            connect.return_value = DummyClient()
            self.assertFalse(backend.display_on_keypad(1, 1, 0, "Hi"))
            self.assertFalse(backend.display_on_keypad(1, 1, 7, "Hi"))
            self.assertFalse(backend.display_on_keypad(1, 1, 1, "x" * 13))
            self.assertFalse(backend.display_on_keypad(1, 1, 1, "café"))
            self.assertFalse(backend.display_on_keypad(1, 7, 1, "Hi"))

        connect.assert_called()


if __name__ == "__main__":
    unittest.main()
