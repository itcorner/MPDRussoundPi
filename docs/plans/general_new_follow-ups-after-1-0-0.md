# Follow-ups after 1.0.0

Status: **new** (2026-12-19): small, independent items that no 1.0.0 plan
finishes, collected so that those plans can close. None is scheduled; each can
be picked up on its own, and an item that grows gets its own plan.

Collected from the [installer](./general_done_installer.md#follow-ups-not-required-for-100),
[release 1.0.0](./general_open_release-1-0-0.md),
[update status and restarts](./general_done_update-status-and-restarts.md) and
[Pi system updates](./general_done_pi-system-updates.md), and, when they
closed on 2026-12-20, [backup and restore](./general_done_backup-and-restore.md),
the [Wi-Fi bootstrap](./general_done_wifi-bootstrap.md) and
[network relocation](./general_done_network-relocation.md).

## Updates and recovery

- [ ] **Progress lines for recovery and native operations**, like the deploy
  already prints them.
- [ ] **Rolling back a committed audio deployment.** Recovery covers a failed
  one; a deployment that was committed and turns out wrong later has no undo
  yet ([installer, A6](./general_done_installer.md#design-of-a6-updates-of-the-audio-side-from-the-system-page-confirmed-2026-11-29)).
- [ ] **An automatic security installation seen on the System page.** The daily
  runs happen; so far none found a security update to install. Passive: check
  the page after the next Debian security update.
- [ ] **Restart a single service without a reboot** from the System page.
- [ ] **Updates and restarts on other hosts** (split layouts: web, gateway or
  agent on other machines). The installer supports one Pi only, so this only
  matters if split layouts come; then it belongs in their plan.

## Installer and images

- [ ] **Native arm64 check after publishing:** run the published arm64 image on
  arm64 once, not only the build.
- [ ] **Automatic reboot test** on a new card during `install-pi.yml`.
- [ ] **Q4: the reference Pi's audio configuration** inspected read-only for the
  markers the audio deployment expects; first check whether this is still open
  ([installer, Q4](./general_done_installer.md#design-of-a1-and-a2-draft-for-review-2026-11-29)).

## The Pi system

- [ ] **The journal is not kept across restarts** although `/var/log/journal`
  exists (seen on the reference Pi in December 2026): find out why and keep it,
  with a size limit.

## Network changes

- [ ] **Renew the web certificate when the addresses change**, not only on the
  timer. The renewal runs every 5 minutes and adds a new address to the
  certificate; in the delivery test of the rc.5 acceptance (2026-12-19) the Pi
  was on the phone's hotspot (`172.20.10.3`) for about 3.5 minutes, between
  two runs, so the address never reached the certificate. `musicpi.local`
  worked, by name. Idea (owner, 2026-12-19): a NetworkManager dispatcher hook
  (`up`, `dhcp4-change`), like the Wi-Fi setup's cable hook, starts
  `mpdrussoundpi-web-tls-renew.service` at once; the timer stays as the
  fallback.

## The app and the rooms

- [ ] **Station logos in the source dropdown** (owner, 2026-12-19). The Pi adds
  each bound input's station ID to `/api/rooms` (next to `display_name`,
  from the same selection); the app shows the logo it already loads for the
  Radio tab, and none without a station. A station change already sends a
  state change (#251), so the logo follows at once. Needs an app release
  candidate; the app must cope with Pis without the field.

## Tests not done for 1.0.0

Not run in the 1.0.0 acceptance (owner, 2026-12-19); the
[backup and restore plan](./general_done_backup-and-restore.md#acceptance) and the
[app plan](./general_open_app-finds-its-pi.md) have the expected results.

- [ ] **B3:** restore a backup as an "additional Pi" while the old Pi still
  runs: both work, with different IDs, and each phone stays with its own Pi.
- [ ] **B8:** power cut during the save of a restore on a new card: after the
  restart the setup opens again, and the restore started again completes.
- [ ] **A4:** the Pi renamed and redeployed: the app finds it again as the same
  Pi ([the app finds its Pi](./general_open_app-finds-its-pi.md)).

## Elsewhere

- Networks beyond a normal home network, Docker ranges, the clock and
  per-interface routing: [networks idea](./general_idea_networks-beyond-a-home-network.md).
- Clock and network problems explained to the user: in the
  [guided diagnostics idea](./general_idea_guided-diagnostics.md).
- Logos for plain URL stations: [idea](./general_idea_url-station-logos.md).
- Recoverable configuration saves, preview and conflict comparison:
  [their plan](./web_new_recoverable-config-saves-and-preview.md).
- Automatic backups: [their plan](./general_new_automatic-backups.md).
- The app: [MusicPi issue #1](https://github.com/itcorner/MusicPi/issues/1)
  (Settings → Change Pi marks another device with this Pi's ID "This Pi").
