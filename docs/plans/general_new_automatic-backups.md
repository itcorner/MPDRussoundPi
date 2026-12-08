# Automatic backups

Status: **new** (2026-12-08): planned for after 1.0.0 (*decided* by the owner);
the target for copies off the Pi is not decided. Builds on
[backup and restore](./general_open_backup-and-restore.md), which brings the
backup file, the manual download, both restores and one safety copy before a
restore in `v1.0.0-rc.5`.

## Goal

The owner does not have to remember to download a backup:

- mistakes in normal editing (a deleted room, a wrong source) can be undone;
- a dead card loses at most the changes since the last automatic copy.

## Two parts

A copy that lives only on the Pi does not survive the card, so the two parts
solve different problems.

### 1. Snapshots on the Pi

- The Pi writes a backup file, in the format of
  [backup and restore](./general_open_backup-and-restore.md#backup-file), after
  every saved configuration change. The last 10 are kept (*to decide*: number,
  or age).
- The safety copy before a restore becomes one of them, so there is a single
  list instead of a list plus one extra file.
- The "Backup and restore" panel on the Status page lists them with the date and
  what changed ("Zones changed"), each with "Download" and "Restore". "Restore"
  opens the normal restore workflow.
- They undo mistakes. They do not help when the card dies, and the panel says
  so.
- A backup is a few KB (the example configuration has about 2 KB), so even 10
  of them do not matter for the card's space or wear.

### 2. A copy off the Pi

Candidates (*to decide*):

| Target | How | For | Against |
|---|---|---|---|
| The phone app | the app fetches a backup when the configuration revision changed and keeps the last few on the phone; restore by sharing the file to the browser | no setup at all; the phone is with the owner and already trusts the Pi | the download needs the administrator or a separate permission for the app; only phones with the app |
| USB stick in the Pi | a host-side job copies each snapshot to a stick with a known label | works without network or phone | mounting and writing on the host (the container cannot); a stick gets lost or unplugged |
| Network share (SMB) | the Pi copies to a share on a NAS | familiar for NAS owners | share credentials stored on the Pi, more setup and more ways to fail |

Proposal: the phone app first, because it costs the owner nothing. That needs a
way for the app to fetch a backup without the administrator password. The file
holds no secrets, and guests can already read the configuration on `/config`,
so a read-only backup download for anyone on the network may be acceptable.
That needs a decision, not an assumption.

## Steps

- [ ] Decide: number or age of the snapshots; the first target off the Pi; how
      the app may fetch a backup.
- [ ] Snapshots: writing after a saved change, retention, the list in the panel;
      the safety copy before a restore becomes a snapshot.
- [ ] The first target off the Pi.
- [ ] Acceptance, then rename this plan to `done`.

## Related

- [Backup and restore of an installation](./general_open_backup-and-restore.md)
- [The phone app finds its Pi again](./general_open_app-finds-its-pi.md)
