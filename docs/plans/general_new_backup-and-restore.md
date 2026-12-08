# Backup and restore of an installation

Status: **new** (2026-12-08): draft; the points marked *decided* were decided
by the owner. Target (*decided*): the backup download and the restore in the
guided setup before `v1.0.0-rc.5`; the restore on an installed Pi and automatic
backups after 1.0.0.

## Goal

When the SD card dies, or the Pi is replaced, the owner flashes a new card, runs
the installer and gets the old installation back: rooms, sources, radio stations
and the identity apps know it by. No SSH, no controller, no files edited by hand.

## Today

- **No backup leaves the Pi.** The only backups are the updater's, taken before
  an image update and kept on the Pi (`/var/lib/mpdrussoundpi-updater/evidence`,
  listed in `/api/status/updates`). The Status page calls them "kept on this Pi
  only (not disaster recovery)". "Restore backup" on the page only uses the
  backup of a failed update. A dead card takes everything with it.
- **A new card starts empty.** The installer prepares the Pi, and the web UI
  then leads to the guided setup at `/setup` as long as no configuration exists
  (`RussoundController.setup_required()`).
- **Page updates do not run Ansible plays.** Anything a play writes on the host
  (announcement, certificates, Wi-Fi setup) only changes with an installer run
  or a play run from a controller.

## What an installation holds

| Data | Where (Pi defaults) | In the backup? |
|---|---|---|
| Web configuration: controllers, zones, sources, shortcuts | web data, `config/russound_config.json` | **yes** |
| Installation ID ([the app finds its Pi](./general_new_app-finds-its-pi.md)) | web data, file to be decided there | **yes**: it is the identity |
| Zone state (power, source, volume) | web data, `data/russound_state.json` | **no** (*decided*): the controller holds the real state, and old values could switch rooms on |
| Radio stations: the agent's favorites and each output's chosen station | audio user's home, `.config/mpdrussoundpi/config.json` and `.local/state/mpdrussoundpi/playback.json` (*to verify* which file holds what) | **yes**, through the agent (see design) |
| Administrator password | scrypt hash, `/run/secrets/russound-admin.scrypt` or the override next to the state | **no**: chosen again in the restore (below) |
| Web CA key, server key | `/etc/mpdrussoundpi-web-tls/` | **no** (*decided*: the CA key never leaves the Pi) |
| Playback agent token, proxy certificates | secrets mount, agent home | **no**: the installer creates new ones |
| Wi-Fi networks and passwords | NetworkManager | **no**: the [Wi-Fi bootstrap](./general_open_wifi-bootstrap.md) asks for them |
| Release channel | updater state | **yes** (*decided*) |
| Hostname | host | no: the installer sets it |
| Logs, update evidence, images | various | no |

Without secrets, a backup file holds room names, source names, stations and the
controller layout. That is not sensitive enough to need encryption, so the first
version stores it as plain, readable JSON. If the CA is ever included
(below), that changes.

## Design

### Backup file

One file, for example `musicpi-2026-12-08.musicpi-backup`: a zip archive with

- `manifest.json`: format version, the software version that wrote it, each
  member's [schema version](./general_done_persisted-data-schema-version.md),
  size and SHA-256, the installation ID, the Pi's name and the time;
- the members from the table above, each in its own file.

Readable on any computer, so a user can check what it contains.

**Integrity (*decided*: checksums in the file).** The restore refuses the whole
file, before writing anything, when a member is missing, an unlisted member is
present, or a size or SHA-256 differs from the manifest. The manifest itself is
covered by the zip format's own CRC-32 and by a strict check of its structure.
Checksums catch damage (a broken download, a bad USB stick, a truncated file);
they do not prove who wrote the file, because anyone who edits it can compute
new ones. That is acceptable: only the administrator uploads a backup, and the
restore validates every member's content as strictly as the configuration API
does, whatever its checksum says. A signature would need a key that survives
the card, the same problem as the CA, so there is none.

### Making a backup

- The Status page, administrator only: "Download backup". No password re-entry,
  because the file holds no secrets, but logged like other administrator
  actions.
- Proposed later: a reminder on the Status page when there is no backup newer
  than the last configuration change, and automatic backups to a USB stick or a
  network share.

### Restoring onto a new card

In the guided setup, before the first step: **"Restore from a backup"** next to
"Set up a new installation".

1. Upload the file. The Pi checks the manifest, the checksums and the schema
   versions. Data written by a newer version is refused with a clear message
   ("Update this Pi first"), as the schema version plan does for updates.
2. Summary: the Pi's name, the date, rooms, sources and stations, and which
   controllers it expects. A controller that does not answer is shown, not
   blocking.
3. **Same Pi or a copy?**
   - "This Pi replaces the old one" (default): keep the installation ID, so
     phones find it as the same Pi.
   - "This is an additional Pi": create a new installation ID, so two Pis never
     share one. This answers open question 3 of
     [the app finds its Pi](./general_new_app-finds-its-pi.md#open-questions).
4. Choose the administrator password, as in the normal setup.
5. Apply: write the web data, hand the stations to the playback agent, update
   the announcement (below), then show the results page of the guided setup.

Afterwards, every browser and phone that trusted the old CA has to trust the new
one, once. The app shows its "Your Pi was reinstalled" question with the new
fingerprint. The results page says so too, with a link to the trust page.

### Restoring on an installed Pi

Proposed after 1.0.0: the Status page, administrator with password re-entry
(like the existing restore). First a local copy of the current data, so that the
restore itself can be undone.

### Pieces outside the web container

- **Stations.** The web application cannot write the agent's files. Proposed:
  restore them through the agent's API (favorites and each output's station),
  the same path the guided setup uses. To check: whether the API covers
  everything the files hold.
- **Announcement.** The installation ID is in the Avahi file, which a play
  writes. A restore changes the ID without any play running. Proposed: a small
  host-side systemd path unit, installed by `deploy-web-tls.yml`, that watches
  the ID file and rewrites `/etc/avahi/services/mpdrussoundpi.service` from it.
  The alternative is that the root updater service writes it. Whichever is
  chosen, the
  [app plan's open question 1](./general_new_app-finds-its-pi.md#open-questions)
  follows it.

### The CA (*decided*, 2026-12-08)

Not in the backup. A restored Pi gets a new CA, and devices trust it once. An
opt-in CA backup, encrypted with a password the user chooses, would spare that
step. It is noted here as a possible extension, not planned.

## Steps

- [ ] Verify the table: which agent file holds the favorites and the chosen
      stations, whether the agent API can restore them, the web data paths on
      the host.
- [x] Decided 2026-12-08: zone state out, release channel in, checksums per
      member; the download and the restore in the guided setup for rc.5.
- [ ] Backup format and its reader and writer in one module, with tests (also
      for a damaged, a newer-schema and an older-schema file).
- [ ] `GET /api/admin/backup` (download) and the Status page button.
- [ ] The restore in the guided setup, with its API and the same/copy choice.
- [ ] Announcement follows the ID (host path unit or updater).
- [ ] Documentation: a user guide for "Back up and restore", [web/API.md](../../web/API.md).
- [ ] Acceptance (below), then rename this plan to `done`.

## Acceptance

| # | Test | Expected |
|---|---|---|
| B1 | Backup from the reference Pi, opened on a computer | readable; no password hash, keys, tokens or Wi-Fi passwords in it |
| B2 | New card, installer, restore "replaces the old one" | same rooms, sources and stations; same installation ID in the API and the announcement; the app asks about the new CA once, then works |
| B3 | Restore "additional Pi" while the old Pi still runs | both work; different IDs; each phone stays with its own Pi |
| B4 | Damaged file (one byte changed in a member, a truncated file, an extra or missing member), file from a newer version | refused with a clear message; nothing written |
| B5 | Controller missing during the restore | restore completes; the missing controller shows on the Status page |
| B6 | Screen reader and phone layout of the new setup step | usable |

## Open questions

1. Is downloading to a phone enough for 1.0.0, or does it need an automatic
   target (USB stick, network share) from the start?
2. Should the phone app keep a copy of the latest backup? It already talks to
   the Pi and is with the owner. Possible later, not proposed for 1.0.0.
3. The file extension and whether the Pi's name belongs in the file name.

## Related

- [The phone app finds its Pi again](./general_new_app-finds-its-pi.md): the
  installation ID this plan backs up.
- [Guided first-time setup](./general_open_guided-first-time-setup.md): where the
  restore starts.
- [Schema version for persisted application data](./general_done_persisted-data-schema-version.md)
- [HTTPS for the web UI](../documentation/web-ui-https.md): why the CA stays on the Pi.
- [Installer for new installations](./general_open_installer.md)
