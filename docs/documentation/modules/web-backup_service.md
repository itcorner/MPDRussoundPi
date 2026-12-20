# `web/backup_service.py`

## Documentation

Backups and restores for the web application
([backup and restore](../../plans/general_open_backup-and-restore.md)).
`BackupService` keeps a checked backup between the check and the save (one per
administrator session, for 30 minutes), writes the single safety copy before a
restore on an installed Pi (`<data>/backups/before-restore.musicpi-backup`) and
remembers when the last backup was downloaded and for which configuration
revision (`<data>/backups/backup-status.json`). `pi_name` picks the Pi's short
name from its certificate names.

The routes are in `web/russound_server.py` (`/api/admin/backup*`, and the
restore headers on `POST /api/config`); see [web/API.md](../../../web/API.md).

## Requirements

- Python 3.11+, standard library only.

## Test Cases

[Backup and restore web tests](../../../tests/test_backup_restore_web.py) run
the server against the real updater socket: download and its record, the
safety copy and its undo (twice), the password asked again on an installed Pi,
the identity question, damaged files, a checked backup bound to its session,
and the restore in the first setup.
