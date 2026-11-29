# Plan: installer for new installations (target 1.0.0)

Status: **open** (plan written 2026-11-28; idea of the same day). The
[fresh installation acceptance](general_done_fresh-install-acceptance.md)
showed what a new Pi needs; its small gaps (5 to 13) are fixed. What remains is
the installer itself: from an empty Raspberry Pi OS Lite card to a working
system **with audio and playback**, configured in the browser, under the same
review, backup and recovery contract as updates. Decisions D1 to D6 were
confirmed by the user on 2026-11-28 as recommended.

## Progress

| Date | Package | State |
|---|---|---|
| 2026-11-28 | P1: `ansible/playbooks/install-pi.yml` (checks, upgrade with reboot, Docker repository with pinned key fingerprint, fixed package list, system MPD disabled, resumable marker `/var/lib/mpdrussoundpi-install/pending`) | Implemented; refusal verified on the reference Pi (`changed=0`). The full run needs a freshly flashed card: the spare card already carries the manual test installation and is refused too. |
| 2026-11-28 | P2: `tool/deployment_baseline.py` (render from the target spec and a registry selection with a clean environment, both layout additions, checks, install root 0600, never replaces) | Implemented; the real render of the shipped Compose files is accepted by `ComposeDeployment` (contract test). Byte comparison with the fresh card's hand-made baseline follows on the card. |
| 2026-11-28 | P3: `tool/install_host.py` (`init`/`show`: `~/.config/russound/<host>/` with inventory, pinned known hosts, target spec with the reference layout, evidence; host key confirmed on the terminal or imported; never replaces) and `web_tls_ca_copy` for the CA copy | Implemented; an inventory created for the reference Pi (key imported) connects with strict host-key checking and points the CA copy into its folder. |
| 2026-11-28 | P4: `tool/install_pi.py` (one command: resolve the release, minimal web configuration per D6, `install-pi.yml`, bootstrap, mDNS, HTTPS, updater, `install-pi-target.yml`, the first operator deploy approved by the user, HTTPS check, marker removed; reruns skip tooling and deploy when present) and `ansible/playbooks/install-pi-target.yml` (directories, config never overwritten, baseline, preflight; only while the installer marker exists) | Implemented; on the reference Pi the target play refuses without an installer run (`changed=0`) and the read-only state queries work. The complete run is the acceptance on a freshly flashed card. |
| 2026-11-29 | P4 fix: the Pi's tooling comes from the controller checkout's commit (clean `tool/` and `ansible/`, pushed), not from the image's commit. Images are only rebuilt when they change, so the `dev` image can be older than the tooling (found before the first run: `dev` stayed at `b85f1c8` after tooling-only merges). `--channel dev` installs the newest develop build; a dev installation follows the Development channel by itself. | Implemented |
| 2026-11-29 | First run on the fresh card: passwordless sudo now explained before anything needs it (facts gathered without sudo); the image's updates needed a reboot, which the installer now does by itself and continues (installer runs only) | Implemented |
| 2026-11-29 | First run completed (dev `b85f1c8`, tooling `1cdd712`): containers healthy, controller over USB connected, Development channel by itself. The admin password command failed: the SSH user is not in the docker group and `-it` needs `ssh -t`; the installer's message, the README and the login dialog's reset hint now use `ssh -t` and `sudo docker` | Implemented |
| 2026-11-29 | P5: guide [Install a new Raspberry Pi](../documentation/install-new-pi.md), written from the first run; linked from the README | Implemented |

## Goal for 1.0.0

A user with a Raspberry Pi, a supported USB audio device and a Russound
controller on a USB serial adapter can:

1. flash Raspberry Pi OS Lite (64-bit) with the Imager settings from the guide;
2. run **one** installer command from the controller and approve its reviews;
3. open `https://<pi>.local`, trust the CA once, set the admin password and
   configure controllers, rooms, inputs and playback in the browser;
4. hear playback on the configured outputs and control the Russound zones;
5. later update everything from the Status page, as today.

The reference Pi stays installed and updatable throughout; nothing in this plan
reinstalls it.

## Where we start (2026-11-28)

| Area | Today | Gap |
|---|---|---|
| OS and packages | Manual: Docker repository and key, `apt-get install --no-install-recommends …`, `sudo` rule, upgrade and reboot | No fixed package list, no check of the OS |
| Tooling, mDNS, HTTPS, updater | Separate plays; all run on any single host now | Order and inputs spread over the docs |
| Data, baseline, target spec | Documented by hand ("Prepare the target baseline") | Rendered and installed manually; spec written by hand |
| First Docker deploy | Operator `deploy` with an explicit selection | Needs a hand-written web configuration (no empty-config first install, guided setup I4) |
| Audio (MPD, PipeWire, supervisor) | `setup-musicpi.yml --tags stage` only; the old `init,new` activation is disabled | No reviewed activation |
| Playback agent, TLS proxy, egress | Agent: stage only. Proxy and egress: plays that activate | No reviewed agent activation; token and CA reach the web container by hand |
| Web connection to the agent | `RUSSOUND_PLAYBACK_AGENTS` and secrets prepared by hand | Not an accepted layout addition; no first-install path |
| Guided setup | Foundations (load states, revisions, config store); I0 to I7 open | Browser journey not built |

## Decisions (confirmed 2026-11-28)

- **D1. Controller-driven installer (recommended)** rather than a script run on
  the Pi. It reuses the existing Ansible plays, the operator's review and
  approval in the terminal, and keeps evidence and the CA copy on the
  controller. An on-Pi installer (for example from a release archive, no
  controller needed) can follow after 1.0.0 on top of the same steps.
- **D2. New installations follow Stable** (release channels, decision 4): the
  installer resolves `latest` at install time, records Stable, and the Status
  page offers later releases. An explicit version stays possible for tests.
- **D3. Order: part 1, then part 2, with part 3 in parallel.** Part 1 makes the
  fresh card reproducible, which every later test needs. Part 2 is the largest
  and the one users miss most (no audio today). Guided setup can proceed up to
  I3 independently and joins at I4.
- **D4. Audio scope for 1.0.0: the reference hardware profile.** The installer
  writes the seed audio configuration (USB device selector, sinks, three
  outputs) for the supported device class; the user can edit
  `~/.config/mpdrussoundpi/config.json` before activation. Configuring audio
  outputs in the browser is a later step, not part of 1.0.0.
- **D5. Wi-Fi bootstrap stays separate** ([idea](general_idea_wifi-bootstrap.md));
  the guide uses the Imager's network settings.
- **D6. First deploy with an empty web configuration once I4 exists.** Until
  then the installer writes a minimal configuration from inventory values
  (controller count, zone and input names), as the fresh test did by hand.

## Part 1: setup playbook (`install-pi.yml`)

One reviewed entry point that prepares a new Pi and ends with the first
operator deploy. It **refuses a host that already has an installation**
(tooling, deployment state or a recorded project) and never deletes anything;
an interrupted run can be resumed with the same inputs.

Steps, each idempotent and reported:

1. **Checks:** Debian 13 arm64 (Raspberry Pi OS Lite), passwordless `sudo -n`,
   free space, time synchronised, no existing installation.
2. **Packages:** pinned Docker apt repository (key fingerprint checked,
   deb822 source), then a fixed list with `--no-install-recommends`
   (`docker-ce docker-ce-cli containerd.io docker-compose-plugin git caddy
   nftables openssl mpd pipewire python3-venv python3-packaging`); the system
   `mpd` service stays disabled. Full upgrade first; a needed reboot happens
   automatically during an installer run (changed by the user on 2026-11-29 after
   the first run stopped there: a new card has nothing running yet), and the play
   continues once the Pi is back.
3. **Tooling, mDNS, HTTPS, updater:** the existing plays in order
   (`bootstrap-deployment`, `deploy-mdns`, `deploy-web-tls` with start,
   `deploy-updater`), reusing their checks.
4. **Data and baseline:** directories and owners, the web configuration (D6),
   the baseline rendered on the Pi by a new `tool.deployment_baseline` command
   (the documented procedure, with the two layout additions built in), the
   target spec written on the controller.
5. **Preflight and first deploy:** `deploy-dev.yml -e russound_action=preflight`,
   then the operator `deploy` of the selected release (D2); the user approves
   in the terminal. Then the HTTPS play's check through the proxy.

**Per-host controller files:** everything the installer writes on the
controller goes to `~/.config/russound/<host>/` (inventory, known hosts, target
spec, selection, evidence, CA copy), so several Pis never share files. The
host key is pinned on first contact and shown for comparison.

| Package | Content | Done when |
|---|---|---|
| P1 | `install-pi.yml` checks and packages (steps 1 and 2) | Fresh card: packages as listed, nothing else; rerun changes nothing |
| P2 | `tool.deployment_baseline` (render, add layout, install 0600) with tests | Same bytes as the hand procedure on the fresh card |
| P3 | Target spec and per-host controller files | Second inventory host never touches the first one's files |
| P4 | Orchestration of steps 3 to 5, resume after interruption | Fresh card from empty to running web and gateway with one command and one approval |
| P5 | Guide: flashing, Imager settings, the command, trusting the CA, setting the password | A reader without project knowledge completes it |

## Later in part 1: host information without the playback agent

Noted 2026-11-29 after the first installed Pi showed no Host card: the Status
page's host information (network, Wi-Fi signal, CPU, memory, temperature,
power, disk, clock) comes only from the playback agent (`GET /v1/host`). A Pi
without audio, or with a stopped agent, shows none, exactly when it would help.
**H1:** the updater, which runs as a host service on every Docker installation
and already has a socket into the web container, serves the same host data
(reusing the agent's collector) as a fallback; the web prefers the agent's
data when present. Planned after P5 and before part 2, since it also helps
testing part 2 on the fresh Pi.

**H1 implemented (2026-11-29):** the updater's `host` request returns the
collector's cached snapshot; the web polls it every 10 s in the background and
shows it as "This Pi" (`source: updater`) when no agent entry is `ok`. Rollout:
tools upgrade and an updater restart (new code) plus a web image with the card
title; an older updater simply adds no entry.

## Part 2: native activation runner (audio and playback)

The audio side becomes a reviewed native transaction like the Docker one: a
plan the operator approves, an off-host backup of everything it changes,
apply, checks, and an explicit recovery; no automatic rollback. On an empty host
it is a first install; on an installed host an update.

**Scope** (from the retired `init,new` path in `setup-musicpi.yml`, which is
the blueprint, and the agent, proxy and egress plays):

- the audio user's lingering, seat-less device access, the persistent audio
  configuration (`config.json`, seeded per D4, never overwriting calibrated
  gains) and runtime state;
- generated PipeWire configuration and the MPD user units per output
  (`mpd_<id>.service` and config), the meta control and the supervisor;
- the playback agent (from its staged candidate) with its token, the TLS proxy
  and the egress filter;
- the **web connection**: `RUSSOUND_PLAYBACK_AGENTS`, the token and the proxy
  certificate in the web container. This needs a third accepted layout
  addition for updates (exact environment value and the two secret files under
  the existing secrets bind) and is part of the baseline on a first install.

**Contract:** the shared host reservation with the Compose deployment (one
operation at a time); a backup of the user units, audio configuration and
state, agent files and proxy configuration, sent off-host and verified before
anything stops; checks afterwards (units active, each MPD answers on its
loopback port, routes and gains as configured, agent health through the proxy,
the web app's playback health `ok`); recovery restores the backup and the
previous units.

| Package | Content | Done when |
|---|---|---|
| A1 | Review and plan: components, units, files and the interruption | Plan lists exactly what changes; digest-bound approval |
| A2 | Backup and recovery of the native audio files and units | Recovery restores a previous state on a test host byte for byte |
| A3 | Apply: audio stack, MPD units, supervisor (from the staged candidate) | Fresh card: outputs play the seed stations |
| A4 | Agent activation with token, proxy and egress | Agent health `ok` through the proxy; non-public streams blocked |
| A5 | Web connection (layout addition 3, first-install baseline) | Playback page shows the outputs; updates keep the connection |
| A6 | Updates of the audio side through the Status page | A later release updates audio like the images today |

A6 may move after 1.0.0 if the operator path covers audio updates first; that
is decided after A5.

## Part 3: guided setup

The browser journey is planned in
[guided first-time setup](general_open_guided-first-time-setup.md) (I0 to I7).
For 1.0.0 the required parts are **I4** (truthful first install with an absent
configuration, which part 1 then uses, D6), **I5** (the setup journey for
controllers, rooms and inputs, plus the playback mapping for the outputs part
2 installs) and **I6** (results that distinguish saved, active and verified).
I0 to I3 are their prerequisites; I7 is the acceptance.

## Acceptance for 1.0.0

On the spare card, from a freshly flashed image:

- the guide and one installer command lead to a running system with HTTPS,
  the Russound controller over USB and audio playback on all outputs;
- the browser setup configures rooms, inputs and the playback mapping;
- an update to a later release candidate works from the Status page, including
  the audio side if A6 is in;
- the reference Pi is not touched and keeps updating normally.

Intermediate releases (`0.10.x`) can ship parts as they are accepted; each
keeps the reference Pi's update path intact.

## Risks

- **Audio hardware variety.** Only the reference USB device class is tested;
  D4 keeps 1.0.0 to it and says so in the guide.
- **Native recovery is harder than Docker's.** User units and PipeWire state are
  spread over the home directory; A2 comes before A3 for that reason.
- **First-install trust.** The host key is accepted on first contact; the guide
  asks the user to compare it where a monitor is available.
- **Effort.** Part 1 is days; part 2 weeks; part 3 depends on I0 to I3. The plan
  is reviewed after part 1 against the fresh card.
