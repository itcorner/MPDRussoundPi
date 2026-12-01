"""Wi-Fi setup hotspot (docs/plans/general_open_wifi-bootstrap.md): the play and its two scripts."""

from pathlib import Path
import os
import subprocess
import tempfile
import unittest

from jinja2 import Environment, StrictUndefined
import yaml

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "ansible/templates"
DEFAULTS = yaml.safe_load((ROOT / "ansible/roles/deployment_inputs/defaults/wifi_setup.yml").read_text())
# nmcli -t -f DEVICE,TYPE,STATE device, as on the test card (2026-12-01): Docker's veth devices
# are type "ethernet" and "connected (externally)".
DEVICES_CABLE = """eth0:ethernet:connected
br-326715e48577:bridge:connected (externally)
docker0:bridge:connected (externally)
veth511f059:ethernet:connected (externally)
wlan0:wifi:connected
"""
DEVICES_NO_CABLE = DEVICES_CABLE.replace("eth0:ethernet:connected", "eth0:ethernet:unavailable")


def render(name):
    return Environment(undefined=StrictUndefined, keep_trailing_newline=True).from_string(
        (TEMPLATES / name).read_text()).render(**DEFAULTS)


def play():
    return yaml.safe_load((ROOT / "ansible/playbooks/deploy-wifi-setup.yml").read_text())[0]


class Scripts(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.log = self.root / "calls"

    def fake(self, name, body):
        path = self.root / name
        path.write_text("#!/bin/sh\n" + body)
        path.chmod(0o755)
        return path

    def script(self, template, devices, active=""):
        nmcli = self.fake("nmcli", f"""echo "nmcli $*" >> {self.log}
case "$*" in
  *"DEVICE,TYPE,STATE device"*) printf '%s' '{devices}' ;;
  *"GENERAL.TYPE device show eth0"*) echo ethernet ;;
  *"UUID,TYPE connection show --active"*) printf '%s' '{active}' ;;
  *"802-11-wireless.mode connection show hs-uuid"*) echo ap ;;
  *"802-11-wireless.mode connection show"*) echo infrastructure ;;
esac
""")
        systemctl = self.fake("systemctl", f'echo "systemctl $*" >> {self.log}\n')
        text = render(template).replace("/usr/bin/nmcli", str(nmcli)).replace("/usr/bin/systemctl", str(systemctl))
        return self.fake("script", text.removeprefix("#!/bin/sh\n"))

    def calls(self):
        return self.log.read_text().splitlines() if self.log.exists() else []

    def test_only_a_real_ethernet_port_holds_the_hotspot_back(self):
        self.assertEqual(subprocess.run([self.script("wifi-setup-no-ethernet.j2", DEVICES_CABLE)]).returncode, 1)
        self.assertEqual(subprocess.run([self.script("wifi-setup-no-ethernet.j2", DEVICES_NO_CABLE)]).returncode, 0,
                         "a connected veth device is not a cable")
        self.assertEqual(subprocess.run([self.script("wifi-setup-no-ethernet.j2", "enp1s0:ethernet:connected\n")])
                         .returncode, 1)

    def test_a_cable_stops_the_hotspot_and_unplugging_starts_comitup(self):
        script = self.script("wifi-setup-dispatcher.j2", DEVICES_CABLE,
                             active="home-uuid:802-11-wireless\nhs-uuid:802-11-wireless\nwired:802-3-ethernet\n")
        subprocess.run([script, "eth0", "up"], check=True)
        calls = self.calls()
        self.assertIn("systemctl stop comitup.service comitup-web.service", calls)
        self.assertIn("nmcli connection down hs-uuid", calls, "the hotspot goes down")
        self.assertNotIn("nmcli connection down home-uuid", calls, "the home network stays")
        self.assertEqual(calls[-1], "systemctl start mpdrussoundpi-web-proxy.service")
        self.log.unlink()
        subprocess.run([script, "eth0", "down"], check=True)
        self.assertEqual(self.calls(), ["systemctl --no-block start comitup.service"])
        self.log.unlink()
        for device in ("veth511f059", "wlan0", "docker0"):
            subprocess.run([script, device, "up"], check=True)
            subprocess.run([script, device, "down"], check=True)
        self.assertEqual(self.calls(), [], "containers and Wi-Fi changes leave Comitup alone")

    def test_configuration_and_unit_dropin(self):
        self.assertIn("ap_name: <hostname>-setup\n", render("comitup.conf.j2"))
        self.assertIn("web_service: mpdrussoundpi-web-proxy.service\n", render("comitup.conf.j2"))
        self.assertNotIn("ap_password", render("comitup.conf.j2"), "an open hotspot (decided 2026-12-01)")
        dropin = render("comitup-dropin.conf.j2")
        self.assertIn("ExecCondition=/usr/local/lib/mpdrussoundpi-wifi-setup/no-ethernet\n", dropin)
        self.assertIn("SuccessExitStatus=SIGKILL\n", dropin)


class Play(unittest.TestCase):
    def names(self):
        return [task["name"] for task in play()["tasks"]]

    def test_the_configuration_is_written_before_the_package_and_comitup_starts_last(self):
        names = self.names()
        self.assertLess(names.index("Install the Ethernet check and the Comitup configuration before the package"),
                        names.index("Install Comitup without starting it yet"))
        self.assertEqual(names[-1], "Start Comitup (skipped by its condition while a cable is plugged in)")
        self.assertTrue(play()["tasks"][-1]["ansible.builtin.systemd_service"]["no_block"])

    def test_the_package_cannot_start_comitup_and_a_foreign_policy_is_kept(self):
        block = next(task for task in play()["tasks"] if task["name"] == "Install Comitup without starting it yet")
        inner = [task["name"] for task in block["block"]]
        self.assertLess(inner.index("Hold back service starts by packages"), inner.index("Install the Comitup package"))
        self.assertLess(inner.index("Refuse to replace an existing policy-rc.d"),
                        inner.index("Hold back service starts by packages"))
        cleanup = block["always"][0]
        self.assertEqual(cleanup["ansible.builtin.file"], {"path": "/usr/sbin/policy-rc.d", "state": "absent"})
        self.assertIn("not wifi_setup_policy.stat.exists", cleanup["when"])

    def test_scripts_are_root_owned_and_executable(self):
        files = next(task for task in play()["tasks"] if task["name"].startswith("Install the Ethernet check"))
        modes = {item["template"]: item["mode"] for item in files["loop"]}
        self.assertEqual(modes["wifi-setup-no-ethernet.j2"], "0755")
        hook = next(task for task in play()["tasks"] if task["name"].startswith("Install the NetworkManager hook"))
        self.assertEqual((hook["ansible.builtin.template"]["owner"], hook["ansible.builtin.template"]["mode"]),
                         ("root", "0755"), "NetworkManager ignores hooks not owned by root or writable by others")


if __name__ == "__main__":
    unittest.main()
