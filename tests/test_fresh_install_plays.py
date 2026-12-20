"""Playbook fixes from the fresh installation acceptance (docs/plans/general_done_fresh-install-acceptance.md)."""

from pathlib import Path
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
PLAYS = ROOT / "ansible/playbooks"
PI_PLAYS = ("deploy-mdns", "deploy-web-tls", "deploy-wifi-setup", "remove-playback-agent", "setup-musicpi",
            "deploy-playback-agent", "deploy-playback-agent-proxy", "deploy-playback-egress")


def play(name):
    return yaml.safe_load((PLAYS / f"{name}.yml").read_text())[0]


def tasks(value):
    return value.get("pre_tasks", []) + value.get("tasks", [])


def named(value, name):
    return next(task for task in tasks(value) if task.get("name") == name)


class FreshInstallPlayTests(unittest.TestCase):
    def test_pi_plays_run_on_any_single_host(self):
        for name in PI_PLAYS:
            with self.subTest(play=name):
                value = play(name)
                self.assertEqual(value["hosts"], "all")
                check = value["pre_tasks"][0]
                self.assertEqual(check["ansible.builtin.assert"]["that"], ["ansible_play_hosts_all | length == 1"])
                self.assertEqual(check["tags"], "always")
        self.assertNotIn("hosts: musicpi", "".join(path.read_text() for path in PLAYS.glob("*.yml")))

    def test_bootstrap_installs_packaging_and_resumes_only_its_own_revision(self):
        value = play("bootstrap-deployment")
        guard = named(value, "Refuse implicit replacement of existing trusted tooling")["ansible.builtin.assert"]
        condition = " ".join(guard["that"])
        self.assertIn("not deployment_tools_destination.stat.exists or", condition)
        self.assertIn("== deployment_tools_revision", condition)
        names = [task["name"] for task in tasks(value)]
        packaging = names.index("Install the Python packaging module that Ansible's pip module needs")
        marker = names.index("Mark this bootstrap as unfinished until the tooling is complete")
        self.assertLess(packaging, names.index("Create the isolated deployment tooling environment"))
        self.assertLess(marker, names.index("Fetch only the approved tooling commit"))
        self.assertEqual(names[-1], "Mark the bootstrap as complete")
        self.assertIn("--no-install-recommends python3-packaging", named(
            value, "Install the Python packaging module that Ansible's pip module needs")["ansible.builtin.shell"])

    def test_web_tls_handles_the_caddy_default_site_the_first_deploy_and_several_pis(self):
        value = play("deploy-web-tls")
        refusal = named(value, "Refuse to compete with a caddy.service that serves a changed Caddyfile")
        self.assertEqual(refusal["ansible.builtin.assert"]["that"],
                         ["web_tls_caddy_site is skipped or web_tls_caddy_site.stdout == 'default'"])
        stop = named(value, "Stop and disable the package's Caddy default site, which serves nothing of ours")
        self.assertEqual(stop["when"], ["web_tls_start | bool", "web_tls_caddy_site is not skipped"])
        names = [task["name"] for task in tasks(value)]
        self.assertLess(names.index("Stop and disable the package's Caddy default site, which serves nothing of ours"),
                        names.index("Start and enable the web proxy"))
        self.assertIn("Start the package's Caddy default site again", names)
        check = named(value, "Verify the web UI over HTTPS with the CA pinned")["ansible.builtin.uri"]
        self.assertEqual(check["status_code"], "{{ [200] if web_tls_upstream.status | default(-1) == 200 else [502] }}")
        self.assertIs(check["validate_certs"], True)
        fetch = named(value, "Copy only the public CA certificate to the controller")["ansible.builtin.fetch"]
        self.assertEqual(fetch["dest"], "{{ web_tls_ca_copy }}")
        defaults = yaml.safe_load((ROOT / "ansible/roles/deployment_inputs/defaults/web_tls.yml").read_text())
        self.assertTrue(defaults["web_tls_ca_copy"].endswith("/docker/secrets/{{ inventory_hostname }}-web-ca.crt"))


if __name__ == "__main__":
    unittest.main()
