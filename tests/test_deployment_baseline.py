"""Installer package P2: tool.deployment_baseline (docs/plans/general_open_installer.md)."""

import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import Mock, patch

from tool import deployment_baseline as baseline
from tool.deployment_compose import ComposeError, encoded, https_parts, is_updater_mount
from tool.deployment_images import resolve
from test_deployment_images import FixtureRegistry

ROOT = Path(__file__).resolve().parents[1]


def spec_fixture(**changes):
    return {
        "schema_version": 1, "deployment": "russound", "project": "russound",
        "compose": "/etc/mpdrussoundpi-deploy/russound-compose.json", "data_dir": "/srv/russound",
        "uid": 1000, "gid": 1000, "gateway": "managed", "platform": "linux/arm64",
        "publish_host": "127.0.0.1", "publish_port": 8000, "serial_device": "/dev/ttyUSB0",
        "serial_gid": 20, "require_controller": True, "require_playback": False, "adopt": False, **changes,
    }


def rendered(images, debug="false"):
    return {"name": "russound", "services": {
        "russound-web": {"image": images["web"], "environment": {"RUSSOUND_DEBUG": debug},
                         "ports": [{"host_ip": "127.0.0.1", "target": 8000, "published": "8000"}],
                         "volumes": [{"type": "bind", "source": "/srv/russound/config", "target": "/config"}]},
        "russound-ser2net": {"image": images["ser2net"]},
    }}


class BaselineTests(unittest.TestCase):
    def setUp(self):
        self.selection = resolve("managed", "linux/arm64", FixtureRegistry())
        self.images = {name: self.selection["images"][name]["reference"] for name in ("web", "ser2net")}

    def run_with(self, config, returncode=0):
        return Mock(return_value=Mock(returncode=returncode, stdout=json.dumps(config), stderr="boom"))

    def test_render_uses_only_the_spec_and_selection_and_adds_both_layout_additions(self):
        run = self.run_with(rendered(self.images))
        with patch.dict(os.environ, {"RUSSOUND_DEBUG": "true", "COMPOSE_FILE": "x.yml"}), \
                patch.object(baseline.shutil, "which", return_value="/usr/bin/docker"):
            config = baseline.render(spec_fixture(), self.selection, tools=ROOT, run=run)
        argv, kwargs = run.call_args.args[0], run.call_args.kwargs
        self.assertTrue(argv[0].endswith("docker"))
        self.assertEqual(argv[1:6], ["compose", "--env-file", "/dev/null", "--project-name", "russound"])
        self.assertEqual(argv[6:], ["-f", str(ROOT / "compose.dev.yml"), "-f", str(ROOT / "compose.gateway.yml"),
                                    "config", "--format", "json"])
        env = kwargs["env"]
        self.assertNotIn("RUSSOUND_DEBUG", env, "nothing ambient")
        self.assertNotIn("COMPOSE_FILE", env)
        self.assertEqual((env["RUSSOUND_WEB_IMAGE"], env["RUSSOUND_SERIAL_GID"], env["RUSSOUND_DATA_DIR"]),
                         (self.images["web"], "20", "/srv/russound"))
        web = config["services"]["russound-web"]
        self.assertTrue(all(https_parts(web).values()))
        self.assertEqual(sum(1 for mount in web["volumes"] if is_updater_mount(mount)), 1)

    def test_refusals(self):
        patcher = patch.object(baseline.shutil, "which", return_value="/usr/bin/docker")
        patcher.start()
        self.addCleanup(patcher.stop)
        for spec, message in ((spec_fixture(gateway="external", serial_gid=None), "managed USB gateway only"),
                              (spec_fixture(publish_host="0.0.0.0"), "127.0.0.1"),
                              (spec_fixture(adopt=True), "never adopts")):
            with self.subTest(message=message), self.assertRaisesRegex(ComposeError, message):
                baseline.render(spec, self.selection, tools=ROOT, run=self.run_with(rendered(self.images)))
        with self.assertRaisesRegex(ComposeError, "could not render"):
            baseline.render(spec_fixture(), self.selection, tools=ROOT, run=self.run_with({}, returncode=1))
        other = dict(self.images, web="itcornernet/mpdrussoundpi-web@sha256:" + "f" * 64)
        with self.assertRaisesRegex(ComposeError, "other images"):
            baseline.render(spec_fixture(), self.selection, tools=ROOT, run=self.run_with(rendered(other)))
        with self.assertRaisesRegex(ComposeError, "debug level"):
            baseline.render(spec_fixture(), self.selection, tools=ROOT,
                            run=self.run_with(rendered(self.images, debug="true")))
        with self.assertRaisesRegex(ComposeError, "layout differ"):
            baseline.render(spec_fixture(platform="linux/amd64"), self.selection, tools=ROOT,
                            run=self.run_with(rendered(self.images)))

    def test_install_writes_once_keeps_an_identical_file_and_never_replaces(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "deploy" / "russound-compose.json"
            config = {"name": "russound"}
            with patch.object(baseline.os, "geteuid", return_value=0), patch.object(baseline.os, "chown"):
                self.assertEqual(baseline.install(path, config), "installed")
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                self.assertEqual(path.parent.stat().st_mode & 0o777, 0o700)
                self.assertEqual(path.read_bytes(), encoded(config))
                self.assertEqual(baseline.install(path, config), "unchanged")
                with self.assertRaisesRegex(ComposeError, "never replaces"):
                    baseline.install(path, {"name": "other"})
                self.assertEqual(path.read_bytes(), encoded(config))
                self.assertEqual(list(path.parent.iterdir()), [path], "no temporary file left")
            with patch.object(baseline.os, "geteuid", return_value=1000), \
                    self.assertRaisesRegex(ComposeError, "requires root"):
                baseline.install(Path(directory) / "other.json", config)

    @unittest.skipUnless(shutil.which("docker"), "Docker Compose is required")
    def test_real_render_of_the_shipped_compose_files(self):
        config = baseline.render(spec_fixture(), self.selection, tools=ROOT)
        web, gateway = config["services"]["russound-web"], config["services"]["russound-ser2net"]
        self.assertEqual((web["image"], gateway["image"]), (self.images["web"], self.images["ser2net"]))
        self.assertTrue(all(https_parts(web).values()))
        self.assertEqual(web["environment"]["RUSSOUND_DEBUG"], "false")
        self.assertEqual(web["ports"][0]["host_ip"], "127.0.0.1")
        self.assertIn("/srv/russound/config", [mount["source"] for mount in web["volumes"]])

    @unittest.skipUnless(shutil.which("docker"), "Docker Compose is required")
    def test_the_deployment_accepts_the_rendered_baseline(self):
        from tool.deployment_compose import ComposeDeployment, paths
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            root.chmod(0o700)
            spec = spec_fixture(compose=str(root / "compose.json"))
            path = root / "compose.json"
            path.write_bytes(encoded(baseline.render(spec, self.selection, tools=ROOT)))
            path.chmod(0o600)
            operations = root / "operations"
            operations.mkdir(mode=0o700)
            with patch("tool.deployment_compose.local_engine", return_value="default"):
                target = ComposeDeployment(spec, self.selection, paths(operations))
            self.assertIsNone(target.layout_change, "a first install has no recorded layout to change")


if __name__ == "__main__":
    unittest.main()
