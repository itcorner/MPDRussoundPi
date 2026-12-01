"""Installer plan H1: host facts from the updater when no playback agent delivers them."""

from __future__ import annotations

import copy
import json
from pathlib import Path
import shutil
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock

from test_deployment_updater import FakeTransaction, SPEC, candidate, INSTALLED
from tool.deployment_updater import Updater, UpdaterError, UpdaterServer
from web import russound_server
from web.russound_server import RussoundHTTPServer
from web.updater_client import UpdaterClient

FIXTURE = json.loads((Path(__file__).parent / "fixtures/host-info-v1.json").read_text())["agent_response"]


class FakeCollector:
    def __init__(self):
        self.reads = 0

    def snapshot(self):
        self.reads += 1
        return copy.deepcopy(FIXTURE)


def FakeAgent(status):
    """A playback client double: only host_snapshot matters here."""
    agent = Mock()
    agent.host_snapshot.return_value = {
        "agent_id": "musicpi", "status": status, "error": None, "last_success_at": None, "stale": False,
        "host": {"view": {"overall": "ok"}} if status == "ok" else None}
    return agent


class HostFromUpdaterTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        (root / "evidence").mkdir(mode=0o700)
        self.updater = Updater(SPEC, root / "evidence", root / "state.json",
                               changelog=lambda *commits: {"entries": [], "more": 0}, resolve=lambda gateway, platform, channel="dev": candidate(),
                               committed=lambda: candidate(INSTALLED), transaction=FakeTransaction())
        short = tempfile.mkdtemp(prefix="host", dir="/tmp")
        self.addCleanup(shutil.rmtree, short, True)
        server = UpdaterServer(Path(short) / "u.sock", self.updater, None)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.socket = Path(short) / "u.sock"

    def web(self, agents=()):
        server = RussoundHTTPServer(None, None, updater=UpdaterClient(self.socket), playback_clients=list(agents))
        self.addCleanup(server.server_close)
        return server

    def wait_for(self, server, status):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            hosts = server.build_host_status_payload()["hosts"]
            if hosts and hosts[-1]["status"] == status:
                return hosts
            time.sleep(0.02)
        self.fail(f"never {status}: {server.build_host_status_payload()}")

    def test_the_updater_answers_host_requests_only_with_a_collector(self):
        with self.assertRaisesRegex(UpdaterError, "not collected"):
            self.updater.handle({"op": "host"})
        self.updater.host = FakeCollector()
        self.assertEqual(self.updater.handle({"op": "host"})["snapshot_at"], FIXTURE["snapshot_at"])

    def test_without_an_agent_the_page_shows_this_pi_from_the_updater(self):
        collector = self.updater.host = FakeCollector()
        server = self.web()
        first = server.build_host_status_payload()
        self.assertEqual(first["hosts"][0]["source"], "updater", "pending until the first poll")
        hosts = self.wait_for(server, "ok")
        self.assertEqual(len(hosts), 1)
        host = hosts[0]
        self.assertEqual((host["source"], host["agent_id"], host["stale"]), ("updater", None, False))
        self.assertIn("view", host["host"])
        self.assertTrue(server.build_host_status_payload()["configured"])
        reads = collector.reads
        for _ in range(20):
            server.build_host_status_payload()
        self.assertEqual(collector.reads, reads, "requests never call the updater; the poll does")
        self.assertIsInstance(server.build_overview_payload(), dict)

    def test_an_agent_with_host_facts_is_preferred(self):
        self.updater.host = FakeCollector()
        payload = self.web([FakeAgent("ok")]).build_host_status_payload()
        self.assertEqual([(host["source"], host["status"]) for host in payload["hosts"]], [("agent", "ok")])

    def test_a_stopped_agent_falls_back_to_the_updater(self):
        self.updater.host = FakeCollector()
        hosts = self.wait_for(self.web([FakeAgent("unavailable")]), "ok")
        self.assertEqual([host["source"] for host in hosts], ["agent", "updater"])

    def test_an_updater_without_host_facts_adds_nothing_and_no_updater_means_no_entry(self):
        server = self.web()  # the updater has no collector: it refuses the request
        server.build_host_status_payload()
        time.sleep(0.2)
        self.assertEqual(server.build_host_status_payload(), {"api_version": 1, "configured": False, "hosts": []})
        missing = RussoundHTTPServer(None, None, updater=UpdaterClient(self.socket.with_name("absent.sock")),
                                     playback_clients=[])
        self.addCleanup(missing.server_close)
        self.assertEqual(missing.build_host_status_payload()["hosts"], [])

    def test_old_facts_are_stale(self):
        self.updater.host = FakeCollector()
        server = self.web()
        self.wait_for(server, "ok")
        with server._updater_host_lock:
            server._updater_host["received"] -= russound_server.UPDATER_HOST_STALE_SECONDS + 1
        self.assertTrue(server.build_host_status_payload()["hosts"][0]["stale"])


if __name__ == "__main__":
    unittest.main()
