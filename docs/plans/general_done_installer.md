# Plan: installer for new installations (target 1.0.0)

Status: **done** (2026-12-20): the [acceptance for 1.0.0](#acceptance-for-100) passed with
`1.0.0-rc.5` and `1.0.0-rc.6` on freshly flashed cards ([release plan](./general_open_release-1-0-0.md),
steps 3 and 4), and `v1.0.0` is released. What is left is in the
[follow-ups after 1.0.0](./general_new_follow-ups-after-1-0-0.md).

Earlier status (2026-12-01): parts 1 to 3 are implemented and passed two pre-flight
installations on a freshly flashed card with `--channel dev` (2026-11-29 and
2026-11-30); what remains is the [acceptance for 1.0.0](#acceptance-for-100) from a
release candidate. Plan written 2026-11-28 (idea of the same day). The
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
| 2026-11-29 | A2a: `tool/deployment_audio.py`: the exact inventory of an audio activation (from the generators and plays), a read-only snapshot (facts and hashes, ownership markers, user and system unit states), refusal reasons, the absence list and the previously active units | Implemented; on the fresh Pi the snapshot reads as a clean first install (20 paths absent, no problems) |
| 2026-11-29 | A2b: `FileBackup.capture` takes per-source owners; `deployment_audio.capture_backup` backs up every existing managed path in one backup (audio user's files with its UID, system files as root) only while MPD, its controls and the agent are stopped, and records the sources, the absence list and the previously active units | Implemented; checked for real on the fresh Pi in a throwaway tree under `/tmp` (two owners, as root, Linux xattrs): capture and verification pass. Restoring such a backup is A2c's job and is checked there. |
| 2026-11-29 | A2c: `deployment_audio.recover` (stop every managed unit, restore the backup into a private staging tree, move the current files aside to `<name>.failed-<recovery>` and rename the backed-up copies into place, move aside what the activation created, reload the managers, start the units that ran before and check them; nothing deleted, nothing retried) and `recovery_record` (also for a first install without a backup) | Implemented; checked for real on the fresh Pi in a throwaway tree with both owners (systemctl replaced): the changed user unit and proxy unit came back identical in content, owner and mode, the created file was moved aside, the previously active unit started again. After a recovery, a moved-aside `50-egress.conf.failed-…` makes the ownership check refuse the next activation until it is inspected and removed, on purpose. |

| 2026-11-29 | A1 and A3: operator actions `audio-deploy` and `audio-recover` (target side `deployment_audio.AudioDeployment` and `audio_recover`). Preflight (tooling at the revision, configuration valid, ownership markers, distribution MPD inactive, PipeWire enabled for users, MPD ports free, backup space); a review bound to the snapshot, the units and their enablement; the candidate staged from the tooling commit as the audio user; the host reservation; MPD, its controls and the agent stopped; the backup sent off-host and verified; then lingering, the seed configuration (reference profile, only when absent), `audio-setup`, `mpd-setup`, `mpd-supervisor --initialize`, the meta control, MPD restarted, `mpd-supervisor --once` (routes and gains) and the supervisor; checks: every unit active and each MPD answering on its port. The same revision and configuration only check. `install_host` writes `audio.json`; guide section 7. | Implemented; tested with a simulated Pi (first install, unchanged, failed update recovered from the backup, failure before the backup recovered without one, refusals). On the fresh Pi: the clone as the audio user needs the tooling's own `tool/tooling-safe.gitconfig` (git 2.47 ignores `-c safe.directory` for another user's repository). The first real activation is the next step. |

Adjustments to the A1/A2 design found while building A1 and A3:

- **Enablement:** `mpd-setup` and the transaction enable the meta control and the
  supervisor (symlinks in `default.target.wants`). The snapshot records
  `is-enabled`; a recovery disables what the activation enabled (before moving the
  unit files aside) and enables what was enabled before.
- **The backup describes itself:** the recovery record, the specification and the
  review are backed up with the files (`audio-record`), so a first install also
  has an off-host backup and `audio-recover` needs only the backup and its
  identity.
- **Recovery without a backup** is allowed only when the transaction stopped
  before its backup boundary (no file changed): it starts the units that ran.
- **The playback agent**, if it ran, is stopped for the backup and started again
  after the supervisor; it stays otherwise untouched until A4.
- **A failed staging** (for example no network for `pip`) happens before the
  reservation and before anything stops; the partial candidate is moved aside to
  `<revision>.failed-<operation>` because a venv cannot be moved into place later.
- **Prerequisites stay in the setup:** group `audio`, the distribution MPD
  disabled and PipeWire enabled for users come from `install-pi.yml`; the
  transaction checks them and names the playbook.

Open after A1 and A3: the installer runs `audio-deploy` itself (with A5);
rolling back a committed audio deployment (recovery covers a failed one).

| Date | Package | State |
|---|---|---|
| 2026-11-29 | A1–A3 accepted on the fresh card: first `audio-deploy` (all checks passed, the outputs play the seed stations); then the recovery proof: a real update (changed output label) with the USB sound device unplugged failed after the backup reached the controller, and `audio-recover` restored the 12 backed-up files, moved the regenerated ones aside, enabled and started what ran before and released the reservation (committed state still the first install). The moved-aside files were removed afterwards. | Accepted |
| 2026-11-29 | A4: with an audio specification of schema 2 (`agent`: ID and proxy address; `web`: project, secrets directory and IDs; written by `install_host`) the same transaction installs the egress filter before MPD starts (root-owned filter package, slice, drop-ins, system unit with the resolvers from `/etc/resolv.conf`), the agent (token created once and kept, unit with operations and TuneIn, from the audio candidate's venv, now with the agent dependencies) and its TLS proxy (certificate created once on the Pi for the proxy address and checked like the play did, Caddyfile validated before it is installed, allowed sources: the web container's Docker networks and the Pi itself), and copies the token and the public certificate into the web app's secrets folder. Checks add the agent's health through the proxy (token and pinned certificate), the nftables table and every MPD inside `mpdstreams.slice`. The snapshot and recovery now also record and restore the enablement of the agent, proxy and egress units. | Implemented; tested with the simulated Pi (first install with the agent, unchanged run keeps token and certificate, failed first install recovered without leftovers, refusals); on the fresh Pi the generated Caddyfile passes `caddy validate`, the units pass `systemd-analyze verify` and the certificate checks behave as in the play. The real activation follows the merge. |
| 2026-11-29 | A5: the playback connection is the third named layout addition (`deployment_compose.layout_changes`): the web service's `RUSSOUND_PLAYBACK_AGENTS` from empty to exactly one agent behind its proxy (`https://<IPv4>:8443`, token and certificate under `/run/secrets`), nothing else changed; changing or removing it is refused. `tool.deployment_playback_connect` (on the Pi) writes the connected Compose input beside the current one and checks the secrets with the runtime validation; `tool.connect_playback` (controller) runs it, points `target.json` to it with `require_playback` (old copy kept), reinstalls the updater's specification and starts the reviewed deploy with the running images. Fixed on the way: with the same images the operator took the "unchanged pin" path and would have skipped a layout addition. | Implemented; tested (layout rules, target and controller steps, rerun, operator gate). On the fresh Pi the real Compose input plus the agent is exactly this addition (read-only check). The real connection follows the A4 activation. |
| 2026-11-29 | A4 and A5 accepted on the fresh card. The first `audio-deploy` with the agent failed only its own health check: it expected `status: ok`, the agent answers `alive` (agent and proxy worked, HTTP 200 through the proxy); fixed in #177 with a test against the real agent's answer. `audio-recover` restored the A3 state (agent, proxy and egress moved aside, their units disabled), the moved-aside files were removed, and the rerun passed all checks. The output label left over from the recovery proof was restored from the copy taken before it, followed by an update. `tool.connect_playback` connected the web app; the Playback page shows the three outputs. Plain URL stations (radio 88.6) have no logo by design ([idea](general_idea_url-station-logos.md)). | Accepted |
| 2026-11-29 | A6a: `tool/update_parts.py` finds the target commit with `git ls-remote` (Stable: the peeled tag `v<version>`; Development: `develop`) and compares each part's git tree IDs between the installed and the target commit in an updater-owned cache repository (`/var/lib/mpdrussoundpi-updater/source.git`, only the needed commits, `--depth=1 --filter=blob:none`). The updater's `parts_check` runs it in the background and `status` reports `parts`; `capabilities` lists the supported operations and steps (`images` until A6b and A6c add theirs). A part shows the installed release number only when its commit is that release's tag commit, otherwise its short commit. | Implemented; on the Mac `v0.9.1` resolves to its tag commit and the docs-only merge #178 compares as unchanged for both parts; on the fresh Pi as root (tooling and audio at `556e409`, develop at `4453f86`) both parts are unchanged, 2.3 s, cache 656 KB. |
| 2026-11-29 | A6b: `tool/tooling_update.py` runs the steps of `upgrade-deployment.yml` and `restore-deployment-tools.yml` without Ansible (which would run from the directory the update swaps away): the guarded switch script from a private copy, a fresh clone of exactly the target commit, a new venv, `pip check` and the operator's `--help`, verify and release; reconcile on failure, prune after success. The updater's `tooling_review` (offered only when a part moves the tooling commit) and `tooling_restore` use the existing review window, `approve` and `cancel`; afterwards the updater restarts itself (`systemd-run --on-active=3`). After a restore the same target cannot be installed again until its kept checkout is pruned (as with the CLI play). | Implemented; on the fresh Pi as root the real steps updated the tooling `556e409` → `f1c9013` (this branch) in 33 s and restored it in 4 s, state clean afterwards. The update through the updater's socket follows once A6a–A6c are merged. |
| 2026-11-29 | A6c: the updater's `audio_review` and `audio_restore` run `audio-deploy` and `audio-recover` over the same local pipes as image updates, so the backup is received and verified in the updater's evidence on this Pi; the review summary names the changing components, the outputs, the interruption and what is kept. An unchanged audio side (`verify-unchanged`) is approved without asking (Q7). A failure before the backup boundary offers a restore without a backup (starts what ran). `deploy-updater.yml` installs `audio.json` when `updater_audio_spec` is given and names it in `updater.json`; `connect_playback` passes it; `capabilities` lists `audio` only then. | Implemented; tested with a simulated transaction. The real run through the socket follows with the A6 acceptance after the merges. |
| 2026-11-29 | A6d: the System page's guided update card (as the mock-up): the parts with installed and available versions and what each means, the three steps with their state, and the next step's button (step 1 tooling, step 2 audio when it changed; the web app update waits until both are done); after each finished step the page asks the updater to compare again. Reviews for the tooling and audio steps and their restores; a failed audio step restores through `audio-restore`. Every review (also the image update, restores and the Pi system actions) is confirmed with a checkbox and the Confirm button; the typed word is gone, and an unticked box never approves. Web: `capabilities` (an older updater: images only), the new routes, the sanitized `parts`, `tooling`, `step_text` and part reviews; `web/API.md`. | Implemented; JS and web tests. The acceptance (a development update of the fresh Pi in all three steps from the browser) follows the merges. |
| 2026-11-29 | The installer activates audio and connects the playback page itself: `install_pi` steps 9 (`audio-deploy`, you approve it) and 10 (`tool.connect_playback`, you approve its deploy), each skipped when the Pi already has it; the updater gets `audio.json` from the start, so audio updates work from the System page; a folder without `audio.json` gets one; an audio-only specification (DNS address) skips the connection; `--no-audio` skips both. Guide: steps 9 and 10 with what to check, sections 7 and 8 for older installations and recovery. | Implemented; installer tests. The real run is the 1.0.0 acceptance on a freshly flashed card. |
| 2026-11-29 | Guided setup I4 (part 3): the first install runs without a web configuration. Compose preflight, review scope (`configuration: absent …`) and runtime checks accept its absence; `install_pi` writes no minimal configuration (D6 done, `--zones`/`--inputs` removed) and installs one from the host folder only when present. | Implemented; tests. Accepted with the 1.0.0 run on a freshly flashed card. |
| 2026-11-29 | Guided setup I5 (step-by-step setup on the configuration page, #194) and I6 (results after saving, #196); with I4 the guided setup for 1.0.0 is complete. The tooling update to 73df2ee from the System page left `/opt/mpdrussoundpi-deploy` readable without a manual `chmod` (umask fix #190 confirmed). | Implemented; checked in headless Chrome against a local server. On the Pi with a real controller and agent: to do. |
| 2026-11-30 | Fresh-card pre-flight with `--channel dev` (develop 385b598) passed. On the owner's request the three deploy steps of a first installation approve themselves when the review is exactly as expected (`deployment_operator --expect`, `install_pi` expectations: the selected images, no adoption or other layout change; the first audio activation that only creates; the named playback connection); `--review` asks for each, updates always ask. The install guide's intro no longer says audio is missing. | Implemented; tests with the real reviews of the pre-flight. To repeat on the test card. |

## Goal for 1.0.0

A user with a Raspberry Pi, a supported USB audio device and a Russound
controller on a USB serial adapter can:

1. flash Raspberry Pi OS Lite (64-bit) with the Imager settings from the guide;
2. run **one** installer command from the controller and approve its reviews;
3. open `https://<pi>.local`, trust the CA once, set the admin password and
   configure controllers, rooms, inputs and playback in the browser;
4. hear playback on the configured outputs and control the Russound zones;
5. later update everything from the System page, as today.

The reference Pi stays installed and updatable throughout; nothing in this plan
reinstalls it.

## Where we start (2026-11-28)

| Area | Today | Gap |
|---|---|---|
| OS and packages | Manual: Docker repository and key, `apt-get install --no-install-recommends …`, `sudo` rule, upgrade and reboot | No fixed package list, no check of the OS |
| Tooling, mDNS, HTTPS, updater | Separate plays; all run on any single host now | Order and inputs spread over the docs |
| Data, baseline, target spec | Documented by hand ("Prepare the target baseline") | Rendered and installed manually; spec written by hand |
| First Docker deploy | Operator `deploy` with an explicit selection | Runs without a web configuration since I4 (2026-11-29); the browser opens the setup |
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
- **D5. Wi-Fi bootstrap stays separate** ([idea](general_done_wifi-bootstrap.md));
  the guide uses the Imager's network settings.
- **D6. First deploy with an empty web configuration once I4 exists.** Until
  then the installer writes a minimal configuration from inventory values
  (controller count, zone and input names), as the fresh test did by hand.
  **Done 2026-11-29:** the installer writes no configuration any more (`--zones`
  and `--inputs` are gone); a `russound_config.json` in the host folder is
  installed when present, an existing one on the Pi is kept.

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
   nftables openssl mpd mpc pipewire pipewire-pulse wireplumber pulseaudio-utils
   ffmpeg python3-venv python3-packaging`; the audio packages added for part 2, Q3); the system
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
| A6 | Updates of the audio side through the System page | A later release updates audio like the images today |

A6 is part of 1.0.0, together with tooling updates from the System page (decided
2026-11-29): without them only a controller with the operator can update audio.
Design below.

### Design of A1 and A2 (draft for review, 2026-11-29)

Basis: the retired `init,new` path in `setup-musicpi.yml` (what an activation
does), the agent, proxy and egress plays, the native web transaction
(`tool/deployment_native.py`: reservation, quiescence, `FileBackup.capture`,
off-host verification, apply, checks, finalize, explicit recovery) and the
ownership markers of the generated audio files
([headless MPD](../documentation/mpd-headless-deployment.md#removing-managed-audio-configuration)).

#### What an activation touches

| Component | Where | Today |
|---|---|---|
| Packages `mpc`, `pipewire-pulse`, `wireplumber`, `pulseaudio-utils`, `ffmpeg` | apt | Installed by the retired path; **missing from `install-pi.yml`** |
| Audio user | group `audio`, `/var/lib/systemd/linger/<user>`, the user manager | Retired path |
| Audio code | `~/.local/share/mpdrussoundpi/audio-candidates/<rev>` (source and venv, immutable) | `setup-musicpi.yml --tags stage` |
| Audio configuration | `~/.config/mpdrussoundpi/config.json` (seeded once, never overwritten), `~/.local/state/mpdrussoundpi/playback.json` (agent-owned) | Retired path |
| PipeWire and WirePlumber fragments | generated by `audio-setup --install` under `~/.config/pipewire` and `~/.config/wireplumber`, with ownership headers | Retired path |
| MPD | `~/.config/mpd/mpd_<id>.conf`; user units `mpd_<id>.service`, `mpd_meta_control.service`, `mpd_playback_supervisor.service` in `~/.config/systemd/user` (markers) | Retired path (`mpd-setup --install`) |
| Playback agent | candidate in `~/.local/share/mpdrussoundpi/agent-candidates/<rev>`, active `~/.local/share/mpdrussoundpi-agent`, token in `~/.config/mpdrussoundpi-agent`, operation database in `~/.local/state/mpdrussoundpi-agent`, a user unit | Stage only |
| TLS proxy for the agent | `/etc/caddy/certs` (certificate and key), its Caddyfile and system unit, `/var/lib/caddy/playback-agent` | `deploy-playback-agent-proxy.yml` activates |
| Egress filter | nftables files and a `50-egress.conf` drop-in per MPD unit (markers) | `deploy-playback-egress.yml` activates |
| Web connection | token and proxy certificate in `<data_dir>/secrets`, `RUSSOUND_PLAYBACK_AGENTS` in the web service | By hand |

#### A1: one reviewed audio transaction

- **New operator action `audio-deploy`** (target side `tool/deployment_audio.py`)
  over the same SSH channel, approval, progress lines and evidence as the
  Docker deploy. It uses the host-wide reservation, so it never overlaps an
  image or system update, and records its own deployment (`<deployment>-audio`)
  in the state store, with `begin`, `advance` and `finalize` like the others.
- **Inputs:** an audio specification in the Pi's folder, written by
  `install_host`: audio user, path of the audio configuration (seed for a first
  install), agent ID and port, proxy name and allowed sources (the web
  container's network on the same Pi), operations and TuneIn switches. **Code:**
  the trusted tooling commit (Q1), staged into the candidate directories by the
  transaction itself when absent; staged candidates are immutable and kept.
- **Preflight (read-only):**
  - the audio user, linger and the audio device the configuration selects;
  - free MPD ports, agent port and proxy port;
  - Caddy and `nft` present;
  - every existing generated file carries the MPDRussoundPi ownership marker,
    so unowned or legacy files refuse with the documented migration;
  - no other operation running.
- **Plan** (digest-bound like the Docker review):
  - `kind: audio-activation-review`, `host`, `operation`, mode `first-install`
    or `update`, the audio and agent revisions;
  - per component: `create`, `replace` or `unchanged`, with the files (paths
    only) and the units it starts or restarts;
  - the interruption: "playback on all outputs stops for about one to two
    minutes; Russound control and the web app keep running";
  - the backup size, `offhost_backup_required: true`, `automatic_rollback: false`.

  The digest also covers the current files' hashes: anything that changes
  between review and apply refuses.
- **Apply** (after the backup, A2): user setup, `audio-setup --install`,
  `mpd-setup --install`, `mpd-supervisor --initialize`, agent activation with a
  new token if none exists, proxy and egress, then start the units the plan
  names.
- **Checks:**
  - every unit active;
  - each MPD answers on its loopback port;
  - routes and gains as configured (`mpdctrl --check-route`);
  - agent health through the proxy;
  - non-public stream destinations blocked.

  Failure reports what did not come back and never repairs or rolls back by
  itself.
- **Web connection (A5):** a third accepted layout addition (the exact
  `RUSSOUND_PLAYBACK_AGENTS` value and the two secret files under the existing
  secrets bind) applied by an ordinary Docker update, which the installer runs
  right after a successful audio transaction (Q2).

#### A2: backup and recovery

- **Backup before anything stops for good:**
  - the transaction stops the writers first (supervisor, agent, MPD units) and
    checks they are quiet;
  - then `FileBackup.capture` takes named roots: the audio configuration and
    state, `~/.config/mpd`, the managed user units and drop-ins, the managed
    PipeWire and WirePlumber fragments, the agent's active directory, token and
    database, and the proxy and egress files under `/etc`;
  - before the stop it records which units were active and which files did not
    exist.

  Candidates are not copied: they are immutable and stay. The backup goes
  off-host to the Pi's folder and is verified there before apply, exactly like
  the Docker backup.
- **Recovery action `audio-recover`** (reviewed and approved like a deploy;
  never automatic):
  - restores the backed-up files byte for byte, with owners and modes;
  - removes only files the activation created (from the recorded absence list);
  - reloads the user and system managers and starts the units that were active
    before;
  - checks that they are back (units, MPD ports, agent health).

  On a first install the "previous state" is absence, so recovery cleanly
  removes a failed first activation.
- **Order of proof:**
  1. On the fresh card: a first install, a deliberately failed update (an
     injected failing check), then `audio-recover` back to the previous state.
  2. Only then an update of the reference Pi, after a read-only inspection of
     its audio files: markers present, units unmodified.

#### Questions for the user (confirmed as recommended, 2026-11-29)

- **Q1. Audio and agent code from the tooling commit (recommended)**, so one
  commit describes everything on the Pi (as the installer already does for the
  tooling), instead of separately chosen audio and agent revisions.
- **Q2. A separate audio transaction, then a Docker update for the web
  connection (recommended)**, instead of one combined transaction: each keeps
  its own backup and recovery, and a failed audio step never touches the
  running web app.
- **Q3. The packages** (`mpc`, `pipewire-pulse`, `wireplumber`,
  `pulseaudio-utils`, `ffmpeg`) **join `install-pi.yml`**: packages have no
  undo, so they belong to the setup, not to the reviewed transaction. The
  reference Pi has them already.
- **Q4. The reference Pi's audio** is inspected read-only when its card is back
  in, before it ever gets an `audio-deploy`; if its files lack the markers, the
  documented migration comes first.

### Design of A6: updates of the audio side from the System page (confirmed 2026-11-29)

**Why:** today an audio update needs the controller: `upgrade-deployment.yml`
for the tooling, then `audio-deploy` with the backup sent to the controller.
The audio code comes from the tooling commit (Q1), so a new release can only
bring new audio code together with new tooling. A user without the controller
setup can update the images from the System page, but never the tooling or the
audio side.

**Goal:** one guided update per release on the System page, in three steps,
each with its own review, approval, backup and restore, as today:

1. **Tooling** (`/opt/mpdrussoundpi-deploy`) to the release's commit;
2. **audio side** with the new tooling's `AudioDeployment`; when neither the
   code nor the configuration changed, it only checks (no interruption);
3. **images** as today.

Packages (system updates) stay separate.

#### Part versions: only real changes start a step

Each part has its own version, and a part counts as changed only when its own
files change between the installed commit and the target commit:

| Part | Its files | Never counted |
|---|---|---|
| Tooling | `tool/`, `ansible/`, `compose.dev.yml`, `compose.gateway.yml`, the tooling's requirement files | `tests/`, `docs/`, `.github/`, README and other repository files |
| Audio and playback | `mpdrussoundpi/` with its requirement files, `pyproject.toml` | as above |
| Web app and gateway | the images (by digest, as today) | |

- The Pi compares git's tree IDs of those paths (`git rev-parse <commit>:<path>`),
  so a release that only touches tests, docs or housekeeping offers no tooling or
  audio step.
- **Shown version:** on Stable the release in which the part last changed (an
  untouched part keeps "1.0.0 · unchanged" in a 1.0.1 release); on Development
  the short commit that last changed its paths.
- The audio code comes from the tooling commit (Q1): when only audio changed,
  the tooling commit still moves, and step 1's review says "the tooling itself
  is unchanged".

#### Release identity of the tooling

- **Stable:** the commit the release tag `vX.Y.Z` names, read from GitHub
  (as the bootstrap and `upgrade-deployment.yml` already fetch). The image
  revision cannot be used: images are only rebuilt when they change.
- **Development:** the head of `develop` when the check runs.
- The check shows "tooling up to date" when the installed commit is the
  target; otherwise the guided update starts with step 1.

#### Step 1: tooling update by the updater

- New updater operations `tooling_review`, `tooling_approve`,
  `tooling_cancel` and `tooling_restore` (same pattern as the image operations).
- **Apply:** the updater runs the existing `upgrade-deployment.yml` locally
  (`ansible_connection=local`, like the Compose apply). This is one code path:
  reservation, staged checkout, verification, atomic exchange, pruning
  (previous two kept).
- **Review:** current and target commit, release notes link, "no service is
  interrupted; the updater restarts".
- **Restore:** exchange back to the retained previous checkout
  (`deployment_tool_upgrade`), reviewed and approved like the others.
- **Updater restart:** after a verified switch the updater asks systemd for a
  delayed restart of itself (`systemd-run --on-active=3 systemctl restart
  mpdrussoundpi-updater`) and reports `restarting`; the page reconnects and
  continues with step 2.

#### Step 2: audio update by the updater

- New operations `audio_review`, `audio_approve`, `audio_cancel` and
  `audio_restore`. The updater runs the audio transaction in a root child
  process, exactly as it runs the image transaction (the operator's `serve`
  over pipes instead of SSH).
- **Backup kept on the Pi**, like image updates (decision 3 of the
  user-triggered updates: not disaster recovery). The operator path from the
  controller keeps the off-host backup.
- **Specification:** `deploy-updater.yml` installs `audio.json` next to the
  updater's `target.json`; without it the step is skipped ("audio not
  activated").
- **Review summary for the page:**
  - what changes, as components (audio stack, MPD units, agent, proxy,
    egress), not every file path;
  - the interruption;
  - "configuration, calibrated gains, token and certificate are kept";
  - the full plan stays in the evidence.
- **Restore:** `audio_recover` with that backup; the page offers it after a
  failure, with its own approval.

#### Approval on the page

Every review (all three steps, every restore, and the existing image update
and restore) ends with a checkbox ("I have read this review. Update … now.")
and a Confirm button that stays disabled until the box is ticked; the typed
confirmation word goes away. Reviews still expire after their window, so an old
tab cannot approve. Mock-up (states, wording, layout):
[Guided update mock-up](https://claude.ai/artifact/89wEVt7zZj3egKEKF8J26j).

#### Step 3 and the System page

- **Step 3:** the image update as today.
- **The page:** one card "Update to 1.0.1" with the three steps and their
  state (up to date, review, running, done, failed). Each review appears
  after the previous step finished; the progress lines are the ones the
  operator prints.
- **On failure:** the guided update stops at that step. Later steps are not
  offered; the step's Restore button and its reason are shown. Nothing rolls
  back by itself.
- **First update after this lands:** the web image contains the new card, so
  a Pi still on an older web image first updates its images as today (the
  old card); from then on the guided update works. The web app asks the
  updater for its `capabilities` and shows only the steps it supports.

#### Questions for the user (confirmed as recommended, 2026-11-29)

- **Q5. One approval per step (recommended):** each step's review can only be
  computed after the previous one (step 2 runs the new tooling's code), so a
  single approval would cover changes nobody has seen. The page guides from
  one step to the next.
- **Q6. Audio backup on the Pi for Status-page updates (recommended),** like
  the image updates; the controller path keeps its off-host backup.
- **Q7. An unchanged audio side is checked without asking (recommended):**
  nothing changes or stops, so there is nothing to approve; a failed check
  stops the guided update and is shown.
- **Q8. Tooling target:** the release tag's commit on Stable, the head of
  `develop` on Development (recommended).

#### Packages

| Package | Content | Done when |
|---|---|---|
| A6a | Release identity of the tooling, part versions from tree IDs; updater `capabilities` | The check names the target commit and which parts changed, for both channels |
| A6b | Tooling update and restore by the updater, its self-restart | The fresh Pi updates and restores its tooling from the updater's socket |
| A6c | Audio update and restore by the updater, backup on the Pi, `audio.json` installed | The fresh Pi updates and restores audio from the socket |
| A6d | System page: the guided update card; checkbox approval for every review | A development update on the fresh Pi runs all three steps from the browser |
| A6e | Guide and acceptance | A release candidate updates the fresh Pi from the System page alone |

## Part 3: guided setup

The browser journey is planned in
[guided first-time setup](general_done_guided-first-time-setup.md) (I0 to I7).
For 1.0.0 the required parts are **I4** (truthful first install with an absent
configuration, which part 1 then uses, D6), **I5** (the setup journey for
controllers, rooms and inputs, plus the playback mapping for the outputs part
2 installs) and **I6** (results that distinguish saved, active and verified).
I0 to I3 are their prerequisites; I7 is the acceptance. **I4, I5 and I6 are
done (2026-11-29)**; I2 is deferred and the wizard uses the existing save path.

## Acceptance for 1.0.0

On the spare card, from a freshly flashed image:

- the guide and one installer command lead to a running system with HTTPS,
  the Russound controller over USB and audio playback on all outputs;
- the browser setup configures rooms, inputs and the playback mapping;
- updates work from the System page in all three steps (tooling, audio, web
  app). Release candidates are not a channel ([release channels, decision
  3](general_done_release-channels.md#decisions-confirmed-by-the-user-on-2026-11-27)): a Pi installed with
  `--version 1.0.0-rc.1` is never offered a later candidate, so the update is
  checked through the channels instead (decided 2026-12-01):
  1. on Stable the candidate is up to date (`0.9.1` is older and never
     offered);
  2. after at least one merge to `develop` since the candidate, stable →
     development offers that newer development build; it installs in all
     steps, each review showing what is new;
  3. development → stable waits for a release that contains the installed
     build (moved from the release channels plan, stage 5);
  4. that build is tagged as the next candidate (`v1.0.0-rc.2`, the same
     commit) and the release is made from it, so `v1.0.0` contains the
     installed build: the System page offers `1.0.0` and it installs;
- delivery to another network (the use case behind the
  [Wi-Fi bootstrap](general_done_wifi-bootstrap.md) and
  [network relocation](general_done_network-relocation.md), added 2026-12-01):
  with the cable unplugged and no known Wi-Fi in reach the open hotspot
  `musicpi-setup` appears, the phone opens our setup page (the list at the top),
  the Pi joins the chosen network, `https://musicpi.local` works there and radio
  plays (DNS of that network); with a cable plugged in no hotspot appears;
- pulling the cable while music plays over it: playback continues over Wi-Fi
  within seconds (the watchdog's network-change check), and plugging it in
  again does not interrupt it;
- the reference Pi is not touched and keeps updating normally.

Intermediate releases (`0.10.x`) can ship parts as they are accepted; each
keeps the reference Pi's update path intact.

Result (2026-12-19 and 2026-12-20, [release plan log](./general_open_release-1-0-0.md#log)): passed on
three freshly flashed cards with `1.0.0-rc.5` and `1.0.0-rc.6`: all 12 installer
steps without failures in about 12 minutes, the guided setup (I7), radio on all
three outputs, updates through the channels (a candidate on Stable is up to date,
Development offers a newer build in its steps, Stable offers `1.0.0` and it
installs), delivery to another network through `musicpi-setup`, and pulling the
cable while music plays. **Accepted limit (D1 of the release plan):** plugging the
cable in again while the streams run over Wi-Fi stops them for 30 to 45 s until
the watchdog restarts them; per-interface routing is in the
[networks idea](./general_idea_networks-beyond-a-home-network.md).

## Follow-ups (not required for 1.0.0)

Collected 2026-11-29; each is small and independent unless noted.

- ~~**Updater bytecode cache.**~~ Done 2026-11-30: `Environment=PYTHONDONTWRITEBYTECODE=1`
  in the unit (applies to the processes it starts too). The updater service runs as root with
  `UMask=0077` and writes `__pycache__` files (mode `600`, two directories
  `700`) into `/opt/mpdrussoundpi-deploy` on its first import after a restart
  (seen after the update to 73df2ee: 18 entries). Harmless (other users
  recompile from the readable `.py` files), but untidy. Fix: one line in the
  unit, `Environment=PYTHONDONTWRITEBYTECODE=1` or a `PYTHONPYCACHEPREFIX`
  below `/var/cache/mpdrussoundpi-updater`.
- ~~Name the reason when an update stops before any interruption~~ (done
  2026-11-29: the target's own refusal reaches the System page).
- *Moved to the [follow-ups after 1.0.0](general_new_follow-ups-after-1-0-0.md), 2026-12-19:* progress lines for recovery and native operations.
- ~~Web UI certificate follows the addresses~~ and ~~web to agent path by
  name~~ (both done 2026-11-29): [network relocation idea](general_done_network-relocation.md)
  (aspects 9 and 2).
- *Moved (follow-ups after 1.0.0):* Q4, the reference Pi's audio configuration.
- *Moved (follow-ups after 1.0.0):* rollback of a committed audio deployment.
- *Moved (follow-ups after 1.0.0):* an automatic security installation seen on
  the System page.
- *Moved (follow-ups after 1.0.0):* restart a single service without a reboot,
  and updates or restarts on other hosts (split layouts).
- Station logos from URLs: stays an [idea](general_idea_url-station-logos.md).
- *Moved (follow-ups after 1.0.0):* native arm64 check after publishing.
  Node 24 is checked in the rc.5 release run ([release plan, step 2](general_open_release-1-0-0.md#2-release-candidate-rc5)).
- *Moved (follow-ups after 1.0.0):* automatic reboot test on a new card.
- *Moved:* guided setup I2 and the I3 remainder, to
  [recoverable configuration saves and a preview](web_new_recoverable-config-saves-and-preview.md).

## Risks

- **Audio hardware variety.** Only the reference USB device class is tested;
  D4 keeps 1.0.0 to it and says so in the guide.
- **Native recovery is harder than Docker's.** User units and PipeWire state are
  spread over the home directory; A2 comes before A3 for that reason.
- **First-install trust.** The host key is accepted on first contact; the guide
  asks the user to compare it where a monitor is available.
- **Effort.** Part 1 is days; part 2 weeks; part 3 depends on I0 to I3. The plan
  is reviewed after part 1 against the fresh card.
