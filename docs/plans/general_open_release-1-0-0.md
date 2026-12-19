# Release 1.0.0 of the Pi software and the first final app version

Status: **open** (2026-12-13). Tracks the way from the current state to `v1.0.0`
of MPDRussoundPi and the first version of the
[MusicPi](https://github.com/itcorner/MusicPi) app that is not a release
candidate. The work itself is in the plans linked below; this page holds the
order, what is accepted and the decisions still open. Steps are worked through
one at a time and ticked here, with a line in the [log](#log).

## Goal

- `v1.0.0` on `main`, built from the commit of the last accepted release
  candidate, published as the Docker `latest` images and offered to Pis on the
  Stable channel.
- A final MusicPi version on GitHub Releases (not marked as a pre-release), that
  works with `1.0.0`.
- Every plan with target 1.0.0 is either `done` or has its leftovers moved to
  a plan for after 1.0.0.

## Where we stand (2026-12-13)

| | State |
|---|---|
| Pi, last tag | `v1.0.0-rc.4` (2026-12-03). Accepted on a freshly flashed card on 2026-12-08: guided setup, the shutdown link disappears after the save, all three stations play, volume and status of the hardware work. |
| Pi, `develop` since rc.4 | Three web fixes from the rc.4 acceptance (#232 to #234), the announcement `_mpdrussoundpi._tcp` (#235), installation ID with backup and restore (#236, #237, #239), the song shown belongs to the station shown (#241). On the reference Pi through the System page (development build `8a00dc5`); the installation ID and backup and restore are not accepted yet. |
| App | `0.9.0-rc.4` (2026-12-13), Android APK on GitHub Releases; iOS only through Xcode. Uses the installation ID, `matches_selection` and the update status from the Pi. |

The hold on `v1.0.0-rc.5` (until the installation ID and backup work was
merged) is resolved by #236 to #239.

## Rule for the release commit

A Pi installed from a release candidate is never offered a later candidate
([installer acceptance](general_open_installer.md#acceptance-for-100)), and
Stable offers `1.0.0` only when it contains the installed build. So `v1.0.0` is
tagged on **the same commit** as the last accepted candidate. A fix found in a
candidate's acceptance means a new candidate and its acceptance, not a fix
straight into the release.

## Steps

### 1. Accept what came after rc.4, on the reference Pi

The reference Pi already runs it. No new tag needed.

- [ ] Backup and restore, B1 to B10
      ([acceptance](general_open_backup-and-restore.md#acceptance)). B2 and B8
      need a new card; they can move to step 3.
- [ ] The app finds its Pi again, A1 to A8, on the iPhone
      ([acceptance](general_open_app-finds-its-pi.md#acceptance)). A6 follows
      from B2.
- [ ] The app on the iPhone: what came since rc.2 (demo, title bar, About and
      licenses, update notice on the "Your Pi" card, a station change shows
      "Switching to …"), and the update dialog's path for a phone that
      already trusts the Pi's CA, which was never tested.

### 2. Release candidate rc.5

- [ ] Plans brought up to date with step 1: the acceptance results and status
      lines of [backup and restore](general_open_backup-and-restore.md) and
      [the app finds its Pi](general_open_app-finds-its-pi.md).
- [ ] Tag `v1.0.0-rc.5` on `develop` (owner approves); images on Docker Hub.
- [ ] App: a release candidate as well if it changed since `0.9.0-rc.4`.

### 3. Acceptance of rc.5 on a freshly flashed card

As a new installation for a customer. Each part is implemented and waits for
this run.

- [ ] Installer: empty Raspberry Pi OS Lite card to a running system with
      HTTPS, controller over USB and audio on all outputs
      ([installer](general_open_installer.md#acceptance-for-100)).
- [ ] Guided setup, I7: rooms, inputs, playback mapping, first password,
      stations, results ([guided setup](general_open_guided-first-time-setup.md)).
- [ ] The rc.4 fixes: a guest is asked to log in before the setup shutdown
      once a password exists (#232), "Newer installed" for the web/gateway row
      (#233), audio readiness after the save (#234).
- [ ] Backup and restore on the new card: B2 and B8 if moved from step 1.
      A backup made on the candidate names its software version in
      `manifest.json` (`1.0.0-rc.5`); on a development build it is `null`,
      because the updater knows no release version there (seen in B1).
- [ ] Delivery to another network: prepared at home, then moved to a network
      the Pi has never seen (a phone hotspot will do), without a cable and
      without a laptop: the open hotspot `musicpi-setup` appears, the phone
      chooses the network, the Pi joins it, `https://musicpi.local` works and
      radio plays ([Wi-Fi bootstrap](general_open_wifi-bootstrap.md),
      [network relocation](general_open_network-relocation.md)). With a cable
      plugged in no hotspot appears; pulling the cable while music plays
      continues over Wi-Fi.
- [ ] Updates through the channels, as the installer acceptance describes: on
      Stable the candidate is up to date; Stable → Development offers a newer
      development build and installs it in all three steps.
- [ ] The app against the new card: first setup, finding the Pi, a station
      change, the update notice.
- [ ] The reference Pi keeps updating normally.

### 4. Fixes

- [ ] What step 3 finds is fixed on `develop`, then the next candidate
      (`rc.6`, …) and its acceptance, limited to what changed plus a short
      check of the rest. Repeat until a candidate passes.

### 5. Release `v1.0.0` of the Pi software

- [ ] Release notes: what 1.0.0 brings compared with `0.9.1`, how to update,
      known limits.
- [ ] Pull request `develop` → `main` (owner approves the merge).
- [ ] Tag `v1.0.0` on the commit of the accepted candidate (owner approves the
      `release` environment); Docker `latest` moves to 1.0.0.
- [ ] Check: a Pi on Stable with a candidate is offered `1.0.0` and installs
      it; the reference Pi on Development moves to Stable once `develop` has a
      commit after `v1.0.0`.

### 6. Final app version

After `v1.0.0`, because the app relies on its API.

- [ ] Version number per [D2](#open-decisions), `versionCode` raised, tag
      without a suffix, so GitHub does not mark it as a pre-release.
- [ ] Release notes on the GitHub release.
- [ ] The app's [Android guide](https://github.com/itcorner/MusicPi/blob/main/docs/install-android.md):
      "so far there are only release candidates" replaced; Obtainium without
      "Include prereleases" now finds the release.
- [ ] iPhone per [D3](#open-decisions).

### 7. After the release

- [ ] Plans with target 1.0.0 renamed to `done`, or their leftovers moved:
      the rest of [safe configuration changes](web_open_safe-configuration-changes.md)
      (preview, field errors, conflict comparison, recoverable transaction),
      [automatic backups](general_new_automatic-backups.md), the parts of
      [network relocation](general_open_network-relocation.md) left for later
      (D1).
- [ ] Known follow-ups: the Pi's journal is not kept across restarts although
      `/var/log/journal` exists; clock and network diagnostics.

## Open decisions

| # | Question | Recommendation |
|---|---|---|
| D1 | Network relocation: which of the undecided points belong in 1.0.0? Docker ranges against the new LAN (4), clock (5), operator and user access (6), special networks (7), interaction with the hotspot (8). The web certificate, the agent by name and the egress DNS resolver are implemented. | Decide after the move test in step 3: what breaks there goes into 1.0.0, the rest after it. |
| D2 | App version number of the final version: `0.9.0` as so far, or `1.0.0` together with the Pi? | Open. |
| D3 | iPhone: only through Xcode (with a free Apple ID the app runs for 7 days, then has to be installed again), or TestFlight or the App Store (needs the paid Apple developer account)? | Open. Xcode is enough for the owner's own phones; for customers' iPhones it is not. |
| D4 | Android has only run in the emulator, which cannot see the network's announcements. A real Android phone for rc.5 (discovery, finding the Pi again, app lock)? | Yes, if one can be borrowed; otherwise the final release names it as untested on real Android phones. |

## Log

| Date | Step | Result |
|---|---|---|
| 2026-12-13 | Plan written | State as above. |
| 2026-12-19 | 1, B1 | Passed. Backup from the reference Pi (development build `8a00dc5`), 1487 bytes, four members: zones, inputs with their outputs, five favorites, each output's station, release channel. No password hash, keys, tokens or Wi-Fi data; sizes and SHA-256 match the manifest; installation ID as in the API and the announcement. `software_version` is `null` on a development build: checked again in step 3. |
| 2026-12-19 | 1, B4 | Passed, through `POST /api/admin/backup/check` (the check the System page uses; how the page shows the messages belongs to B6). One byte changed: "config.json does not match its checksum"; cut in half: "not a backup of this Pi, or it is damaged"; extra or missing member: "parts of it are missing or unexpected"; newer format and newer configuration schema: `newer`, "made by a newer version … Update this Pi first". The intact backup passed ("The same configuration as now"). Installation ID, zones, inputs, favorites and configuration revision unchanged afterwards. Finding: "not a backup of this Pi" reads as if another Pi's backup were refused, which B3 and B10 allow. |
| 2026-12-19 | 1, B7 | Passed, through the API as the System page does it (check, password again, save with the restore token). A test backup with zone 1 renamed: restored, then "Undo the last restore" brought the current configuration back, a second undo the older one again, a third the current one. Each restore wrote a safety copy; release channel and installation ID unchanged; certificate (SHA-256 `6C:9F:…:64:A8`) and password unchanged. |
| 2026-12-19 | 1, B10 | Passed. A test backup with another installation ID and name, zone 2 renamed, restored with "keep this Pi separate": the configuration came from the backup, the installation ID stayed `86eae0dc…` (API and announcement); undone afterwards. At the end zones, inputs, favorites, configuration revision, installation ID and certificate were as before, all three outputs playing. B9 (setup opened and left) is a browser test: with B6. |

## Related

- [Installer](general_open_installer.md)
- [Guided first-time setup](general_open_guided-first-time-setup.md)
- [Wi-Fi bootstrap](general_open_wifi-bootstrap.md)
- [Moving the installation to another network](general_open_network-relocation.md)
- [Backup and restore](general_open_backup-and-restore.md)
- [The app finds its Pi again](general_open_app-finds-its-pi.md)
- [Release channels](general_done_release-channels.md)
- [Docker image release](../documentation/docker-image-release.md)
