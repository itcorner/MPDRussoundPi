# Idea: factory reset

Status: **idea, not scheduled** (owner, 2026-12-20): after 1.0.0.

## Goal

Bring an installed Pi back to the state right after the installer: no
configuration, the guided setup opens again, as on a freshly flashed card,
but without flashing and reinstalling. Uses:

- a Pi that goes to another customer, or back to the owner;
- starting over after a configuration that went wrong;
- tests of the first setup (I7, #232, B8) without a new card: in the 1.0.0
  acceptance each of them cost a reflash and an installation.

## What a reset would remove, keep or decide

| Part | Proposal | To decide |
|---|---|---|
| Configuration: controllers, zones, inputs, shortcuts | Removed | |
| Runtime state of the rooms | Removed | |
| Radio stations: favorites and each output's station | Removed | |
| Administrator password | Removed: whoever opens the setup first sets it, as after the installer | How the reset itself is protected (password again, as for a restore) |
| Installation ID | New: phones treat it as another Pi | Or keep it, for "start over on the same Pi" |
| Certificate authority and web certificate | New, so a former owner's devices no longer trust it | Or keep: every device would have to trust the Pi again |
| Wi-Fi networks | Removed, so the hotspot appears away from the cable | Or keep the current one |
| Release channel | Back to the installed version's channel | |
| Backup records, safety copy | Removed | |
| Software: images, tooling, audio side, packages | Kept | |
| The operator's SSH access and passwordless sudo | Kept | |

## Open questions

- Where it starts: the System page (administrator, password again, a clear
  warning and a typed confirmation), and from the operator's computer
  (`tool.install_host` or the updater) for a Pi nobody can sign in to.
- One reset, or two levels: "configuration only" (keep identity, CA and
  Wi-Fi) and "everything" (as for a new owner).
- Offer a backup download right before the reset.
- Whether the updater does it (it already owns backup, restore and the
  installation ID) and how a reset interrupted by a power cut ends: like the
  [recoverable configuration saves](./web_new_recoverable-config-saves-and-preview.md).
- How the phone app reacts: a reset Pi with a new ID and CA looks like a new
  Pi; with the old ID and a new CA it asks the "reinstalled" question.

## Related

- [Backup and restore](./general_done_backup-and-restore.md): the opposite
  direction, and the safety copy.
- [Guided first-time setup](./general_done_guided-first-time-setup.md): what
  the Pi shows after the reset.
- [Wi-Fi bootstrap](./general_done_wifi-bootstrap.md): the hotspot after the
  Wi-Fi networks are removed.
