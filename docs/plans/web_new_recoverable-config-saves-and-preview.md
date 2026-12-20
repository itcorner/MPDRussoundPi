# Recoverable configuration saves and a preview before saving

Status: **new** (2026-12-19): planned for after 1.0.0, not started. Takes over
what remained of [safe configuration changes](./web_done_safe-configuration-changes.md)
and of the [guided first-time setup](./general_done_guided-first-time-setup.md)
(I2, the I3 remainder, the rest of I0), which the owner deferred on 2026-11-29.

## What exists

- Every save carries the configuration's revision (`X-Config-Revision`): a
  missing one is refused with `428`, a stale one with `409`, and the editor
  keeps the user's edits ([PR #56](https://github.com/itcorner/MPDRussoundPi/pull/56)).
- Configuration and runtime state are each written atomically and durably,
  through one owner, the [config and state store](../../web/config_store.py).
- A restore keeps a safety copy and can be undone
  ([backup and restore](./general_done_backup-and-restore.md)).

What is missing is described below. Each part can be planned and shipped on its
own.

## 1. Recoverable save of configuration and state (I2)

State is written before the configuration, each file on its own. A failure or a
power cut between the two writes can leave them inconsistent. Wanted: a save
that either completes or is recognized and repaired at the next start, without
overwriting later valid edits.

- Finish the I0 inventory first: every reader and writer of both files, start
  paths, supported mounts, reproductions of the failures (stale save,
  state-before-config failure). Design notes:
  [recoverable persistence protocol](./general_done_guided-first-time-setup.md#recoverable-persistence-protocol)
  and [config and state store](./general_done_guided-first-time-setup.md#config-and-state-store-first-step-of-i2).
- Then choose the protocol (journal, pending record, reconciliation at start)
  and implement it inside the store.

## 2. Preview, field errors and conflict comparison (I3 remainder)

- **Preview:** the server checks a complete candidate and lists the
  consequential changes before anything is saved: connection or mode, removed
  zones or bindings, affected shortcuts, a reconnect or a possible loss of
  control.
- **Structured field errors:** the server names the field that is wrong, and
  the editor shows the message at that field.
- **Conflict comparison:** on a `409`, the editor shows what changed meanwhile
  and lets the user reload, compare and apply again on purpose; conflicting
  changes are never merged silently.
- Overridden saved values stay as they are, and effective and saved values stay
  distinguishable ([inline override metadata](./web_done_effective-config-overrides.md)).

## Acceptance

Taken over from the safe configuration changes plan:

- [ ] Stale-editor and interrupted-save cases reproduced; all writers, locking
  and state ownership documented before the transaction semantics are chosen.
- [ ] Concurrent tabs and cooperating writers, stale and identical revisions,
  invalid submissions and kept drafts tested; configuration overrides and the
  serial mode are neither persisted nor removed by accident.
- [ ] Failures injected before, between and after the writes, during recovery
  and after an interrupted restart: a documented consistent outcome, no silent
  data loss, clear messages.
- [ ] Preview and the conflict and recovery flows usable on a phone and with a
  screen reader; the migration checked without changing a running
  installation.

## Related

- [Safe configuration changes](./web_done_safe-configuration-changes.md): the
  revision and conflict protection that exists.
- [Guided first-time setup](./general_done_guided-first-time-setup.md): the
  detailed design of I0 to I3.
- [Automatic backups](./general_new_automatic-backups.md).
