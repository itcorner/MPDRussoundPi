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


PAGES = ROOT / "ansible/files/comitup-web"


def page(name, **values):
    """As comitup-web renders it: Flask's Jinja environment autoescapes .html templates."""
    from jinja2 import DictLoader, Environment as Jinja, select_autoescape
    files = {path.name: path.read_text() for path in PAGES.iterdir()}
    files["_mpdrussoundpi_host.html"] = "musicpi"
    return Jinja(loader=DictLoader(files), autoescape=select_autoescape(["html"]),
                 undefined=StrictUndefined).get_template(name).render(**values)


class Pages(unittest.TestCase):
    """The variables are those comitup-web 1.43 passes (create_app in comitupweb.py)."""

    def test_the_list_offers_each_network_and_a_hidden_one(self):
        html = page("index.html", can_blink=True, points=[
            {"ssid": "Home <5G>", "ssid_encoded": "Home%20%3C5G%3E", "security": "encrypted"},
            {"ssid": "Cafe", "ssid_encoded": "Cafe", "security": "unencrypted"}])
        self.assertIn('href="confirm?ssid=Home%20%3C5G%3E&amp;encrypted=encrypted"', html)
        self.assertIn("Home &lt;5G&gt;", html, "network names are escaped")
        self.assertEqual(html.count('class="lock"'), 1, "a lock only for the network that needs a password")
        self.assertIn('aria-label="needs a password"', html)
        self.assertIn('name="ssid"', html)
        before_list = html.split('<ul class="networks">')[0]
        self.assertNotIn("<input", before_list, "nothing to focus above the list")
        hidden = html.split('<details class="panel hidden-network">')[1].split("</details>")[0]
        self.assertIn('type="text" name="ssid"', hidden, "the hidden-network field waits behind a closed toggle")
        self.assertNotIn("autofocus", html)
        self.assertEqual(html.count('type="text"'), 1)
        self.assertNotIn("blink", html.lower(), "no Locate button (user, 2026-12-01)")
        self.assertNotIn("Comitup", html.replace("comitup-web", ""), "no Comitup branding shown")
        self.assertNotIn("http", html.replace("https://", "").split("<style>")[0] + html.split("</style>")[1],
                         "self-contained: the phone has no Internet")
        empty = page("index.html", can_blink=False, points=[])
        self.assertIn("No networks found yet", empty)

    def test_confirm_asks_for_the_password_only_when_needed(self):
        secured = page("confirm.html", ssid="Home", ssid_encoded="Home", encrypted="encrypted", mode="single",
                       can_blink=False)
        self.assertIn('type="password" name="password"', secured)
        self.assertIn('<form action="/connect" method="POST"', secured)
        self.assertIn('name="ssid" value="Home"', secured)
        self.assertIn("closes and your phone leaves it", secured)
        open_network = page("confirm.html", ssid="Cafe", ssid_encoded="Cafe", encrypted="unencrypted",
                            mode="single", can_blink=False)
        self.assertIn('<input type="hidden" name="password" value="">', open_network)

    def test_connect_names_the_next_step_and_never_the_password(self):
        html = page("connect.html", ssid="Home", password=b"secret-passphrase")
        self.assertIn("https://musicpi.local", html)
        self.assertIn("Connect this phone (or any device) to <strong>Home</strong>", html)
        self.assertNotIn("secret", html)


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

    def test_comitups_pages_are_diverted_before_ours_are_installed(self):
        names = self.names()
        self.assertLess(names.index("Install Comitup without starting it yet"),
                        names.index("Keep Comitup's own setup pages beside ours, also across package updates"))
        self.assertLess(names.index("Keep Comitup's own setup pages beside ours, also across package updates"),
                        names.index("Install the setup pages in the look of the web app"))
        divert = next(task for task in play()["tasks"] if task["name"].startswith("Keep Comitup's own"))
        self.assertEqual(divert["ansible.builtin.command"]["argv"][:4], ["dpkg-divert", "--local", "--rename", "--divert"])
        self.assertEqual(DEFAULTS["wifi_setup_pages"], ["index.html", "confirm.html", "connect.html"])
        self.assertEqual({path.name for path in PAGES.iterdir()},
                         {*DEFAULTS["wifi_setup_pages"], "_mpdrussoundpi_base.html"})

    def test_the_wifi_radio_is_switched_on_before_comitup_starts(self):
        # A card flashed without Wi-Fi settings has the radio off (rc.1 acceptance, 2026-12-02).
        names = self.names()
        switch = "Switch the Wi-Fi radio on (off on a Pi flashed without Wi-Fi settings)"
        self.assertLess(names.index("Read whether the Wi-Fi radio is on"), names.index(switch))
        self.assertLess(names.index(switch), names.index("Enable Comitup"))
        task = next(task for task in play()["tasks"] if task["name"] == switch)
        self.assertEqual(task["ansible.builtin.command"]["argv"], ["/usr/bin/nmcli", "radio", "wifi", "on"])
        self.assertIn("wifi_setup_radio.stdout | trim != 'enabled'", task["when"])

    def test_scripts_are_root_owned_and_executable(self):
        files = next(task for task in play()["tasks"] if task["name"].startswith("Install the Ethernet check"))
        modes = {item["template"]: item["mode"] for item in files["loop"]}
        self.assertEqual(modes["wifi-setup-no-ethernet.j2"], "0755")
        hook = next(task for task in play()["tasks"] if task["name"].startswith("Install the NetworkManager hook"))
        self.assertEqual((hook["ansible.builtin.template"]["owner"], hook["ansible.builtin.template"]["mode"]),
                         ("root", "0755"), "NetworkManager ignores hooks not owned by root or writable by others")


if __name__ == "__main__":
    unittest.main()
