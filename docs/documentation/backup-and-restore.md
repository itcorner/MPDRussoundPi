# Back up and restore

How to keep a copy of your installation and bring it back: onto a new SD card,
onto a replacement Pi, or onto the same Pi after a change you want to undo.
Background and decisions: [the plan](../plans/general_open_backup-and-restore.md).

## What a backup holds

| In the backup | Not in the backup |
|---|---|
| Controllers, rooms (zones), sources (inputs), shortcuts and the connection to the controller | The administrator password: you choose it again when you restore |
| The radio stations: the favorites and the station each playback output plays | The Pi's certificate and its keys: a new Pi gets new ones |
| The update channel (stable or development) | Wi-Fi networks and passwords |
| Which Pi this is (its installation ID), so phones find it again | Power, source and volume of the rooms right now |

The file holds no passwords or keys. You can open it on a computer: it is a zip
archive of readable text files. Each part carries a checksum, so a damaged file
is refused before anything changes.

## Make a backup

1. Open the **System** page and sign in (admin mode).
2. In **Backup and restore**, choose **Download backup**. The browser saves a
   file such as `musicpi-2026-12-08.musicpi-backup`.
3. Keep it somewhere other than the Pi: on your phone, your computer or a cloud
   drive. A copy on the Pi does not survive a broken SD card.

The panel shows when you last downloaded a backup. When it says **Back up
again**, the configuration changed since then: download a new one.

## Restore onto a new SD card or a replacement Pi

1. Install the new card as usual ([install a new Pi](./install-new-pi.md)),
   up to the point where the browser shows the guided setup.
2. On the welcome step, choose **Restore from a backup**.
3. Choose the administrator password. It is never taken from the backup.
4. Choose the backup file. The Pi checks all of it first; nothing changes yet.
5. **Check the backup** shows what it holds. When the backup comes from
   another Pi, it asks **Which Pi is this?**
   - **This Pi replaces the one in the backup** (the usual choice): phones
     and the app treat it as the same Pi.
   - **Keep this Pi separate**: for a second Pi with the same rooms. Two Pis
     should never share an identity.
6. **Review and restore** shows everything filled in. If the new Pi is wired
   differently (another serial adapter or gateway), go **Back** to the
   Connection step and change it there.
7. Choose **Restore**. The results show what was restored, the controller,
   the playback agent and the radio stations.

**Trust the Pi again on each device.** A new card creates a new certificate
authority. Open `http://musicpi.local/ca/` on every phone and computer that used
the old Pi and trust it once, as after the first installation. The phone app
asks the same: "Your Pi was set up again". Compare the fingerprint before you
confirm.

## Restore on an installed Pi

To go back to an earlier configuration on the same Pi:

1. Open the **System** page, sign in, and choose **Restore from a backup…** in
   **Backup and restore**.
2. Choose the file and check what it holds. **Compared with now** lists what
   changes, or says **The same configuration as now**.
3. Review and choose **Restore**. You are asked for the administrator password
   again, because the whole configuration is replaced.

Before it saves anything, the Pi keeps a **safety copy** of the current state.

## Undo the last restore

After a restore on an installed Pi, **Backup and restore** on the System page
offers:

- **Undo the last restore**: brings back the state from before it, through the
  same steps (check, review, Restore). An undo keeps a safety copy as well, so
  it can be undone too.
- **Download the safety copy**: keeps that state as a file.

There is only one safety copy: the next restore replaces it. It does not help
when the SD card breaks; only a downloaded backup does.

## If something goes wrong

| Message | What it means |
|---|---|
| The backup is damaged … does not match its checksum | The file changed since it was made, for example a broken download. Use another copy. |
| This file is not a backup (.musicpi-backup) | Another file was chosen, or the download was cut off. Download the backup again. A backup of another Pi is fine. |
| This backup was made by a newer version of the software | Update this Pi on the System page first, then restore. |
| The checked backup is no longer available | More than 30 minutes passed since the check, or you signed in again. Choose the file again. |
| Radio stations: not restored | The playback output does not exist on this Pi, or the station was a stream that only the installer can add. Choose it on the Playback page. |

A restore that is interrupted (power cut, closed browser) before **Restore**
changes nothing. One interrupted while saving can simply be started again.
