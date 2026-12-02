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
    """As comitup-web renders it: Flask's Jinja environment autoescapes .html templates and
    passes Flask's request (the phone reached the Pi as 10.41.0.1 here)."""
    from types import SimpleNamespace
    from jinja2 import DictLoader, Environment as Jinja, select_autoescape
    files = {path.name: path.read_text() for path in PAGES.iterdir()}
    files["_mpdrussoundpi_host.html"] = "musicpi"
    values.setdefault("request", SimpleNamespace(host="10.41.0.1"))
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

    def test_the_list_page_offers_a_shutdown_behind_a_closed_toggle(self):
        # Decided 2026-12-02: without a network and a cable, the Pi could only be unplugged.
        html = page("index.html", can_blink=False, points=[])
        power = html.split('<details class="panel power">')[1].split("</details>")[0]
        self.assertIn('<form method="post" action="//10.41.0.1:%d/shutdown">' % DEFAULTS["wifi_setup_power_port"], power,
                      "posted to the shutdown service on the hotspot")
        self.assertIn('name="confirm" value="yes"', power)
        self.assertIn("unplugged and plugged in again", power)
        portal = page("index.html", can_blink=False, points=[], request=__import__("types").SimpleNamespace(
            host="captive.apple.com"))
        self.assertIn("//10.41.0.1:%d/shutdown" % DEFAULTS["wifi_setup_power_port"], portal,
                      "the hotspot's fixed address, whatever name the phone's portal used")
        self.assertEqual(DEFAULTS["wifi_setup_pages_for"], "1.43", "10.41.0.1 is Comitup 1.43's hotspot address")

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

    def test_the_shutdown_service_is_installed_and_running(self):
        names = self.names()
        self.assertLess(names.index("Install the shutdown service of the setup page"),
                        names.index("Run the shutdown service (it refuses everything outside the setup hotspot)"))
        unit = render("wifi-setup-power.service.j2")
        self.assertIn(f"--port {DEFAULTS['wifi_setup_power_port']}", unit)
        self.assertIn("NoNewPrivileges=yes", unit)
        self.assertTrue(os.access(ROOT / "ansible/files/wifi-setup/hotspot-power", os.X_OK))

    def test_scripts_are_root_owned_and_executable(self):
        files = next(task for task in play()["tasks"] if task["name"].startswith("Install the Ethernet check"))
        modes = {item["template"]: item["mode"] for item in files["loop"]}
        self.assertEqual(modes["wifi-setup-no-ethernet.j2"], "0755")
        hook = next(task for task in play()["tasks"] if task["name"].startswith("Install the NetworkManager hook"))
        self.assertEqual((hook["ansible.builtin.template"]["owner"], hook["ansible.builtin.template"]["mode"]),
                         ("root", "0755"), "NetworkManager ignores hooks not owned by root or writable by others")


def power_module():
    import importlib.machinery
    import importlib.util
    path = ROOT / "ansible/files/wifi-setup/hotspot-power"
    loader = importlib.machinery.SourceFileLoader("hotspot_power", str(path))
    spec = importlib.util.spec_from_loader("hotspot_power", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def nmcli(active, modes, addresses):
    """A fake nmcli: active connections (UUID:TYPE:DEVICE), each connection's mode, each device's addresses."""
    def run(argv):
        if argv[1:] == ["-t", "-f", "UUID,TYPE,DEVICE", "connection", "show", "--active"]:
            return active
        if argv[1:4] == ["-g", "802-11-wireless.mode", "connection"]:
            return modes.get(argv[-1], "") + "\n"
        if argv[1:4] == ["-g", "IP4.ADDRESS", "device"]:
            return addresses.get(argv[-1], "") + "\n"
        raise AssertionError(argv)
    return run


class HotspotPower(unittest.TestCase):
    """The shutdown service of the setup page (decided 2026-12-02)."""

    def setUp(self):
        self.power = power_module()
        self.hotspot = nmcli("hs-uuid:802-11-wireless:wlan0\neth-uuid:802-3-ethernet:eth0\n",
                             {"hs-uuid": "ap"}, {"wlan0": "10.41.0.1/24"})
        self.joined = nmcli("home-uuid:802-11-wireless:wlan0\n", {"home-uuid": "infrastructure"},
                            {"wlan0": "192.168.1.105/24"})

    def test_only_a_confirmed_request_on_the_hotspot_address_shuts_down(self):
        decide = self.power.decide
        self.assertEqual(self.power.hotspot_addresses(self.hotspot), {"10.41.0.1"})
        self.assertTrue(decide("10.41.0.1", b"confirm=yes", self.hotspot))
        self.assertFalse(decide("10.41.0.1", b"", self.hotspot), "not confirmed")
        self.assertFalse(decide("10.41.0.1", b"confirm=no", self.hotspot))
        self.assertFalse(decide("172.17.0.1", b"confirm=yes", self.hotspot), "reached on another address")
        self.assertFalse(decide("192.168.1.105", b"confirm=yes", self.joined), "joined to a network: no hotspot")
        self.assertEqual(self.power.hotspot_addresses(nmcli("", {}, {})), set())

    def test_the_service_answers_and_powers_off_only_after_its_answer(self):
        import http.client
        import threading
        from http.server import ThreadingHTTPServer
        calls = []

        class Handler(self.power.Handler):
            poweroff = staticmethod(lambda: calls.append("poweroff"))
            runner = staticmethod(nmcli("hs:802-11-wireless:wlan0\n", {"hs": "ap"}, {"wlan0": "127.0.0.1/8"}))

        self.power.POWEROFF_DELAY_SECONDS = 0.05
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        def post(path, body):
            connection = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)
            connection.request("POST", path, body, {"Content-Type": "application/x-www-form-urlencoded"})
            response = connection.getresponse()
            return response.status, response.read().decode()

        self.assertEqual(post("/shutdown", "confirm=no")[0], 403)
        self.assertEqual(post("/other", "confirm=yes")[0], 404)
        self.assertEqual(calls, [])
        status, text = post("/shutdown", "confirm=yes")
        self.assertEqual(status, 200)
        self.assertIn("green light on the Pi has stopped flickering", text)
        deadline = __import__("time").monotonic() + 5
        while not calls and __import__("time").monotonic() < deadline:
            __import__("time").sleep(0.01)
        self.assertEqual(calls, ["poweroff"])


if __name__ == "__main__":
    unittest.main()
