# Documentation index

| Folder | Contents | Maintained? |
|---|---|---|
| [documentation/](./documentation/) | How the system works and how to run it: guides, API contracts, architecture, references | Yes, kept current |
| [plans/](./plans/) | Ideas, implementation plans and backlogs, from proposal to done | File name and status line follow the work |

When a plan is implemented, keep it in `plans/`, rename it to `done` and update
its status line. Move lasting facts (behavior, contracts, procedures) into `documentation/`, and
record deployment acceptance in the plan it belongs to.

## Documentation

**Guides**

- [Back up and restore](./documentation/backup-and-restore.md): download a backup, restore it onto a new SD card or the same Pi, undo a restore.
- [Container deployment and recovery](./documentation/container-deployment.md), including [separate web and prepared backend hosts](./documentation/container-deployment.md#split-host-deployment-on-prepared-hosts).
- [Docker image preparation and release](./documentation/docker-image-release.md): build-only artifacts, image boundaries and publication prerequisites.
- [Development and release workflow](./documentation/development-workflow.md): branch roles, feature PRs, release promotion and hotfix back-merges.
- [HTTPS for the web UI](./documentation/web-ui-https.md): local CA, Caddy proxy on port 443, device trust, renewal and rollback.
- [Reliable `musicpi.local`](./documentation/mdns-hostname.md): Avahi limited to the LAN and IPv4, restart on failure, a watchdog timer, and network-side advice.
- [Playback deployment](./documentation/playback-agent-deployment.md): install or update the Pi playback stack and connect it to the web dashboard.
- [Headless MPD deployment and recovery](./documentation/mpd-headless-deployment.md), including [audio graph and hardware notes](./documentation/mpd-headless-deployment.md#audio-graph-and-hardware-notes).
- [Playback endurance and USB reconnect recorder](./documentation/mpd-playback-endurance-test.md)

**Architecture and API contracts**

- [Software architecture](./documentation/software-architecture.md): how the web application, serial gateway, playback agent, supervisor and MPD work together; runtime flows, state ownership and concurrency rules.
- [MPD integration with the Russound web interface](./documentation/mpd-web-integration-architecture.md)
- [Playback read API v1](./documentation/mpd-playback-read-api.md)
- [Manual playback operations API](./documentation/mpd-playback-operations-api.md)
- [Python MPD backend API](./documentation/mpd-backend-api.md)
- The web HTTP API is documented in [web/API.md](../web/API.md).

**Reference**

- [Russound RNET protocol knowledge base](./documentation/rnet-protocol-knowledge.md)
- [Test coverage review](./documentation/test-coverage.md)
- [Module pages](./documentation/modules/): one page per Python module in `web/` and `tool/`.
- [Screenshots](./documentation/screenshots/) used by the top-level README.

## Plans

File names follow `<subsystem>_<status>_<topic>.md`. Underscores separate the
three fields, hyphens join words inside the topic.

| Field | Values |
|---|---|
| Subsystem | `web`: web server and browser UI; `mpd`: MPD playback stack, agent and config on the Pi; `usb`: USB audio hardware and recovery; `general`: spans several subsystems |
| Status | `idea`: proposal without a decision; `new`: planned, not started; `open`: in progress or items remain; `done`: implemented, only follow-ups remain |

When the status changes, rename the file with `git mv` and update the links to it.

| Plan | Status |
|---|---|
| [Release 1.0.0 of the Pi software and the first final app version](./plans/general_done_release-1-0-0.md) | Done 2026-12-31: MPDRussoundPi `v1.0.0` (2026-12-20) and MusicPi `1.0.0` (2026-12-31); the steps, acceptances and decisions of the release |
| [Installer for new installations](./plans/general_done_installer.md) | Done 2026-12-20: one command for a new Pi, accepted with `1.0.0-rc.5` and `1.0.0-rc.6` on freshly flashed cards; released in 1.0.0 |
| [Schema version for persisted application data](./plans/general_done_persisted-data-schema-version.md) | Done 2026-12-01: version field, image label, updater refusal and read-only newer data; the cross-version rehearsal passed on the spare Pi |
| [Release channels: stable and development](./plans/general_done_release-channels.md) | Done 2026-11-29: release publication, channel selection on the System page, releases `v0.9.0` and `v0.9.1`; the channel acceptance moved to the 1.0.0 acceptance |
| [Fresh installation acceptance on a spare SD card](./plans/general_done_fresh-install-acceptance.md) | Done 2026-11-28 before `v0.9.0`; its gaps led to the installer plan |
| [Progress output for the manual operator](./plans/general_done_operator-progress.md) | Done 2026-11-28 for the Docker update and the first install |
| [GitHub Actions on Node.js 24](./plans/general_done_actions-node24.md) | Done 2026-12-01: all pinned actions on Node.js 24; no Node.js 20 warning in a full images run |
| [Logos for plain URL stations](./plans/general_idea_url-station-logos.md) | Idea, not scheduled |
| [Factory reset](./plans/general_idea_factory-reset.md) | Idea for after 1.0.0 (2026-12-20): back to the state after the installer, without reflashing |
| [Networks beyond a normal home network](./plans/general_idea_networks-beyond-a-home-network.md) | Idea for after 1.0.0 (2026-12-20): per-interface routing (the cable finding), Docker ranges, clock, access, special networks, the hotspot |
| [MPD agent containerization](./plans/mpd_new_agent-containerization.md) | Planned; design required before adding an agent image |
| [CI/CD pipeline and Docker image release path](./plans/general_done_cicd-docker-release.md) | Done 2026-11-29: validation, branch protection, development publication and the release path; releases `v0.9.0` and `v0.9.1` |
| [MPD web integration](./plans/general_done_mpd-web-integration.md) | Manual integration complete with accepted limitations; holds the [deployment acceptance](./plans/general_done_mpd-web-integration.md#6-deployment-acceptance) record and Pi platform follow-ups |
| [Hardware-driven playback automation](./plans/general_new_hardware-playback-automation.md) | Lower priority; former S10 and automation-specific acceptance, not implemented |
| [Live stream level meter](./plans/general_idea_live-level-meter.md) | Idea, not scheduled |
| [Deployment and runtime configuration overview](./plans/general_done_deployment-status-overview.md) | Done 2026-12-01: host (with interfaces), web, gateway, agent and audio sections; topology and per-host web facts only matter for split layouts, not carried forward |
| [Effective configuration and environment overrides](./plans/web_done_effective-config-overrides.md) | Implemented, test-deployed and phone-accepted; release and screen-reader checks follow |
| [Publish development images only when they changed](./plans/general_done_publish-only-changed-images.md) | Done 2026-11-25: docs-only pushes publish nothing (reason in the `changes` job), web changes publish again; 7-day refresh; `Publish-Images: force` |
| [Clean up old Docker images after a successful update](./plans/general_done_docker-image-cleanup.md) | Done 2026-11-25: after each verified update (from the page or over SSH) this project's images except the current and previous versions are removed; accepted on the Pi; operation file retention is a separate decision |
| [Pi system updates from the System page](./plans/general_done_pi-system-updates.md) | Done 2026-12-01: check, install, automatic security updates, restart and shutdown accepted; seeing an automatic security installation moved to the installer follow-ups |
| [Update status and controlled restarts](./plans/general_done_update-status-and-restarts.md) | Done 2026-11-29, replaced by the image update, Pi system update and installer plans; single-service restarts and other hosts moved to the installer follow-ups |
| [Simplify deployment and configuration](./plans/general_done_simplify-deployment-configuration.md) | S0–S5 complete; Pi handover and rollback validated; six-hour observation passed |
| [Package layout and single module names](./plans/general_done_package-layout.md) | Done 2026-11-20; one module name, installable package, deployed; transition bootstrap removed |
| [Guided first-time setup](./plans/general_done_guided-first-time-setup.md) | Done 2026-12-20: `/setup` with the first admin password, radio stations and results; I7 accepted in the 1.0.0 acceptance; I2 and the I3 remainder in the recoverable saves plan |
| [Wi-Fi bootstrap on the Raspberry Pi](./plans/general_done_wifi-bootstrap.md) | Done 2026-12-20: Comitup, open hotspot `<host>-setup` only without Ethernet; the delivery test passed in the 1.0.0 acceptance |
| [Moving the installation to another network](./plans/general_done_network-relocation.md) | Done 2026-12-20: web certificate, agent by name and egress DNS follow the network; 1.0.0 supports normal home networks (D1); the rest in the networks idea |
| [The phone app finds its Pi again](./plans/general_done_app-finds-its-pi.md) | Done 2026-12-31: the installation ID in the announcement and the API; the app finds its Pi again, accepted on iPhone and Android, released with MusicPi 1.0.0 |
| [Backup and restore of an installation](./plans/general_done_backup-and-restore.md) | Done 2026-12-20: backup by hand, restore in the setup and on an installed Pi, with a safety copy; B3 and B8 not tested, in the follow-ups |
| [Automatic backups](./plans/general_new_automatic-backups.md) | Planned after 1.0.0 (2026-12-08): snapshots on the Pi after each configuration change; a copy off the Pi (proposed: the phone app) not decided |
| [Follow-ups after 1.0.0](./plans/general_new_follow-ups-after-1-0-0.md) | Planned after 1.0.0 (2026-12-19): small independent items from the 1.0.0 plans (updates and recovery, installer and images, the journal) |
| [Guided diagnostics](./plans/general_idea_guided-diagnostics.md) | Idea, not scheduled; reuse deployment health observations |
| [Safe configuration change handling](./plans/web_done_safe-configuration-changes.md) | Done 2026-12-19: required revision checks and durable single-file writes; the rest moved to the next plan |
| [Recoverable configuration saves and a preview](./plans/web_new_recoverable-config-saves-and-preview.md) | Planned after 1.0.0 (2026-12-19): recoverable config/state save (I2), preview, field errors, conflict comparison |
| [Operation file retention](./plans/general_done_operation-file-retention.md) | Done 2026-11-26: after each verified update the large files of all but the current and previous operation are removed (backups, image archives, the updater's copies); tooling upgrades keep two previous checkouts; backlog removed (about 11 GB, disk 47% → 29%); accepted with a deliberately failed update and its restore |
| [User-triggered Docker image updates](./plans/general_done_user-triggered-image-updates.md) | Done 2026-11-29: admin login, updater service, page flow, rollout and acceptance; the cross-version rehearsal moved to the schema version plan |
| [Administrator mode and protected settings](./plans/web_done_admin-mode-and-protected-settings.md) | Done 2026-11-25. Amber admin mode, login dialog, System page rework, Restore backup, a protected configuration (read-only for guests) and password change on the page. Accepted on the Pi, on Mac and phone, including idle logout, lockout, password re-entry for a restore, and keyboard and VoiceOver checks |
| [HTTPS for the web UI](./plans/general_done_web-ui-https.md) | Done 2026-11-23; local CA with name constraints and automatic renewal, Caddy on 443, web listener on loopback, logins only over HTTPS; accepted on Mac and phone |
| [Playback stability and management follow-up](./plans/mpd_done_playback-stability-follow-up.md) | Done 2026-12-01: stable for weeks on Wi-Fi and Ethernet; watchdog events moved to the guided diagnostics idea, the deferred recovery ideas dropped |
| [MPD playback stall watchdog and USB audio stability](./plans/mpd_done_playback-stall-watchdog.md) | Watchdog implemented and live-validated 2026-11-02; remaining topics moved to follow-up |
| [Config split](./plans/mpd_done_config-split.md) | Rolled out 2026-10-17 |
| [Playback egress hardening](./plans/mpd_done_playback-egress-hardening.md) | Deployed 2026-10-17 |
| [USB audio recovery](./plans/usb_done_audio-recovery.md) | Deployed 2026-10-16 |
| [Audio diagnostic freshness](./plans/general_done_audio-diagnostic-freshness.md) | Done 2026-11-14; fix deployed, diagnosis and six-hour acceptance passed |
| [Web UI live-update rerender fix](./plans/web_done_live-update-rerender.md) | Implemented 2026-10-24 |
| [API payload cleanup](./plans/web_done_api-payload-cleanup.md) | Implemented and deployed 2026-11-02; deprecated `/api/state` removed the same day |
| [Long-uptime reliability backlog](./plans/web_done_reliability-backlog.md) | All 13 items done |
