# `web/installation_backup.py`

## Documentation

The backup file of an installation
([backup and restore](../../plans/general_open_backup-and-restore.md)): `build`
writes the zip archive (manifest with sizes and SHA-256 checksums, the
configuration in its schema version, the stations and the release channel),
`read` checks one completely and returns a `Backup` or raises `BackupError`
(`NewerBackupError` for a file from a newer version). A file is refused when it
is not a zip archive, a member is missing or extra, a size or checksum differs,
or any content fails the same checks as the configuration API. Stream URLs,
passwords, keys and tokens never enter a backup; `stations_from_playback` keeps
only keys, TuneIn IDs and names.

## Requirements

- Python 3.11+, standard library only (plus `web.config_types` and
  `mpdrussoundpi.common.dataschema`).

## Test Cases

[Backup file tests](../../../tests/test_installation_backup.py): round trip,
no secrets in the file, one changed byte, every flipped byte refused cleanly,
truncated and foreign files, missing and extra members, newer format and newer
configuration schema, invalid content with matching checksums, stream URLs in
the stations, the file name.
