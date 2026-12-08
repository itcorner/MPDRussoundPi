# Backup and restore of an installation

Status: **new** (2026-12-08): draft; the points marked *decided* were decided
by the owner. Target (*decided*): making a backup by hand, the restore in the
first-time setup and the restore on an installed Pi, all before
`v1.0.0-rc.5`. Proposed for rc.5 as well: the snapshots on the Pi; automatic
copies off the Pi after 1.0.0.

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

### Where it lives in the UI

**The Status page, a new panel "Backup and restore"**, shown in admin mode next
to "Pi system" (hidden for guests, like that panel). The Status page already
holds the installation-wide administrator tasks (updates, Pi system); a backup
covers more than the configuration (stations, channel, identity), so it does not
belong on the Configuration page. The panel holds:

- "Download backup" and when the last one was downloaded, with a hint when the
  configuration changed since then;
- "Restore from a backup…", which opens the restore workflow below;
- the automatic snapshots on the Pi (below), each with "Download" and
  "Restore".

**The existing panel "Restore backup" is renamed** "Undo a failed update": it
restores the updater's backup of a failed image update (software and data
together), a different thing. Two panels both called "restore backup" would
invite the wrong one.

The Configuration page gets no buttons of its own; after a saved change its
confirmation links to the panel ("Download a backup of this configuration").

### Making a backup

"Download backup", administrator only. No password re-entry, because the file
holds no secrets, but logged like other administrator actions. The Pi remembers
the configuration revision of the last download, for the hint above.

### The restore workflow

One workflow with two entry points, so that there is one implementation and one
set of tests. It runs on `/setup`, because the guided setup already is the
configuration editor in steps, with one model and one save path (decision D1 of
the [guided setup](./general_open_guided-first-time-setup.md)). A restore loads
the backup into that model instead of writing files directly: everything goes
through the same validation and the same save as a hand-made configuration.

1. **Choose the file.** The Pi checks it completely (manifest, checksums, every
   member's content, schema versions) and writes nothing yet. Refused with a
   clear message: a damaged file, or one from a newer version ("Update this Pi
   first, then restore"). A file from an older version is converted as the
   [schema version rules](./general_done_persisted-data-schema-version.md) say.
2. **Summary.** The Pi's name and the date of the backup, rooms, sources,
   stations, release channel. On an installed Pi also what changes compared to
   now ("5 rooms instead of 6, 2 sources renamed").
3. **Identity**, asked only when the backup's installation ID differs from this
   Pi's:
   - "This Pi replaces the one in the backup": take the backup's ID, so phones
     treat it as the same Pi;
   - "Keep this Pi separate": keep its own ID, so two Pis never share one. This
     answers open question 3 of
     [the app finds its Pi](./general_new_app-finds-its-pi.md#open-questions).
4. **Check before saving.** The step "Review and save" with everything filled
   in. "Back" walks through the normal steps, all filled in from the backup,
   to change something first. That matters most for the Connection step: new
   hardware can have another serial port or gateway address, and the step's
   connection test shows it before saving.
5. **Save.** In this order, so that an interruption leaves a state the
   workflow can simply start again from:
   1. on an installed Pi, a snapshot of the current state (below);
   2. stations to the playback agent, release channel, installation ID (each
      on its own, repeating one does no harm);
   3. the configuration, last. Until it is saved, a new Pi stays in setup
      mode, so an interrupted restore on a new card just shows the setup again.
6. **Results**, the guided setup's results page: what was restored, what was
   skipped (for example stations when no playback agent is configured), a
   controller that does not answer, and the note that browsers and phones have
   to trust the Pi's new certificate once, with the link to the trust page.

#### First start on a new card

The welcome step offers two buttons: **"Set up a new installation"** and
**"Restore from a backup"**. Both continue with the administrator password
(while none exists), so that the restore is never open to anyone on the
network for longer than the existing first step. Then the restore continues at
step 1 above. The password is never taken from the backup.

#### When the setup is opened again

Today `/setup` with an existing configuration needs the administrator and edits
the current configuration (a small link on `/config` in admin mode). With this
plan:

- The welcome step then offers **"Go through the setup again"** (as today,
  starting from the current configuration) and **"Restore from a backup"**.
- "Restore from a backup…" on the Status page opens the same, directly at
  step 1.
- The restore needs the password re-entered (like "Undo a failed update"),
  because it replaces the whole configuration.
- The administrator password and the Pi's certificate stay as they are.
- A snapshot is taken first, so the restore itself can be undone from the
  panel.
- Leaving the workflow before "Save" changes nothing.

Other cases:

| Situation | Behaviour |
|---|---|
| Password set, setup interrupted before the configuration was saved (power loss, shutdown) | the setup opens again; whoever opens it signs in first (as today), then chooses again between new and restore |
| Restore interrupted while saving | stations, channel and ID may already be written, the configuration not: a new Pi shows the setup again, an installed Pi keeps its old configuration; starting the restore again completes it |
| Configuration file invalid | `/config` shows the repair guidance (as today), which gets a "Restore from a backup" link |
| Playback agent missing or not answering | the restore saves everything else and lists the stations as skipped; they can be set on the Playback page |
| Two browsers in the setup at once | the configuration revision check of the save refuses the second save (as today) |

### Automatic backups

A copy that only lives on the Pi does not survive the card, so automatic
backups have two parts:

1. **Snapshots on the Pi (proposed for rc.5).** The Pi writes a backup file,
   in the same format, after every saved configuration change and before every
   restore, and keeps the last 10. They undo mistakes ("the restore was the
   wrong file", "I deleted a room") and can be downloaded from the panel. They
   do not help when the card dies, and the panel says so.
2. **A copy off the Pi (after 1.0.0, needs a decision).** Candidates:

   | Target | How | For | Against |
   |---|---|---|---|
   | The phone app | the app fetches a backup when the configuration revision changed and keeps the last few on the phone; restore by sharing the file to the browser | no setup at all, the phone is with the owner and already trusts the Pi | the download needs the administrator or a separate permission for the app; only phones with the app |
   | USB stick in the Pi | a host-side job copies each snapshot to a stick with a known label | works without network or phone | mounting and writing on the host (the container cannot), a stick gets lost or unplugged |
   | Network share (SMB) | the Pi copies to a share on a NAS | familiar for NAS owners | share credentials stored on the Pi, more setup and more ways to fail |

   Proposal: the phone app first, because it costs the owner nothing.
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
      member; the download and both restores (new card, installed Pi) for rc.5.
- [ ] Decide: the snapshots on the Pi for rc.5; the target for copies off the Pi.
- [ ] Backup format and its reader and writer in one module, with tests (also
      for a damaged, a newer-schema and an older-schema file).
- [ ] `GET /api/admin/backup` (download), the "Backup and restore" panel, and
      renaming "Restore backup" to "Undo a failed update".
- [ ] The restore workflow on `/setup`: loading a checked backup into the
      editor model, the identity question, the save order, the results page;
      both entry points (welcome step, Status panel) and the re-entered
      password on an installed Pi.
- [ ] Snapshots on the Pi (if decided), listed in the panel.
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
| B7 | Restore on the installed reference Pi from an older backup, then undo it from the snapshot | the older configuration, then the current one again; password and certificate unchanged |
| B8 | Power cut during the save of a restore on a new card | after the restart the setup opens again; the restore started again completes |
| B9 | Setup opened again with a configuration, left before saving | nothing changed |
| B10 | Restore a backup of another Pi onto the installed reference Pi, "keep this Pi separate" | configuration restored, installation ID unchanged |
| B6 | Screen reader and phone layout of the new setup step | usable |

## Open questions

1. Snapshots on the Pi for rc.5, and how many to keep.
2. Copies off the Pi: which target first (proposed: the phone app), and how the
   app may fetch a backup without the administrator password.
3. The file extension and whether the Pi's name belongs in the file name.

## Related

- [The phone app finds its Pi again](./general_new_app-finds-its-pi.md): the
  installation ID this plan backs up.
- [Guided first-time setup](./general_open_guided-first-time-setup.md): where the
  restore starts.
- [Schema version for persisted application data](./general_done_persisted-data-schema-version.md)
- [HTTPS for the web UI](../documentation/web-ui-https.md): why the CA stays on the Pi.
- [Installer for new installations](./general_open_installer.md)
