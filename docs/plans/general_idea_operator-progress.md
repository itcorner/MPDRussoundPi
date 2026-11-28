# Idea: progress output for the manual operator

Status: **idea** (2026-11-28, requested by the user after the `0.9.1-rc.1`
operator update). Planned right after `0.9.1`, on `develop`; it changes only
the operator tooling, not the images.

## Problem

After `approve <operation>`, `tool.deployment_operator deploy` prints nothing
until the final result, about three minutes for an update of the reference Pi.
The target side writes nothing either (its `.ssh.log` stays empty), so the
operator cannot tell a slow step from a hang.

## Proposal

- The target sends progress messages over the existing channel at each step:
  off-host backup, image transfer and load, staging, switching the containers,
  each required check (containers, http, backend, playback), cleanup and
  retention.
- The controller prints one timestamped line per step to stderr by default,
  for example `[21:33:40] Backup verified (63 MB). Transferring images…`;
  `--verbose` adds sizes, durations and per-check details.
- The JSON result on stdout and the evidence files stay unchanged; progress
  messages are informational and never decide success.
- Recovery (`restore`) and first installs show the same steps.
- Useful for the installer for `1.0.0` ([idea](general_idea_installer.md)), which
  runs the same operator.
