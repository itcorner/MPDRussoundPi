# Fresh installation acceptance on a spare SD card

Status: **done** (2026-11-28), before the stable tag `v0.9.0`. Result: the
Docker part works from an empty card with manual preparation; no defect in
the released images or the update path, so no further release candidate.

## Goal

So far every acceptance updated an existing installation. The reference Pi was
set up natively years ago and later handed over to Docker, so the path from an
empty Raspberry Pi OS to a working system has never been run end to end with
the current tooling. This test runs it once on a spare SD card in the reference
Pi, with `0.9.0-rc.3`, and records every gap.

**Expected outcome:** a list of gaps, not a clean pass. Two are known already:

- **The native audio stack cannot be installed.** `setup-musicpi.yml` only
  stages a candidate; the old `init,new` activation is disabled until a reviewed
  native activation runner exists
  ([headless playback](../documentation/mpd-headless-deployment.md),
  [playback deployment](../documentation/playback-agent-deployment.md#1-prepare-the-pi-audio-stack)).
- **The first Docker install is manual.** The operator needs a hand-rendered
  Compose baseline, prepared data, configuration and secret directories with
  the right owners, and a valid web configuration
  ([prerequisites](../documentation/container-deployment.md#prerequisites-and-trusted-tooling)).
  Guided setup (I4/G2) is not built yet.

The result decides the release notes of `0.9.0`: what a fresh installation can
and cannot do yet. Only a defect in the released images or the update path
(not a missing install step) would call for another release candidate.

## Safety

- **The current SD card is the rollback.** It is removed, labelled and stored;
  nothing reads or writes it. Putting it back restores the reference Pi exactly.
- **Separate controller files.** The fresh card gets a new SSH host key and a
  new web CA. Use a separate inventory, known-hosts file and target spec under
  `~/.config/russound/fresh/`; never touch `ansible/inventory.yaml`,
  `pi-known_hosts` or `pi-target.json`.
- **The web CA copy on the controller.** `deploy-web-tls.yml` fetches the CA
  to `docker/secrets/musicpi-web-ca.crt`; a fresh card creates a new CA and
  would overwrite the reference Pi's copy. Back it up before, restore it after.
- **Same host name and address.** With the old card offline, `musicpi.local`
  and the DHCP reservation move to the fresh card. Browsers will see a new,
  untrusted certificate; trust the fresh CA only on one test device, or accept
  the warning, and remove it afterwards.
- **Approvals.** Claude may install the base packages on the fresh card
  (user, 2026-11-28); the operator's live approval stays with the user. No
  production data is involved.

## Steps

### 0. Prepare (Claude, no Pi access)

- Back up `docker/secrets/musicpi-web-ca.crt`.
- Create `~/.config/russound/fresh/` (mode 0700) with an inventory for host
  `musicpi-fresh` (same address), an empty known-hosts file, and an evidence
  directory.
- Resolve the selection for `0.9.0-rc.3` (already published).

### 1. New card (user)

- Shut the Pi down, remove the current card, label and store it.
- Flash **Raspberry Pi OS Lite (64-bit), Debian 13 (trixie)** with Raspberry
  Pi Imager: host name `musicpi`, user `musicpi`, SSH with public-key
  authentication only (the controller's key), the same network as before.
- Boot, then read the host key fingerprint on the console or through the
  Imager's first-boot log if possible:
  `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub`. Otherwise accept the key
  on first connection on the trusted LAN and note that in the result.

### 2. Base system (Claude runs, approved by the user on 2026-11-28)

- Packages, matching the reference Pi: Docker CE with the Compose plugin
  (Docker's Debian repository), `git`, `python3-venv`, `caddy`, `nftables`,
  `openssl`, `mpd`, `pipewire`. Record every command; none of this is
  automated today, which is itself a finding.
- Passwordless `sudo -n` for `musicpi` (Imager default), user lingering for
  the audio services.

### 3. Docker part: the scope of `0.9.0` (Claude runs, user approves the deploy)

Follow only the published documentation and record each place where it is
missing, unclear or wrong:

1. `bootstrap-deployment.yml` with `deployment_tools_revision` = rc.3's commit
   `8ac8db961b5acf7f520ede67cfa8ff2583424412`.
2. `deploy-mdns.yml`.
3. `deploy-web-tls.yml -e web_tls_start=true` (new CA; see Safety).
4. Prepare the target: data, config, logs and secrets directories with the
   service UID/GID, the serial group for the USB gateway, the rendered Compose
   baseline JSON (mode 0600, root), and a new web configuration written from
   scratch from the documentation, not copied from the reference Pi (user,
   2026-11-28). Compare it with
   the reference configuration afterwards.
5. Target spec `fresh/target.json` with `gateway: "managed"`,
   `require_controller: true`, `require_playback: false`.
6. `deploy-updater.yml`.
7. **First operator deploy** of `0.9.0-rc.3` (user runs it and approves).

**Checks:** HTTPS with the fresh CA; Status page; the Russound controller
responds through the managed USB gateway (zones switch, volume changes); update
check shows "No release published yet"; the updater's status names
`0.9.0-rc.3`; admin login and password change.

### 4. Audio part (known gap)

- Run `setup-musicpi.yml --tags stage` with the rc.3 commit: staging must work
  on an empty host.
- **Stop there.** Activation has no supported path; using the disabled legacy
  path would test something no user can do. Record the gap with what an
  activation would need (MPD units, PipeWire configuration, supervisor, agent,
  TLS proxy, egress filter, web connection).

### 5. Back to the reference card (user, Claude checks)

- Shut down, put the original card back, boot.
- Restore `docker/secrets/musicpi-web-ca.crt`; check that the stored
  known-hosts file still matches.
- Check: containers `0.9.0-rc.3` healthy, HTTPS with the old CA, audio plays.
- Keep the fresh card as it is for the work towards `1.0.0`.

## Before the 0.9.0 release

- Restart and shut down the Pi from the Status page at any time
  ([Pi system updates, stage 6](general_done_pi-system-updates.md)); requested
  during this test because swapping the card needed SSH.

## Result

### Log (2026-11-28)

1. **Card:** Raspberry Pi OS Lite (64-bit), Debian 13, kernel 6.18.50, 633
   packages; Imager settings: host name and user `musicpi`, Wi-Fi, SSH with
   public-key authentication only, time zone Europe/Vienna. Host key accepted on
   first connection on the home LAN (no monitor), pinned in the separate
   known-hosts file.
2. **Gap: no passwordless sudo.** The current image does not give the first
   user `NOPASSWD`; the tooling needs `sudo -n`. The user added
   `/etc/sudoers.d/010_musicpi-nopasswd` by hand. Neither documented nor
   automated.
3. **Upgrade:** 65 packages were already outdated in the image;
   `apt-get full-upgrade` and a reboot (kernel 6.18.60). `/run/reboot-required`
   was not created although the kernel changed.
4. **Packages (gap: manual):** Docker's apt repository (key fingerprint
   `9DC8 5822 9FC7 DD38 854A E2D8 8D81 803C 0EBF CD88`, deb822 source), then
   `apt-get install --no-install-recommends docker-ce docker-ce-cli
   containerd.io docker-compose-plugin git caddy mpd pipewire` (Docker 29.10.1,
   Compose 5.8.1, Caddy 2.6.2, MPD 0.24.4, PipeWire 1.4.2): 633 → 850 packages.
   `python3-venv`, `nftables`, `openssl`, `curl` were already in the image. The
   system `mpd` service stays inactive. Caddy starts its default site on port 80.
5. **Gap: bootstrap needs `python3-packaging`** (Ansible's pip module); not in
   the Lite image. The failed run left a bare checkout in
   `/opt/mpdrussoundpi-deploy` that blocks a rerun ("refuse implicit
   replacement"); it was moved aside by hand. Bootstrap then passed (tooling
   8ac8db9, venv, control roots).
6. **Gap: `deploy-mdns.yml` and `deploy-web-tls.yml` are bound to
   `hosts: musicpi`.** A second host name cannot run them; the test inventory
   names the host `musicpi` (separate file and known hosts).
7. **Gap: the Caddy package's default site runs after installation;**
   `deploy-web-tls.yml` refuses it (clear message). Disabled with
   `systemctl disable --now caddy`.
8. **Gap: order.** `deploy-web-tls.yml` ends with a check of `/status` through
   the proxy, which needs the running web app: 502 on a new host. The CA
   (fingerprint `B6:8C:5C:…`), certificate and proxy are installed; the play is
   rerun after the first deploy.
9. **Gap: the baseline procedure is missing.** The docs point to a "protected
   target-baseline preparation procedure above" that does not exist. Rendered
   on the Pi with the preview's exact command and environment
   (`compose.dev.yml` + `compose.gateway.yml`, project `russound`, data
   `/srv/russound`, UID/GID 1000, loopback 8000, serial group 20), then the
   documented HTTPS layout and updater socket mount added; installed as
   `/etc/mpdrussoundpi-deploy/russound-compose.json` (root, 0600).
10. **Data and configuration:** `/srv/russound/{config,data,logs}` (1000, 0755),
    `secrets` (0700); configuration written from scratch (one controller, six
    zones and inputs with plain names, no playback), valid by
    `validate_russound_config`. Target spec `fresh/target.json`
    (`require_playback: false`). `deploy-updater.yml` passed; it creates the
    socket directory the baseline mounts, so it runs before the first deploy.
11. **Gap: preflight needs the `docker` group** for the SSH user (not
    documented); added. Ansible's persistent SSH connection kept the old groups
    until it was closed.
12. **Bug: the managed-gateway preflight cannot pass through `deploy-dev.yml`.**
    It needs root for the serial check, but the play sets `become: false`, which
    overrides `--become`. Run directly instead
    (`sudo python3 tool/deployment_preflight.py` in the tooling checkout): passed
    (project absent, listener available, serial unclaimed, 55 GB free).
13. **First operator deploy of `0.9.0-rc.3`: passed** (user approved; web
    `f10e0c14…`, ser2net `694d51b5…`; required checks apply, containers, http,
    backend and playback passed; controller `reported-connected`, playback
    `not-configured`). Both containers healthy. Small finding: the review shows
    `"host": "fixture"` instead of the target host (`tool/deployment_compose.py`,
    `DevelopmentRun(host="fixture")`); cosmetic, but the reviewed scope should
    name the real host.
14. **`deploy-web-tls.yml` rerun: passed** (changed 0); HTTPS with the fresh CA
    verifies, `/` and `/status` return 200.
15. **Checks over HTTPS:** update check `no_release` on Stable, installed
    `0.9.0-rc.3` (8ac8db9); updater idle, `configured: true`, installed
    `0.9.0-rc.3`; Pi system updates ready (0 pending); the controller answers
    through the managed USB gateway (six zones with live power, source and
    volume, six inputs).
16. **Manual SSH needs the separate known-hosts file.** The documented password
    reset (`ssh` then `docker exec … admin_auth set`) failed on the user's
    machine: `~/.ssh/known_hosts` holds the reference card's key for the same
    address. Expected with a card swap; kept intact for the way back and used
    `-o UserKnownHostsFile=~/.config/russound/fresh/known_hosts` instead. For
    the installer: per-host controller files must cover manual SSH as well.
17. **User checks passed:** admin password set over SSH, browser login, password
    change, a zone switched and its volume changed, "No release yet" shown.
18. **Audio staging (step 4): passed on the empty host.** `setup-musicpi.yml
    --tags stage` with revision 8ac8db9: candidate source and venv under
    `~/.local/share/mpdrussoundpi/audio-candidates/8ac8db9…` (0700),
    `activation: not-performed`, `services: untouched`, "operational config not
    present". The system `mpd` stays inactive, no user units exist.
19. **Gap (known): no supported audio activation.** Stopped after staging as
    planned. An activation would need: MPD user units and configuration per
    zone, the PipeWire configuration, the supervisor, the playback agent with
    its TLS proxy and egress filter, the operational audio configuration, and
    the web connection (playback mapping, agent pairing); all under the update
    contract (review, backup, recovery).

20. **Back to the reference card: passed.** The stored host key matches; both
    containers healthy on `0.9.0-rc.3`; HTTPS verifies with the old CA (the
    controller copy was restored from the backup); the six audio user units,
    the playback agent and the updater are active, playback health `ok`, the
    controller connected. The fresh card is kept as it is, with its CA copy
    and controller files in `~/.config/russound/fresh/`.

### Summary

No defect in the released images or the update path: the first operator deploy
of `0.9.0-rc.3` passed on an empty host, and so did every check. The gaps are
all missing or undocumented install steps:

| # | Gap | Step | Concerns |
|---|---|---|---|
| 2 | No passwordless `sudo` in the current image | 2 | prerequisites, installer part 1 |
| 3, 4 | Packages and upgrade are manual; no fixed package list | 2 | installer part 1 |
| 5 | Bootstrap needs `python3-packaging`; a failed run blocks a rerun (**fixed** 2026-11-28: installed by the bootstrap; an unfinished bootstrap resumes with the same revision) | 3.1 | `bootstrap-deployment.yml` |
| 6 | mDNS and HTTPS plays bound to `hosts: musicpi` (**fixed** 2026-11-28: all seven Pi plays run on any single host; the CA copy is per inventory host) | 3.2, 3.3 | playbooks, installer principle "several Pis" |
| 7 | Caddy's default site runs after installation (**fixed** 2026-11-28: an unchanged default site is stopped on start, restored by rollback) | 3.3 | prerequisites, installer part 1 |
| 8 | HTTPS play checks `/status` before the first deploy exists (**fixed** 2026-11-28: accepts the proxy's 502 without a web app and asks for a rerun) | 3.3 | `deploy-web-tls.yml`, `web-ui-https.md` |
| 9 | Referenced baseline procedure does not exist (**fixed** 2026-11-28: written as "Prepare the target baseline") | 3.4 | `container-deployment.md` |
| 11 | Preflight needs the `docker` group | 3.4 | `container-deployment.md` |
| 12 | **Bug:** managed-gateway preflight cannot pass through `deploy-dev.yml` (**fixed** 2026-11-28: the probe task runs as root for serial gateways) | 3.4 | `deploy-dev.yml` |
| 13 | Review names `"host": "fixture"` (**fixed** 2026-11-28: the target's own host name) | 3.7 | `tool/deployment_compose.py` |
| 16 | Manual SSH needs the per-host known-hosts file | 3 | docs, installer |
| 19 | No supported audio activation (known) | 4 | installer part 2 |
| – | The baseline rendered from `compose.dev.yml` enabled debug logging (**fixed** 2026-11-28: `RUSSOUND_DEBUG` is opt-in) | 3.4 | `compose.dev.yml` |

**Fix before `0.9.0`?** None is required: they concern a new installation,
which `0.9.0` does not claim to support, and the bug (12) has a documented
direct alternative. The bug and the "fixture" label (13) are small and can go
into `0.9.1` or `1.0.0`; the docs gaps (8, 9, 11) go with the installer.

**Statement for the `0.9.0` release notes:**

> Accepted for updates of existing installations (Development and Stable
> channels, web update with review, backup and recovery). A new installation
> is possible but manual: the Docker part (web app and USB gateway) was
> installed and accepted from an empty Raspberry Pi OS Lite card with
> hand-prepared packages, Compose baseline, directories and configuration; the
> audio part (MPD, PipeWire, playback agent) has no supported installation yet.
> An installer and a guided first-time setup are planned for `1.0.0`.

**Follow-ups for `1.0.0`** in the [installer idea](general_open_installer.md):
part 1 (setup playbook) covers gaps 2 to 9, 11 and 16; part 2 (native
activation runner) covers 19; guided setup I4/G2 replaces the hand-written
configuration. Gaps 12 and 13 are fixes on their own.
