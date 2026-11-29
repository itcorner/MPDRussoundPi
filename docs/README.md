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
| [Installer for new installations](./plans/general_open_installer.md) | Open, target 1.0.0: installer, audio and playback activation, guided updates of tooling, audio and web, and the browser setup implemented; the acceptance on a freshly flashed card remains |
| [Schema version for persisted application data](./plans/general_open_persisted-data-schema-version.md) | Open: schema versions, the refusal in update reviews and the migration framework implemented; the cross-version rehearsal remains |
| [Release channels: stable and development](./plans/general_done_release-channels.md) | Done 2026-11-29: release publication, channel selection on the Status page, releases `v0.9.0` and `v0.9.1`; the channel acceptance moved to the 1.0.0 acceptance |
| [Fresh installation acceptance on a spare SD card](./plans/general_done_fresh-install-acceptance.md) | Done 2026-11-28 before `v0.9.0`; its gaps led to the installer plan |
| [Progress output for the manual operator](./plans/general_done_operator-progress.md) | Done 2026-11-28 for the Docker update and the first install |
| [GitHub Actions on Node.js 24](./plans/general_idea_actions-node24.md) | In progress: pins updated, develop runs without the Node 20 warning; a release candidate run remains |
| [Logos for plain URL stations](./plans/general_idea_url-station-logos.md) | Idea, not scheduled |
| [MPD agent containerization](./plans/mpd_new_agent-containerization.md) | Planned; design required before adding an agent image |
| [CI/CD pipeline and Docker image release path](./plans/general_done_cicd-docker-release.md) | Done 2026-11-29: validation, branch protection, development publication and the release path; releases `v0.9.0` and `v0.9.1` |
| [MPD web integration](./plans/general_done_mpd-web-integration.md) | Manual integration complete with accepted limitations; holds the [deployment acceptance](./plans/general_done_mpd-web-integration.md#6-deployment-acceptance) record and Pi platform follow-ups |
| [Hardware-driven playback automation](./plans/general_new_hardware-playback-automation.md) | Lower priority; former S10 and automation-specific acceptance, not implemented |
| [Live stream level meter](./plans/general_idea_live-level-meter.md) | Idea, not scheduled |
| [Deployment and runtime configuration overview](./plans/general_open_deployment-status-overview.md) | Open: host information (with the Ethernet and Wi-Fi interfaces), component and audio sections done; topology, the web host's own facts and deployment metadata not started |
| [Effective configuration and environment overrides](./plans/web_done_effective-config-overrides.md) | Implemented, test-deployed and phone-accepted; release and screen-reader checks follow |
| [Publish development images only when they changed](./plans/general_done_publish-only-changed-images.md) | Done 2026-11-25: docs-only pushes publish nothing (reason in the `changes` job), web changes publish again; 7-day refresh; `Publish-Images: force` |
| [Clean up old Docker images after a successful update](./plans/general_done_docker-image-cleanup.md) | Done 2026-11-25: after each verified update (from the page or over SSH) this project's images except the current and previous versions are removed; accepted on the Pi; operation file retention is a separate decision |
| [Pi system updates from the Status page](./plans/general_open_pi-system-updates.md) | Open: check, install, automatic security updates, restart and shutdown implemented and accepted; one automatic security run still to be seen on the page |
| [Update status and controlled restarts](./plans/general_done_update-status-and-restarts.md) | Done 2026-11-29, replaced by the image update, Pi system update and installer plans; single-service restarts and other hosts moved to the installer follow-ups |
| [Simplify deployment and configuration](./plans/general_done_simplify-deployment-configuration.md) | S0–S5 complete; Pi handover and rollback validated; six-hour observation passed |
| [Package layout and single module names](./plans/general_done_package-layout.md) | Done 2026-11-20; one module name, installable package, deployed; transition bootstrap removed |
| [Guided first-time setup](./plans/general_open_guided-first-time-setup.md) | Open: first install without configuration (I4), the setup on `/setup` with the first admin password (I5) and the results (I6) done; I2 deferred, the I3 remainder and the I7 acceptance open |
| [Wi-Fi bootstrap on the Raspberry Pi](./plans/general_idea_wifi-bootstrap.md) | Idea; no solution chosen; options (Comitup, wifi-connect, own component, out-of-band) and a test plan collected |
| [Moving the installation to another network](./plans/general_idea_network-relocation.md) | Idea; the web certificate follows the Pi's addresses and the web app reaches the agent by name (both done 2026-11-29); egress DNS, Docker ranges, clock and access boundary open |
| [Guided diagnostics](./plans/general_idea_guided-diagnostics.md) | Idea, not scheduled; reuse deployment health observations |
| [Safe configuration change handling](./plans/web_open_safe-configuration-changes.md) | Open; required revision checks and durable single-file writes implemented; preview, external writers and config/state transaction remain |
| [Operation file retention](./plans/general_done_operation-file-retention.md) | Done 2026-11-26: after each verified update the large files of all but the current and previous operation are removed (backups, image archives, the updater's copies); tooling upgrades keep two previous checkouts; backlog removed (about 11 GB, disk 47% → 29%); accepted with a deliberately failed update and its restore |
| [User-triggered Docker image updates](./plans/general_done_user-triggered-image-updates.md) | Done 2026-11-29: admin login, updater service, page flow, rollout and acceptance; the cross-version rehearsal moved to the schema version plan |
| [Administrator mode and protected settings](./plans/web_done_admin-mode-and-protected-settings.md) | Done 2026-11-25. Amber admin mode, login dialog, Status page rework, Restore backup, a protected configuration (read-only for guests) and password change on the page. Accepted on the Pi, on Mac and phone, including idle logout, lockout, password re-entry for a restore, and keyboard and VoiceOver checks |
| [HTTPS for the web UI](./plans/general_done_web-ui-https.md) | Done 2026-11-23; local CA with name constraints and automatic renewal, Caddy on 443, web listener on loopback, logins only over HTTPS; accepted on Mac and phone |
| [Playback stability and management follow-up](./plans/mpd_open_playback-stability-follow-up.md) | Open; USB and reachability observation, watchdog visibility and deferred recovery ideas |
| [MPD playback stall watchdog and USB audio stability](./plans/mpd_done_playback-stall-watchdog.md) | Watchdog implemented and live-validated 2026-11-02; remaining topics moved to follow-up |
| [Config split](./plans/mpd_done_config-split.md) | Rolled out 2026-10-17 |
| [Playback egress hardening](./plans/mpd_done_playback-egress-hardening.md) | Deployed 2026-10-17 |
| [USB audio recovery](./plans/usb_done_audio-recovery.md) | Deployed 2026-10-16 |
| [Audio diagnostic freshness](./plans/general_done_audio-diagnostic-freshness.md) | Done 2026-11-14; fix deployed, diagnosis and six-hour acceptance passed |
| [Web UI live-update rerender fix](./plans/web_done_live-update-rerender.md) | Implemented 2026-10-24 |
| [API payload cleanup](./plans/web_done_api-payload-cleanup.md) | Implemented and deployed 2026-11-02; deprecated `/api/state` removed the same day |
| [Long-uptime reliability backlog](./plans/web_done_reliability-backlog.md) | All 13 items done |
