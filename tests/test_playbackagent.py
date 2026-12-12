from dataclasses import replace
import importlib
import json
from pathlib import Path
import sys
import socket
import subprocess
import tempfile
import threading
import time
import unittest
from urllib.request import Request, urlopen
from unittest.mock import Mock, patch

from test_playbackstatus import status

SCRIPTS = Path(__file__).resolve().parents[1] / "mpdrussoundpi/russound"
agent = importlib.import_module("mpdrussoundpi.russound.lib.playbackagent")

TOKEN = "test-service-token-" + "x" * 32


class FakeCollector:
    def __init__(self, revision="a" * 64):
        self.config_revision = revision
        self.outputs = (status.OutputObservation("front", "Front stream", -7.1, None, None),)
        self.refresh = Mock()
        self.close = Mock()
        self.apply_state = Mock()
        self.playback_running = Mock(return_value=False)

    def snapshot(self):
        return self.outputs


class PlaybackAgentTests(unittest.TestCase):
    def setUp(self):
        self.backend = Mock()
        self.backend.configuration_snapshot.return_value = ({}, (), "a" * 64)
        self.backend.favorites.return_value = ((), "a" * 64, "b" * 64)
        self.observer = agent.AgentObserver("unused.json", backend=self.backend)
        self.addCleanup(self.observer.close)
        self.collector = FakeCollector()
        patcher = patch.object(agent, "PlaybackCollector", return_value=self.collector)
        self.factory = patcher.start()
        self.addCleanup(patcher.stop)
        self.app = agent.create_app(self.observer, "musicpi", TOKEN)
        self.client = self.app.test_client()
        self.auth = {"Authorization": "Bearer " + TOKEN}
        self.fixtures = json.loads((Path(__file__).parent / "fixtures/playback-read-v1.json").read_text())

    def get(self, path="/v1/outputs", **kwargs):
        return self.client.get(path, headers=self.auth, **kwargs)

    def test_all_routes_and_errors_require_authentication(self):
        for path in ("/v1/health", "/v1/capabilities", "/v1/outputs",
                     "/v1/outputs/front", "/missing"):
            for headers in ({}, {"Authorization": "Bearer wrong"},
                            {"Authorization": "Bearer \u00e9"}):
                response = self.client.get(path, headers=headers)
                self.assertEqual(response.status_code, 401)
                self.assertEqual(response.json, self.fixtures["unauthorized"])
                self.assertEqual(response.headers["WWW-Authenticate"], "Bearer")
                self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.backend.assert_not_called()
        self.backend.configuration_snapshot.assert_not_called()

    def test_liveness_and_capabilities_match_fixtures_without_config(self):
        for path, fixture in (("/v1/health", "health"), ("/v1/capabilities", "capabilities")):
            value = self.get(path).json
            expected = dict(self.fixtures[fixture], epoch=value["epoch"])
            self.assertEqual(value, expected)
        self.assertEqual(self.get().status_code, 503)
        self.assertEqual(self.get().json, self.fixtures["snapshot_unavailable"])
        self.assertEqual(self.get("/v1/outputs/front").status_code, 503)

    def test_epoch_is_distinct_for_new_app(self):
        other = agent.create_app(self.observer, "musicpi", TOKEN).test_client()
        self.assertNotEqual(self.get("/v1/health").json["epoch"],
                            other.get("/v1/health", headers=self.auth).json["epoch"])

    def test_identity_and_token_are_required(self):
        for identity, token in (("MusicPi", TOKEN), ("x/y", TOKEN), ("musicpi", ""),
                                ("musicpi", "x" * 31), ("musicpi", "x" * 4097),
                                ("musicpi", "x" * 32 + "\n"), ("musicpi", "\u00e9" * 32),
                                ("musicpi", "x" * 32 + "\x7f"), ("musicpi", "x" * 32 + " ")):
            with self.assertRaises(ValueError):
                agent.create_app(self.observer, identity, token)
        for size in (32, 4096):
            app = agent.create_app(self.observer, "musicpi", "x" * size)
            response = app.test_client().get("/v1/health", headers={"Authorization": "Bearer " + "x" * size})
            self.assertEqual(response.status_code, 200)

    def test_cli_rejects_credentials_before_opening_config_or_creating_ledger(self):
        with tempfile.TemporaryDirectory() as directory:
            token = Path(directory) / "private-token"
            ledger = Path(directory) / "operations.sqlite"
            config = Path(directory) / "missing-config.json"
            for identity, value in (("musicpi", "short-secret"), ("MusicPi", TOKEN),
                                    ("musicpi", TOKEN + "\n\n")):
                token.write_text(value)
                result = subprocess.run([
                    sys.executable, "-m", "mpdrussoundpi.russound.playbackagent", str(config),
                    "--agent-id", identity, "--token-file", str(token),
                    "--operations-db", str(ledger),
                ], capture_output=True, text=True, timeout=5, cwd=SCRIPTS.parents[1])
                self.assertEqual(result.returncode, 2)
                self.assertIn("Invalid agent identity or service token file", result.stderr)
                self.assertNotIn(value.strip(), result.stdout + result.stderr)
                self.assertFalse(ledger.exists())
                self.assertFalse(config.exists())

    def test_cold_inventory_and_single_output_are_cached(self):
        self.observer.tick()
        self.backend.configuration_snapshot.reset_mock()
        self.collector.refresh.reset_mock()
        inventory = self.get().json
        output = self.get("/v1/outputs/front").json
        self.assertEqual(output["output"], inventory["outputs"][0])
        self.assertEqual(output["revision"], inventory["revision"])
        self.assertEqual(inventory["outputs"][0]["playback"], {**self.fixtures["pending_probe"], "matches_selection": None})
        self.assertEqual(self.get("/v1/outputs/absent").json, self.fixtures["not_found"])
        self.assertEqual(self.get("/v1/outputs/absent").status_code, 404)
        self.backend.configuration_snapshot.assert_not_called()
        self.collector.refresh.assert_not_called()

    def test_head_matches_get_without_body(self):
        self.observer.tick()
        for path in ("/v1/health", "/v1/capabilities", "/v1/outputs", "/v1/outputs/front",
                     "/v1/outputs/absent", "/unknown"):
            head = self.client.head(path, headers=self.auth)
            get = self.get(path)
            self.assertEqual(head.status_code, get.status_code)
            self.assertEqual(head.data, b"")
            self.assertEqual(head.headers["Content-Type"], get.headers["Content-Type"])
            self.assertEqual(head.headers["Cache-Control"], "no-store")

    def test_malformed_and_mutation_requests_return_json(self):
        for path in ("/v1/health?q=x", "/v1/outputs/UPPER", "/v1/outputs/x%20y"):
            self.observer.tick()
            self.assertEqual(self.get(path).status_code, 400)
        self.assertEqual(self.get(data="body").status_code, 400)
        for method in ("POST", "PUT", "PATCH", "DELETE", "OPTIONS"):
            response = self.client.open("/v1/outputs", method=method, headers=self.auth)
            self.assertEqual(response.status_code, 405)
            self.assertEqual(response.json, self.fixtures["method_not_allowed"])
            self.assertEqual(response.headers["Allow"], "GET, HEAD")
        self.assertEqual(self.get("/not-found").json["error"]["code"], "route_not_found")

    def test_snapshot_staleness_uses_monotonic_age(self):
        with patch.object(agent.time, "monotonic", return_value=100):
            self.observer.tick()
        with patch.object(agent.time, "monotonic", return_value=109.999):
            self.assertFalse(self.get().json["stale"])
        with patch.object(agent.time, "monotonic", return_value=110):
            result = self.get().json
        self.assertTrue(result["stale"])
        self.assertEqual(result["snapshot_age_ms"], 10000)

    def test_invalid_config_removes_old_inventory_and_recovers(self):
        self.observer.tick()
        self.backend.configuration_snapshot.side_effect = ValueError("secret config path")
        self.observer._config_due = 0
        self.observer.tick()
        result = self.get()
        self.assertEqual(result.status_code, 503)
        self.assertEqual(result.json, self.fixtures["configuration_invalid"])
        self.assertNotIn("secret", result.text)
        self.collector.close.assert_called_once()
        self.assertEqual(self.get("/v1/health").status_code, 200)
        self.backend.configuration_snapshot.side_effect = None
        self.observer._config_due = 0
        self.observer.tick()
        self.assertEqual(self.get().status_code, 200)

    def test_config_failure_backoff_is_bounded(self):
        self.backend.configuration_snapshot.side_effect = agent.BackendError("offline")
        with patch.object(agent.time, "monotonic", return_value=100):
            self.observer.tick()
            self.assertEqual(self.observer._config_due, 102)
            self.observer.tick()
            self.assertEqual(self.backend.configuration_snapshot.call_count, 1)
            for _ in range(8):
                self.observer._config_due = 0
                self.observer.tick()
            self.assertEqual(self.observer._config_due, 130)

    def test_replacement_published_before_old_collector_shutdown(self):
        self.observer.tick()
        replacement = FakeCollector("b" * 64)
        replacement.outputs = (replace(replacement.outputs[0], label="Changed"),)
        self.factory.return_value = replacement
        self.backend.configuration_snapshot.return_value = ({}, (), "b" * 64)
        self.collector.close.side_effect = lambda: self.assertEqual(
            self.get().json["outputs"][0]["label"], "Changed")
        self.observer._config_due = 0
        self.observer.tick()
        self.assertEqual(self.get().json["config_revision"], "b" * 64)

    def test_partial_errors_do_not_hide_healthy_outputs(self):
        self.observer.tick()
        healthy = status.Playback(
            "play", "1", 1, 1234.5, None, 128, "44100:24:2", None,
            status.NowPlaying("Example track", None, None, "Stereo Front"),
        )
        first = replace(self.collector.outputs[0], playback=status.Probe(
            "ok", "2026-10-14T18:50:00Z",
            status.TimedValue("2026-10-14T18:50:00Z", time.monotonic(), healthy)))
        second = replace(first, id="rear", playback=status.Probe(
            "error", error=status.ObservationError("mpd_unavailable", "MPD is unreachable.")))
        self.collector.outputs = (first, second)
        self.observer.tick()
        result = self.get()
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json["outputs"][0]["playback"]["value"],
                         self.fixtures["healthy_inventory"]["outputs"][0]["playback"]["value"])
        self.assertEqual(result.json["outputs"][1]["playback"]["status"], "error")

    def test_playback_failure_backoff_is_per_output_and_audio_is_separate(self):
        with patch.object(agent.time, "monotonic", return_value=100):
            self.observer.tick()
            first = self.collector.outputs[0]
            failed = replace(first, playback=status.Probe(
                "error", attempted_at="first",
                error=status.ObservationError("mpd_unavailable", "MPD is unreachable.")))
            self.collector.outputs = (failed, replace(first, id="rear"))
            self.observer.tick()
            self.assertEqual(self.observer._due["front"], 102)
            self.collector.refresh.reset_mock()
            self.observer._due["rear"] = 0
            self.observer.tick()
            self.collector.refresh.assert_called_once_with(output_ids=("rear",))
            for number in range(7):
                self.collector.outputs = (replace(failed, playback=replace(
                    failed.playback, attempted_at=str(number))),)
                self.observer.tick()
            self.assertEqual(self.observer._due["front"], 130)
            self.observer._audio_due = 0
            self.collector.refresh.reset_mock()
            self.observer.tick()
            self.collector.refresh.assert_called_once_with(audio=True, playback=False)

    def test_observe_now_reads_state_and_output_at_the_next_tick(self):
        with patch.object(agent.time, "monotonic", return_value=100):
            self.observer.tick()
        # As after a fresh observation: the next one is two seconds away.
        self.observer._due["front"] = 102
        self.collector.refresh.reset_mock()
        reads = self.backend.configuration_snapshot.call_count
        with patch.object(agent.time, "monotonic", return_value=100.5):
            self.observer.tick()
            self.collector.refresh.assert_not_called()
            self.observer.observe_now("front")
            self.observer.observe_now("unknown")
            self.observer.tick()
        self.assertEqual(self.backend.configuration_snapshot.call_count, reads + 1)
        self.collector.apply_state.assert_called()
        self.collector.refresh.assert_called_once_with(output_ids=("front",))

    def test_observe_now_waits_for_a_running_observation(self):
        with patch.object(agent.time, "monotonic", return_value=100):
            self.observer.tick()
        # As after a fresh observation: the next one is two seconds away.
        self.observer._due["front"] = 102
        self.collector.refresh.reset_mock()
        self.collector.playback_running.return_value = True
        with patch.object(agent.time, "monotonic", return_value=100.5):
            self.observer.observe_now("front")
            self.observer.tick()
            self.collector.refresh.assert_not_called()
            # The running observation may have read MPD before the change; the next one starts once it is done.
            self.collector.playback_running.return_value = False
            self.observer.tick()
        self.collector.refresh.assert_called_once_with(output_ids=("front",))

    def test_observe_now_without_output_reads_only_the_runtime_state(self):
        with patch.object(agent.time, "monotonic", return_value=100):
            self.observer.tick()
        # As after a fresh observation: the next one is two seconds away.
        self.observer._due["front"] = 102
        self.collector.refresh.reset_mock()
        reads = self.backend.configuration_snapshot.call_count
        with patch.object(agent.time, "monotonic", return_value=100.5):
            self.observer.observe_now()
            self.observer.tick()
        self.assertEqual(self.backend.configuration_snapshot.call_count, reads + 1)
        self.collector.refresh.assert_not_called()

    def test_clean_shutdown_and_no_restart(self):
        self.observer.tick()
        self.observer.start()
        self.observer.close()
        self.assertFalse(self.observer._thread.is_alive())
        self.collector.close.assert_called_once()
        with self.assertRaises(RuntimeError):
            self.observer.start()

    def test_audio_refresh_precedes_unchanged_freshness_deadline(self):
        with patch.object(agent.time, "monotonic", return_value=100):
            self.observer.tick()
        self.assertEqual(agent.AUDIO_REFRESH_INTERVAL_SECONDS, 20)
        self.assertEqual(self.observer._audio_due, 120)
        first = replace(self.collector.outputs[0], readiness=status.Probe(
            "ok", "fixture", status.TimedValue("fixture", 100.4, status.Readiness())))
        self.collector.outputs = (first,)
        self.collector.refresh.reset_mock()
        with patch.object(agent.time, "monotonic", return_value=119.9):
            self.observer.tick()
        self.assertFalse(any(call.kwargs.get("audio") for call in self.collector.refresh.call_args_list))
        with patch.object(agent.time, "monotonic", return_value=120.1):
            self.observer.tick()
        self.collector.refresh.assert_any_call(audio=True, playback=False)
        self.assertAlmostEqual(self.observer._audio_due, 140.1)
        self.assertFalse(self.observer.snapshot().outputs[0].to_dict(122)["audio"]["readiness"]["stale"])

        refreshed = replace(first, readiness=status.Probe(
            "ok", "fixture", status.TimedValue("fixture", 122, status.Readiness())))
        self.collector.outputs = (refreshed,)
        with patch.object(agent.time, "monotonic", return_value=122.1):
            self.observer.tick()
        report = self.observer.snapshot().outputs[0].to_dict(130.5)["audio"]["readiness"]
        self.assertTrue(report["value"]["ready"])
        self.assertFalse(report["stale"])

    def test_scheduled_audio_refresh_does_not_extend_old_observation_freshness(self):
        with patch.object(agent.time, "monotonic", return_value=100):
            self.observer.tick()
        self.collector.outputs = (replace(self.collector.outputs[0], readiness=status.Probe(
            "ok", "fixture", status.TimedValue("fixture", 100, status.Readiness()))),)
        with patch.object(agent.time, "monotonic", return_value=120):
            self.observer.tick()
        published = self.observer.snapshot().outputs[0]
        self.assertFalse(published.to_dict(129.999)["audio"]["readiness"]["stale"])
        self.assertTrue(published.to_dict(130)["audio"]["readiness"]["stale"])
        self.assertTrue(published.to_dict(131)["audio"]["readiness"]["value"]["ready"])

        self.collector.outputs = (replace(published, readiness=status.Probe(
            "error", "fixture", last_known=published.readiness.current,
            error=status.ObservationError("audio_unavailable", "Audio inspection failed."))),)
        with patch.object(agent.time, "monotonic", return_value=131):
            self.observer.tick()
        failed = self.observer.snapshot().outputs[0].to_dict(131)["audio"]["readiness"]
        self.assertTrue(failed["stale"])
        self.assertEqual(failed["status"], "error")
        self.assertIsNone(failed["value"])

    def test_unexpected_scheduler_failure_is_explicit_and_sanitized(self):
        with patch.object(self.observer, "tick", side_effect=TypeError("private")):
            with self.assertLogs(level="ERROR") as logs:
                self.observer._run()
        self.assertNotIn("private", str(logs.output))
        self.assertEqual(self.get().status_code, 503)
        with self.assertRaisesRegex(RuntimeError, "observer failed"):
            self.observer.close()
        self.observer._failed = False

    def test_unexpected_http_failure_is_sanitized(self):
        with patch.object(self.observer, "snapshot", side_effect=TypeError("private URL")):
            with self.assertLogs(level="ERROR"):
                result = self.get()
        self.assertEqual(result.status_code, 500)
        self.assertEqual(result.json["error"]["code"], "internal_error")
        self.assertNotIn("private", result.text)

    def test_real_waitress_loopback_is_responsive_without_config(self):
        from waitress import create_server
        server = create_server(self.app, host="127.0.0.1", port=0, threads=2)
        errors = []
        def run():
            try:
                server.run()
            except Exception as error:
                errors.append(error)
        thread = threading.Thread(target=run)
        thread.start()
        try:
            url = f"http://127.0.0.1:{server.effective_port}/v1/health"
            with urlopen(Request(url, headers=self.auth), timeout=3) as response:
                self.assertEqual(response.status, 200)
                self.assertEqual(json.load(response)["status"], "alive")
        finally:
            server.trigger.pull_trigger(server.close)
            thread.join(timeout=5)
            server.task_dispatcher.shutdown()
        self.assertFalse(thread.is_alive())
        self.assertEqual(errors, [])

    def test_real_backend_invalid_config_is_diagnosable(self):
        with tempfile.TemporaryDirectory() as directory:
            observer = agent.AgentObserver(Path(directory) / "missing.json")
            try:
                observer.tick()
                client = agent.create_app(observer, "musicpi", TOKEN).test_client()
                result = client.get("/v1/outputs", headers=self.auth)
                self.assertEqual(result.status_code, 503)
                self.assertEqual(result.json["error"]["code"], "configuration_invalid")
            finally:
                observer.close()

    def test_real_collector_dead_mpd_and_audio_are_cached_failures(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            config = json.loads((SCRIPTS / "config.json").read_text())
            for entry, identity in zip(config["outputs"], ("front", "centerlfe", "rear")):
                entry.update(id=identity, label=identity)
            path.write_text(json.dumps(config))
            original = path.read_bytes()
            backend = agent.MPDBackend(path, path.parent / "playback.json")
            observer = agent.AgentObserver(path, backend=backend)
            client = agent.create_app(observer, "musicpi", TOKEN).test_client()
            with patch.object(agent, "PlaybackCollector", status.PlaybackCollector):
                with patch.object(agent.MPDBackend, "observation_connection",
                                  side_effect=status.BackendError("private endpoint")) as connections:
                    with patch.object(status, "audio_ready_config", side_effect=OSError("private audio")):
                        with patch.object(status, "read_sink_gain", side_effect=OSError("private mixer")):
                            try:
                                observer.tick()
                                for job in observer._collector._jobs.values():
                                    job.result(timeout=5)
                                observer.tick()
                                result = client.get("/v1/outputs", headers=self.auth)
                                self.assertEqual(result.status_code, 200)
                                for output in result.json["outputs"]:
                                    self.assertEqual(output["playback"]["status"], "error")
                                    self.assertEqual(output["audio"]["readiness"]["status"], "error")
                                    self.assertEqual(output["audio"]["gain"]["status"], "error")
                                self.assertEqual(connections.call_count, 3)
                                self.assertNotIn("private", result.text)
                                self.assertEqual(path.read_bytes(), original)
                                self.assertEqual(list(Path(directory).iterdir()), [path])
                            finally:
                                observer.close()

    def test_get_does_not_wait_for_collector_retirement(self):
        self.observer.tick()
        entered, release = threading.Event(), threading.Event()
        def retire():
            entered.set()
            if not release.wait(5):
                raise RuntimeError("Test retirement timed out")
        self.collector.close.side_effect = retire
        self.factory.return_value = FakeCollector("b" * 64)
        self.backend.configuration_snapshot.return_value = ({}, (), "b" * 64)
        self.observer._config_due = 0
        thread = threading.Thread(target=self.observer.tick)
        thread.start()
        try:
            self.assertTrue(entered.wait(2))
            self.assertEqual(self.get().json["config_revision"], "b" * 64)
            self.assertEqual(self.get("/v1/health").status_code, 200)
        finally:
            release.set()
            thread.join(timeout=5)
        self.assertFalse(thread.is_alive())

    def test_failed_replacement_is_not_published_as_old_success(self):
        self.observer.tick()
        self.backend.configuration_snapshot.return_value = ({}, (), "b" * 64)
        self.factory.side_effect = ValueError("Invalid output identity")
        self.observer._config_due = 0
        self.observer.tick()
        self.assertEqual(self.get().status_code, 503)
        self.assertEqual(self.get().json["error"]["code"], "configuration_invalid")
        self.collector.close.assert_called_once()

    def test_recovery_resets_output_backoff(self):
        with patch.object(agent.time, "monotonic", return_value=100):
            self.observer.tick()
            first = self.collector.outputs[0]
            self.collector.outputs = (replace(first, playback=status.Probe(
                "error", error=status.ObservationError("mpd_unavailable", "Failed"))),)
            self.observer.tick()
            self.observer._delays["front"] = 30
            value = status.Playback(
                "stop", None, 0, None, None, None, None, None,
                status.NowPlaying(None, None, None, None),
            )
            self.collector.outputs = (replace(first, playback=status.Probe(
                "ok", current=status.TimedValue("2026-10-15T00:00:00Z", 100, value))),)
            self.observer.tick()
            self.assertEqual(self.observer._delays["front"], 2)
            self.assertEqual(self.observer._due["front"], 102)

    def test_cli_serves_liveness_without_config_and_exits_on_sigterm(self):
        with tempfile.TemporaryDirectory() as directory:
            token_file = Path(directory) / "token"
            token_file.write_text(TOKEN)
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            process = subprocess.Popen([
                sys.executable, "-m", "mpdrussoundpi.russound.playbackagent",
                str(Path(directory) / "missing.json"), "--agent-id", "musicpi",
                "--token-file", str(token_file), "--port", str(port),
            ], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=SCRIPTS.parents[1])
            try:
                deadline = time.monotonic() + 5
                while True:
                    try:
                        with urlopen(Request(
                            f"http://127.0.0.1:{port}/v1/health", headers=self.auth,
                        ), timeout=1) as response:
                            self.assertEqual(json.load(response)["status"], "alive")
                        break
                    except OSError:
                        if process.poll() is not None or time.monotonic() >= deadline:
                            self.fail("CLI did not become responsive")
                        time.sleep(0.05)
            finally:
                process.terminate()
                try:
                    stdout, stderr = process.communicate(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    stdout, stderr = process.communicate()
                    self.fail("CLI did not shut down cleanly")
            self.assertEqual(process.returncode, 0, stdout + stderr)
            self.assertNotIn(TOKEN, stdout + stderr)
            self.assertNotIn(str(Path(directory) / "missing.json"), stdout + stderr)

class PlaybackFavoritesAgentTests(unittest.TestCase):
    def setUp(self):
        import test_mpdbackend as backend_tests
        from mpdrussoundpi.russound.lib.playbackoperations import OperationManager
        backend_tests.MPDBackendTests.setUp(self)
        self.config["outputs"][1].pop("default_station")
        self.path.write_text(json.dumps(self.config))
        self.manager = OperationManager(self.api, self.path.parent / "operations.sqlite3")
        self.addCleanup(self.manager.close)
        self.observer = agent.AgentObserver(self.path, backend=self.api, controls_enabled=True)
        self.addCleanup(self.observer.close)
        refresh = patch.object(agent.PlaybackCollector, "refresh", return_value=())
        refresh.start()
        self.addCleanup(refresh.stop)
        self.client_http = agent.create_app(self.observer, "musicpi", TOKEN, self.manager).test_client()
        self.auth = {"Authorization": "Bearer " + TOKEN}

    def request(self, action, **kwargs):
        return {
            "action": action, "expected_config_revision": self.api.configuration_snapshot()[2],
            "expected_control_revision": self.api.control_revision(),
            "idempotency_key": "favorite-agent-request-key", **kwargs,
        }

    def get(self, path):
        return self.client_http.get(path, headers=self.auth)

    def test_favorites_unavailable_until_tick_then_public_cached_snapshot(self):
        response = self.get("/v1/favorites")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json["error"]["code"], "favorites_unavailable")
        self.observer.tick()
        with patch.object(self.api, "favorites", side_effect=AssertionError("handler must use cache")):
            response = self.get("/v1/favorites")
        value = response.json
        self.assertEqual(response.status_code, 200)
        self.assertEqual(value["api_version"], 1)
        self.assertEqual(value["agent_id"], "musicpi")
        self.assertEqual(value["epoch"], self.get("/v1/health").json["epoch"])
        self.assertEqual(value["config_revision"], self.api.configuration_snapshot()[2])
        self.assertEqual(value["control_revision"], self.api.control_revision())
        self.assertEqual(value["favorites"], [station.public() for station in self.api.favorites()[0]])
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertNotIn("url", value["favorites"][0])
        self.assertEqual(self.client_http.head("/v1/favorites", headers=self.auth).data, b"")

    def test_favorites_routes_require_auth_and_json_and_validate_payload(self):
        self.assertEqual(self.client_http.get("/v1/favorites").status_code, 401)
        payload = self.request("add_favorite", station_id="s42", station_name="Radio")
        self.assertEqual(self.client_http.post("/v1/favorites/operations", json=payload).status_code, 401)
        self.assertEqual(self.client_http.post("/v1/favorites/operations", data="{}", headers=self.auth).status_code, 400)
        self.assertEqual(self.client_http.post("/v1/favorites/operations", json={**payload, "url": "https://evil.example"}, headers=self.auth).status_code, 400)
        self.assertEqual(self.get("/v1/favorites?unexpected=1").status_code, 400)

    def test_post_favorite_returns_accepted_location_and_durable_result(self):
        original = self.path.read_bytes()
        response = self.client_http.post("/v1/favorites/operations", json=self.request(
            "add_favorite", station_id="s42", station_name="New Favorite",
        ), headers=self.auth)
        self.assertEqual(response.status_code, 202)
        accepted = response.json["operation"]
        self.assertIsNone(accepted["output_id"])
        self.assertEqual(accepted["status"], "queued")
        self.assertEqual(response.headers["Location"], "/v1/operations/" + accepted["id"])
        self.manager.run_once()
        result = self.get(response.headers["Location"]).json["operation"]
        self.assertEqual(result["status"], "applied")
        self.observer._config_due = 0
        self.observer.tick()
        self.assertEqual(self.get("/v1/favorites").json["favorites"][-1]["key"], "tunein:s42")
        self.assertEqual(self.path.read_bytes(), original)

    def test_disabled_tunein_rejects_favorites_edits_but_allows_select_favorite(self):
        self.manager.tunein_selection_enabled = False
        for payload in (
            self.request("add_favorite", station_id="s42", station_name="Radio"),
            self.request("remove_favorite", key="front-radio"),
            self.request("move_favorite", key="front-radio", index=0),
        ):
            response = self.client_http.post("/v1/favorites/operations", json=payload, headers=self.auth)
            self.assertEqual(response.status_code, 403)
            self.assertEqual(response.json["error"]["code"], "station_selection_disabled")
        writes = self.get("/v1/capabilities").json["write_operations"]
        self.assertIn("select_favorite", writes)
        for action in ("set_tunein_station", "add_favorite", "remove_favorite", "move_favorite"):
            self.assertNotIn(action, writes)
        response = self.client_http.post("/v1/outputs/output_0/operations", json=self.request(
            "select_favorite", key="front-radio",
        ), headers=self.auth)
        self.assertEqual(response.status_code, 202)
        self.manager.run_once()
        self.assertEqual(self.get(response.headers["Location"]).json["operation"]["status"], "applied")

    def test_inventory_has_station_and_empty_selection_contract(self):
        self.observer.tick()
        outputs = {item["id"]: item for item in self.get("/v1/outputs").json["outputs"]}
        self.assertEqual(outputs["output_0"]["control"], {
            "mode": "manual", "desired_state": "play", "has_station": True,
        })
        self.assertEqual(outputs["output_1"]["control"], {
            "mode": "manual", "desired_state": "stop", "has_station": False,
        })
        self.assertEqual(outputs["output_1"]["selection"], {
            "key": None, "label": None, "source": None, "provider": None,
            "station_id": None, "station_name": None,
        })
        selection = outputs["output_0"]["selection"]
        self.assertEqual(selection["key"], "front-radio")
        self.assertEqual(selection["label"], "Front Radio")
        self.assertEqual(selection["provider"], "url")

    def test_no_configured_or_resolved_stream_urls_in_any_agent_response(self):
        import test_mpdbackend as backend_tests
        backend_tests.MPDBackendTests.prepare_source_operation(self)
        self.observer.tick()
        responses = [self.get(path).json for path in (
            "/v1/outputs", "/v1/outputs/output_0", "/v1/favorites", "/v1/capabilities", "/v1/health",
        )]
        response = self.client_http.post("/v1/outputs/output_0/operations", json=self.request(
            "select_favorite", key="front-radio",
        ), headers=self.auth)
        responses.append(response.json)
        self.manager.run_once()
        responses.append(self.get(response.headers["Location"]).json)
        response = self.client_http.post("/v1/outputs/output_0/operations", json=self.request(
            "select_favorite", key="tunein:s8007", idempotency_key="tunein-public-result-key",
        ), headers=self.auth)
        responses.append(response.json)
        self.manager.run_once()
        result = self.get(response.headers["Location"]).json
        self.assertEqual(result["operation"]["status"], "applied")
        responses.append(result)
        self.observer._config_due = 0
        self.observer.tick()
        responses.extend(self.get(path).json for path in ("/v1/outputs", "/v1/favorites"))
        public = json.dumps(responses)
        for url in [s["url"] for s in self.config["stations"] if "url" in s] + [self.tunein_resolve.return_value]:
            self.assertNotIn(url, public)
        self.assertNotIn('"url":', public)
        self.assertNotIn('"resolved_url":', public)

    def test_runtime_state_tick_reuses_collector_and_probes(self):
        self.observer.tick()
        collector = self.observer._collector
        original = collector.snapshot()[0]
        self.api._write_outputs({"output_0": {"gain_db": -12}})
        self.observer._config_due = 0
        self.observer.tick()
        self.assertIs(self.observer._collector, collector)
        updated = next(item for item in collector.snapshot() if item.id == "output_0")
        self.assertEqual(updated.configured_db, -12)
        self.assertIs(updated.playback, original.playback)
        self.assertEqual(self.get("/v1/outputs/output_0").json["output"]["gain"]["configured_db"], -12)


class FakeHost:
    """Stands in for the host collector; serving a request must never collect."""

    def __init__(self):
        self.document = {key: value for key, value in json.loads(
            (Path(__file__).parent / "fixtures/host-info-v1.json").read_text())["agent_response"].items()
            if key not in ("api_version", "agent_id", "epoch")}
        self.refresh = Mock()
        self.refresh_due = Mock()

    def snapshot(self):
        return self.document


class PlaybackAgentHostRouteTests(unittest.TestCase):
    def setUp(self):
        self.backend = Mock()
        self.observer = agent.AgentObserver("unused.json", backend=self.backend)
        self.addCleanup(self.observer.close)
        self.host = FakeHost()
        self.auth = {"Authorization": "Bearer " + TOKEN}
        self.client = agent.create_app(self.observer, "musicpi", TOKEN, None, self.host).test_client()

    def test_capability_is_advertised_only_with_a_collector(self):
        with_host = self.client.get("/v1/capabilities", headers=self.auth).json
        self.assertEqual(with_host["read_features"][-1], "host_info")
        without = agent.create_app(self.observer, "musicpi", TOKEN).test_client()
        self.assertNotIn("host_info", without.get("/v1/capabilities", headers=self.auth).json["read_features"])

    def test_host_route_requires_authentication_like_every_route(self):
        for headers in ({}, {"Authorization": "Bearer wrong"}):
            response = self.client.get("/v1/host", headers=headers)
            self.assertEqual(response.status_code, 401)
            self.assertEqual(response.headers["WWW-Authenticate"], "Bearer")
        self.host.refresh.assert_not_called()

    def test_host_route_returns_identity_and_cached_sections_without_collecting(self):
        response = self.client.get("/v1/host", headers=self.auth)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        health = self.client.get("/v1/health", headers=self.auth).json
        body = response.json
        self.assertEqual((body["api_version"], body["agent_id"], body["epoch"]), (1, "musicpi", health["epoch"]))
        self.assertEqual({key: value for key, value in body.items() if key not in ("api_version", "agent_id", "epoch")},
                         self.host.document)
        self.host.refresh.assert_not_called()
        self.host.refresh_due.assert_not_called()

    def test_host_route_is_read_only_and_takes_no_parameters(self):
        self.assertEqual(self.client.get("/v1/host?refresh=1", headers=self.auth).status_code, 400)
        self.assertEqual(self.client.post("/v1/host", headers=self.auth, json={}).status_code, 405)
        self.assertEqual(self.client.get("/v1/host/extra", headers=self.auth).status_code, 404)

    def test_host_route_does_not_exist_without_a_collector(self):
        client = agent.create_app(self.observer, "musicpi", TOKEN).test_client()
        self.assertEqual(client.get("/v1/host", headers=self.auth).status_code, 404)

    def test_command_line_can_disable_host_information(self):
        with tempfile.TemporaryDirectory() as directory:
            token = Path(directory) / "token"
            token.write_text(TOKEN)
            result = subprocess.run([
                sys.executable, "-m", "mpdrussoundpi.russound.playbackagent", "--help",
            ], capture_output=True, text=True, timeout=20, cwd=SCRIPTS.parents[1])
        self.assertIn("--disable-host-info", result.stdout)


class PlaybackAgentAudioRouteTests(unittest.TestCase):
    def setUp(self):
        from mpdrussoundpi.russound.lib.outputconfig import parse_configuration
        from playbackfixtures import configuration
        self.parse = lambda config: parse_configuration(json.dumps(config).encode())
        self.config = self.parse(configuration())
        self.backend = Mock()
        self.backend.configuration_snapshot.return_value = (self.config, (), "a" * 64)
        self.backend.favorites.return_value = ((), "a" * 64, "b" * 64)
        self.observer = agent.AgentObserver("unused.json", backend=self.backend)
        self.addCleanup(self.observer.close)
        patcher = patch.object(agent, "PlaybackCollector", return_value=FakeCollector())
        patcher.start()
        self.addCleanup(patcher.stop)
        self.auth = {"Authorization": "Bearer " + TOKEN}
        self.client = agent.create_app(self.observer, "musicpi", TOKEN, audio=True).test_client()

    def test_capability_is_opt_in_for_the_factory_and_listed_last(self):
        self.assertEqual(self.client.get("/v1/capabilities", headers=self.auth).json["read_features"][-1], "audio_info")
        plain = agent.create_app(self.observer, "musicpi", TOKEN).test_client()
        self.assertNotIn("audio_info", plain.get("/v1/capabilities", headers=self.auth).json["read_features"])
        self.assertEqual(plain.get("/v1/audio", headers=self.auth).status_code, 404)

    def test_route_serves_the_cached_description_with_identity_and_revision(self):
        self.assertEqual(self.client.get("/v1/audio", headers=self.auth).status_code, 503, "nothing observed yet")
        self.observer.tick()
        response = self.client.get("/v1/audio", headers=self.auth)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        body = response.json
        self.assertEqual((body["api_version"], body["agent_id"], body["config_revision"]), (1, "musicpi", "a" * 64))
        self.assertEqual(set(body), {"api_version", "agent_id", "epoch", "config_revision", "devices", "outputs"})
        self.assertEqual([item["id"] for item in body["outputs"]], ["front", "rear"])
        self.backend.configuration_snapshot.assert_called_once()  # the request never read the configuration

    def test_route_requires_authentication_and_is_read_only(self):
        self.observer.tick()
        for headers in ({}, {"Authorization": "Bearer wrong"}):
            self.assertEqual(self.client.get("/v1/audio", headers=headers).status_code, 401)
        self.assertEqual(self.client.get("/v1/audio?x=1", headers=self.auth).status_code, 400)
        self.assertEqual(self.client.post("/v1/audio", headers=self.auth, json={}).status_code, 405)

    def test_description_follows_the_configuration_revision_and_clears_when_invalid(self):
        self.observer.tick()
        first = self.observer.audio_info()
        self.observer._config_due = 0
        self.observer.tick()
        self.assertIs(self.observer.audio_info(), first, "an unchanged revision keeps the cached description")
        changed = copy_config_with_output_label(self.parse)
        self.backend.configuration_snapshot.return_value = (changed, (), "c" * 64)
        self.observer._config_due = 0
        self.observer.tick()
        self.assertEqual(self.observer.audio_info()[0], "c" * 64)
        self.backend.configuration_snapshot.side_effect = agent.BackendError("invalid")
        self.observer._config_due = 0
        self.observer.tick()
        self.assertIsNone(self.observer.audio_info())
        self.assertEqual(self.client.get("/v1/audio", headers=self.auth).status_code, 503)

    def test_a_description_problem_never_breaks_the_playback_inventory(self):
        with patch.object(agent, "describe_audio", side_effect=TypeError("unexpected shape")):
            self.observer.tick()
        self.assertIsNone(self.observer.audio_info())
        self.assertEqual(self.observer.snapshot().error_code, "ok")
        self.assertIsNotNone(self.observer.snapshot().outputs)

    def test_command_line_can_disable_audio_information(self):
        result = subprocess.run([sys.executable, "-m", "mpdrussoundpi.russound.playbackagent", "--help"],
                                capture_output=True, text=True, timeout=20, cwd=SCRIPTS.parents[1])
        self.assertIn("--disable-audio-info", result.stdout)


def copy_config_with_output_label(parse):
    from playbackfixtures import configuration
    config = configuration()
    config["outputs"][0]["label"] = "Renamed"
    return parse(config)


if __name__ == "__main__":
    unittest.main()
